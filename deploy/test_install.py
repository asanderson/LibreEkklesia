"""Tests for deploy/install.py: python3 -m unittest discover -s deploy"""

import hashlib
import importlib
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from typing import Any
from unittest import mock

import install

COMMIT = "0123456789abcdef0123456789abcdef01234567"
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
        self.missing = tuple(missing)  # succeeds() is false for a command line with one of these
        self.commands: list[list[str]] = []
        self.environments: list[Mapping[str, str] | None] = []
        self.asked: list[str] = []
        self.said: list[str] = []
        self.root_user = True
        self.cpu = "x86_64"
        os_release = self.path(install.OS_RELEASE)
        os_release.parent.mkdir(parents=True, exist_ok=True)
        os_release.write_text(UBUNTU)

    def is_root(self) -> bool:
        return self.root_user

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
        pass

    def run(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        quiet: bool = False,
    ) -> None:
        self.commands.append(list(command))
        self.environments.append(env)
        if any(part in " ".join(command) for part in self.failing):
            raise subprocess.CalledProcessError(1, list(command))

    def succeeds(self, command: Sequence[str]) -> bool:
        return not any(part in " ".join(command) for part in self.missing)

    def download(self, url: str, destination: pathlib.Path) -> str:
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
        self.refused(host, "sudo python3 install.py")

    def test_only_ubuntu_24_04_on_x86_64_is_supported(self) -> None:
        other = self.host()
        other.path(install.OS_RELEASE).write_text(
            'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\nVERSION_ID="13"\n'
        )
        self.refused(other, "not Debian GNU/Linux 13 (trixie) on x86_64")
        arm = self.host()
        arm.cpu = "aarch64"
        self.refused(arm, "Ubuntu 24.04 LTS on x86-64 only")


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
        self.assertNotIn("Automatic-Reboot", host.path(install.APT_CONF).read_text())
        self.assertIn("https://church.example.org/app/", host.output)

    def test_what_the_options_settle_is_not_asked_again(self) -> None:
        host = self.host(answers=["y"])
        code = self.install(
            host, "--host", "church.example.org", "--version", "v0.1.0", "--no-auto-reboot"
        )
        self.assertEqual(code, 0, host.output)
        self.assertEqual(len(host.asked), 1)
        self.assertNotIn("Automatic-Reboot", host.path(install.APT_CONF).read_text())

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
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn(message, host.output)
        self.assertEqual(host.lines("docker"), [])
        self.assertFalse((host.folder / ".env").exists())
        self.assertFalse((host.folder / "compose.yaml").exists())
        self.assertFalse((host.folder / "release.json").exists())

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

    def test_a_newer_kind_of_release_json_asks_for_a_newer_installer(self) -> None:
        self.nothing_installed(
            self.host(pages=release(schema=2)), "needs a newer installer than this one"
        )

    def test_cosign_must_match_its_pinned_hash(self) -> None:
        host = self.host(pages={**release(), install.COSIGN_URL: b"another binary"})
        self.nothing_installed(host, "not the pinned sha256:")
        self.assertEqual(list((host.folder / "bin").iterdir()), [])

    def test_every_check_passes_before_an_image_is_pulled(self) -> None:
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        lines = [" ".join(command) for command in host.commands]
        checks = [index for index, line in enumerate(lines) if "/bin/cosign verify" in line]
        pulls = [index for index, line in enumerate(lines) if line.startswith("docker pull")]
        self.assertEqual(len(checks), 3)
        self.assertEqual(len(pulls), 2)
        self.assertLess(max(checks), min(pulls))
        for index in checks:
            self.assertIn(COMMIT, lines[index])
            self.assertIn("refs/tags/v0.1.0", lines[index])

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
                "apt-get update",
                "apt-get install --yes --no-install-recommends unattended-upgrades docker.io "
                "docker-compose-v2",
            ],
        )
        self.assertEqual(host.environments[0], {"DEBIAN_FRONTEND": "noninteractive"})

    def test_a_docker_that_is_there_already_is_kept(self) -> None:
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 0, host.output)
        self.assertEqual(
            host.lines("apt-get", "install"),
            ["apt-get install --yes --no-install-recommends unattended-upgrades"],
        )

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
                f"docker compose --project-directory {host.folder} up --detach --no-build "
                "--pull never --remove-orphans --wait --wait-timeout 300"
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

    def test_a_later_run_keeps_the_restart_choice_unless_told_otherwise(self) -> None:
        self.install(self.host(), "--yes", "--version", "0.1.0", "--reboot-time", "04:30")
        again = self.host()
        self.install(again, "--yes", "--version", "0.1.0")
        self.assertIn('Automatic-Reboot-Time "04:30";', again.path(install.APT_CONF).read_text())
        off = self.host()
        self.install(off, "--yes", "--version", "0.1.0", "--no-auto-reboot")
        self.install(self.host(), "--yes", "--version", "0.1.0")
        self.assertNotIn("Automatic-Reboot", off.path(install.APT_CONF).read_text())
        on = self.host()
        self.install(on, "--yes", "--version", "0.1.0", "--auto-reboot")
        self.assertIn('Automatic-Reboot "true";', on.path(install.APT_CONF).read_text())

    def test_an_older_release_is_refused(self) -> None:
        self.install(self.host(pages=release("0.2.0")), "--yes", "--version", "0.2.0")
        host = self.host()
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("This server runs version 0.2.0", host.output)
        self.assertEqual(host.commands, [])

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
        self.assertEqual(json.loads((host.folder / "release.json").read_text())["version"], "0.1.0")
        again = self.host()
        self.assertEqual(self.install(again, "--yes", "--version", "0.1.0"), 0, again.output)

    def test_a_web_server_that_does_not_answer_is_an_error(self) -> None:
        host = self.host(failing=["port 80"])
        self.assertEqual(self.install(host, "--yes", "--version", "0.1.0"), 1)
        self.assertIn("does not answer for localhost on port 80", host.output)
        self.assertFalse((host.folder / "release.json").exists())


if __name__ == "__main__":
    unittest.main()
