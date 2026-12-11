"""Tests for deploy/uninstall.py: python3 -m unittest discover -s deploy"""

import pathlib
import subprocess
import tempfile
import unittest
from collections.abc import Sequence

import uninstall

WEB = "ghcr.io/asanderson/libreekklesia-web@sha256:" + "a" * 64
CADDY = "ghcr.io/asanderson/libreekklesia-caddy@sha256:" + "b" * 64
ENV = (
    "LIBREEKKLESIA_HOST=church.example.org\nDJANGO_SECRET_KEY=k\n"
    f"LIBREEKKLESIA_WEB_IMAGE={WEB}\nLIBREEKKLESIA_CADDY_IMAGE={CADDY}\n"
)


class FakeHost(uninstall.Host):
    """A server in a folder with LibreEkklesia installed, and every command faked."""

    def __init__(self, root: pathlib.Path, *, answers: Sequence[str] = ()) -> None:
        super().__init__(root)
        self.answers = list(answers)
        self.tty = True
        self.root_user = True
        self.compose_installed = True
        self.failing: tuple[str, ...] = ()
        self.volumes = ""  # what docker volume ls prints
        self.commands: list[str] = []
        self.asked: list[str] = []
        self.said: list[str] = []
        folder = self.path(uninstall.INSTALL_DIR)
        (folder / "bin").mkdir(parents=True)
        (folder / "bin" / "cosign").write_text("cosign")
        (folder / ".env").write_text(ENV)
        for name in ("compose.yaml", "install.py", "uninstall.py", "release.json"):
            (folder / name).write_text(name)
        settings = self.path(uninstall.APT_CONF)
        settings.parent.mkdir(parents=True)
        settings.write_text("settings")

    def is_root(self) -> bool:
        return self.root_user

    def interactive(self) -> bool:
        return self.tty

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.answers:
            raise AssertionError(f"A question nobody expected: {prompt}")
        return self.answers.pop(0)

    def say(self, text: str = "") -> None:
        self.said.append(text)

    def run(self, command: Sequence[str]) -> None:
        self.commands.append(" ".join(command))
        if any(part in self.commands[-1] for part in self.failing):
            raise subprocess.CalledProcessError(1, list(command))

    def output(self, command: Sequence[str]) -> str:
        self.commands.append(" ".join(command))
        return self.volumes

    def succeeds(self, command: Sequence[str]) -> bool:
        if command[:2] == ["docker", "compose"]:
            return self.compose_installed
        self.commands.append(" ".join(command))
        return True

    @property
    def folder(self) -> pathlib.Path:
        return self.path(uninstall.INSTALL_DIR)

    @property
    def text(self) -> str:
        return "\n".join(self.said)

    def left(self) -> list[str]:
        return sorted(entry.name for entry in self.folder.iterdir())


class UninstallTestCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)

    def host(self, *answers: str) -> FakeHost:
        return FakeHost(self.root, answers=answers)

    def unchanged(self, host: FakeHost, code: int) -> None:
        self.assertEqual(code, 1)
        self.assertEqual(host.commands, [])
        self.assertEqual(len(host.left()), 6)
        self.assertTrue(host.path(uninstall.APT_CONF).exists())


class WithoutQuestionsTest(UninstallTestCase):
    def test_yes_keeps_the_data_and_what_a_later_install_needs(self) -> None:
        host = self.host()
        host.tty = False
        self.assertEqual(uninstall.main(["--yes"], host), 0, host.text)
        self.assertEqual(host.asked, [])
        self.assertEqual(
            host.commands,
            [
                f"docker compose --project-directory {host.folder} down --remove-orphans",
                f"docker image rm {WEB}",
                f"docker image rm {CADDY}",
            ],
        )
        self.assertEqual(host.left(), [".env", "uninstall.py"])
        self.assertFalse(host.path(uninstall.APT_CONF).exists())
        self.assertIn("Its data is kept in Docker volumes", host.text)
        self.assertIn("uninstall.py --yes --delete-data", host.text)

    def test_yes_with_delete_data_removes_everything(self) -> None:
        host = self.host()
        host.volumes = "libreekklesia_old\n"
        self.assertEqual(uninstall.main(["--yes", "--delete-data"], host), 0, host.text)
        self.assertEqual(
            host.commands[:3],
            [
                f"docker compose --project-directory {host.folder} down --remove-orphans --volumes",
                "docker volume ls --quiet --filter label=com.docker.compose.project=libreekklesia",
                "docker volume rm libreekklesia_old",
            ],
        )
        self.assertFalse(host.folder.exists())
        self.assertIn("LibreEkklesia and its data are removed.", host.text)

    def test_without_yes_somebody_must_be_there_to_ask(self) -> None:
        host = self.host()
        host.tty = False
        self.unchanged(host, uninstall.main([], host))
        self.assertIn("run with --yes", host.text)

    def test_it_must_run_as_root(self) -> None:
        host = self.host()
        host.root_user = False
        self.unchanged(host, uninstall.main(["--yes"], host))
        self.assertIn("sudo python3", host.text)

    def test_kept_data_can_be_deleted_later_with_the_kept_script(self) -> None:
        host = self.host()
        uninstall.main(["--yes"], host)
        host.commands.clear()
        host.volumes = "libreekklesia_data libreekklesia_media"
        self.assertEqual(uninstall.main(["--yes", "--delete-data"], host), 0, host.text)
        self.assertEqual(
            host.commands,
            [
                "docker compose --project-name libreekklesia down --remove-orphans --volumes",
                "docker volume ls --quiet --filter label=com.docker.compose.project=libreekklesia",
                "docker volume rm libreekklesia_data libreekklesia_media",
                f"docker image rm {WEB}",
                f"docker image rm {CADDY}",
            ],
        )
        self.assertFalse(host.folder.exists())

    def test_a_server_without_docker_compose_still_loses_the_files(self) -> None:
        host = self.host()
        host.compose_installed = False
        self.assertEqual(uninstall.main(["--yes", "--delete-data"], host), 0, host.text)
        self.assertEqual(host.commands, [])
        self.assertFalse(host.folder.exists())

    def test_a_failed_command_stops_before_any_file_goes(self) -> None:
        host = self.host()
        host.failing = (" down ",)
        self.assertEqual(uninstall.main(["--yes", "--delete-data"], host), 1)
        self.assertIn("this command failed: docker compose", host.text)
        self.assertEqual(len(host.left()), 6)


class WithQuestionsTest(UninstallTestCase):
    def test_both_questions_default_to_no(self) -> None:
        host = self.host("")
        self.unchanged(host, uninstall.main([], host))
        self.assertEqual(host.asked, ["Remove LibreEkklesia? [y/N]: "])
        self.assertEqual(host.said[-1], "Nothing was changed.")

    def test_yes_then_enter_removes_it_and_keeps_the_data(self) -> None:
        host = self.host("y", "")
        self.assertEqual(uninstall.main([], host), 0, host.text)
        self.assertEqual(host.left(), [".env", "uninstall.py"])
        self.assertNotIn("--volumes", " ".join(host.commands))

    def test_deleting_the_data_takes_the_word_delete(self) -> None:
        host = self.host("yes", "y", "DELETE")
        self.assertEqual(uninstall.main([], host), 0, host.text)
        self.assertIn("--volumes", host.commands[0])
        self.assertFalse(host.folder.exists())

    def test_any_other_word_changes_nothing(self) -> None:
        host = self.host("y", "y", "delete")
        self.unchanged(host, uninstall.main([], host))

    def test_the_option_does_not_skip_the_word(self) -> None:
        host = self.host("y", "DELETE")
        self.assertEqual(uninstall.main(["--delete-data"], host), 0, host.text)
        self.assertEqual(len(host.asked), 2)
        self.assertFalse(host.folder.exists())
        refused = FakeHost(pathlib.Path(tempfile.mkdtemp(dir=self.root)), answers=["y", "no"])
        self.unchanged(refused, uninstall.main(["--delete-data"], refused))

    def test_an_answer_that_is_neither_is_asked_again(self) -> None:
        host = self.host("maybe", "n")
        self.unchanged(host, uninstall.main([], host))
        self.assertIn("Please answer y or n.", host.text)


if __name__ == "__main__":
    unittest.main()
