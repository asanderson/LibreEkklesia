"""Tests for tools/release_images.py: python3 -m unittest discover -s tools"""

import contextlib
import hashlib
import io
import json
import pathlib
import tarfile
import tempfile
import unittest
from collections.abc import Sequence
from typing import cast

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
            (f"blobs/sha256/{digest.removeprefix('sha256:')}", manifest if blob is None else blob),
        ):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return digest


def spdx(*packages: str) -> bytes:
    return json.dumps(
        {"spdxVersion": "SPDX-2.3", "packages": [{"name": name} for name in packages]}
    ).encode()


SBOMS = {name: spdx("a", "b") for name in release_images.SBOMS}
DIGESTS = {"web": "sha256:" + "a" * 64, "caddy": "sha256:" + "b" * 64}


class FakeShell(release_images.Shell):
    """Records commands; a build writes an archive whose manifest depends on the build's input."""

    def __init__(self, *, builder_exists: bool = False) -> None:
        self.commands: list[list[str]] = []
        self.builder_exists = builder_exists

    def output(self, command: Sequence[str]) -> str:
        self.commands.append(list(command))
        if command[:3] == ["git", "log", "-1"]:
            return "1765000000\n"
        if command[:2] == ["git", "rev-parse"]:
            return f"{COMMIT}\n"
        if command[:3] == ["docker", "buildx", "build"]:
            output = command[command.index("--output") + 1]
            dest = output.split("dest=", 1)[1].split(",", 1)[0]
            oci_archive(pathlib.Path(dest), " ".join(command).encode())
        if command[0] == "skopeo":
            digest_file = pathlib.Path(command[command.index("--digestfile") + 1])
            archive = pathlib.Path(command[-2].removeprefix("oci-archive:"))
            digest_file.write_text(release_images.archive_digest(archive) + "\n")
        return ""

    def succeeds(self, command: Sequence[str]) -> bool:
        self.commands.append(list(command))
        return self.builder_exists


class BuildCommandTest(unittest.TestCase):
    WEB, CADDY = release_images.IMAGES

    def command(
        self, image: release_images.Image, version: str | None = None, source_url: str | None = None
    ) -> list[str]:
        build = release_images.Build(1765000000, COMMIT, version=version, source_url=source_url)
        return release_images.build_command(image, pathlib.Path("/out/x.tar"), build)

    def test_the_build_is_reproducible(self) -> None:
        command = self.command(self.WEB)
        self.assertIn("SOURCE_DATE_EPOCH=1765000000", command)
        self.assertEqual(command[command.index("--provenance") + 1], "false")
        self.assertEqual(command[command.index("--sbom") + 1], "false")
        self.assertIn("type=oci,dest=/out/x.tar,rewrite-timestamp=true", command)
        self.assertEqual(command[command.index("--builder") + 1], release_images.BUILDER)
        self.assertEqual(command[-1], ".")

    def test_labels_come_from_the_commit(self) -> None:
        command = self.command(self.WEB, version="0.1.0")
        self.assertIn("org.opencontainers.image.created=2025-12-06T05:46:40Z", command)
        self.assertIn(f"org.opencontainers.image.revision={COMMIT}", command)
        self.assertIn("org.opencontainers.image.version=0.1.0", command)
        self.assertIn(f"org.opencontainers.image.source={release_images.SOURCE}", command)
        self.assertNotIn("org.opencontainers.image.version=0.1.0", " ".join(self.command(self.WEB)))

    def test_only_the_caddy_image_takes_the_source_address(self) -> None:
        url = "https://github.com/asanderson/LibreEkklesia/tree/v0.1.0"
        self.assertIn(f"VITE_SOURCE_URL={url}", self.command(self.CADDY, source_url=url))
        self.assertNotIn("VITE_SOURCE_URL", " ".join(self.command(self.WEB, source_url=url)))
        self.assertNotIn("VITE_SOURCE_URL", " ".join(self.command(self.CADDY)))

    def test_the_web_image_stops_at_its_runtime_stage(self) -> None:
        self.assertEqual(
            self.command(self.WEB)[self.command(self.WEB).index("--target") + 1], "runtime"
        )
        self.assertNotIn("--target", self.command(self.CADDY))


class BuildKitPinTest(unittest.TestCase):
    def test_the_pin_in_the_repository_is_read(self) -> None:
        image = release_images.buildkit_image(release_images.BUILDKIT_PIN.read_text())
        self.assertRegex(image, r"^moby/buildkit:v[0-9.]+@sha256:[0-9a-f]{64}$")

    def test_a_tag_alone_is_refused(self) -> None:
        with self.assertRaises(ReleaseError):
            release_images.buildkit_image("FROM moby/buildkit:v0.35.1 AS buildkit\n")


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
        first = {"web": "sha256:" + "a" * 64, "caddy": "sha256:" + "b" * 64}
        second = {"web": "sha256:" + "a" * 64, "caddy": "sha256:" + "c" * 64}
        self.assertEqual(release_images.differences(first, first), [])
        (found,) = release_images.differences(first, second)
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


class BuildTest(unittest.TestCase):
    def test_both_images_are_built_in_a_new_pinned_builder(self) -> None:
        shell = FakeShell(builder_exists=True)
        with tempfile.TemporaryDirectory() as folder:
            out = pathlib.Path(folder)
            digests = release_images.build(out, version="0.1.0", source_url=None, shell=shell)
            self.assertEqual(release_images.read_digests(out / "digests.json"), digests)
        steps = [" ".join(command[:3]) for command in shell.commands]
        self.assertEqual(
            steps,
            [
                "git log -1",
                "git rev-parse HEAD",
                "docker buildx inspect",
                "docker buildx rm",
                "docker buildx create",
                "docker buildx build",
                "docker buildx build",
                "docker buildx rm",
            ],
        )
        create = shell.commands[4]
        self.assertIn(
            "image=" + release_images.buildkit_image(release_images.BUILDKIT_PIN.read_text()),
            create,
        )

    def test_a_version_that_is_not_semver_is_refused_before_building(self) -> None:
        shell = FakeShell()
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(ReleaseError):
            release_images.build(pathlib.Path(folder), version="v0.1", source_url=None, shell=shell)
        self.assertEqual(shell.commands, [])


class ManifestTest(unittest.TestCase):
    def test_the_manifest_names_images_by_digest_and_hashes_the_sboms(self) -> None:
        manifest = release_images.release_manifest("0.1.0", COMMIT, DIGESTS, SBOMS)
        self.assertEqual(
            manifest["images"],
            {
                "web": "ghcr.io/asanderson/libreekklesia-web@sha256:" + "a" * 64,
                "caddy": "ghcr.io/asanderson/libreekklesia-caddy@sha256:" + "b" * 64,
            },
        )
        self.assertEqual(manifest["tag"], "v0.1.0")
        self.assertEqual(
            manifest["source"], "https://github.com/asanderson/LibreEkklesia/tree/v0.1.0"
        )
        sboms = cast(dict[str, str], manifest["sboms"])
        self.assertEqual(sorted(sboms), sorted(release_images.SBOMS))
        self.assertEqual(
            sboms["web.spdx.json"], "sha256:" + hashlib.sha256(SBOMS["web.spdx.json"]).hexdigest()
        )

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
                release_images.release_manifest(version, commit, DIGESTS, sboms)


class PushTest(unittest.TestCase):
    def test_each_archive_is_pushed_under_the_version_and_its_digest_checked(self) -> None:
        shell = FakeShell()
        with tempfile.TemporaryDirectory() as folder:
            images = pathlib.Path(folder)
            digests = {
                name: oci_archive(images / f"{name}.tar", name.encode())
                for name in release_images.NAMES
            }
            manifest = release_images.release_manifest("0.1.0", COMMIT, digests, SBOMS)
            with contextlib.redirect_stdout(io.StringIO()):
                release_images.push(images, manifest, shell)
            pushes = [command for command in shell.commands if command[0] == "skopeo"]
            self.assertEqual(
                [command[-1] for command in pushes],
                [
                    "docker://ghcr.io/asanderson/libreekklesia-web:0.1.0",
                    "docker://ghcr.io/asanderson/libreekklesia-caddy:0.1.0",
                ],
            )
            self.assertTrue(all("--preserve-digests" in command for command in pushes))

            other = {**digests, "caddy": "sha256:" + "f" * 64}
            wrong = release_images.release_manifest("0.1.0", COMMIT, other, SBOMS)
            shell.commands.clear()
            with self.assertRaisesRegex(ReleaseError, "caddy.tar is not the image"):
                release_images.push(images, wrong, shell)
            self.assertEqual(shell.commands, [], "nothing is pushed when one archive is wrong")


class MainTest(unittest.TestCase):
    def test_compare_fails_when_the_builds_differ(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            first, second = (
                pathlib.Path(folder) / "first.json",
                pathlib.Path(folder) / "second.json",
            )
            first.write_text(
                json.dumps({"web": "sha256:" + "a" * 64, "caddy": "sha256:" + "b" * 64})
            )
            second.write_text(
                json.dumps({"web": "sha256:" + "a" * 64, "caddy": "sha256:" + "c" * 64})
            )
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(release_images.main(["compare", str(first), str(first)]), 0)
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(release_images.main(["compare", str(first), str(second)]), 1)
            self.assertIn("The two builds differ. caddy:", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
