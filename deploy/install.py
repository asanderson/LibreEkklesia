"""Install LibreEkklesia on a server, or move an install to a newer release.

For Ubuntu 24.04 LTS on x86-64 (docs/stack-decisions.md, section 10). Run it as root:

    sudo python3 -I install.py          # asks a few questions; Enter takes the answer in brackets
    sudo python3 -I install.py --yes    # asks nothing: options, then defaults

docs/installation.md is the guide, and says where a first copy of this file comes from. What the
script does, in order:

1. Settles what to install: the site's address, and the release (a version, or the newest one
   on the public or the pilot channel).
2. Downloads cosign's release binary and checks it against the hash pinned below.
3. Checks, with cosign, that this project's Release workflow signed the release's release.json
   for that release's tag and commit (docs/releasing.md). Downloads the release's compose.yaml
   and scripts and checks them against the hashes in release.json. Checks each image's
   signature.
4. Installs Docker and Docker Compose from Ubuntu's own packages, unless Docker Compose is there
   already, and turns on the server's automatic security updates.
5. Pulls the images by digest, writes /opt/libreekklesia/.env, keeping an earlier install's
   secret key and site address, and starts the bundle.

Nothing of the server's packages, settings or containers changes until every check in step 3
has passed. After a failed check a first install removes the folder it made, and a running
install is as it was. All that can stay is cosign's own cache in root's home folder, and in an
existing install a newer copy of cosign. The script uses the standard library only, so it runs
on a fresh server.
"""

import sys

# Python puts the folder a script is in at the front of its module search path, so a file there
# with a module's name, such as argparse.py, would run as root. The guides start this script
# with "python3 -I", which leaves that folder out. Started without it, the script takes the
# folder out itself, before it imports anything else.


def script_folder_is_searched(flags: object = sys.flags) -> bool:
    """Whether Python put the script's folder on its module search path. "-I" keeps it off:
    Python 3.11 and newer show that as safe_path, older ones only as isolated. An older Python
    must get past this line too, to be told which system the installer needs."""
    return not getattr(flags, "safe_path", getattr(flags, "isolated", False))


if __name__ == "__main__" and script_folder_is_searched():
    del sys.path[0]

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import pathlib
import platform
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

REPOSITORY = "asanderson/LibreEkklesia"
SOURCE = f"https://github.com/{REPOSITORY}"
API = f"https://api.github.com/repos/{REPOSITORY}"
WORKFLOW = ".github/workflows/release.yml"
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
REGISTRY = "ghcr.io/asanderson"
IMAGES = ("web", "caddy")
# What a release carries for servers, with hashes in its signed release.json.
KIT = ("compose.yaml", "install.py", "uninstall.py")
UNINSTALLER = "uninstall.py"
MANIFEST, BUNDLE = "release.json", "release.json.sigstore.json"
MANIFEST_SCHEMA = 1

SUPPORTED_OS = ("ubuntu", "24.04")
SUPPORTED_MACHINE = "x86_64"
INSTALL_DIR = "/opt/libreekklesia"
OS_RELEASE = "/etc/os-release"
# Read after Ubuntu's own 20auto-upgrades and 50unattended-upgrades, so these settings win.
APT_CONF = "/etc/apt/apt.conf.d/52libreekklesia"
PACKAGES = ("docker.io", "docker-compose-v2")
PROJECT = "libreekklesia"
# A new server often runs its own first update when the installer starts, and holds apt's locks.
APT_LOCK_SECONDS = 300
APT_UPDATE_TRIES = 6
APT_UPDATE_PAUSE = 20

# cosign's release binary: the same version and hash as .github/actions/cosign/action.yml
# (tools/check_pins.py keeps them equal). Update both from the release's cosign_checksums.txt.
COSIGN_VERSION = "v3.1.6"
COSIGN_SHA256 = "318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6"
COSIGN_URL = (
    f"https://github.com/sigstore/cosign/releases/download/{COSIGN_VERSION}/cosign-linux-amd64"
)

DEFAULT_SITE = "localhost"
# Django wants a secret key of at least 50 characters; this many random bytes give more.
SECRET_KEY_LENGTH = 50
DEFAULT_CHANNEL = "public"
DEFAULT_REBOOT_TIME = "03:00"
CHANNELS = ("public", "pilot")

VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
COMMIT = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
CLOCK_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
# A host name or an address: letters, digits and hyphens in labels joined by dots.
SITE = re.compile(
    r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
)
START_TIMEOUT = 300
PAGE_SIZE = 100
# The pilot channel reads GitHub's list of releases, 100 to a page.
MAX_PAGES = 20
HTTP_NOT_FOUND = 404
HTTP_PORT = 80
REDIRECTS = (301, 302, 307, 308)
# No download may fill the server's disk or run without end: release.json, its signature, the
# kit's files and GitHub's answers are small, and cosign's binary is the one large file.
SMALL_FILE = 8 * 1024 * 1024
COSIGN_FILE = 400 * 1024 * 1024
DOWNLOAD_SECONDS = 900
# Every command the installer runs gets a small environment that is the same however the
# installer was started: with sudo, with "sudo -E" or from a root shell. Settings from the
# caller's environment would otherwise outrank what the installer has checked: Compose reads
# its own names and the bundle's before .env, Docker and cosign take addresses and trust
# settings from theirs, HOME and PATH decide which docker and which Compose plugin run, and apt
# reads APT_CONFIG. What passes is the language, the terminal and a proxy, if the server needs
# one to reach the network. A proxy cannot change what is installed: every file is checked
# against a signature or a signed hash.
ROOT_UID = 0
ROOT_HOME = "/root"
# What the installer writes is for root to change and for nobody else: the next run trusts
# these files. Three things could say otherwise, and the installer leaves none of them a say.
# The umask it was started with: it sets its own. Permissions that a folder hands down to what
# is made in it (a default ACL), which outrank the umask: it takes them off its own folder.
# And the moment between making a file and setting its permissions: every file is made for
# root alone, under another name, and moved into place once it is whole.
#
# Nobody but root needs to read what is in the install folder either, so its files stay root's
# alone; the folder itself can be entered, since the guides' commands start there. The one
# file that every user must be able to read is apt's: apt reads its settings as whoever runs it.
UMASK = 0o022
FOLDER_MODE = 0o755
ROOT_ONLY = 0o600
ROOT_ONLY_PROGRAM = 0o700
FOR_ALL_TO_READ = 0o644
# What a folder hands down to what is made in it, and what it was handed itself.
HANDED_DOWN = ("system.posix_acl_default", "system.posix_acl_access")
# Ubuntu's own search path for commands run with sudo.
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"
PASSED_ON = (
    "LANG",
    "LANGUAGE",
    "TERM",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
)
PASSED_ON_PREFIX = "LC_"


class InstallError(Exception):
    """The install can't go on. The message tells the operator why, and what to do."""


class NotFound(InstallError):
    """The address answered 404."""


class Declined(InstallError):
    """The operator said no. Not a fault, so it is reported without "error"."""


def environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for a command: root's home, a fixed search path, the few names in
    PASSED_ON from this process's own environment, and what the command needs."""
    kept = {
        name: value
        for name, value in os.environ.items()
        if name in PASSED_ON or name.startswith(PASSED_ON_PREFIX)
    }
    return {**kept, "HOME": ROOT_HOME, "PATH": SAFE_PATH, **(extra or {})}


def roots_alone(found: os.stat_result) -> bool:
    """Whether a file or a folder belongs to root and nobody else can write to it. A link's own
    permissions say nothing, so for a link only its owner counts."""
    if found.st_uid != ROOT_UID:
        return False
    return stat.S_ISLNK(found.st_mode) or not found.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def make_folder(folder: pathlib.Path) -> None:
    """Make folder, with the folders above it, unless it is there. A new one is root's alone to
    write to, and hands no permissions of its own down to what is made in it."""
    if folder.is_dir():
        return
    folder.mkdir(mode=FOLDER_MODE, parents=True)
    for name in HANDED_DOWN:
        # It had none, or the file system has no such thing: both are fine.
        with contextlib.suppress(OSError):
            os.removexattr(folder, name)
    folder.chmod(FOLDER_MODE)


def new_file(path: pathlib.Path) -> int:
    """Make path as a new, empty file that is root's alone to read and write from its first
    moment, and return it open for writing. Whatever was there before is removed first."""
    path.unlink(missing_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, ROOT_ONLY)
    os.fchmod(descriptor, ROOT_ONLY)
    return descriptor


def put(data: bytes, target: pathlib.Path, mode: int = ROOT_ONLY) -> None:
    """Write data as target: made under another name for root alone, given its permissions once
    it is whole, then moved into place. So target is never there half written, and nobody else
    can open it before its permissions are set."""
    partial = target.with_name(f"{target.name}.partial")
    with open(new_file(partial), "wb") as file:
        file.write(data)
    partial.chmod(mode)
    partial.replace(target)


class Host:
    """The server and the network, as the installer uses them. Tests replace the methods."""

    def __init__(self, root: pathlib.Path = pathlib.Path("/")) -> None:
        self.root = root

    def path(self, absolute: str) -> pathlib.Path:
        return self.root / absolute.lstrip("/")

    def is_root(self) -> bool:
        return os.geteuid() == ROOT_UID

    def foreign(self, folder: pathlib.Path) -> pathlib.Path | None:
        """What keeps folder from being root's alone, if anything does: folder itself, when it
        is not a real folder of root's that nobody else can write to, or the first thing in it
        that is not root's alone. None when all of it is."""

        def stop(error: OSError) -> None:
            raise error

        try:
            found = folder.lstat()
            if not stat.S_ISDIR(found.st_mode) or not roots_alone(found):
                return folder
            for parent, folders, files in os.walk(folder, onerror=stop):
                for name in (*folders, *files):
                    path = pathlib.Path(parent, name)
                    found = path.lstat()
                    # An install holds files and folders only. A link, even one of root's,
                    # can lead to a file that someone else is still able to change.
                    plain = stat.S_ISREG(found.st_mode) or stat.S_ISDIR(found.st_mode)
                    if not plain or not roots_alone(found):
                        return path
        except OSError:
            return folder
        return None

    def open_above(self, folder: pathlib.Path) -> pathlib.Path | None:
        """The first folder above folder that someone other than root can change, if there is
        one. Whoever can change it can put another folder in folder's place. Where a folder
        above is a link, the link counts and so does every folder above where it leads."""
        above = [*folder.parents, *pathlib.Path(os.path.realpath(folder)).parents]
        for parent in above:
            try:
                if not roots_alone(parent.lstat()):
                    return parent
            except OSError:
                continue  # not there yet: the installer makes it, as root
        return None

    def machine(self) -> str:
        return platform.machine()

    def interactive(self) -> bool:
        return sys.stdin.isatty()

    def ask(self, prompt: str) -> str:
        return input(prompt)

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def run(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        quiet: bool = False,
    ) -> None:
        """Run a command and let the operator see its output, unless quiet."""
        # The commands are the fixed ones in this file; nothing outside chooses a program.
        subprocess.run(  # noqa: S603
            command,
            check=True,
            env=environment(env),
            stdout=subprocess.DEVNULL if quiet else None,
        )

    def succeeds(self, command: Sequence[str]) -> bool:
        try:
            result = subprocess.run(  # noqa: S603
                command,
                check=False,
                env=environment(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            return False
        return result.returncode == 0

    def download(self, url: str, destination: pathlib.Path, *, limit: int = SMALL_FILE) -> str:
        """Save what url serves as destination, if it is no larger than limit bytes; return its
        sha256 hash."""
        if not url.startswith("https://"):
            raise InstallError(f"Refusing to download {url}: not an https address.")
        # Only https addresses get this far.
        request = urllib.request.Request(  # noqa: S310
            url, headers={"User-Agent": "libreekklesia-install"}
        )
        digest = hashlib.sha256()
        size = 0
        deadline = time.monotonic() + DOWNLOAD_SECONDS
        complete = False
        try:
            with (
                urllib.request.urlopen(request, timeout=60) as response,  # noqa: S310
                open(new_file(destination), "wb") as file,
            ):
                # read1 returns what has arrived, so a slow sender cannot stretch the time
                # limit by the length of one large read.
                while chunk := response.read1(1024 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise InstallError(
                            f"{url} is larger than the {limit} bytes it may be. "
                            "LibreEkklesia was not installed or changed."
                        )
                    if time.monotonic() > deadline:
                        raise InstallError(
                            f"{url} took longer than {DOWNLOAD_SECONDS // 60} minutes to download."
                        )
                    digest.update(chunk)
                    file.write(chunk)
            complete = True
        except urllib.error.HTTPError as error:
            if error.code == HTTP_NOT_FOUND:
                raise NotFound(f"{url} was not found.") from error
            raise InstallError(f"{url} answered {error.code} {error.reason}.") from error
        except (OSError, http.client.HTTPException) as error:
            raise InstallError(f"Could not download {url}: {error}.") from error
        finally:
            if not complete:
                destination.unlink(missing_ok=True)
        return f"sha256:{digest.hexdigest()}"

    def fetch(self, url: str) -> bytes:
        """What url serves: for small files and GitHub's API."""
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "download"
            self.download(url, target)
            return target.read_bytes()

    def redirects_to_https(self, site: str) -> bool:
        """Whether the web server on this machine sends plain HTTP for the site on to HTTPS."""
        connection = http.client.HTTPConnection("127.0.0.1", HTTP_PORT, timeout=10)
        try:
            connection.request("GET", "/", headers={"Host": site})
            response = connection.getresponse()
            location = response.getheader("Location") or ""
            return response.status in REDIRECTS and location.startswith("https://")
        except (OSError, http.client.HTTPException):
            return False
        finally:
            connection.close()


@dataclass(frozen=True)
class Options:
    """What the command line gave. None means: ask, or take the default."""

    site: str | None = None
    channel: str | None = None
    version: str | None = None
    auto_reboot: bool | None = None
    reboot_time: str | None = None
    yes: bool = False


@dataclass(frozen=True)
class Plan:
    """What will be installed, once every question is settled."""

    site: str
    channel: str
    version: str | None
    auto_reboot: bool
    reboot_time: str


def ask(host: Host, question: str, default: str) -> str:
    return host.ask(f"{question} [{default}]: ").strip() or default


def confirm(host: Host, question: str, *, default: bool) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        answer = host.ask(f"{question} [{hint}]: ").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        host.say("Please answer y or n.")


def check_site(value: str) -> str:
    site = value.strip().lower()
    if SITE.fullmatch(site) is None:
        raise InstallError(
            f"{value!r} is not a host name. Give the name alone, such as church.example.org, "
            "without https:// or a path."
        )
    return site


def check_version(value: str) -> str:
    version = value.strip().removeprefix("v")
    if VERSION.fullmatch(version) is None:
        raise InstallError(f"Versions look like 1.2.3, not {value!r}.")
    return version


def check_channel(value: str) -> str:
    channel = value.strip().lower()
    if channel not in CHANNELS:
        raise InstallError(f"The channel is public or pilot, not {value!r}.")
    return channel


def check_reboot_time(value: str) -> str:
    if CLOCK_TIME.fullmatch(value.strip()) is None:
        raise InstallError(f"The restart time looks like 03:00, not {value!r}.")
    return value.strip()


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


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


def check_server(host: Host) -> None:
    if not host.is_root():
        raise InstallError("Run this as root: sudo python3 -I install.py")
    release = read_env(host.path(OS_RELEASE))
    found = (release.get("ID", "").strip('"'), release.get("VERSION_ID", "").strip('"'))
    if found != SUPPORTED_OS or host.machine() != SUPPORTED_MACHINE:
        name = release.get("PRETTY_NAME", "this system").strip('"')
        raise InstallError(
            f"This installer supports Ubuntu 24.04 LTS on x86-64 only, not {name} on "
            f"{host.machine()}. docs/installation.md says what it would do, for installing by "
            "hand elsewhere."
        )
    # The installer trusts what it finds in its folder: an earlier install's settings, its
    # record of the installed version, the scripts and the copy of cosign. So nobody but root
    # may be able to change any of it, or to put another folder in its place.
    folder = host.path(INSTALL_DIR)
    above = host.open_above(folder)
    if above is not None:
        raise InstallError(
            f"{above} is above {INSTALL_DIR}, and someone other than root can change it. To "
            f"make it root's alone: sudo chown root:root {above} && sudo chmod go-w {above}"
        )
    foreign = host.foreign(folder) if folder.exists() or folder.is_symlink() else None
    if foreign is not None:
        raise InstallError(
            f"{INSTALL_DIR} must be a real folder that belongs to root, with everything in it, "
            "and nobody else may be able to write to any of it: the installer trusts what it "
            f"finds there. {foreign} is not like that. If you know every file in the folder: "
            f"sudo chown -R root:root {INSTALL_DIR} && sudo chmod -R go-w {INSTALL_DIR}. If you "
            f"do not, move it aside and install afresh: sudo mv {INSTALL_DIR} {INSTALL_DIR}.old"
        )


def installed_version(host: Host) -> str | None:
    """The version of the release this server runs, if LibreEkklesia is installed."""
    path = host.path(INSTALL_DIR) / MANIFEST
    if not path.is_file():
        return None
    try:
        version = json.loads(path.read_text()).get("version")
    except (ValueError, AttributeError, RecursionError):
        version = None
    if not isinstance(version, str) or VERSION.fullmatch(version) is None:
        raise InstallError(f"{path} is damaged: it names no version.")
    return version


def earlier_restarts(host: Host) -> tuple[bool, str] | None:
    """What an earlier install chose for automatic restarts, and when, if there was one."""
    path = host.path(APT_CONF)
    if not path.is_file():
        return None
    text = path.read_text()
    time = re.search(r'Automatic-Reboot-Time "([0-9:]+)"', text)
    return (
        'Automatic-Reboot "true"' in text,
        time.group(1) if time and CLOCK_TIME.fullmatch(time.group(1)) else DEFAULT_REBOOT_TIME,
    )


def settle(host: Host, options: Options) -> Plan:
    """Turn the options into a plan: ask what the options leave open, unless told not to."""
    earlier = read_env(host.path(INSTALL_DIR) / ".env")
    site = options.site or earlier.get("LIBREEKKLESIA_HOST") or DEFAULT_SITE
    channel = options.channel or DEFAULT_CHANNEL
    restarts, restart_time = earlier_restarts(host) or (True, DEFAULT_REBOOT_TIME)
    auto_reboot = options.auto_reboot if options.auto_reboot is not None else restarts
    reboot_time = options.reboot_time or restart_time
    if not options.yes:
        if not host.interactive():
            raise InstallError(
                "There is nobody to ask: run with --yes to install with the defaults and the "
                "options given."
            )
        host.say("Enter takes the answer in brackets.")
        host.say()
        if options.site is None:
            host.say("The site's address is the host name people will type, such as")
            host.say("church.example.org. It must already point to this server. With localhost,")
            host.say("the site works on this machine only, for a first look.")
            site = ask(host, "Site address", site)
        if options.version is None and options.channel is None:
            host.say("Releases reach the pilot channel first and the public channel 3 days later.")
            channel = ask(host, "Release channel, public or pilot", channel)
        if options.auto_reboot is None:
            host.say("Some security updates only take effect after a restart of the server.")
            auto_reboot = confirm(
                host,
                f"Restart automatically at {reboot_time}, server time, when an update needs it?",
                default=auto_reboot,
            )
    plan = Plan(
        site=check_site(site),
        channel=check_channel(channel),
        version=check_version(options.version) if options.version else None,
        auto_reboot=auto_reboot,
        reboot_time=check_reboot_time(reboot_time),
    )
    if not options.yes:
        host.say()
        for line in summary(host, plan):
            host.say(line)
        if not confirm(host, "Install now?", default=True):
            raise Declined("Nothing was changed.")
    return plan


def summary(host: Host, plan: Plan) -> list[str]:
    release = f"version {plan.version}" if plan.version else f"the {plan.channel} channel's release"
    restart = (
        f"with restarts at {plan.reboot_time} when needed" if plan.auto_reboot else "no restarts"
    )
    earlier = installed_version(host)
    return [
        "About to:",
        "  - install Docker from Ubuntu's packages, if Docker Compose is missing",
        f"  - turn on automatic security updates ({restart})",
        f"  - install {release} in {INSTALL_DIR}"
        + (f" (version {earlier} is on record there)" if earlier else ""),
        f"  - serve the site at https://{plan.site}/",
    ]


def apt_conf(plan: Plan) -> str:
    lines = [
        "// Written by the LibreEkklesia installer; its uninstaller removes this file.",
        "// Security updates install on their own (docs/stack-decisions.md, section 8).",
        'APT::Periodic::Update-Package-Lists "1";',
        'APT::Periodic::Unattended-Upgrade "1";',
    ]
    if plan.auto_reboot:
        lines += [
            "// Some updates, such as the kernel's, only take effect after a restart.",
            'Unattended-Upgrade::Automatic-Reboot "true";',
            f'Unattended-Upgrade::Automatic-Reboot-Time "{plan.reboot_time}";',
        ]
    else:
        lines += [
            "// The operator chose no automatic restarts. Said outright, so that the choice",
            "// also wins over a setting in a file that apt reads earlier.",
            'Unattended-Upgrade::Automatic-Reboot "false";',
        ]
    return "\n".join(lines) + "\n"


def prepare_server(host: Host, plan: Plan) -> None:
    """Docker, Docker Compose and automatic security updates."""
    packages = ["unattended-upgrades"]
    if host.succeeds(["docker", "compose", "version"]):
        host.say("Docker Compose is here already; keeping it.")
    else:
        packages += PACKAGES
    apt = {"DEBIAN_FRONTEND": "noninteractive"}
    apt_get = ["apt-get", "--option", f"DPkg::Lock::Timeout={APT_LOCK_SECONDS}"]
    for attempt in range(1, APT_UPDATE_TRIES + 1):
        try:
            host.run([*apt_get, "update"], env=apt)
            break
        except subprocess.CalledProcessError:
            if attempt == APT_UPDATE_TRIES:
                raise
            host.say(
                "The package lists could not be updated; the server may be running its own "
                f"update. Trying again in {APT_UPDATE_PAUSE} seconds."
            )
            host.sleep(APT_UPDATE_PAUSE)
    host.run([*apt_get, "install", "--yes", "--no-install-recommends", *packages], env=apt)
    # Ubuntu's package starts Docker now and at every boot. A Docker from elsewhere may have no
    # such unit, and is fine as long as it answers.
    if not host.succeeds(["systemctl", "enable", "--now", "docker"]) and not host.succeeds(
        ["docker", "info"]
    ):
        raise InstallError("Docker is installed but not running: start it, then run this again.")
    path = host.path(APT_CONF)
    path.parent.mkdir(parents=True, exist_ok=True)
    put(apt_conf(plan).encode(), path, FOR_ALL_TO_READ)


def copy(source: pathlib.Path, destination: pathlib.Path, limit: int) -> str | None:
    """Copy source into destination, made as a new file for root alone; return the sha256 hash
    of what was written. A source larger than limit bytes is not copied to its end, and there
    is no hash for it."""
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as data, open(new_file(destination), "wb") as file:
        while chunk := data.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                return None
            digest.update(chunk)
            file.write(chunk)
    return f"sha256:{digest.hexdigest()}"


def install_cosign(host: Host) -> pathlib.Path:
    """Put the pinned cosign in the install folder: an earlier run's copy if its hash is the
    pinned one, else a download. Either way the program that will run is a new file, whose hash
    was taken as it was written: nobody who had the earlier file open can change this one."""
    pinned = f"sha256:{COSIGN_SHA256}"
    target = host.path(INSTALL_DIR) / "bin" / "cosign"
    make_folder(target.parent)
    partial = target.with_name("cosign.partial")
    if not target.is_file() or copy(target, partial, COSIGN_FILE) != pinned:
        found = host.download(COSIGN_URL, partial, limit=COSIGN_FILE)
        if found != pinned:
            partial.unlink()
            raise InstallError(
                f"cosign {COSIGN_VERSION} from {COSIGN_URL} has the hash {found}, not the pinned "
                f"{pinned}. LibreEkklesia was not installed or changed."
            )
    partial.chmod(ROOT_ONLY_PROGRAM)
    partial.replace(target)
    return target


def file_hash(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def api(host: Host, path: str) -> Any:
    try:
        return json.loads(host.fetch(f"{API}{path}"))
    except (ValueError, RecursionError) as error:
        raise InstallError(f"GitHub's answer for {path} was not JSON.") from error


def signed(release: Any) -> bool:
    assets = release.get("assets") if isinstance(release, dict) else None
    names = {asset.get("name") for asset in (assets or []) if isinstance(asset, dict)}
    return {MANIFEST, BUNDLE} <= names


def find_release(host: Host, plan: Plan) -> str:
    """The tag of the release to install. A given version needs no call to GitHub's API."""
    if plan.version:
        return f"v{plan.version}"
    if plan.channel == "public":
        try:
            tag = api(host, "/releases/latest").get("tag_name")
        except NotFound:
            raise InstallError(
                "There is no release on the public channel yet. A new release spends its first "
                "3 days on the pilot channel: to install that one, run again with --channel pilot."
            ) from None
        if not isinstance(tag, str) or VERSION.fullmatch(tag.removeprefix("v")) is None:
            raise InstallError(f"GitHub's latest release has the tag {tag!r}, not a version.")
        return tag
    versions: list[str] = []
    page = 1
    while True:
        batch = api(host, f"/releases?per_page={PAGE_SIZE}&page={page}")
        if not isinstance(batch, list):
            raise InstallError("GitHub's release list was not a list.")
        for release in batch:
            tag = release.get("tag_name") if isinstance(release, dict) else None
            if (
                isinstance(tag, str)
                and VERSION.fullmatch(tag.removeprefix("v"))
                and tag.startswith("v")
                and not release.get("draft")
                and signed(release)
            ):
                versions.append(tag.removeprefix("v"))
        if len(batch) < PAGE_SIZE:
            break
        if page == MAX_PAGES:
            raise InstallError(
                f"GitHub's release list is longer than {MAX_PAGES} pages. Give the version to "
                "install with --version."
            )
        page += 1
    if not versions:
        raise InstallError("There is no release yet.")
    return f"v{max(versions, key=version_key)}"


def identity(tag: str, commit: str) -> list[str]:
    """cosign's options that accept only this project's Release workflow, run for the release of
    this tag, from this commit. The same options as tools/release_images.py (a test checks)."""
    return [
        "--certificate-identity",
        f"{SOURCE}/{WORKFLOW}@refs/tags/{tag}",
        "--certificate-oidc-issuer",
        OIDC_ISSUER,
        "--certificate-github-workflow-trigger",
        "release",
        "--certificate-github-workflow-repository",
        REPOSITORY,
        "--certificate-github-workflow-ref",
        f"refs/tags/{tag}",
        "--certificate-github-workflow-sha",
        commit,
    ]


def signing_commit(manifest: Any, tag: str) -> str:
    """The commit that an unchecked release.json names. It decides nothing by itself: it only
    narrows which signature cosign accepts."""
    commit = manifest.get("commit") if isinstance(manifest, dict) else None
    if not isinstance(commit, str) or COMMIT.fullmatch(commit) is None:
        raise InstallError(f"The release.json of {tag} doesn't have the expected shape.")
    return commit


def check_manifest(manifest: Any, tag: str) -> dict[str, Any]:
    """Check that release.json has the expected shape and is for this tag; return it."""
    problem = InstallError(f"The release.json of {tag} doesn't have the expected shape.")
    if not isinstance(manifest, dict):
        raise problem
    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise InstallError(
            f"{tag} needs a newer installer than this one. docs/installation.md says how to get "
            "the installer of a release."
        )
    version, commit = manifest.get("version"), manifest.get("commit")
    images, files = manifest.get("images"), manifest.get("files")
    if (
        not isinstance(version, str)
        or VERSION.fullmatch(version) is None
        or not isinstance(commit, str)
        or COMMIT.fullmatch(commit) is None
        or not isinstance(images, dict)
        or sorted(images) != sorted(IMAGES)
        or not isinstance(files, dict)
        or sorted(files) != sorted(KIT)
        or not all(isinstance(value, str) and DIGEST.fullmatch(value) for value in files.values())
    ):
        raise problem
    if manifest.get("tag") != tag or tag != f"v{version}":
        raise InstallError(f"The release.json of {tag} is for {manifest.get('tag')!r}.")
    for name in IMAGES:
        prefix = f"{REGISTRY}/libreekklesia-{name}@"
        reference = images[name]
        if (
            not isinstance(reference, str)
            or not reference.startswith(prefix)
            or DIGEST.fullmatch(reference.removeprefix(prefix)) is None
        ):
            raise problem
    return manifest


def cosign_check(host: Host, command: Sequence[str], what: str, tag: str) -> None:
    try:
        host.run(command, quiet=True)
    except (subprocess.CalledProcessError, OSError) as error:
        raise InstallError(
            f"cosign could not confirm that the Release workflow signed {what} for {tag}. "
            "LibreEkklesia was not installed or changed."
        ) from error


def fetch_release(
    host: Host, cosign: pathlib.Path, tag: str, folder: pathlib.Path
) -> dict[str, Any]:
    """Download the release's files into folder and check every signature and hash; return
    release.json. Nothing but folder is written to, and nothing is believed before its signature
    or its signed hash has been checked."""
    base = f"{SOURCE}/releases/download/{tag}"
    try:
        for name in (MANIFEST, BUNDLE):
            host.download(f"{base}/{name}", folder / name)
    except NotFound:
        raise InstallError(
            f"There is no release {tag} with a signed release.json. Releases are listed at "
            f"{SOURCE}/releases."
        ) from None
    try:
        unchecked = json.loads((folder / MANIFEST).read_text())
    except (ValueError, RecursionError) as error:
        raise InstallError(f"The release.json of {tag} is not JSON.") from error
    options = identity(tag, signing_commit(unchecked, tag))
    cosign_check(
        host,
        [
            str(cosign),
            "verify-blob",
            *options,
            "--bundle",
            str(folder / BUNDLE),
            str(folder / MANIFEST),
        ],
        MANIFEST,
        tag,
    )
    # Signed, so its contents count from here on.
    manifest = check_manifest(unchecked, tag)
    for name in KIT:
        found = host.download(f"{base}/{name}", folder / name)
        if found != manifest["files"][name]:
            raise InstallError(
                f"{name} of {tag} has the hash {found}, not the {manifest['files'][name]} that "
                "its signed release.json names. LibreEkklesia was not installed or changed."
            )
    for name in IMAGES:
        reference = manifest["images"][name]
        cosign_check(host, [str(cosign), "verify", *options, reference], reference, tag)
    return manifest


def write_env(host: Host, plan: Plan, manifest: Mapping[str, Any]) -> None:
    """Write .env for the release: an earlier secret key and any other settings stay."""
    path = host.path(INSTALL_DIR) / ".env"
    settings = read_env(path)
    settings["LIBREEKKLESIA_HOST"] = plan.site
    if not settings.get("DJANGO_SECRET_KEY"):
        settings["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(SECRET_KEY_LENGTH)
    for name in IMAGES:
        settings[f"LIBREEKKLESIA_{name.upper()}_IMAGE"] = manifest["images"][name]
    text = "# Written by the LibreEkklesia installer. Keep it secret: it holds the site's key.\n"
    text += "".join(f"{key}={value}\n" for key, value in settings.items())
    put(text.encode(), path)


def compose(host: Host, *arguments: str) -> list[str]:
    """A Docker Compose command for the install. The files are named outright, so that nothing
    in the environment or the folder can make Compose read others."""
    folder = host.path(INSTALL_DIR)
    return [
        "docker",
        "compose",
        "--project-directory",
        str(folder),
        "--file",
        str(folder / "compose.yaml"),
        "--env-file",
        str(folder / ".env"),
        *arguments,
    ]


def place_uninstaller(host: Host, staged: pathlib.Path) -> None:
    """Put the checked uninstaller in the install folder before anything else on the server
    changes, so that an install that fails at a later step can be taken off again. Where a
    release is on record, its own uninstaller is there and stays until the new release has
    started. Where none is, whatever is there by that name is replaced: it is the script the
    operator is sent to after a fault, so it has to be the checked one."""
    folder = host.path(INSTALL_DIR)
    if not (folder / MANIFEST).is_file():
        put((staged / UNINSTALLER).read_bytes(), folder / UNINSTALLER)


def pull(host: Host, manifest: Mapping[str, Any]) -> None:
    """Pull the checked images, each by its digest."""
    for name in IMAGES:
        host.run(["docker", "pull", manifest["images"][name]])


def start(host: Host, plan: Plan, manifest: Mapping[str, Any], staged: pathlib.Path) -> None:
    """Put the release's files in place and start the bundle from images that are here."""
    folder = host.path(INSTALL_DIR)
    if (folder / "compose.yaml").is_file():
        # An earlier version may be running. Its task worker stops before the new web container
        # changes the database (docs/plan.md, P0-14).
        if (folder / ".env").is_file():
            host.run(compose(host, "stop", "worker"))
        else:
            # Without its settings Compose cannot read the earlier file, so the worker is
            # stopped by the project's name. If that fails, starting the new version replaces
            # the worker anyway.
            host.succeeds(["docker", "compose", "--project-name", PROJECT, "stop", "worker"])
    for name in KIT:
        put((staged / name).read_bytes(), folder / name)
    write_env(host, plan, manifest)
    try:
        host.run(
            compose(
                host,
                "up",
                "--detach",
                "--no-build",
                "--pull",
                "never",
                "--remove-orphans",
                "--wait",
                "--wait-timeout",
                str(START_TIMEOUT),
            )
        )
    except subprocess.CalledProcessError as error:
        raise InstallError(
            "The containers did not start. To see why: "
            f"sudo docker compose --project-directory {INSTALL_DIR} logs"
        ) from error
    for _ in range(30):
        if host.redirects_to_https(plan.site):
            break
        host.sleep(2)
    else:
        raise InstallError(
            f"The web server does not answer for {plan.site} on port 80. To see why: "
            f"sudo docker compose --project-directory {INSTALL_DIR} logs caddy"
        )
    # Only now is this the installed release. After a failed start the record still names the
    # earlier version, so that one can be installed again.
    for name in (MANIFEST, BUNDLE):
        put((staged / name).read_bytes(), folder / name)


@dataclass
class Progress:
    """How far an install got, for what is said after a fault."""

    changing: bool = False  # every check has passed, and the server has begun to change


def install(host: Host, options: Options, progress: Progress | None = None) -> None:
    progress = progress or Progress()
    check_server(host)
    plan = settle(host, options)
    earlier = installed_version(host)
    tag = find_release(host, plan)
    version = tag.removeprefix("v")
    if earlier and version_key(version) < version_key(earlier):
        # The record is an install's, or what an uninstall kept with the data.
        raise InstallError(
            f"Version {earlier} is on record for this server. Only the same or a newer version "
            f"can be installed over it, and {tag} is older. Nothing was changed."
        )
    folder = host.path(INSTALL_DIR)
    fresh = not folder.exists()
    make_folder(folder)
    checked = False
    try:
        with tempfile.TemporaryDirectory(dir=folder) as staging:
            staged = pathlib.Path(staging)
            host.say(f"Checking the signatures of {tag}.")
            cosign = install_cosign(host)
            manifest = fetch_release(host, cosign, tag, staged)
            # Every check has passed. Only now does the server change.
            checked = progress.changing = True
            place_uninstaller(host, staged)
            host.say("Preparing the server: Docker and automatic security updates.")
            prepare_server(host, plan)
            host.say(f"Starting LibreEkklesia {version}.")
            pull(host, manifest)
            start(host, plan, manifest, staged)
    except BaseException:
        if fresh and not checked:
            # A first install that failed a check leaves the server as it found it.
            shutil.rmtree(folder, ignore_errors=True)
        raise
    host.say()
    host.say(f"LibreEkklesia {version} is running: https://{plan.site}/app/")
    if plan.site == DEFAULT_SITE:
        host.say("With localhost the certificate comes from the server's own authority, so a")
        host.say("browser warns once. Run again with --host to serve a real address.")
    else:
        host.say("The first visit can take a minute while the certificate is issued.")
    host.say(f"Everything is in {INSTALL_DIR}. docs/administration.md is the guide from here.")
    host.say(f"To remove it: sudo python3 -I {INSTALL_DIR}/uninstall.py")


def say_how_to_undo(host: Host, progress: Progress) -> None:
    """After a fault: if a first install got past its checks in this run and then stopped, say
    how to take off what it did. The uninstaller it checked is there, and no release is on
    record yet. Before the checks have passed, nothing in the folder is pointed at."""
    folder = host.path(INSTALL_DIR)
    unfinished = (folder / UNINSTALLER).is_file() and not (folder / MANIFEST).is_file()
    if progress.changing and unfinished:
        host.say(
            "The install is unfinished. Run the installer again once the cause is fixed, or take "
            f"off what it did so far: sudo python3 -I {INSTALL_DIR}/uninstall.py"
        )


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        prog="install.py",
        description="Install LibreEkklesia on Ubuntu 24.04 LTS, or move an install to a newer "
        "release. Without --yes it asks for whatever the options leave open.",
    )
    cli.add_argument(
        "--host",
        dest="site",
        metavar="NAME",
        help=f"the site's host name, such as church.example.org (default: an earlier install's, "
        f"else {DEFAULT_SITE})",
    )
    release = cli.add_mutually_exclusive_group()
    release.add_argument(
        "--channel",
        choices=CHANNELS,
        help=f"install the newest release of this channel (default: {DEFAULT_CHANNEL})",
    )
    release.add_argument("--version", metavar="X.Y.Z", help="install exactly this version")
    restarts = cli.add_mutually_exclusive_group()
    restarts.add_argument(
        "--auto-reboot",
        dest="auto_reboot",
        action="store_const",
        const=True,
        help="restart the server on its own when an update needs it (default: an earlier "
        "install's choice, else on)",
    )
    restarts.add_argument(
        "--no-auto-reboot",
        dest="auto_reboot",
        action="store_const",
        const=False,
        help="never restart the server on its own",
    )
    cli.add_argument(
        "--reboot-time",
        metavar="HH:MM",
        help="when to restart, in the server's time (default: an earlier install's choice, "
        f"else {DEFAULT_REBOOT_TIME})",
    )
    cli.add_argument(
        "--yes",
        action="store_true",
        help="ask nothing: use the options given and the defaults for the rest",
    )
    return cli


def main(argv: Sequence[str] | None = None, host: Host | None = None) -> int:
    args = parser().parse_args(argv)
    host = host or Host()
    os.umask(UMASK)
    options = Options(
        site=args.site,
        channel=args.channel,
        version=args.version,
        auto_reboot=args.auto_reboot,
        reboot_time=args.reboot_time,
        yes=args.yes,
    )
    progress = Progress()
    try:
        install(host, options, progress)
    except Declined as declined:
        host.say(str(declined))
        return 1
    except InstallError as error:
        host.say(f"error: {error}")
        say_how_to_undo(host, progress)
        return 1
    except subprocess.CalledProcessError as error:
        host.say(f"error: this command failed: {' '.join(map(str, error.cmd))}")
        say_how_to_undo(host, progress)
        return 1
    except (KeyboardInterrupt, EOFError):
        host.say()
        host.say("Stopped.")
        say_how_to_undo(host, progress)
        return 130
    except (OSError, http.client.HTTPException) as error:
        # A full disk, a file that cannot be written, a broken connection: said plainly.
        host.say(f"error: {error}")
        say_how_to_undo(host, progress)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
