# The web server image: Caddy with the built browser app (docs/stack-decisions.md, section 7).
# Build from the repository root: docker build --file deploy/caddy.Dockerfile .
# Base images are pinned by digest and were at least 7 days old when chosen, apart from a release
# taken for its security fixes (section 2).
# Releases build it with tools/release_images.py, and two builds of one commit must give the same
# image (docs/releasing.md): nothing here may depend on when or where it is built.

FROM node:22.23.5-trixie-slim@sha256:f0960f8dc047f358e3fb428f36ccba21732194fa5f0cac849f401e63e62fb9e6 AS app
# Corepack installs the pnpm release that frontend/package.json names, and checks its hash.
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
# A church that runs a changed version points the footer's source link at its own published
# source (AGPL-3.0, section 13).
ARG VITE_SOURCE_URL=
# The build runs the packages' own code (Vite and its plugins), so it gets no network: nothing
# in it can fetch or send anything.
RUN --network=none pnpm run build

# Caddy, built from its source the way its own releases are built (.goreleaser.yml at v2.11.9): a
# module named caddy around Caddy's cmd/caddy/main.go, without cgo, with -trimpath, the tags
# nobadger, nomysql and nopgx, and -s -w. deploy/caddy/go.mod names the module versions and
# go.sum their hashes, and go refuses a download whose hash differs. Building Caddy here lets the
# image take a Go or module release with security fixes before Caddy publishes one (owner,
# 19 December 2026: every HIGH or CRITICAL advisory with a fix is fixed).
FROM golang:1.27.5-trixie@sha256:7431b4b97b9492df0caa432bb1ea7f2c82c7018d2f7a19ae682695d521b74ac2 AS caddy
ENV CGO_ENABLED=0 \
    GOTOOLCHAIN=local \
    GOFLAGS=-mod=readonly \
    GOPROXY=https://proxy.golang.org
WORKDIR /src/caddy
COPY deploy/caddy/go.mod deploy/caddy/go.sum deploy/caddy/main.go ./
# Only Go's module proxy, never a version control host, and go.mod and go.sum must already name
# every module: the download may not add a requirement or a hash of its own.
RUN cp go.mod go.sum /tmp/ && go mod download && cmp go.mod /tmp/go.mod && cmp go.sum /tmp/go.sum
# Compiling runs no code from the modules, and it needs no network either.
RUN --network=none GOPROXY=off \
    go build -trimpath -tags nobadger,nomysql,nopgx -ldflags '-s -w' -o /out/caddy .

# Everything the web server runs with, laid out for an image that holds nothing else: no shell,
# no package manager and no libraries, so no operating-system package is left to carry an
# advisory; the scan still reads Caddy's modules and Go's standard library in the binary. The
# root certificates, which Caddy needs to reach Let's Encrypt, and the MIME types come from
# Debian, in the Go image, with their copyright files.
FROM caddy AS rootfs
COPY deploy/Caddyfile /rootfs/etc/caddy/Caddyfile
COPY --from=app /src/frontend/dist /rootfs/srv/app
# Caddy runs as its own user, written straight into /etc/passwd and /etc/group. New volumes for
# its certificates take the ownership of /data and /config; /srv/site is the mount point for the
# public site, which the web container writes and Caddy only reads.
RUN mkdir -p /rootfs/usr/bin /rootfs/etc/ssl/certs /rootfs/data/caddy /rootfs/config/caddy \
        /rootfs/srv/site /rootfs/tmp /rootfs/usr/share/doc/ca-certificates \
        /rootfs/usr/share/doc/media-types \
    && cp /out/caddy /rootfs/usr/bin/caddy \
    && cp /etc/ssl/certs/ca-certificates.crt /rootfs/etc/ssl/certs/ca-certificates.crt \
    && cp /etc/mime.types /rootfs/etc/mime.types \
    && cp /usr/share/doc/ca-certificates/copyright /rootfs/usr/share/doc/ca-certificates/ \
    && cp /usr/share/doc/media-types/copyright /rootfs/usr/share/doc/media-types/ \
    && printf 'root:x:0:0:root:/root:/sbin/nologin\ncaddy:x:10002:10002::/home/caddy:/sbin/nologin\n' \
        > /rootfs/etc/passwd \
    && printf 'root:x:0:\ncaddy:x:10002:\n' > /rootfs/etc/group \
    && chown -R 10002:10002 /rootfs/data /rootfs/config \
    && chmod 0700 /rootfs/data/caddy /rootfs/config/caddy \
    && chmod 1777 /rootfs/tmp
# Validating provisions Caddy's local certificate authority, so it runs here, against throwaway
# storage: only /rootfs goes into the image. It runs all of Caddy's modules, and needs no network.
RUN --network=none \
    LIBREEKKLESIA_HOST=localhost XDG_DATA_HOME=/tmp/caddy-validate XDG_CONFIG_HOME=/tmp/caddy-validate \
    /rootfs/usr/bin/caddy validate --config /rootfs/etc/caddy/Caddyfile --adapter caddyfile

FROM scratch
COPY --from=rootfs /rootfs/ /
ENV PATH=/usr/bin \
    XDG_CONFIG_HOME=/config \
    XDG_DATA_HOME=/data \
    LIBREEKKLESIA_HOST=localhost
WORKDIR /srv
USER 10002:10002
EXPOSE 80 443 443/udp
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
