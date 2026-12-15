"""Tests for deploy/install.py: python3 -m unittest discover -s deploy"""

import contextlib
import hashlib
import http.server
import importlib
import io
import itertools
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from collections.abc import Iterator, Mapping, Sequence
from typing import Any
from unittest import mock

import install
import uninstall

COMMIT = "0123456789abcdef0123456789abcdef01234567"
APT_GET = "apt-get --option DPkg::Lock::Timeout=300"
COSIGN = b"the cosign binary"
UBUNTU = 'PRETTY_NAME="Ubuntu 24.04.3 LTS"\nID=ubuntu\nVERSION_ID="24.04"\n'
KIT = {
    "compose.yaml": b"name: libreekklesia\n",
    "install.py": b"# the installer\n",
    "uninstall.py": b"# the uninstaller\n",
}
API = "https://api.github.com/repos/asanderson/LibreEkklesia"
DOWNLOADS = "https://github.com/asanderson/LibreEkklesia/releases/download"
SIGNED = [{"name": "release.json"}, {"name": "release.json.sigstore.json"}]


def sha(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def manifest(version: str = "0.1.0", **changes: object) -> dict[str, object]:
    """A release.json as the Release workflow writes it."""
    return {
        "schema": 1,
        "version": version,
        "tag": f"v{version}",
        "commit": COMMIT,
        "images": {
            "web": "ghcr.io/asanderson/libreekklesia-web@sha256:" + "a" * 64,
            "caddy": "ghcr.io/asanderson/libreekklesia-caddy@sha256:" + "b" * 64,
        },
        "files": {name: sha(data) for name, data in KIT.items()},
        **changes,
    }


def release(version: str = "0.1.0", **changes: object) -> dict[str, bytes]:
    """The addresses a release answers at, and what each serves."""
    base = f"{DOWNLOADS}/v{version}"
    return {
        f"{base}/release.json": json.dumps(manifest(version, **changes)).encode(),
        f"{base}/release.json.sigstore.json": b"{}",
        **{f"{base}/{name}": data for name, data in KIT.items()},
    }


class FakeHost(install.Host):
    """An Ubuntu 24.04 server in a folder, with the network and every command faked."""

    def __init__(
        self,
        root: pathlib.Path,
        *,
        pages: Mapping[str, bytes] | None = None,
        answers: Sequence[str] = (),
        failing: Sequence[str] = (),
        missing: Sequence[str] = (),
    ) -> None:
        super().__init__(root)
        self.pages = {install.COSIGN_URL: COSIGN, **(release() if pages is None else pages)}
        self.answers = list(answers)
        self.tty = True
        self.failing = tuple(failing)  # run() fails for a command line that holds one of these
        self.failing_once: list[str] = []  # the same, but only the first time
        self.missing = tuple(missing)  # succeeds() is false for a command line with one of these
        self.commands: list[list[str]] = []
        self.environments: list[Mapping[str, str] | None] = []
        self.probes: list[list[str]] = []
        self.limits: dict[str, int] = {}
        self.slept: list[float] = []
        self.asked: list[str] = []
        self.said: list[str] = []
        self.root_user = True
        self.private_folder = True
        self.open_folder: pathlib.Path | None = None
        self.cpu = "x86_64"
        self.interrupt: str | None = None  # the operator presses Ctrl-C at this download
        os_release = self.path(install.OS_RELEASE)
        os_release.parent.mkdir(parents=True, exist_ok=True)
        os_release.write_text(UBUNTU)

    def is_root(self) -> bool:
        return self.root_user

    def foreign(self, folder: pathlib.Path) -> pathlib.Path | None:
        return None if self.private_folder else folder / "bin"

    def open_above(self, folder: pathlib.Path) -> pathlib.Path | None:
        return self.open_folder

    def machine(self) -> str:
        return self.cpu

    def interactive(self) -> bool:
        return self.tty

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.answers:
            raise AssertionError(f"A question nobody expected: {prompt}")
        return self.answers.pop(0)

    def say(self, text: str = "") -> None:
        self.said.append(text)

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)

    def run(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        quiet: bool = False,
    ) -> None:
        self.commands.append(list(command))
        self.environments.append(env)
        line = " ".join(command)
        if any(part in line for part in self.failing):
            raise subprocess.CalledProcessError(1, list(command))
        for part in self.failing_once:
            if part in line:
                self.failing_once.remove(part)
                raise subprocess.CalledProcessError(1, list(command))

    def succeeds(self, command: Sequence[str]) -> bool:
        self.probes.append(list(command))
        return not any(part in " ".join(command) for part in self.missing)

    def download(
        self, url: str, destination: pathlib.Path, *, limit: int = install.SMALL_FILE
    ) -> str:
        self.limits[url] = limit
        if url == self.interrupt:
            raise KeyboardInterrupt
        if url not in self.pages:
            raise install.NotFound(f"{url} was not found.")
        destination.write_bytes(self.pages[url])
        return sha(self.pages[url])

    def redirects_to_https(self, site: str) -> bool:
        return "port 80" not in self.failing

    def lines(self, *start: str) -> list[str]:
        """The commands that were run and begin with these words, each as one line."""
        return [" ".join(command) for command in self.commands if command[: len(start)] == [*start]]

    @property
    def folder(self) -> pathlib.Path:
        return self.path(install.INSTALL_DIR)

    @property
    def output(self) -> str:
        return "\n".join(self.said)


class InstallTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        pin = mock.patch.object(install, "COSIGN_SHA256", hashlib.sha256(COSIGN).hexdigest())
        pin.start()
        self.addCleanup(pin.stop)

    def host(self, **settings: Any) -> FakeHost:
        return FakeHost(self.root, **settings)

    def install(self, host: FakeHost, *argv: str) -> int:
        return install.main(list(argv), host)

    def env(self, host: FakeHost) -> dict[str, str]:
        return install.read_env(host.folder / ".env")


class ServerTest(InstallTestCase):
    def refused(self, host: FakeHost, message: str) -> None:
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn(message, host.output)
        self.assertEqual(host.commands, [])

    def test_it_must_run_as_root(self) -> None:
        host = self.host()
        host.root_user = False
        self.refused(host, "sudo python3 -I install.py")

    def test_only_ubuntu_24_04_on_x86_64_is_supported(self) -> None:
        other = self.host()
        other.path(install.OS_RELEASE).write_text(
            'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nVERSION_ID="13"\n'
        )
        self.refused(other, "not Debian GNU/Linux 13 (trixie) on x86_64")
        arm = self.host()
        arm.cpu = "aarch64"
        self.refused(arm, "Ubuntu 24.04 LTS on x86-64 only")

    def test_an_install_folder_that_others_can_change_is_refused(self) -> None:
        host = self.host()
        host.folder.mkdir(parents=True)
        (host.folder / ".env").write_text("LIBREEKKLESIA_HOST=someone-elses.example.org\n")
        host.private_folder = False
        self.refused(host, "must be a real folder that belongs to root, with everything in it")
        self.assertIn(f"{host.folder / 'bin'} is not like that.", host.output)
        self.assertIn("If you do not, move it aside and install afresh", host.output)
        self.assertEqual(host.commands, [])

    def test_a_server_without_the_folder_needs_no_such_check(self) -> None:
        host = self.host()
        host.private_folder = False
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)

    def test_a_folder_above_that_others_can_change_is_refused(self) -> None:
        host = self.host()
        host.open_folder = pathlib.Path("/opt")
        self.refused(host, "/opt is above /opt/libreekklesia, and someone other than root can")
        self.assertEqual(host.commands, [])
        self.assertFalse(host.folder.exists())


class QuestionsTest(InstallTestCase):
    def test_yes_asks_nothing_and_takes_every_default(self) -> None:
        pages = {**release(), f"{API}/releases/latest": b'{"tag_name": "v0.1.0"}'}
        host = self.host(pages=pages)
        host.tty = False
        self.assertEqual(self.install(host, "--yes"), 0, host.output)
        self.assertEqual(host.asked, [])
        self.assertEqual(self.env(host)["LIBREEKKLESIA_HOST"], "localhost")
        settings = host.path(install.APT_CONF).read_text()
        self.assertIn('APT::Periodic::Unattended-Upgrade "1";', settings)
        self.assertIn('Unattended-Upgrade::Automatic-Reboot "true";', settings)
        self.assertIn('Unattended-Upgrade::Automatic-Reboot-Time "03:00";', settings)
        self.assertIn("LibreEkklesia 0.1.0 is running: https://localhost/app/", host.output)

    def test_without_yes_somebody_must_be_there_to_ask(self) -> None:
        host = self.host()
        host.tty = False
        self.assertEqual(self.install(host, "--version", "0.1.0"), 1)
        self.assertIn("run with --yes", host.output)
        self.assertEqual(host.commands, [])

    def test_enter_takes_the_default_of_every_question(self) -> None:
        pages = {**release(), f"{API}/releases/latest": b'{"tag_name": "v0.1.0"}'}
        host = self.host(pages=pages, answers=["", "", "", ""])
        self.assertEqual(self.install(host), 0, host.output)
        self.assertEqual(
            [prompt.rsplit(" [", 1)[1] for prompt in host.asked],
            ["localhost]: ", "public]: ", "Y/n]: ", "Y/n]: "],
        )
        self.assertTrue(host.asked[-1].startswith("Install now?"))
        self.assertEqual(self.env(host)["LIBREEKKLESIA_HOST"], "localhost")

    def test_answers_replace_the_defaults(self) -> None:
        listing = [{"tag_name": "v0.1.0", "assets": SIGNED}]
        pages = {**release(), f"{API}/releases?per_page=100&page=1": json.dumps(listing).encode()}
        host = self.host(pages=pages, answers=["Church.Example.org", "pilot", "n", "y"])
        self.assertEqual(self.install(host), 0, host.output)
        self.assertEqual(self.env(host)["LIBREEKKLESIA_HOST"], "church.example.org")
        self.assertIn('Automatic-Reboot "false";', host.path(install.APT_CONF).read_text())
        self.assertIn("https://church.example.org/app/", host.output)

    def test_what_the_options_settle_is_not_asked_again(self) -> None:
        host = self.host(answers=["y"])
        code = self.install(
            host, "--host", "church.example.org", "--version", "v0.1.0", "--no-auto-reboot"
        )
        self.assertEqual(code, 0, host.output)
        self.assertEqual(len(host.asked), 1)
        settings = host.path(install.APT_CONF).read_text()
        # Said outright, so that it also wins over a "true" in a file that apt reads earlier.
        self.assertIn('Unattended-Upgrade::Automatic-Reboot "false";', settings)
        self.assertNotIn("Automatic-Reboot-Time", settings)

    def test_declining_changes_nothing(self) -> None:
        host = self.host(answers=["", "", "n"])
        self.assertEqual(self.install(host, "--version", "0.1.0"), 1)
        self.assertEqual(host.said[-1], "Nothing was changed.")
        self.assertEqual(host.commands, [])
        self.assertFalse(host.folder.exists())

    def test_the_summary_says_what_is_about_to_happen(self) -> None:
        host = self.host(answers=["y", "y"])
        self.install(
            host, "--host", "church.example.org", "--version", "0.1.0", "--reboot-time", "04:30"
        )
        self.assertIn("  - install version 0.1.0 in /opt/libreekklesia", host.output)
        self.assertIn("with restarts at 04:30 when needed", host.output)
        self.assertIn("  - serve the site at https://church.example.org/", host.output)

    def test_values_that_are_not_what_they_should_be_are_refused(self) -> None:
        for argv, message in (
            (["--host", "https://church.example.org/"], "is not a host name"),
            (["--host", "church example"], "is not a host name"),
            (["--version", "1.2"], "Versions look like 1.2.3"),
            (["--reboot-time", "25:00"], "The restart time looks like 03:00"),
        ):
            with self.subTest(argv=argv):
                host = self.host()
                extra = [] if "--version" in argv else ["--version", "0.1.0"]
                self.assertEqual(self.install(host, "--yes", *argv, *extra), 1)
                self.assertIn(message, host.output)
                self.assertEqual(host.commands, [])


class ReleaseTest(InstallTestCase):
    def test_the_public_channel_is_githubs_latest_release(self) -> None:
        pages = {**release("0.2.0"), f"{API}/releases/latest": b'{"tag_name": "v0.2.0"}'}
        host = self.host(pages=pages)
        self.assertEqual(self.install(host, "--yes", "--channel", "public"), 0, host.output)
        self.assertIn("LibreEkklesia 0.2.0 is running", host.output)

    def test_no_public_release_yet_points_to_the_pilot_channel(self) -> None:
        host = self.host()
        self.assertEqual(self.install(host, "--yes"), 1)
        self.assertIn("run again with --channel pilot", host.output)
        self.assertEqual(host.commands, [])

    def test_the_pilot_channel_is_the_newest_signed_release(self) -> None:
        listing = [
            {"tag_name": "v0.9.0", "assets": SIGNED},
            {"tag_name": "v0.10.0", "assets": SIGNED},
            {"tag_name": "v0.11.0", "assets": [{"name": "release.json"}]},
            {"tag_name": "v0.12.0", "assets": SIGNED, "draft": True},
            {"tag_name": "nightly", "assets": SIGNED},
        ]
        pages = {
            **release("0.10.0"),
            f"{API}/releases?per_page=100&page=1": json.dumps(listing).encode(),
        }
        host = self.host(pages=pages)
        self.assertEqual(self.install(host, "--yes", "--channel", "pilot"), 0, host.output)
        self.assertIn("LibreEkklesia 0.10.0 is running", host.output)

    def test_a_release_list_without_end_is_not_followed_for_ever(self) -> None:
        listing = json.dumps([{"tag_name": "v0.1.0", "assets": SIGNED}]).encode()
        pages = {f"{API}/releases?per_page=1&page={page}": listing for page in (1, 2, 3)}
        host = self.host(pages={**release(), **pages})
        with mock.patch.multiple(install, PAGE_SIZE=1, MAX_PAGES=2):
            self.assertEqual(self.install(host, "--yes", "--channel", "pilot"), 1)
        self.assertIn("longer than 2 pages", host.output)
        self.assertNotIn(f"{API}/releases?per_page=1&page=3", host.limits)
        self.assertEqual(host.commands, [])

    def test_a_given_version_needs_no_call_to_githubs_api(self) -> None:
        host = self.host()  # Its pages hold the release's own files only.
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)

    def test_a_version_that_was_never_released_is_an_error(self) -> None:
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "9.9.9"), 1)
        self.assertIn("There is no release v9.9.9 with a signed release.json", host.output)
        self.assertEqual(host.lines("docker"), [])


class ChecksTest(InstallTestCase):
    def nothing_installed(self, host: FakeHost, message: str) -> None:
        """A first install that fails a check leaves the server as it found it."""
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn(message, host.output)
        self.assertEqual(host.lines("docker"), [])
        self.assertEqual(host.lines("apt-get"), [])
        # Docker and systemctl are first asked about once the checks have passed.
        self.assertEqual(host.probes, [])
        self.assertNotIn("The install is unfinished", host.output)
        self.assertFalse(host.path(install.APT_CONF).exists())
        self.assertFalse(host.folder.exists())

    def test_the_signature_on_release_json_must_verify(self) -> None:
        self.nothing_installed(
            self.host(failing=["verify-blob"]),
            "cosign could not confirm that the Release workflow signed release.json for v0.1.0",
        )

    def test_each_image_signature_must_verify(self) -> None:
        self.nothing_installed(
            self.host(failing=["cosign verify --"]),
            "signed ghcr.io/asanderson/libreekklesia-web@sha256:",
        )

    def test_a_file_that_differs_from_its_signed_hash_is_refused(self) -> None:
        pages = release()
        pages[f"{DOWNLOADS}/v0.1.0/compose.yaml"] = b"name: something-else\n"
        self.nothing_installed(self.host(pages=pages), "compose.yaml of v0.1.0 has the hash")

    def test_a_release_json_for_another_release_is_refused(self) -> None:
        pages = release()
        pages[f"{DOWNLOADS}/v0.1.0/release.json"] = json.dumps(manifest("0.0.9")).encode()
        self.nothing_installed(self.host(pages=pages), "The release.json of v0.1.0 is for 'v0.0.9'")

    def test_a_release_json_of_another_shape_is_refused(self) -> None:
        images = {
            "web": "ghcr.io/someone-else/libreekklesia-web@sha256:" + "a" * 64,
            "caddy": "ghcr.io/asanderson/libreekklesia-caddy@sha256:" + "b" * 64,
        }
        for changes in (
            {"images": images},
            {"images": {"web": "ghcr.io/asanderson/libreekklesia-web:0.1.0"}},
            {"files": {"compose.yaml": sha(b"")}},
            {"commit": "main"},
        ):
            with self.subTest(changes=changes):
                host = self.host(pages=release(**changes))
                self.nothing_installed(host, "doesn't have the expected shape")

    def test_a_release_json_that_is_not_json_is_refused(self) -> None:
        for served in (b"not json", b"[" * 200_000):
            with self.subTest(served=served[:8]):
                root = pathlib.Path(tempfile.mkdtemp(dir=self.root))
                pages = {**release(), f"{DOWNLOADS}/v0.1.0/release.json": served}
                host = FakeHost(root, pages=pages)
                self.nothing_installed(host, "The release.json of v0.1.0 is not JSON.")
                self.assertEqual(host.commands, [])

    def test_a_newer_kind_of_release_json_asks_for_a_newer_installer(self) -> None:
        self.nothing_installed(
            self.host(pages=release(schema=2)), "needs a newer installer than this one"
        )

    def test_only_a_signed_release_json_can_ask_for_a_newer_installer(self) -> None:
        host = self.host(pages=release(schema=2), failing=["verify-blob"])
        self.nothing_installed(host, "cosign could not confirm")
        self.assertNotIn("newer installer", host.output)

    def test_cosign_must_match_its_pinned_hash(self) -> None:
        host = self.host(pages={**release(), install.COSIGN_URL: b"another binary"})
        self.nothing_installed(host, "not the pinned sha256:")
        self.assertEqual(host.commands, [])

    def test_an_earlier_cosign_is_used_again_but_as_a_new_file(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        cosign = self.host().folder / "bin" / "cosign"
        # Somebody who had the earlier file open keeps that file, not the one that runs next.
        with cosign.open("rb") as held:
            host = self.host()
            self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
            self.assertNotIn(install.COSIGN_URL, host.limits, "it was not downloaded again")
            self.assertFalse(os.path.samestat(os.fstat(held.fileno()), cosign.stat()))
        self.assertEqual(cosign.read_bytes(), COSIGN)
        self.assertEqual(stat.filemode(cosign.stat().st_mode), "-rwx------")

    def test_an_earlier_cosign_that_is_too_large_is_not_copied_to_its_end(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        cosign = self.host().folder / "bin" / "cosign"
        target = cosign.with_name("copied")
        self.assertEqual(install.copy(cosign, target, len(COSIGN)), sha(COSIGN))
        self.assertIsNone(install.copy(cosign, target, len(COSIGN) - 1))
        self.assertEqual(target.read_bytes(), b"")
        target.unlink()
        with mock.patch.object(install, "COSIGN_FILE", len(COSIGN) - 1):
            host = self.host()
            self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertIn(install.COSIGN_URL, host.limits, "downloaded instead")

    def test_an_earlier_cosign_with_another_hash_is_replaced_by_a_download(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        cosign = self.host().folder / "bin" / "cosign"
        cosign.write_bytes(b"changed since")
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertIn(install.COSIGN_URL, host.limits)
        self.assertEqual(cosign.read_bytes(), COSIGN)

    def test_a_folder_that_is_refused_is_never_pointed_at(self) -> None:
        # Someone else's folder, with an uninstaller in it and no release on record: the
        # message after a fault must not send the operator to run that script.
        host = self.host()
        host.folder.mkdir(parents=True)
        (host.folder / "uninstall.py").write_text("# somebody else's")
        host.private_folder = False
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("is not like that", host.output)
        self.assertNotIn("uninstall.py", host.said[-1])
        self.assertNotIn("The install is unfinished", host.output)
        # The same before the checks have passed, in a folder that is root's alone.
        host = self.host(failing=["verify-blob"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertNotIn("The install is unfinished", host.output)
        self.assertEqual((host.folder / "uninstall.py").read_text(), "# somebody else's")
        # Once the checks have passed, the script the operator is sent to is the checked one.
        host = self.host(failing=["docker pull"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("take off what it did so far", host.said[-1])
        self.assertEqual((host.folder / "uninstall.py").read_bytes(), KIT["uninstall.py"])

    def test_a_running_install_keeps_its_own_uninstaller_until_the_new_release_has_started(
        self,
    ) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        newer = {**release("0.2.0")}
        newer[f"{DOWNLOADS}/v0.2.0/uninstall.py"] = b"# the newer uninstaller\n"
        files = {**KIT, "uninstall.py": b"# the newer uninstaller\n"}
        newer[f"{DOWNLOADS}/v0.2.0/release.json"] = json.dumps(
            manifest("0.2.0", files={name: sha(data) for name, data in files.items()})
        ).encode()
        host = self.host(pages=newer, failing=["docker pull"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.2.0"), 1)
        self.assertEqual((host.folder / "uninstall.py").read_bytes(), KIT["uninstall.py"])
        host = self.host(pages=newer)
        self.assertEqual(self.install(host, "--yes", "--version", "0.2.0"), 0, host.output)
        self.assertEqual((host.folder / "uninstall.py").read_bytes(), b"# the newer uninstaller\n")

    def test_stopping_during_the_checks_leaves_a_first_install_without_a_trace(self) -> None:
        host = self.host()
        host.interrupt = f"{DOWNLOADS}/v0.1.0/compose.yaml"
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 130)
        self.assertEqual(host.said[-1], "Stopped.")
        self.assertEqual(host.probes, [])
        self.assertFalse(host.path(install.APT_CONF).exists())
        self.assertFalse(host.folder.exists())

    def test_every_check_passes_before_the_server_changes(self) -> None:
        host = self.host(missing=["docker compose version"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        lines = [" ".join(command) for command in host.commands]
        checks = [index for index, line in enumerate(lines) if "/bin/cosign verify" in line]
        changes = [
            index
            for index, line in enumerate(lines)
            if line.startswith(("apt-get", "docker pull", "docker compose"))
        ]
        self.assertEqual(len(checks), 3)
        self.assertEqual(lines[: len(checks)], [lines[index] for index in checks])
        self.assertLess(max(checks), min(changes))
        self.assertEqual(len([line for line in lines if line.startswith("docker pull")]), 2)
        for index in checks:
            self.assertIn(COMMIT, lines[index])
            self.assertIn("refs/tags/v0.1.0", lines[index])

    def test_a_failed_check_leaves_a_running_install_as_it_was(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0", "--reboot-time", "04:30")
        before = {
            path: path.read_bytes()
            for path in (
                *sorted(self.host().folder.glob("*.*")),
                self.host().folder / ".env",
                self.host().path(install.APT_CONF),
            )
        }
        host = self.host(pages=release("0.2.0"), failing=["verify-blob"])
        code = self.install(host, "--yes", "--version", "0.2.0", "--no-auto-reboot")
        self.assertEqual(code, 1)
        self.assertIn("LibreEkklesia was not installed or changed.", host.output)
        self.assertEqual(len(host.commands), 1)  # the one check that failed
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(
            sorted(entry.name for entry in host.folder.iterdir()),
            sorted(["bin", ".env", "release.json", "release.json.sigstore.json", *KIT]),
        )

    def test_no_download_may_be_larger_than_its_kind_allows(self) -> None:
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertEqual(host.limits.pop(install.COSIGN_URL), install.COSIGN_FILE)
        self.assertEqual(len(host.limits), 5)
        self.assertEqual(set(host.limits.values()), {install.SMALL_FILE})

    def test_signatures_are_checked_with_the_release_tools_options(self) -> None:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
        self.addCleanup(sys.path.pop, 0)
        release_images = importlib.import_module("release_images")
        self.assertEqual(
            install.identity("v1.2.3", COMMIT), release_images.identity("v1.2.3", COMMIT)
        )
        self.assertEqual(sorted(install.KIT), sorted(release_images.KIT))
        self.assertEqual(install.MANIFEST_SCHEMA, release_images.MANIFEST_SCHEMA)


class StartTest(InstallTestCase):
    def test_a_fresh_server_gets_docker_from_ubuntus_packages(self) -> None:
        host = self.host(missing=["docker compose version"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertEqual(
            host.lines("apt-get"),
            [
                f"{APT_GET} update",
                f"{APT_GET} install --yes --no-install-recommends unattended-upgrades docker.io "
                "docker-compose-v2",
            ],
        )
        for command, environment in zip(host.commands, host.environments, strict=True):
            if command[0] == "apt-get":
                self.assertEqual(environment, {"DEBIAN_FRONTEND": "noninteractive"})

    def test_a_docker_that_is_there_already_is_kept(self) -> None:
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertEqual(
            host.lines("apt-get")[1:],
            [f"{APT_GET} install --yes --no-install-recommends unattended-upgrades"],
        )

    def test_a_server_that_is_updating_itself_is_waited_for(self) -> None:
        host = self.host()
        host.failing_once = [f"{APT_GET} update"]
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertEqual(host.lines("apt-get")[:2], [f"{APT_GET} update"] * 2)
        self.assertEqual(host.slept, [install.APT_UPDATE_PAUSE])
        self.assertIn("Trying again in 20 seconds", host.output)

    def test_package_lists_that_never_update_stop_the_install(self) -> None:
        host = self.host(failing=[f"{APT_GET} update"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertEqual(len(host.lines("apt-get")), install.APT_UPDATE_TRIES)
        self.assertIn(f"error: this command failed: {APT_GET} update", host.output)
        self.assertEqual(host.lines("docker"), [])

    def test_a_docker_that_does_not_run_stops_the_install(self) -> None:
        host = self.host(missing=["systemctl enable", "docker info"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("Docker is installed but not running", host.output)

    def test_the_release_is_started_from_its_own_files_and_pinned_images(self) -> None:
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        for name, data in KIT.items():
            self.assertEqual((host.folder / name).read_bytes(), data)
        self.assertEqual(json.loads((host.folder / "release.json").read_text())["version"], "0.1.0")
        self.assertTrue((host.folder / "release.json.sigstore.json").is_file())
        settings = self.env(host)
        self.assertEqual(
            settings["LIBREEKKLESIA_WEB_IMAGE"],
            "ghcr.io/asanderson/libreekklesia-web@sha256:" + "a" * 64,
        )
        self.assertEqual(
            settings["LIBREEKKLESIA_CADDY_IMAGE"],
            "ghcr.io/asanderson/libreekklesia-caddy@sha256:" + "b" * 64,
        )
        self.assertGreaterEqual(len(settings["DJANGO_SECRET_KEY"]), 50)
        self.assertEqual((host.folder / ".env").stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            host.lines("docker", "compose"),
            [
                f"docker compose --project-directory {host.folder} "
                f"--file {host.folder}/compose.yaml --env-file {host.folder}/.env "
                "up --detach --no-build --pull never --remove-orphans --wait --wait-timeout 300"
            ],
        )
        self.assertEqual([entry.name for entry in host.folder.iterdir() if entry.is_dir()], ["bin"])

    def test_a_newer_release_keeps_the_key_the_address_and_other_settings(self) -> None:
        first = self.host()
        self.install(first, "--yes", "--version", "0.1.0", "--host", "church.example.org")
        with (first.folder / ".env").open("a") as file:
            file.write("LIBREEKKLESIA_SOURCE_URL=https://example.org/our-fork\n")
        key = self.env(first)["DJANGO_SECRET_KEY"]
        second = self.host(pages=release("0.2.0"))
        self.assertEqual(self.install(second, "--yes", "--version", "0.2.0"), 0, second.output)
        settings = self.env(second)
        self.assertEqual(settings["DJANGO_SECRET_KEY"], key)
        self.assertEqual(settings["LIBREEKKLESIA_HOST"], "church.example.org")
        self.assertEqual(settings["LIBREEKKLESIA_SOURCE_URL"], "https://example.org/our-fork")
        self.assertEqual(
            json.loads((second.folder / "release.json").read_text())["version"], "0.2.0"
        )
        compose = second.lines("docker", "compose")
        self.assertTrue(compose[0].endswith(" stop worker"), compose)
        self.assertIn(" up --detach ", compose[1])

    def test_an_earlier_install_without_its_settings_still_gets_its_worker_stopped(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        (self.host().folder / ".env").unlink()
        host = self.host(pages=release("0.2.0"))
        self.assertEqual(self.install(host, "--yes", "--version", "0.2.0"), 0, host.output)
        self.assertIn(
            ["docker", "compose", "--project-name", "libreekklesia", "stop", "worker"], host.probes
        )
        self.assertEqual(len(host.lines("docker", "compose")), 1)
        self.assertGreaterEqual(len(self.env(host)["DJANGO_SECRET_KEY"]), 50)

    def test_a_later_run_keeps_the_restart_choice_unless_told_otherwise(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0", "--reboot-time", "04:30")
        again = self.host()
        self.install(again, "--yes", "--version", "0.1.0")
        self.assertIn('Automatic-Reboot-Time "04:30";', again.path(install.APT_CONF).read_text())
        off = self.host()
        self.install(off, "--yes", "--version", "0.1.0", "--no-auto-reboot")
        self.install(self.host(), "--yes", "--version", "0.1.0")
        self.assertIn('Automatic-Reboot "false";', off.path(install.APT_CONF).read_text())
        self.assertNotIn("Automatic-Reboot-Time", off.path(install.APT_CONF).read_text())
        on = self.host()
        self.install(on, "--yes", "--version", "0.1.0", "--auto-reboot")
        self.assertIn('Automatic-Reboot "true";', on.path(install.APT_CONF).read_text())

    def test_an_older_release_is_refused(self) -> None:
        self.install(self.host(pages=release("0.2.0")), "--yes", "--version", "0.2.0")
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("Version 0.2.0 is on record for this server", host.output)
        self.assertEqual(host.commands, [])

    def test_an_older_release_is_refused_over_data_an_uninstall_kept(self) -> None:
        self.install(self.host(pages=release("0.2.0")), "--yes", "--version", "0.2.0")
        uninstall.remove_files(uninstall.Host(self.root), delete_data=False)
        host = self.host()
        self.assertFalse((host.folder / "compose.yaml").exists())
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("Version 0.2.0 is on record for this server", host.output)
        self.assertEqual(host.commands, [])
        again = self.host(pages=release("0.2.0"))
        self.assertEqual(self.install(again, "--yes", "--version", "0.2.0"), 0, again.output)

    def test_the_same_release_can_be_installed_again(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        host = self.host()
        self.assertEqual(
            self.install(host, "--yes", "--version", "0.1.0", "--host", "new.example.org"), 0
        )
        self.assertEqual(self.env(host)["LIBREEKKLESIA_HOST"], "new.example.org")

    def test_a_failed_start_leaves_the_earlier_release_on_record(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        host = self.host(pages=release("0.2.0"), failing=[" up --detach"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.2.0"), 1)
        self.assertIn("The containers did not start", host.output)
        self.assertNotIn("The install is unfinished", host.output)
        self.assertEqual(json.loads((host.folder / "release.json").read_text())["version"], "0.1.0")
        again = self.host()
        self.assertEqual(self.install(again, "--yes", "--version", "0.1.0"), 0, again.output)

    def test_a_first_install_that_fails_after_the_checks_can_be_undone(self) -> None:
        for failing, message, started in (
            (f"{APT_GET} install", "this command failed: apt-get", False),
            ("docker pull", "this command failed: docker pull", False),
            (" up --detach", "The containers did not start", True),
        ):
            with self.subTest(failing=failing):
                root = pathlib.Path(tempfile.mkdtemp(dir=self.root))
                host = FakeHost(root, failing=[failing], missing=["docker compose version"])
                self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
                self.assertIn(message, host.output)
                # The server has changed by now, so what is there stays, the uninstaller first.
                self.assertEqual((host.folder / "uninstall.py").read_bytes(), KIT["uninstall.py"])
                self.assertIn(
                    "take off what it did so far: sudo python3 -I /opt/libreekklesia/uninstall.py",
                    host.said[-1],
                )
                self.assertIs((host.folder / ".env").exists(), started)
                self.assertIs((host.folder / "compose.yaml").exists(), started)
                self.assertFalse((host.folder / "release.json").exists())

    def test_the_summary_names_the_version_on_record(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0")
        host = self.host(pages=release("0.2.0"), answers=["", "", "n"])
        self.assertEqual(self.install(host, "--version", "0.2.0"), 1)
        self.assertIn(
            "  - install version 0.2.0 in /opt/libreekklesia (version 0.1.0 is on record there)",
            host.output,
        )

    def written(self, host: FakeHost) -> dict[str, str]:
        """What an install wrote, each with its permissions."""
        paths = [host.folder, *host.folder.rglob("*"), host.path(install.APT_CONF)]
        return {
            str(path.relative_to(self.root)): stat.filemode(path.stat().st_mode) for path in paths
        }

    def test_the_installer_sets_its_own_umask(self) -> None:
        self.addCleanup(os.umask, os.umask(0o000))
        self.install(self.host(), "--yes", "--version", "0.1.0")
        self.assertEqual(os.umask(0o000), 0o022)

    def test_what_the_installer_writes_is_roots_alone_whatever_new_files_get_by_default(
        self,
    ) -> None:
        # A folder can hand permissions down that outrank the umask. A umask of nothing that
        # the installer cannot change stands in for that here: every file must get its
        # permissions outright.
        self.addCleanup(os.umask, os.umask(0o000))
        host = self.host()
        with mock.patch.object(os, "umask"):
            self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertEqual(
            self.written(host),
            {
                # The folder can be entered, as the guides' commands begin there. What is in
                # it is root's alone, and apt's settings are for every user's apt to read.
                "opt/libreekklesia": "drwxr-xr-x",
                "opt/libreekklesia/bin": "drwxr-xr-x",
                "opt/libreekklesia/bin/cosign": "-rwx------",
                "opt/libreekklesia/.env": "-rw-------",
                "opt/libreekklesia/compose.yaml": "-rw-------",
                "opt/libreekklesia/install.py": "-rw-------",
                "opt/libreekklesia/uninstall.py": "-rw-------",
                "opt/libreekklesia/release.json": "-rw-------",
                "opt/libreekklesia/release.json.sigstore.json": "-rw-------",
                "etc/apt/apt.conf.d/52libreekklesia": "-rw-r--r--",
            },
        )

    def test_a_web_server_that_does_not_answer_is_an_error(self) -> None:
        host = self.host(failing=["port 80"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("does not answer for localhost on port 80", host.output)
        self.assertFalse((host.folder / "release.json").exists())


class ErrorsTest(InstallTestCase):
    def test_a_fault_of_the_system_is_said_plainly(self) -> None:
        host = self.host()
        with mock.patch.object(install, "install", side_effect=OSError(28, "No space left")):
            self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertEqual(host.said, ["error: [Errno 28] No space left"])

    def test_stopping_with_the_keyboard_is_not_an_error(self) -> None:
        host = self.host()
        with mock.patch.object(install, "install", side_effect=KeyboardInterrupt):
            self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 130)
        self.assertEqual(host.said, ["", "Stopped."])


def found(mode: int, owner: int) -> os.stat_result:
    """What stat gives for a file or a folder of this kind, mode and owner."""
    return os.stat_result((mode, 0, 0, 1, owner, 0, 0, 0, 0, 0))


class Response(io.BytesIO):
    """What urlopen returns, as far as the installer uses it."""

    def __enter__(self) -> "Response":
        return self


class Trickle(Response):
    """A sender that lets one byte through at a time."""

    def read1(self, size: int | None = -1, /) -> bytes:
        return super().read1(1)


class RealHostTest(unittest.TestCase):
    """The methods the other tests replace, run for real against stand-ins on this machine."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.target = self.folder / "download"
        self.host = install.Host()

    def download(self, served: object, **options: int) -> str:
        with mock.patch("urllib.request.urlopen", side_effect=[served]) as urlopen:
            found = self.host.download("https://example.org/file", self.target, **options)
        self.assertEqual(urlopen.call_args.kwargs, {"timeout": 60})
        return found

    def test_a_download_is_saved_and_hashed(self) -> None:
        data = b"x" * (3 * 1024 * 1024 + 5)
        self.assertEqual(self.download(Response(data)), sha(data))
        self.assertEqual(self.target.read_bytes(), data)

    def test_a_download_is_roots_alone_from_its_first_moment(self) -> None:
        self.addCleanup(os.umask, os.umask(0o000))
        self.target.write_text("left by an earlier run, open to all")
        self.target.chmod(0o666)
        self.download(Response(b"new"))
        self.assertEqual(self.target.read_bytes(), b"new")
        self.assertEqual(stat.filemode(self.target.stat().st_mode), "-rw-------")

    def test_a_file_is_put_in_place_whole_and_with_its_permissions(self) -> None:
        self.addCleanup(os.umask, os.umask(0o000))
        target = self.folder / "compose.yaml"
        target.write_text("the earlier one")
        target.chmod(0o666)
        install.put(b"the new one", target)
        self.assertEqual(target.read_bytes(), b"the new one")
        self.assertEqual(stat.filemode(target.stat().st_mode), "-rw-------")
        settings = self.folder / "52libreekklesia"
        install.put(b"for every user's apt", settings, install.FOR_ALL_TO_READ)
        self.assertEqual(stat.filemode(settings.stat().st_mode), "-rw-r--r--")
        self.assertEqual(
            sorted(path.name for path in self.folder.iterdir()), ["52libreekklesia", "compose.yaml"]
        )

    def test_a_new_folder_is_roots_alone_and_hands_nothing_down(self) -> None:
        self.addCleanup(os.umask, os.umask(0o000))
        folder = self.folder / "opt" / "libreekklesia"
        with mock.patch.object(os, "removexattr") as removed:
            install.make_folder(folder)
        self.assertEqual(stat.filemode(folder.stat().st_mode), "drwxr-xr-x")
        self.assertEqual(
            removed.call_args_list,
            [
                mock.call(folder, "system.posix_acl_default"),
                mock.call(folder, "system.posix_acl_access"),
            ],
        )
        # A folder without such permissions, or a file system without them, is fine.
        other = self.folder / "other"
        with mock.patch.object(os, "removexattr", side_effect=OSError(61, "No data available")):
            install.make_folder(other)
        self.assertTrue(other.is_dir())
        # A folder that is there is left as it is.
        other.chmod(0o700)
        with mock.patch.object(os, "removexattr") as removed:
            install.make_folder(other)
        self.assertEqual(stat.filemode(other.stat().st_mode), "drwx------")
        removed.assert_not_called()

    def test_only_https_addresses_are_downloaded(self) -> None:
        with self.assertRaisesRegex(install.InstallError, "not an https address"):
            self.host.download("http://example.org/file", self.target)
        with self.assertRaisesRegex(install.InstallError, "not an https address"):
            self.host.download("file:///etc/passwd", self.target)
        self.assertFalse(self.target.exists())

    def test_a_download_larger_than_allowed_stops_and_leaves_no_file(self) -> None:
        with self.assertRaisesRegex(install.InstallError, "larger than the 1048576 bytes"):
            self.download(Response(b"x" * (1024 * 1024 + 1)), limit=1024 * 1024)
        self.assertFalse(self.target.exists())
        exactly = b"x" * 1024 * 1024
        self.assertEqual(self.download(Response(exactly), limit=1024 * 1024), sha(exactly))

    def test_a_download_that_takes_too_long_stops(self) -> None:
        with (
            mock.patch.object(install, "DOWNLOAD_SECONDS", -1),
            self.assertRaisesRegex(install.InstallError, "took longer than"),
        ):
            self.download(Response(b"slow"))
        self.assertFalse(self.target.exists())

    def test_a_slow_sender_cannot_stretch_the_time_limit(self) -> None:
        # The clock moves a second with every look at it, and the sender gives a byte at a time:
        # the download must stop at the limit, not wait for a megabyte to fill.
        with (
            mock.patch.object(install, "DOWNLOAD_SECONDS", 3),
            mock.patch.object(time, "monotonic", side_effect=itertools.count()),
            self.assertRaisesRegex(install.InstallError, "took longer than"),
        ):
            self.download(Trickle(b"x" * 100))
        self.assertFalse(self.target.exists())

    def test_an_address_that_is_not_there_is_told_apart_from_other_faults(self) -> None:
        def answer(code: int) -> urllib.error.HTTPError:
            return urllib.error.HTTPError("https://example.org/file", code, "Reason", {}, None)  # type: ignore[arg-type]

        with self.assertRaises(install.NotFound):
            self.download(answer(404))
        with self.assertRaisesRegex(install.InstallError, "answered 500 Reason") as raised:
            self.download(answer(500))
        self.assertNotIsInstance(raised.exception, install.NotFound)
        with self.assertRaisesRegex(install.InstallError, "Could not download"):
            self.download(urllib.error.URLError("no route to host"))
        with self.assertRaisesRegex(install.InstallError, "Could not download"):
            self.download(TimeoutError("timed out"))
        self.assertFalse(self.target.exists())

    @contextlib.contextmanager
    def web_server(self, status: int, location: str | None) -> Iterator[list[str]]:
        """A web server on this machine that answers every request the same way, with the
        installer's probe pointed at its port. Gives the Host header of each request it got."""
        hosts: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                hosts.append(self.headers.get("Host", ""))
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with mock.patch.object(install, "HTTP_PORT", server.server_address[1]):
                yield hosts
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_the_port_80_probe_wants_a_redirect_to_https(self) -> None:
        for status, location, expected in (
            (308, "https://church.example.org/", True),
            (301, "https://church.example.org/", True),
            (302, "http://church.example.org/elsewhere", False),
            (200, None, False),
            (404, None, False),
        ):
            with (
                self.subTest(status=status, location=location),
                self.web_server(status, location) as hosts,
            ):
                self.assertIs(self.host.redirects_to_https("church.example.org"), expected)
                self.assertEqual(hosts, ["church.example.org"])

    def test_the_port_80_probe_is_false_when_nothing_listens(self) -> None:
        with mock.patch.object(install, "HTTP_PORT", 1):
            self.assertFalse(self.host.redirects_to_https("church.example.org"))

    def test_roots_alone_means_roots_and_not_writable_by_anybody_else(self) -> None:
        for mode, owner, expected in (
            (stat.S_IFDIR | 0o755, 0, True),
            (stat.S_IFDIR | 0o700, 0, True),
            (stat.S_IFREG | 0o600, 0, True),
            (stat.S_IFDIR | 0o775, 0, False),
            (stat.S_IFDIR | 0o757, 0, False),
            (stat.S_IFDIR | 0o1777, 0, False),
            (stat.S_IFREG | 0o664, 0, False),
            (stat.S_IFDIR | 0o755, 1000, False),
            (stat.S_IFLNK | 0o777, 0, True),
            (stat.S_IFLNK | 0o777, 1000, False),
        ):
            with self.subTest(mode=oct(mode), owner=owner):
                self.assertIs(install.roots_alone(found(mode, owner)), expected)

    def tree(self) -> pathlib.Path:
        """A folder as an install leaves it, owned by whoever runs the tests."""
        top = self.folder / "libreekklesia"
        (top / "bin").mkdir(parents=True)
        for name, mode in (("compose.yaml", 0o644), (".env", 0o600), ("bin/cosign", 0o755)):
            (top / name).write_text("content")
            (top / name).chmod(mode)
        for folder in (top, top / "bin"):
            folder.chmod(0o755)
        return top

    def test_a_folder_is_roots_alone_only_with_everything_in_it(self) -> None:
        # Whoever runs the tests stands in for root.
        with mock.patch.object(install, "ROOT_UID", os.getuid()):
            top = self.tree()
            self.assertIsNone(self.host.foreign(top))
            # A link, even one of root's own, can lead to a file that someone else can change.
            for name, leads_to in (("link", "/etc/passwd"), ("bin/link", top / "compose.yaml")):
                (top / name).symlink_to(leads_to)
                self.assertEqual(self.host.foreign(top), top / name)
                (top / name).unlink()
            os.mkfifo(top / "pipe", 0o600)
            self.assertEqual(self.host.foreign(top), top / "pipe", "neither a file nor a folder")
            (top / "pipe").unlink()
            self.assertIsNone(self.host.foreign(top))
            for name, mode, why in (
                ("bin/cosign", 0o775, "a file in a folder below that the group can write to"),
                ("bin", 0o757, "a folder below that others can write to"),
                (".env", 0o606, "a file that others can write to"),
                (".", 0o775, "the folder itself"),
            ):
                with self.subTest(why=why):
                    before = stat.S_IMODE((top / name).stat().st_mode)
                    (top / name).chmod(mode)
                    # The one thing that is not root's alone is named.
                    self.assertEqual(self.host.foreign(top), top / name if name != "." else top)
                    (top / name).chmod(before)
                    self.assertIsNone(self.host.foreign(top))
            link = self.folder / "linked"
            link.symlink_to(top)
            self.assertEqual(self.host.foreign(link), link, "a link in the folder's place")
            self.assertEqual(self.host.foreign(top / "compose.yaml"), top / "compose.yaml")
            self.assertEqual(self.host.foreign(self.folder / "missing"), self.folder / "missing")
        with mock.patch.object(install, "ROOT_UID", os.getuid() + 1):
            self.assertEqual(self.host.foreign(top), top, "someone else's files")

    def test_a_folder_above_that_others_can_change_is_found(self) -> None:
        folder = pathlib.Path("/opt/libreekklesia")
        good, link = found(stat.S_IFDIR | 0o755, 0), found(stat.S_IFLNK | 0o777, 0)
        for above, leads_to, expected in (
            ({"/opt": good, "/": good}, None, None),
            ({"/opt": found(stat.S_IFDIR | 0o775, 0), "/": good}, None, "/opt"),
            ({"/opt": found(stat.S_IFDIR | 0o755, 7), "/": good}, None, "/opt"),
            ({"/opt": good, "/": found(stat.S_IFDIR | 0o777, 0)}, None, "/"),
            ({"/": good}, None, None),  # /opt is not there yet
            # /opt is a link of root's: every folder above where it leads counts too.
            ({"/opt": link, "/": good, "/srv/apps": good, "/srv": good}, "/srv/apps", None),
            (
                {
                    "/opt": link,
                    "/": good,
                    "/srv/apps": good,
                    "/srv": found(stat.S_IFDIR | 0o775, 0),
                },
                "/srv/apps",
                "/srv",
            ),
            ({"/opt": found(stat.S_IFLNK | 0o777, 7), "/": good}, "/srv/apps", "/opt"),
        ):

            def stats(
                path: pathlib.Path,
                above: Mapping[str, os.stat_result] = above,
                **_: object,
            ) -> os.stat_result:
                if str(path) not in above:
                    raise FileNotFoundError(str(path))
                return above[str(path)]

            real = f"{leads_to or '/opt'}/libreekklesia"
            with (
                self.subTest(above={name: oct(each.st_mode) for name, each in above.items()}),
                mock.patch.object(pathlib.Path, "lstat", autospec=True, side_effect=stats),
                mock.patch.object(os.path, "realpath", return_value=real),
            ):
                found_above = self.host.open_above(folder)
                self.assertEqual(found_above and str(found_above), expected)

    def test_commands_get_the_same_small_environment_however_the_installer_was_started(
        self,
    ) -> None:
        stray = {
            "COMPOSE_FILE": "/srv/other.yaml",
            "LIBREEKKLESIA_WEB_IMAGE": "example.org/other",
            "DJANGO_SECRET_KEY": "other",
            "DOCKER_HOST": "tcp://example.org:2375",
            "COSIGN_EXPERIMENTAL": "1",
            "SIGSTORE_ROOT_FILE": "/srv/root.pem",
            "TUF_ROOT": "/srv/tuf",
            "APT_CONFIG": "/srv/apt.conf",
            "PYTHONPATH": "/srv/python",
            "XDG_CONFIG_HOME": "/srv/config",
            "SSL_CERT_FILE": "/srv/ca.pem",
        }
        passed = {
            "HTTPS_PROXY": "http://proxy.example.org:3128",
            "no_proxy": "localhost",
            "LANG": "C.UTF-8",
            "LC_MESSAGES": "C",
            "TERM": "xterm",
        }
        callers = {"HOME": "/home/someone", "PATH": "/home/someone/bin:/usr/bin"}
        with mock.patch.dict(os.environ, {**stray, **passed, **callers}, clear=True):
            seen = install.environment({"DEBIAN_FRONTEND": "noninteractive"})
            for name in stray:
                self.assertTrue(self.host.succeeds(["sh", "-c", f'test -z "${name}"']), name)
            for name, value in {**passed, "HOME": "/root", "PATH": install.SAFE_PATH}.items():
                same = self.host.succeeds(["sh", "-c", f'test "${name}" = "$1"', "sh", value])
                self.assertTrue(same, name)
            # run() is the one that pulls images and starts Compose.
            self.host.run(
                ["sh", "-c", 'test -z "$COMPOSE_FILE$DOCKER_HOST" && test "$HOME$MORE" = /rootyes'],
                env={"MORE": "yes"},
            )
            with self.assertRaises(subprocess.CalledProcessError):
                self.host.run(["sh", "-c", 'test -n "$COMPOSE_FILE"'])
        self.assertEqual(
            seen,
            {
                **passed,
                "HOME": "/root",
                "PATH": install.SAFE_PATH,
                "DEBIAN_FRONTEND": "noninteractive",
            },
        )

    def test_both_scripts_give_their_commands_the_same_environment(self) -> None:
        for name in ("ROOT_HOME", "SAFE_PATH", "PASSED_ON", "PASSED_ON_PREFIX"):
            self.assertEqual(getattr(install, name), getattr(uninstall, name), name)
        callers = {"DOCKER_HOST": "tcp://example.org:2375", "LANG": "C", "HOME": "/home/someone"}
        with mock.patch.dict(os.environ, callers, clear=True):
            self.assertEqual(install.environment(), uninstall.environment())


class SearchPathTest(unittest.TestCase):
    """Each script, started as an operator would start it, beside a file named like a module."""

    def started(self, script: str, *python: str) -> subprocess.CompletedProcess[str]:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        copy = pathlib.Path(folder.name) / script
        shutil.copyfile(pathlib.Path(__file__).with_name(script), copy)
        for module in ("argparse", "subprocess", "pathlib"):
            copy.with_name(f"{module}.py").write_text('raise SystemExit("PLANTED CODE RAN")\n')
        return subprocess.run(  # noqa: S603
            [sys.executable, *python, str(copy), "--help"],
            check=False,
            capture_output=True,
            text=True,
            env={"PATH": os.environ["PATH"]},
        )

    def test_a_file_beside_the_script_is_never_loaded_as_a_module(self) -> None:
        for script in ("install.py", "uninstall.py"):
            for python in ((), ("-I",)):
                with self.subTest(script=script, python=python):
                    result = self.started(script, *python)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f"usage: {script}", result.stdout)
                    self.assertNotIn("PLANTED", result.stdout + result.stderr)

    def test_every_python_is_asked_in_the_way_it_can_answer(self) -> None:
        for flags, searched, python in (
            ({"safe_path": True, "isolated": 1}, False, "3.11 or newer, with -I"),
            ({"safe_path": True, "isolated": 0}, False, "3.11 or newer, with -P"),
            ({"safe_path": False, "isolated": 0}, True, "3.11 or newer, plain"),
            ({"isolated": 1}, False, "3.10, with -I"),
            ({"isolated": 0}, True, "3.10, plain"),
        ):
            for script in (install, uninstall):
                with self.subTest(python=python, script=script.__name__):
                    found = script.script_folder_is_searched(types.SimpleNamespace(**flags))
                    self.assertIs(found, searched)


if __name__ == "__main__":
    unittest.main()
