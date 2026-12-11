"""Tests for tools/release_images.py: python3 -m unittest discover -s tools"""

import contextlib
import hashlib
import io
import json
import os
import pathlib
import subprocess
import tarfile
import tempfile
import unittest
from collections.abc import Sequence
from typing import Any, cast

import release_images
from release_images import ReleaseError

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def oci_archive(
    path: pathlib.Path, manifest: bytes, *, blob: bytes | None = None, **overrides: object
) -> str:
    """Write an OCI archive holding one manifest; return the manifest's digest.

    blob replaces the manifest's file, to make one that doesn't match its digest.
    """
    digest = f"sha256:{hashlib.sha256(manifest).hexdigest()}"
    entry: dict[str, object] = {
        "mediaType": release_images.OCI_MANIFEST,
        "digest": digest,
        "size": len(manifest),
    }
    entry.update(overrides)
    index = json.dumps({"schemaVersion": 2, "manifests": [entry]}).encode()
    with tarfile.open(path, "w") as archive:
        for name, data in (
            ("oci-layout", b'{"imageLayoutVersion": "1.0.0"}'),
            ("index.json", index),
            (
                f"blobs/sha256/{digest.removeprefix('sha256:')}",
                manifest if blob is None else blob,
            ),
        ):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return digest


def source_archive(path: pathlib.Path) -> None:
    """What git archive writes: a folder and a file, with the modes tar.umask=0022 gives."""
    with tarfile.open(path, "w") as archive:
        folder = tarfile.TarInfo("deploy")
        folder.type = tarfile.DIRTYPE
        folder.mode = 0o755
        archive.addfile(folder)
        data = b"FROM scratch\n"
        member = tarfile.TarInfo("deploy/web.Dockerfile")
        member.size, member.mode = len(data), 0o644
        archive.addfile(member, io.BytesIO(data))


def spdx(*packages: str) -> bytes:
    return json.dumps(
        {"spdxVersion": "SPDX-2.3", "packages": [{"name": name} for name in packages]}
    ).encode()


SBOMS = {name: spdx("a", "b") for name in release_images.SBOMS}
KIT = {name: f"the release's {name}\n".encode() for name in release_images.KIT}
DIGESTS = {"web": "sha256:" + "a" * 64, "caddy": "sha256:" + "b" * 64}


class FakeShell(release_images.Shell):
    """Records commands, and does what the real ones would do to files."""

    def __init__(
        self, *, builder_exists: bool = False, fail_on: str = "", pushed: str | None = None
    ) -> None:
        self.commands: list[list[str]] = []
        self.builder_exists = builder_exists
        self.fail_on = fail_on  # a command whose text contains this fails
        self.pushed = pushed  # the digest the registry reports, if not the archive's

    def output(self, command: Sequence[str]) -> str:
        self.commands.append(list(command))
        if self.fail_on and self.fail_on in " ".join(command):
            raise subprocess.CalledProcessError(1, list(command))
        if command[:3] == ["git", "log", "-1"]:
            return "1765000000\n"
        if command[:2] == ["git", "rev-parse"]:
            return f"{COMMIT}\n"
        if "archive" in command:
            output = next(part for part in command if part.startswith("--output="))
            source_archive(pathlib.Path(output.removeprefix("--output=")))
        if command[:3] == ["docker", "buildx", "build"]:
            output = command[command.index("--output") + 1]
            dest = output.split("dest=", 1)[1].split(",", 1)[0]
            oci_archive(pathlib.Path(dest), " ".join(command).encode())
        if command[0] == "skopeo":
            digest_file = pathlib.Path(command[command.index("--digestfile") + 1])
            archive = pathlib.Path(command[-2].removeprefix("oci-archive:"))
            digest_file.write_text((self.pushed or release_images.archive_digest(archive)) + "\n")
        return ""

    def succeeds(self, command: Sequence[str]) -> bool:
        self.commands.append(list(command))
        return self.builder_exists


class BuildCommandTest(unittest.TestCase):
    WEB, CADDY = release_images.IMAGES

    def command(
        self, image: release_images.Image, version: str | None = None, source_url: str | None = None
    ) -> list[str]:
        build = release_images.Build(
            pathlib.Path("/build/source"),
            1765000000,
            COMMIT,
            version=version,
            source_url=source_url,
        )
        return release_images.build_command(image, pathlib.Path("/out/x.tar"), build)

    def test_the_build_is_reproducible(self) -> None:
        command = self.command(self.WEB)
        self.assertIn("SOURCE_DATE_EPOCH=1765000000", command)
        self.assertEqual(command[command.index("--provenance") + 1], "false")
        self.assertEqual(command[command.index("--sbom") + 1], "false")
        self.assertIn("type=oci,dest=/out/x.tar,rewrite-timestamp=true", command)
        self.assertEqual(command[command.index("--builder") + 1], release_images.BUILDER)

    def test_the_build_reads_the_exported_commit(self) -> None:
        command = self.command(self.WEB)
        self.assertEqual(command[-1], "/build/source")
        self.assertEqual(
            command[command.index("--file") + 1], "/build/source/deploy/web.Dockerfile"
        )

    def test_labels_come_from_the_commit(self) -> None:
        command = self.command(self.WEB, version="0.1.0")
        self.assertIn("org.opencontainers.image.created=2025-12-06T05:46:40Z", command)
        self.assertIn(f"org.opencontainers.image.revision={COMMIT}", command)
        self.assertIn("org.opencontainers.image.version=0.1.0", command)
        self.assertIn(f"org.opencontainers.image.source={release_images.SOURCE}", command)
        self.assertNotIn("org.opencontainers.image.version=0.1.0", self.command(self.WEB))

    def test_only_the_caddy_image_takes_the_source_address(self) -> None:
        url = f"https://github.com/asanderson/LibreEkklesia/tree/{COMMIT}"
        self.assertIn(f"VITE_SOURCE_URL={url}", self.command(self.CADDY, source_url=url))
        self.assertNotIn("VITE_SOURCE_URL", " ".join(self.command(self.WEB, source_url=url)))
        self.assertNotIn("VITE_SOURCE_URL", " ".join(self.command(self.CADDY)))

    def test_the_web_image_stops_at_its_runtime_stage(self) -> None:
        command = self.command(self.WEB)
        self.assertEqual(command[command.index("--target") + 1], "runtime")
        self.assertNotIn("--target", self.command(self.CADDY))


class BuildKitPinTest(unittest.TestCase):
    def test_the_pin_in_the_repository_is_read(self) -> None:
        image = release_images.buildkit_image(release_images.BUILDKIT_PIN.read_text())
        self.assertRegex(image, r"^moby/buildkit:v[0-9.]+@sha256:[0-9a-f]{64}$")

    def test_a_tag_alone_is_refused(self) -> None:
        with self.assertRaises(ReleaseError):
            release_images.buildkit_image("FROM moby/buildkit:v0.35.1 AS buildkit\n")


class ExportTest(unittest.TestCase):
    def test_modes_come_from_the_archive_not_the_umask(self) -> None:
        old = os.umask(0o002)
        try:
            with tempfile.TemporaryDirectory() as folder:
                source = release_images.export_head(FakeShell(), pathlib.Path(folder))
                self.assertEqual((source / "deploy").stat().st_mode & 0o777, 0o755)
                self.assertEqual((source / "deploy/web.Dockerfile").stat().st_mode & 0o777, 0o644)
        finally:
            os.umask(old)

    def test_git_exports_the_commit_without_line_end_or_mode_settings(self) -> None:
        shell = FakeShell()
        with tempfile.TemporaryDirectory() as folder:
            release_images.export_head(shell, pathlib.Path(folder))
        (command,) = shell.commands
        self.assertEqual(command[-1], "HEAD")
        self.assertIn("core.autocrlf=false", command)
        self.assertIn("tar.umask=0022", command)


class ArchiveDigestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.folder.name) / "web.tar"

    def tearDown(self) -> None:
        self.folder.cleanup()

    def test_the_manifest_digest_is_returned(self) -> None:
        digest = oci_archive(self.path, b'{"manifest": 1}')
        self.assertEqual(release_images.archive_digest(self.path), digest)

    def test_an_index_of_several_images_is_refused(self) -> None:
        oci_archive(self.path, b"{}", mediaType="application/vnd.oci.image.index.v1+json")
        with self.assertRaisesRegex(ReleaseError, "not application/vnd.oci.image.manifest"):
            release_images.archive_digest(self.path)

    def test_a_missing_manifest_is_refused(self) -> None:
        oci_archive(self.path, b"{}", digest="sha256:" + "0" * 64)
        with self.assertRaisesRegex(ReleaseError, "no blobs/sha256/0000"):
            release_images.archive_digest(self.path)

    def test_a_manifest_that_does_not_match_its_digest_is_refused(self) -> None:
        oci_archive(self.path, b"{}", blob=b'{"changed": true}')
        with self.assertRaisesRegex(ReleaseError, "doesn't match its digest"):
            release_images.archive_digest(self.path)


class DigestsTest(unittest.TestCase):
    def test_differences_are_named(self) -> None:
        second = {**DIGESTS, "caddy": "sha256:" + "c" * 64}
        self.assertEqual(release_images.differences(DIGESTS, DIGESTS), [])
        (found,) = release_images.differences(DIGESTS, second)
        self.assertTrue(found.startswith("caddy: "))

    def test_a_digests_file_must_name_every_image(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "digests.json"
            path.write_text(json.dumps({"web": "sha256:" + "a" * 64}))
            with self.assertRaises(ReleaseError):
                release_images.read_digests(path)
            path.write_text(json.dumps({"web": "sha256:" + "a" * 64, "caddy": "latest"}))
            with self.assertRaises(ReleaseError):
                release_images.read_digests(path)

    def test_archives_that_differ_from_the_digests_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            images = pathlib.Path(folder)
            found = {name: oci_archive(images / f"{name}.tar", name.encode()) for name in DIGESTS}
            release_images.verify(images, found)
            with self.assertRaisesRegex(ReleaseError, "^caddy.tar has "):
                release_images.verify(images, {**found, "caddy": "sha256:" + "f" * 64})


class BuildTest(unittest.TestCase):
    def test_both_images_are_built_from_the_commit_in_a_new_pinned_builder(self) -> None:
        shell = FakeShell(builder_exists=True)
        with tempfile.TemporaryDirectory() as folder:
            out = pathlib.Path(folder)
            digests = release_images.build(out, version="0.1.0", shell=shell)
            self.assertEqual(release_images.read_digests(out / "digests.json"), digests)
        steps = [" ".join(command[:3]) for command in shell.commands]
        self.assertEqual(
            steps,
            [
                "git status --porcelain",
                "git log -1",
                "git rev-parse HEAD",
                "git -c core.autocrlf=false",
                "docker buildx inspect",
                "docker buildx rm",
                "docker buildx create",
                "docker buildx build",
                "docker buildx build",
                "docker buildx rm",
            ],
        )
        create = shell.commands[6]
        pin = release_images.buildkit_image(release_images.BUILDKIT_PIN.read_text())
        self.assertIn(f"image={pin}", create)
        web, caddy = shell.commands[7], shell.commands[8]
        source = f"VITE_SOURCE_URL=https://github.com/asanderson/LibreEkklesia/tree/{COMMIT}"
        self.assertIn(source, caddy)
        self.assertNotIn(source, web)

    def test_the_builder_goes_even_when_a_build_fails(self) -> None:
        shell = FakeShell(fail_on="deploy/caddy.Dockerfile")
        with (
            tempfile.TemporaryDirectory() as folder,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            release_images.build(pathlib.Path(folder), version=None, shell=shell)
        self.assertEqual(shell.commands[-1], ["docker", "buildx", "rm", release_images.BUILDER])

    def test_a_version_that_is_not_semver_is_refused_before_building(self) -> None:
        shell = FakeShell()
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(ReleaseError):
            release_images.build(pathlib.Path(folder), version="v0.1", shell=shell)
        self.assertEqual(shell.commands, [])


class ManifestTest(unittest.TestCase):
    def test_the_manifest_names_images_by_digest_and_hashes_the_sboms(self) -> None:
        manifest = release_images.release_manifest("0.1.0", COMMIT, DIGESTS, SBOMS, KIT)
        self.assertEqual(
            manifest["images"],
            {
                "web": "ghcr.io/asanderson/libreekklesia-web@sha256:" + "a" * 64,
                "caddy": "ghcr.io/asanderson/libreekklesia-caddy@sha256:" + "b" * 64,
            },
        )
        self.assertEqual(manifest["tag"], "v0.1.0")
        self.assertEqual(
            manifest["source"], f"https://github.com/asanderson/LibreEkklesia/tree/{COMMIT}"
        )
        sboms = cast(dict[str, str], manifest["sboms"])
        self.assertEqual(sorted(sboms), sorted(release_images.SBOMS))
        self.assertEqual(
            sboms["web.spdx.json"], "sha256:" + hashlib.sha256(SBOMS["web.spdx.json"]).hexdigest()
        )
        self.assertEqual(
            manifest["files"],
            {name: "sha256:" + hashlib.sha256(data).hexdigest() for name, data in KIT.items()},
        )
        self.assertEqual(release_images.check_manifest(manifest), manifest)

    def test_the_kit_is_the_compose_file_and_the_scripts_from_the_repository(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            release_images.copy_kit(pathlib.Path(folder))
            kit = release_images.read_kit(pathlib.Path(folder))
        self.assertEqual(sorted(kit), ["compose.yaml", "install.py", "uninstall.py"])
        root = release_images.ROOT
        self.assertEqual(kit["compose.yaml"], (root / "compose.yaml").read_bytes())
        self.assertEqual(kit["install.py"], (root / "deploy" / "install.py").read_bytes())
        self.assertEqual(kit["uninstall.py"], (root / "deploy" / "uninstall.py").read_bytes())

    def test_a_kit_with_a_file_missing_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            release_images.copy_kit(pathlib.Path(folder))
            (pathlib.Path(folder) / "uninstall.py").unlink()
            with self.assertRaisesRegex(ReleaseError, "lacks uninstall.py"):
                release_images.read_kit(pathlib.Path(folder))
        with self.assertRaisesRegex(ReleaseError, "Expected the kit's files"):
            release_images.release_manifest("0.1.0", COMMIT, DIGESTS, SBOMS, {"install.py": b""})

    def test_bad_input_is_refused(self) -> None:
        for version, commit, sboms in (
            ("v0.1.0", COMMIT, SBOMS),
            ("0.1", COMMIT, SBOMS),
            ("0.1.0", "abc123", SBOMS),
            ("0.1.0", COMMIT, {**SBOMS, "web.spdx.json": b"{}"}),
            ("0.1.0", COMMIT, {**SBOMS, "web.spdx.json": spdx("only-one")}),
            ("0.1.0", COMMIT, {"web.spdx.json": spdx("a", "b")}),
        ):
            with self.subTest(version=version, commit=commit), self.assertRaises(ReleaseError):
                release_images.release_manifest(version, commit, DIGESTS, sboms, KIT)

    def test_a_release_json_of_another_shape_is_refused(self) -> None:
        good = release_images.release_manifest("0.1.0", COMMIT, DIGESTS, SBOMS, KIT)
        images = cast(dict[str, str], good["images"])
        for change in (
            {"tag": "v0.2.0"},
            {"source": "https://example.org/fork"},
            {"schema": 2},
            {"images": {**images, "web": "ghcr.io/someone/else@" + DIGESTS["web"]}},
            {"images": {**images, "caddy": "ghcr.io/asanderson/libreekklesia-caddy:0.1.0"}},
            {"files": {"install.py": "sha256:" + "a" * 64}},
            {"files": dict.fromkeys(release_images.KIT, "not a hash")},
        ):
            with self.subTest(change=change), self.assertRaises(ReleaseError):
                release_images.check_manifest({**good, **change})


class SignatureTest(unittest.TestCase):
    def test_the_identity_names_the_workflow_the_release_and_the_repository(self) -> None:
        options = release_images.identity("v0.1.0", COMMIT)
        pairs = dict(zip(options[::2], options[1::2], strict=True))
        self.assertEqual(
            pairs,
            {
                "--certificate-identity": "https://github.com/asanderson/LibreEkklesia"
                "/.github/workflows/release.yml@refs/tags/v0.1.0",
                "--certificate-oidc-issuer": "https://token.actions.githubusercontent.com",
                "--certificate-github-workflow-trigger": "release",
                "--certificate-github-workflow-repository": "asanderson/LibreEkklesia",
                "--certificate-github-workflow-ref": "refs/tags/v0.1.0",
                "--certificate-github-workflow-sha": COMMIT,
            },
        )
        with self.assertRaises(ReleaseError):
            release_images.identity("0.1.0")

    def test_the_documented_check_uses_every_identity_option(self) -> None:
        docs = (release_images.ROOT / "docs" / "releasing.md").read_text()
        for option in release_images.identity("v1.2.3")[::2]:
            self.assertTrue(option in docs, f"docs/releasing.md's check lacks {option}")

    def test_no_other_workflow_can_call_the_release_workflow(self) -> None:
        workflow = (release_images.ROOT / release_images.WORKFLOW).read_text()
        self.assertNotIn("workflow_call", workflow)

    def check(self, shell: FakeShell, tag: str = "v0.1.0", *, images: bool) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "release.json"
            release_images.write_json(
                path, release_images.release_manifest("0.1.0", COMMIT, DIGESTS, SBOMS, KIT)
            )
            return release_images.check_signatures(
                path, pathlib.Path(folder) / "bundle", tag, images=images, shell=shell
            )

    def test_release_json_and_each_image_are_checked_for_the_tag_and_commit(self) -> None:
        shell = FakeShell()
        self.check(shell, images=True)
        self.assertEqual(
            [command[:2] for command in shell.commands],
            [["cosign", "verify-blob"], ["cosign", "verify"], ["cosign", "verify"]],
        )
        for command in shell.commands:
            self.assertIn(COMMIT, command)
            self.assertIn("refs/tags/v0.1.0", command)

    def test_a_release_json_for_another_tag_is_refused(self) -> None:
        with self.assertRaisesRegex(ReleaseError, "is for v0.1.0, not v0.2.0"):
            self.check(FakeShell(), "v0.2.0", images=False)

    def test_a_failed_cosign_check_is_an_error(self) -> None:
        with self.assertRaisesRegex(ReleaseError, "cosign could not verify"):
            self.check(FakeShell(fail_on="verify-blob"), images=False)


class PushTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.images = pathlib.Path(self.folder.name)
        self.digests = {
            name: oci_archive(self.images / f"{name}.tar", name.encode())
            for name in release_images.NAMES
        }
        self.manifest = release_images.release_manifest("0.1.0", COMMIT, self.digests, SBOMS, KIT)

    def tearDown(self) -> None:
        self.folder.cleanup()

    def test_each_archive_is_pushed_under_the_version(self) -> None:
        shell = FakeShell()
        with contextlib.redirect_stdout(io.StringIO()):
            release_images.push(self.images, self.manifest, shell)
        pushes = [command for command in shell.commands if command[0] == "skopeo"]
        self.assertEqual(
            [command[-1] for command in pushes],
            [
                "docker://ghcr.io/asanderson/libreekklesia-web:0.1.0",
                "docker://ghcr.io/asanderson/libreekklesia-caddy:0.1.0",
            ],
        )
        self.assertTrue(all("--preserve-digests" in command for command in pushes))

    def test_nothing_is_pushed_when_an_archive_is_not_the_named_image(self) -> None:
        shell = FakeShell()
        other = {**self.digests, "caddy": "sha256:" + "f" * 64}
        wrong = release_images.release_manifest("0.1.0", COMMIT, other, SBOMS, KIT)
        with self.assertRaisesRegex(ReleaseError, "caddy.tar is not the image"):
            release_images.push(self.images, wrong, shell)
        self.assertEqual(shell.commands, [])

    def test_a_registry_that_reports_another_digest_is_an_error(self) -> None:
        shell = FakeShell(pushed="sha256:" + "e" * 64)
        with self.assertRaisesRegex(ReleaseError, "The registry has web as sha256:eee"):
            release_images.push(self.images, self.manifest, shell)


class MainTest(unittest.TestCase):
    def test_compare_fails_when_the_builds_differ(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            first = pathlib.Path(folder) / "first.json"
            second = pathlib.Path(folder) / "second.json"
            first.write_text(json.dumps(DIGESTS))
            second.write_text(json.dumps({**DIGESTS, "caddy": "sha256:" + "c" * 64}))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(release_images.main(["compare", str(first), str(first)]), 0)
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(release_images.main(["compare", str(first), str(second)]), 1)
            self.assertIn("The two builds differ. caddy:", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
