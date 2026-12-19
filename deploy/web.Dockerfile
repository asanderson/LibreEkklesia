# The web image: Django under Gunicorn, and the task worker (docs/stack-decisions.md, section 7).
# Build from the repository root: docker build --file deploy/web.Dockerfile .
# Base images are pinned by digest and were at least 7 days old when chosen (section 2).
# Releases build it with tools/release_images.py, and two builds of one commit must give the same
# image (docs/releasing.md): nothing here may depend on when or where it is built.

FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS base
# Debian publishes security fixes before the Python image is rebuilt with them, and every HIGH or
# CRITICAL advisory with a fix is fixed (owner, 19 December 2026). So the base takes every update
# that Debian's snapshot archive held at one fixed time: every build, now or later, installs the
# same packages. The hashes of the snapshot's three InRelease files, which sign every package
# list, pin what it answers; a failed download stops the build instead of skipping updates. To
# take later fixes, move the time forward and put in the new hashes (docs/releasing.md). The
# accounts must come out unchanged, since a new one would record the day of the build; the logs
# and caches that record when the build ran go, and the base image's own package sources come
# back.
RUN set -eux; \
    snapshot=20261219T000000Z; \
    sources=/etc/apt/sources.list.d/debian.sources; \
    cp "$sources" /tmp/debian.sources; \
    sed -i \
        -e "s|^URIs: http://deb.debian.org/debian-security\$|URIs: https://snapshot.debian.org/archive/debian-security/$snapshot|" \
        -e "s|^URIs: http://deb.debian.org/debian\$|URIs: https://snapshot.debian.org/archive/debian/$snapshot|" \
        "$sources"; \
    test "$(grep -c '^URIs: https://snapshot.debian.org/archive/' "$sources")" -eq 2; \
    if grep -rqs 'deb\.debian\.org' /etc/apt/sources.list /etc/apt/sources.list.d; then \
        echo "the package sources still name the live archive" >&2; exit 1; \
    fi; \
    sha256sum /etc/passwd /etc/group /etc/shadow /etc/gshadow > /tmp/accounts.sha256; \
    apt-get --error-on=any -o Acquire::Check-Valid-Until=false -o Acquire::Languages=none \
        -o Acquire::Retries=5 update; \
    test "$(find /var/lib/apt/lists -name '*_InRelease' | wc -l)" -eq 3; \
    printf '%s\n' \
        "bfacad4ca61899ce20d4a0d439f29339f66541561b67506364efb88e27dee870  snapshot.debian.org_archive_debian_${snapshot}_dists_trixie_InRelease" \
        "01c6b6a0da7f5355a4a928cd15abd0da9c64c4bb45915ebf5cc991a14963582e  snapshot.debian.org_archive_debian_${snapshot}_dists_trixie-updates_InRelease" \
        "67719dfef06a0cc2781ceffc03c644a4c6ab500ffb1c231f879bc2bab24e4a5c  snapshot.debian.org_archive_debian-security_${snapshot}_dists_trixie-security_InRelease" \
        | (cd /var/lib/apt/lists && sha256sum --check --strict -); \
    DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 \
        -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
        upgrade --yes --no-install-recommends --with-new-pkgs; \
    sha256sum --check --strict /tmp/accounts.sha256; \
    mv /tmp/debian.sources "$sources"; \
    apt-get dist-clean; \
    rm -rf /var/log/apt /var/log/dpkg.log /var/log/alternatives.log /var/cache/ldconfig/aux-cache \
        /var/cache/debconf/*-old /var/lib/dpkg/*-old /tmp/accounts.sha256
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

# uv builds the virtual environment from backend/uv.lock and stays out of the final image.
FROM base AS build
COPY deploy/requirements-uv.txt /tmp/requirements-uv.txt
RUN pip install --no-cache-dir --require-hashes --only-binary :all: --requirement /tmp/requirements-uv.txt
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
COPY backend/pyproject.toml backend/uv.lock ./
# With SOURCE_DATE_EPOCH set, as release builds set it, the bytecode uv compiles records each
# source file's hash instead of its time.
ARG SOURCE_DATE_EPOCH
RUN uv sync --locked --no-dev

FROM base AS runtime
# pip comes with the Python image but never runs in this one, and the packages it bundles carry
# advisories of their own (P0-11's image scan), so it goes. The app user goes straight into
# /etc/passwd and /etc/group, because useradd would also record the day of the build; the grep
# stops the build if the name or the ID is taken already, as useradd would.
RUN python -m pip uninstall --yes --root-user-action=ignore pip \
    && ! grep -qE '^app:|^[^:]*:[^:]*:10001:' /etc/passwd /etc/group \
    && echo "app:x:10001:" >> /etc/group \
    && echo "app:x:10001:10001::/app:/usr/sbin/nologin" >> /etc/passwd \
    && mkdir -p /data/media /data/site \
    && chown -R app:app /data
COPY --from=build /app/.venv /app/.venv
COPY backend/manage.py ./
COPY backend/config ./config
COPY backend/core ./core
COPY deploy/gunicorn.conf.py ./
COPY deploy/web-healthcheck.py ./healthcheck.py
COPY --chmod=0555 deploy/web-start.sh ./start.sh
ENV PATH=/app/.venv/bin:$PATH \
    DJANGO_SETTINGS_MODULE=config.settings.production \
    LIBREEKKLESIA_DATA_DIR=/data
USER 10001:10001
EXPOSE 8000
CMD ["./start.sh"]

# The backend tests, run inside the image so they use its Python and SQLite:
# docker build --file deploy/web.Dockerfile --target test .
FROM build AS test-environment
RUN uv sync --locked

FROM runtime AS test
COPY --from=test-environment /app/.venv /app/.venv
COPY backend/pyproject.toml ./
COPY backend/tests ./tests
COPY frontend/src/api/openapi.json /frontend/src/api/openapi.json
ENV DJANGO_SETTINGS_MODULE=config.settings.test \
    LIBREEKKLESIA_DATA_DIR=/tmp/libreekklesia-test
RUN python -m pytest -p no:cacheprovider
