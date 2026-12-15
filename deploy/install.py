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

Nothing on the server changes until every check in step 3 has passed: after a failed check a
first install leaves no trace, and a running install is as it was. The script uses the standard
library only, so it runs on a fresh server.
"""

import sys

# Python puts the folder a script is in at the front of its module search path, so a file there
# with a module's name, such as argparse.py, would run as root. The guides start this script
# with "python3 -I", which leaves that folder out. Started without it, the script takes the
# folder out itself, before it imports anything else.
if __name__ == "__main__" and not sys.flags.safe_path:
    del sys.path[0]

import argparse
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
# Settings from root's own environment would outrank what the installer has checked: Compose
# reads these names before .env, and Docker and cosign take addresses and trust settings from
# them. Every command the installer runs gets the environment without them.
UNSAFE_ENVIRONMENT = (
    "COMPOSE_",
    "COSIGN_",
    "DJANGO_",
    "DOCKER_",
    "LIBREEKKLESIA_",
    "SIGSTORE_",
    "TUF_",
)


class InstallError(Exception):
    """The install can't go on. The message tells the operator why, and what to do."""


class NotFound(InstallError):
    """The address answered 404."""


class Declined(InstallError):
    """The operator said no. Not a fault, so it is reported without "error"."""


def environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for a command: this process's own, without the names in
    UNSAFE_ENVIRONMENT, plus what the command needs."""
    kept = {
        name: value for name, value in os.environ.items() if not name.startswith(UNSAFE_ENVIRONMENT)
    }
    return {**kept, **(extra or {})}


class Host:
    """The server and the network, as the installer uses them. Tests replace the methods."""

    def __init__(self, root: pathlib.Path = pathlib.Path("/")) -> None:
        self.root = root

    def path(self, absolute: str) -> pathlib.Path:
        return self.root / absolute.lstrip("/")

    def is_root(self) -> bool:
        return os.geteuid() == 0

    def private(self, folder: pathlib.Path) -> bool:
        """Whether folder is a folder that belongs to root and that only root can write to."""
        try:
            found = folder.stat()
        except OSError:
            return False
        return (
            stat.S_ISDIR(found.st_mode)
            and found.st_uid == 0
            and not found.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        )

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
                destination.open("wb") as file,
            ):
                while chunk := response.read(1024 * 1024):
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
    # record of the installed version and the copy of cosign. So nobody but root may be able to
    # change them.
    folder = host.path(INSTALL_DIR)
    if (folder.exists() or folder.is_symlink()) and not host.private(folder):
        raise InstallError(
            f"{INSTALL_DIR} must be a folder that belongs to root and that only root can write "
            f"to. To make it so: sudo chown root:root {INSTALL_DIR} && sudo chmod 755 "
            f"{INSTALL_DIR}"
        )


def installed_version(host: Host) -> str | None:
    """The version of the release this server runs, if LibreEkklesia is installed."""
    path = host.path(INSTALL_DIR) / MANIFEST
    if not path.is_file():
        return None
    try:
        version = json.loads(path.read_text()).get("version")
    except (ValueError, AttributeError):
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
        + (f", over version {earlier}" if earlier else ""),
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
    path.write_text(apt_conf(plan))


def install_cosign(host: Host) -> pathlib.Path:
    """Put the pinned cosign in the install folder, unless it is there already."""
    target = host.path(INSTALL_DIR) / "bin" / "cosign"
    if target.is_file() and file_hash(target) == f"sha256:{COSIGN_SHA256}":
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name("cosign.partial")
    found = host.download(COSIGN_URL, partial, limit=COSIGN_FILE)
    if found != f"sha256:{COSIGN_SHA256}":
        partial.unlink()
        raise InstallError(
            f"cosign {COSIGN_VERSION} from {COSIGN_URL} has the hash {found}, not the pinned "
            f"sha256:{COSIGN_SHA256}. LibreEkklesia was not installed or changed."
        )
    partial.chmod(0o755)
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
    except ValueError as error:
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
    except ValueError as error:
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
    partial = path.with_name(".env.partial")
    partial.touch(mode=0o600)
    partial.chmod(0o600)
    partial.write_text(text)
    partial.replace(path)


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
        shutil.copyfile(staged / name, folder / name)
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
        shutil.copyfile(staged / name, folder / name)


def install(host: Host, options: Options) -> None:
    check_server(host)
    plan = settle(host, options)
    earlier = installed_version(host)
    tag = find_release(host, plan)
    version = tag.removeprefix("v")
    if earlier and version_key(version) < version_key(earlier):
        raise InstallError(
            f"This server runs version {earlier}. Only the same or a newer version can be "
            f"installed over it, and {tag} is older. Nothing was changed."
        )
    folder = host.path(INSTALL_DIR)
    fresh = not folder.exists()
    folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    checked = False
    try:
        with tempfile.TemporaryDirectory(dir=folder) as staging:
            staged = pathlib.Path(staging)
            host.say(f"Checking the signatures of {tag}.")
            cosign = install_cosign(host)
            manifest = fetch_release(host, cosign, tag, staged)
            # Every check has passed. Only now does the server change.
            checked = True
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
    options = Options(
        site=args.site,
        channel=args.channel,
        version=args.version,
        auto_reboot=args.auto_reboot,
        reboot_time=args.reboot_time,
        yes=args.yes,
    )
    try:
        install(host, options)
    except Declined as declined:
        host.say(str(declined))
        return 1
    except InstallError as error:
        host.say(f"error: {error}")
        return 1
    except subprocess.CalledProcessError as error:
        host.say(f"error: this command failed: {' '.join(map(str, error.cmd))}")
        return 1
    except (KeyboardInterrupt, EOFError):
        host.say()
        host.say("Stopped.")
        return 130
    except (OSError, http.client.HTTPException) as error:
        # A full disk, a file that cannot be written, a broken connection: said plainly.
        host.say(f"error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
