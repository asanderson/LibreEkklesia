"""Rehearse an install on a throwaway machine, with images that were built there.

For a CI runner (the Bundle workflow), never for a server: it installs packages, changes the
machine's update settings and starts the site on ports 80 and 443. Run it as root from the
repository root, once the two images are built and named as IMAGES below names them (the
workflow's "Build the images" step):

    sudo python3 -I deploy/rehearsal.py --throwaway-machine

A release cannot be checked before it exists, so the signature checks are left out here, and so
is the pull of the images by digest, which needs a registry. The unit tests cover the checks
with a stand-in for cosign, and the Release workflow's last job runs the whole installer against
the real release. Everything else after the checks runs for real, through the installer's own
functions: the server's packages and update settings, the files in /opt/libreekklesia, the
start, and a second start over the first, which is what a move to a newer release does. The
workflow then checks the site and runs the uninstaller as an operator would.
"""

import argparse
import dataclasses
import json
import os
import pathlib
import shutil
import stat
import sys
import tempfile
from collections.abc import Sequence

# The installer is the file beside this one. "python3 -I" leaves this folder off the module
# search path, so it is named here; it is the repository's own folder.
DEPLOY = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(DEPLOY))

import install  # noqa: E402

VERSION = "0.0.0"
# The images of this checkout, under names of their own. compose.yaml falls back to the names
# in FALLBACKS when .env names no image, so those must be gone: the site then starts only if
# Compose takes the names from the .env that the installer writes.
IMAGES = {"web": "libreekklesia-web:rehearsal", "caddy": "libreekklesia-caddy:rehearsal"}
FALLBACKS = ("libreekklesia-web:dev", "libreekklesia-caddy:dev")
KIT = {
    "compose.yaml": DEPLOY.parent / "compose.yaml",
    "install.py": DEPLOY / "install.py",
    "uninstall.py": DEPLOY / "uninstall.py",
}


class RehearsalError(Exception):
    """The install did not leave the machine as it should."""


def expect(condition: object, problem: str) -> None:
    if not condition:
        raise RehearsalError(problem)


def release() -> dict[str, object]:
    """A release.json for the images and files of this checkout. Nothing signs it."""
    return {
        "schema": install.MANIFEST_SCHEMA,
        "version": VERSION,
        "tag": f"v{VERSION}",
        "commit": "0" * 40,
        "images": dict(IMAGES),
        "files": {name: install.file_hash(path) for name, path in KIT.items()},
    }


def stage(folder: pathlib.Path, manifest: dict[str, object]) -> None:
    """What the installer would have downloaded and checked."""
    for name, source in KIT.items():
        shutil.copyfile(source, folder / name)
    (folder / install.MANIFEST).write_text(json.dumps(manifest))
    (folder / install.BUNDLE).write_text("{}")


def check(host: install.Host, plan: install.Plan) -> str:
    """Check what the install left on the machine; return the site's secret key."""
    folder = host.path(install.INSTALL_DIR)
    foreign = host.foreign(folder)
    if foreign is not None:
        found = foreign.lstat()
        raise RehearsalError(
            f"{foreign} is not root's alone: it belongs to user {found.st_uid} with the mode "
            f"{stat.filemode(found.st_mode)}"
        )
    for name, source in KIT.items():
        expect(
            install.file_hash(folder / name) == install.file_hash(source),
            f"{folder / name} is not this checkout's {name}",
        )
    expect(install.installed_version(host) == VERSION, "release.json does not record the version")
    env = folder / ".env"
    found = env.stat()
    expect(
        stat.S_IMODE(found.st_mode) == stat.S_IRUSR | stat.S_IWUSR and found.st_uid == 0,
        f"{env} is not readable by root alone",
    )
    settings = install.read_env(env)
    expect(settings.get("LIBREEKKLESIA_HOST") == plan.site, f"{env} has another site address")
    for name, image in IMAGES.items():
        expect(
            settings.get(f"LIBREEKKLESIA_{name.upper()}_IMAGE") == image,
            f"{env} does not name the {name} image",
        )
    key = settings.get("DJANGO_SECRET_KEY", "")
    expect(len(key) >= install.SECRET_KEY_LENGTH, f"{env} has no secret key")
    expect(
        host.path(install.APT_CONF).read_text() == install.apt_conf(plan),
        f"{install.APT_CONF} does not hold the plan's update settings",
    )
    return key


def rehearse(host: install.Host) -> None:
    install.check_server(host)
    folder = host.path(install.INSTALL_DIR)
    expect(not folder.exists(), f"{folder} is there already: this is not a fresh machine")
    plan = install.Plan(
        site=install.DEFAULT_SITE,
        channel=install.DEFAULT_CHANNEL,
        version=VERSION,
        auto_reboot=False,
        reboot_time=install.DEFAULT_REBOOT_TIME,
    )
    manifest = release()
    # Before anything changes: the images must be here, which also shows that Docker runs.
    for image in IMAGES.values():
        expect(
            host.succeeds(["docker", "image", "inspect", image]),
            f"The image {image} is not here: build and name the images as the Bundle workflow "
            "does.",
        )
    for image in FALLBACKS:
        expect(
            not host.succeeds(["docker", "image", "inspect", image]),
            f"The image {image} is here. Remove that name, or a start would not show that "
            "Compose takes the images from .env.",
        )
    install.make_folder(folder)
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        staged = pathlib.Path(staging)
        stage(staged, manifest)
        # The installer's own steps after its checks, in its order, less the pull.
        host.say("Rehearsal: a first install.")
        install.place_uninstaller(host, staged)
        install.prepare_server(host, plan)
        install.start(host, plan, manifest, staged)
        key = check(host, plan)
        host.say("Rehearsal: the same again over it, as a move to a newer release does.")
        later = dataclasses.replace(plan, auto_reboot=True, reboot_time="04:30")
        install.place_uninstaller(host, staged)
        install.prepare_server(host, later)
        install.start(host, later, manifest, staged)
        expect(check(host, later) == key, "the second start changed the site's secret key")
    expect(
        sorted(entry.name for entry in folder.iterdir())
        == sorted([".env", install.MANIFEST, install.BUNDLE, *KIT]),
        f"{folder} holds other files than an install should",
    )
    host.say("Rehearsal: the install is as it should be.")


def main(argv: Sequence[str] | None = None) -> int:
    cli = argparse.ArgumentParser(
        description="Rehearse an install with locally built images. It changes this machine."
    )
    cli.add_argument(
        "--throwaway-machine",
        action="store_true",
        required=True,
        help="say that this machine is a CI runner that is thrown away afterwards",
    )
    cli.parse_args(argv)
    host = install.Host()
    os.umask(install.UMASK)  # as the installer's own start does
    try:
        rehearse(host)
    except (RehearsalError, install.InstallError) as error:
        host.say(f"error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
