"""Remove LibreEkklesia from a server.

Run it as root:

    sudo python3 /opt/libreekklesia/uninstall.py                      # asks first
    sudo python3 /opt/libreekklesia/uninstall.py --yes                # asks nothing; keeps data
    sudo python3 /opt/libreekklesia/uninstall.py --yes --delete-data  # removes the data too

docs/installation.md is the guide. The script stops and removes the containers, their network
and their images, the automatic-update settings that the installer wrote, and the files in
/opt/libreekklesia.

The church's data stays unless --delete-data is given: the database, uploaded files, the
generated site and the web server's certificates, which all live in Docker volumes. With the
data, two files stay in /opt/libreekklesia: .env, which holds the site's secret key and address
for a later install to pick up, and this script, for deleting the data later. Docker and the
server's other packages always stay.

The script uses the standard library only and needs no other file, so it works on its own.
"""

import argparse
import os
import pathlib
import shutil
import subprocess
import sys
from collections.abc import Sequence

PROJECT = "libreekklesia"
INSTALL_DIR = "/opt/libreekklesia"
# The installer's settings for automatic updates (deploy/install.py).
APT_CONF = "/etc/apt/apt.conf.d/52libreekklesia"
IMAGE_SETTINGS = ("LIBREEKKLESIA_WEB_IMAGE", "LIBREEKKLESIA_CADDY_IMAGE")
# What stays in the install folder while the data is kept.
KEPT_WITH_DATA = (".env", "uninstall.py")
CONFIRM_DELETE = "DELETE"


class UninstallError(Exception):
    """The uninstall can't go on. The message tells the operator why."""


class Declined(UninstallError):
    """The operator said no. Not a fault, so it is reported without "error"."""


class Host:
    """The server, as the uninstaller uses it. Tests replace the methods."""

    def __init__(self, root: pathlib.Path = pathlib.Path("/")) -> None:
        self.root = root

    def path(self, absolute: str) -> pathlib.Path:
        return self.root / absolute.lstrip("/")

    def is_root(self) -> bool:
        return os.geteuid() == 0

    def interactive(self) -> bool:
        return sys.stdin.isatty()

    def ask(self, prompt: str) -> str:
        return input(prompt)

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def run(self, command: Sequence[str]) -> None:
        # The commands are the fixed ones in this file; nothing outside chooses a program.
        subprocess.run(command, check=True)  # noqa: S603

    def output(self, command: Sequence[str]) -> str:
        result = subprocess.run(  # noqa: S603
            command, check=True, stdout=subprocess.PIPE, text=True
        )
        return result.stdout

    def succeeds(self, command: Sequence[str]) -> bool:
        try:
            result = subprocess.run(  # noqa: S603
                command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except FileNotFoundError:
            return False
        return result.returncode == 0


def confirm(host: Host, question: str) -> bool:
    """A yes-or-no question whose default is no."""
    while True:
        answer = host.ask(f"{question} [y/N]: ").strip().lower()
        if answer in ("", "n", "no"):
            return False
        if answer in ("y", "yes"):
            return True
        host.say("Please answer y or n.")


def settle(host: Host, *, yes: bool, delete_data: bool) -> bool:
    """Ask what is still open, unless told not to. Returns whether the data goes too."""
    if yes:
        return delete_data
    if not host.interactive():
        raise UninstallError(
            "There is nobody to ask: run with --yes to remove LibreEkklesia and keep its data, "
            "or with --yes --delete-data to remove the data too."
        )
    host.say("This removes LibreEkklesia from this server: its containers, images and the files")
    host.say(f"in {INSTALL_DIR}. Docker and the server's other packages stay.")
    if not confirm(host, "Remove LibreEkklesia?"):
        raise Declined("Nothing was changed.")
    host.say()
    host.say("The church's data is the database, uploaded files, the generated site and the")
    host.say("web server's certificates. Kept data is used again by a later install.")
    if not delete_data:
        delete_data = confirm(host, "Delete the church's data too? This cannot be undone.")
    if delete_data:
        typed = host.ask(f"Type {CONFIRM_DELETE} to delete the data for good: ").strip()
        if typed != CONFIRM_DELETE:
            raise Declined("Nothing was changed.")
    return delete_data


def read_env(path: pathlib.Path) -> dict[str, str]:
    """The KEY=value lines of a .env file, if it exists."""
    if not path.is_file():
        return {}
    settings: dict[str, str] = {}
    for line in path.read_text().splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() and not key.lstrip().startswith("#"):
            settings[key.strip()] = value.strip()
    return settings


def remove_containers(host: Host, *, delete_data: bool) -> None:
    folder = host.path(INSTALL_DIR)
    # With the compose file the project is found by its folder; without it, by its name.
    project = (
        ["--project-directory", str(folder)]
        if (folder / "compose.yaml").is_file() and (folder / ".env").is_file()
        else ["--project-name", PROJECT]
    )
    down = ["docker", "compose", *project, "down", "--remove-orphans"]
    host.run([*down, "--volumes"] if delete_data else down)
    if delete_data:
        # Any volume of the project that the compose file no longer names.
        volumes = host.output(
            [
                "docker",
                "volume",
                "ls",
                "--quiet",
                "--filter",
                f"label=com.docker.compose.project={PROJECT}",
            ]
        ).split()
        if volumes:
            host.run(["docker", "volume", "rm", *volumes])
    for name in IMAGE_SETTINGS:
        image = read_env(folder / ".env").get(name)
        # An image that another container still uses stays; that is not an error.
        if image and not host.succeeds(["docker", "image", "rm", image]):
            host.say(f"Left the image {image} in place.")


def remove_files(host: Host, *, delete_data: bool) -> None:
    host.path(APT_CONF).unlink(missing_ok=True)
    folder = host.path(INSTALL_DIR)
    if not folder.is_dir():
        return
    if delete_data:
        shutil.rmtree(folder)
        return
    for entry in folder.iterdir():
        if entry.name in KEPT_WITH_DATA:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    if not any(folder.iterdir()):
        folder.rmdir()


def uninstall(host: Host, *, yes: bool, delete_data: bool) -> None:
    if not host.is_root():
        raise UninstallError(f"Run this as root: sudo python3 {INSTALL_DIR}/uninstall.py")
    delete_data = settle(host, yes=yes, delete_data=delete_data)
    if host.succeeds(["docker", "compose", "version"]):
        remove_containers(host, delete_data=delete_data)
    else:
        host.say("Docker Compose is not here, so there are no containers to remove.")
    remove_files(host, delete_data=delete_data)
    host.say()
    if delete_data:
        host.say("LibreEkklesia and its data are removed.")
    else:
        host.say("LibreEkklesia is removed. Its data is kept in Docker volumes, and its secret")
        host.say(f"key and address in {INSTALL_DIR}/.env: a later install uses them again.")
        host.say("To delete the data later:")
        host.say(f"  sudo python3 {INSTALL_DIR}/uninstall.py --yes --delete-data")
    host.say("Docker and the server's other packages were left alone.")


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        prog="uninstall.py",
        description="Remove LibreEkklesia from this server. Without --yes it asks first. The "
        "church's data is kept unless --delete-data is given.",
    )
    cli.add_argument(
        "--delete-data",
        action="store_true",
        help="also delete the database, uploaded files, the generated site and the "
        "certificates (default: keep them)",
    )
    cli.add_argument(
        "--yes",
        action="store_true",
        help="ask nothing: remove LibreEkklesia, and its data only with --delete-data",
    )
    return cli


def main(argv: Sequence[str] | None = None, host: Host | None = None) -> int:
    args = parser().parse_args(argv)
    host = host or Host()
    try:
        uninstall(host, yes=args.yes, delete_data=args.delete_data)
    except Declined as declined:
        host.say(str(declined))
        return 1
    except UninstallError as error:
        host.say(f"error: {error}")
        return 1
    except subprocess.CalledProcessError as error:
        host.say(f"error: this command failed: {' '.join(map(str, error.cmd))}")
        return 1
    except (KeyboardInterrupt, EOFError):
        host.say()
        host.say("Stopped.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
