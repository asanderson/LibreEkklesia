"""Build the release images reproducibly, and describe and publish a release (docs/releasing.md).

- build: builds the web and Caddy images in the BuildKit pinned in
  .github/release/buildkit.Dockerfile, saves each as an OCI archive and writes their digests to
  digests.json. Every timestamp in the images comes from the commit (SOURCE_DATE_EPOCH), and no
  provenance attestation, which records when the build ran, is added. So two builds of one
  commit give the same digests.
- compare: fails unless two digests.json files name the same digests.
- verify: fails unless the archives in a folder have the digests that a digests.json names.
- manifest: writes release.json, which names the release's version, commit and source, its
  images by digest and the hashes of its bills of materials. The Release workflow signs it.
- push: pushes the archives to the GitHub container registry with skopeo, keeping their digests.

The Release workflow (.github/workflows/release.yml) runs each of them. Build needs Docker with
buildx; push needs skopeo, logged in to the registry.
"""

import argparse
import datetime
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tarfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILDKIT_PIN = ROOT / ".github" / "release" / "buildkit.Dockerfile"
BUILDER = "libreekklesia-release"
PLATFORM = "linux/amd64"
SOURCE = "https://github.com/asanderson/LibreEkklesia"
REGISTRY = "ghcr.io/asanderson"
LICENSE = "AGPL-3.0-only"
MANIFEST_SCHEMA = 1

OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
COMMIT = re.compile(r"[0-9a-f]{40}")
BUILDKIT_LINE = re.compile(
    r"^FROM (moby/buildkit:v[0-9.]+@sha256:[0-9a-f]{64}) AS buildkit$", re.MULTILINE
)


class ReleaseError(Exception):
    """A check failed. The message says which, and why."""


@dataclass(frozen=True)
class Image:
    name: str
    dockerfile: str
    title: str
    target: str | None = None
    # The build argument that takes the address of the release's source code, if the image
    # shows one (the browser app's footer, docs/scope-decisions.md: AGPL-3.0).
    source_url_arg: str | None = None

    @property
    def repository(self) -> str:
        return f"{REGISTRY}/libreekklesia-{self.name}"


IMAGES = (
    Image("web", "deploy/web.Dockerfile", "LibreEkklesia web", target="runtime"),
    Image(
        "caddy",
        "deploy/caddy.Dockerfile",
        "LibreEkklesia web server",
        source_url_arg="VITE_SOURCE_URL",
    ),
)
NAMES = tuple(image.name for image in IMAGES)
# One bill of materials per image, and one for the browser app's packages, which the Caddy image
# carries bundled into a single script where no scanner can list them.
SBOMS = (*(f"{name}.spdx.json" for name in NAMES), "browser-app.spdx.json")


class Shell:
    """Runs commands from the repository root. Tests replace it."""

    def output(self, command: Sequence[str]) -> str:
        result = subprocess.run(command, cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True)
        return result.stdout

    def succeeds(self, command: Sequence[str]) -> bool:
        result = subprocess.run(
            command, cwd=ROOT, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        return result.returncode == 0


def buildkit_image(dockerfile: str) -> str:
    match = BUILDKIT_LINE.search(dockerfile)
    if match is None:
        raise ReleaseError(
            f"{BUILDKIT_PIN.relative_to(ROOT)} names no BuildKit image pinned by tag and digest."
        )
    return match.group(1)


def check_version(version: str) -> str:
    if VERSION.fullmatch(version) is None:
        raise ReleaseError(f"Release versions look like 1.2.3, not {version!r}.")
    return version


@dataclass(frozen=True)
class Build:
    """What one build of the images is made from, apart from the files."""

    epoch: int  # SOURCE_DATE_EPOCH: the commit's time
    revision: str
    version: str | None = None
    source_url: str | None = None


def build_command(image: Image, archive: pathlib.Path, build: Build) -> list[str]:
    created = datetime.datetime.fromtimestamp(build.epoch, datetime.UTC)
    labels = {
        "org.opencontainers.image.created": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "org.opencontainers.image.licenses": LICENSE,
        "org.opencontainers.image.revision": build.revision,
        "org.opencontainers.image.source": SOURCE,
        "org.opencontainers.image.title": image.title,
    }
    if build.version:
        labels["org.opencontainers.image.version"] = build.version
    command = [
        "docker",
        "buildx",
        "build",
        "--builder",
        BUILDER,
        "--platform",
        PLATFORM,
        "--file",
        image.dockerfile,
        "--progress",
        "plain",
        # A provenance attestation records when the build ran. The bills of materials come
        # from the Release workflow instead.
        "--provenance",
        "false",
        "--sbom",
        "false",
        "--build-arg",
        f"SOURCE_DATE_EPOCH={build.epoch}",
    ]
    if image.target:
        command += ["--target", image.target]
    if image.source_url_arg and build.source_url:
        command += ["--build-arg", f"{image.source_url_arg}={build.source_url}"]
    for key, value in sorted(labels.items()):
        command += ["--label", f"{key}={value}"]
    # rewrite-timestamp sets every file that the build adds or changes to SOURCE_DATE_EPOCH.
    command += ["--output", f"type=oci,dest={archive},rewrite-timestamp=true", "."]
    return command


def read_member(archive: tarfile.TarFile, label: str, name: str) -> bytes:
    for candidate in (name, f"./{name}"):
        try:
            member = archive.extractfile(candidate)
        except KeyError:
            continue
        if member is not None:
            with member:
                return member.read()
    raise ReleaseError(f"{label}: the archive has no {name}.")


def archive_digest(path: pathlib.Path) -> str:
    """The digest of the one image manifest in an OCI archive, checked against its file."""
    with tarfile.open(path) as archive:
        index: Any = json.loads(read_member(archive, path.name, "index.json"))
        manifests = index.get("manifests") if isinstance(index, dict) else None
        if not isinstance(manifests, list) or len(manifests) != 1:
            raise ReleaseError(f"{path.name}: index.json should list exactly one image.")
        manifest = manifests[0]
        media_type = manifest.get("mediaType") if isinstance(manifest, dict) else None
        if media_type != OCI_MANIFEST:
            raise ReleaseError(f"{path.name}: the image is a {media_type}, not {OCI_MANIFEST}.")
        digest = manifest.get("digest")
        if not isinstance(digest, str) or DIGEST.fullmatch(digest) is None:
            raise ReleaseError(f"{path.name}: index.json gives no sha256 digest.")
        blob = read_member(archive, path.name, f"blobs/sha256/{digest.removeprefix('sha256:')}")
        if f"sha256:{hashlib.sha256(blob).hexdigest()}" != digest:
            raise ReleaseError(f"{path.name}: the manifest doesn't match its digest {digest}.")
        return digest


def write_json(path: pathlib.Path, data: Mapping[str, object]) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def read_digests(path: pathlib.Path) -> dict[str, str]:
    data: Any = json.loads(path.read_text())
    if (
        not isinstance(data, dict)
        or sorted(data) != sorted(NAMES)
        or not all(isinstance(value, str) and DIGEST.fullmatch(value) for value in data.values())
    ):
        raise ReleaseError(f"{path}: expected a sha256 digest for each of {', '.join(NAMES)}.")
    return {str(name): str(digest) for name, digest in data.items()}


def differences(first: Mapping[str, str], second: Mapping[str, str]) -> list[str]:
    return [
        f"{name}: {first[name]} from the first build, {second[name]} from the second."
        for name in NAMES
        if first[name] != second[name]
    ]


def build(
    out: pathlib.Path,
    *,
    version: str | None,
    source_url: str | None,
    shell: Shell,
) -> dict[str, str]:
    if version:
        check_version(version)
    settings = Build(
        epoch=int(shell.output(["git", "log", "-1", "--format=%ct"]).strip()),
        revision=shell.output(["git", "rev-parse", "HEAD"]).strip(),
        version=version,
        source_url=source_url,
    )
    buildkit = buildkit_image(BUILDKIT_PIN.read_text())
    # A new builder for every run, so no cache from another BuildKit or an earlier build is used.
    if shell.succeeds(["docker", "buildx", "inspect", BUILDER]):
        shell.output(["docker", "buildx", "rm", BUILDER])
    shell.output(
        [
            "docker",
            "buildx",
            "create",
            "--name",
            BUILDER,
            "--driver",
            "docker-container",
            "--driver-opt",
            f"image={buildkit}",
            "--bootstrap",
        ]
    )
    try:
        out.mkdir(parents=True, exist_ok=True)
        digests: dict[str, str] = {}
        for image in IMAGES:
            archive = out / f"{image.name}.tar"
            shell.output(build_command(image, archive, settings))
            digests[image.name] = archive_digest(archive)
    finally:
        shell.succeeds(["docker", "buildx", "rm", BUILDER])
    write_json(out / "digests.json", digests)
    return digests


def verify(images: pathlib.Path, expected: Mapping[str, str]) -> None:
    found = {name: archive_digest(images / f"{name}.tar") for name in NAMES}
    problems = [
        f"{name}.tar has {found[name]}, not {expected[name]}."
        for name in NAMES
        if found[name] != expected[name]
    ]
    if problems:
        raise ReleaseError(" ".join(problems))


def check_sbom(name: str, data: bytes) -> None:
    try:
        document: Any = json.loads(data)
    except ValueError:
        document = None
    packages = document.get("packages") if isinstance(document, dict) else None
    if (
        not isinstance(document, dict)
        or not str(document.get("spdxVersion", "")).startswith("SPDX-")
        or not isinstance(packages, list)
        or len(packages) < 2
    ):
        raise ReleaseError(f"{name} is not an SPDX document that lists packages.")


def read_sboms(folder: pathlib.Path) -> dict[str, bytes]:
    missing = [name for name in SBOMS if not (folder / name).is_file()]
    if missing:
        raise ReleaseError(f"{folder} lacks {', '.join(missing)}.")
    return {name: (folder / name).read_bytes() for name in SBOMS}


def release_manifest(
    version: str, commit: str, digests: Mapping[str, str], sboms: Mapping[str, bytes]
) -> dict[str, object]:
    check_version(version)
    if COMMIT.fullmatch(commit) is None:
        raise ReleaseError(f"{commit!r} is not a full commit hash.")
    if sorted(sboms) != sorted(SBOMS):
        raise ReleaseError(f"Expected the bills of materials {', '.join(SBOMS)}.")
    for name, data in sboms.items():
        check_sbom(name, data)
    return {
        "commit": commit,
        "images": {image.name: f"{image.repository}@{digests[image.name]}" for image in IMAGES},
        "sboms": {
            name: f"sha256:{hashlib.sha256(data).hexdigest()}" for name, data in sboms.items()
        },
        "schema": MANIFEST_SCHEMA,
        "source": f"{SOURCE}/tree/v{version}",
        "tag": f"v{version}",
        "version": version,
    }


def push_command(
    image: Image, archive: pathlib.Path, version: str, digest_file: pathlib.Path
) -> list[str]:
    return [
        "skopeo",
        "copy",
        # Fails instead of pushing anything whose digest would differ from the archive's.
        "--preserve-digests",
        "--digestfile",
        str(digest_file),
        f"oci-archive:{archive}",
        f"docker://{image.repository}:{version}",
    ]


def push(images: pathlib.Path, manifest: Mapping[str, Any], shell: Shell) -> None:
    version = check_version(str(manifest["version"]))
    for image in IMAGES:
        archive = f"{image.repository}@{archive_digest(images / f'{image.name}.tar')}"
        if archive != manifest["images"][image.name]:
            raise ReleaseError(f"{image.name}.tar is not the image release.json names.")
    for image in IMAGES:
        expected = str(manifest["images"][image.name])
        digest_file = images / f"{image.name}.pushed"
        shell.output(push_command(image, images / f"{image.name}.tar", version, digest_file))
        pushed = digest_file.read_text().strip()
        if f"{image.repository}@{pushed}" != expected:
            raise ReleaseError(f"The registry has {image.name} as {pushed}, not {expected}.")
        print(f"Pushed {expected} as {image.repository}:{version}")


def parser() -> argparse.ArgumentParser:
    main_parser = argparse.ArgumentParser(
        description="Build the release images reproducibly, and describe and publish a release."
    )
    commands = main_parser.add_subparsers(dest="command", required=True)

    build_parser = commands.add_parser("build", help="build the images as OCI archives")
    build_parser.add_argument("--out", type=pathlib.Path, required=True)
    build_parser.add_argument("--version", default="", help="the release's version, if any")
    build_parser.add_argument(
        "--source-url", default="", help="where the release's source code is, if anywhere"
    )

    compare_parser = commands.add_parser("compare", help="compare two builds' digests")
    compare_parser.add_argument("first", type=pathlib.Path)
    compare_parser.add_argument("second", type=pathlib.Path)

    verify_parser = commands.add_parser("verify", help="check archives against digests")
    verify_parser.add_argument("--images", type=pathlib.Path, required=True)
    verify_parser.add_argument("--digests", type=pathlib.Path, required=True)

    manifest_parser = commands.add_parser("manifest", help="write release.json")
    manifest_parser.add_argument("--version", required=True)
    manifest_parser.add_argument("--commit", required=True)
    manifest_parser.add_argument("--digests", type=pathlib.Path, required=True)
    manifest_parser.add_argument("--sboms", type=pathlib.Path, required=True)
    manifest_parser.add_argument("--out", type=pathlib.Path, required=True)

    push_parser = commands.add_parser("push", help="push the archives that release.json names")
    push_parser.add_argument("--images", type=pathlib.Path, required=True)
    push_parser.add_argument("--manifest", type=pathlib.Path, required=True)
    return main_parser


def main(argv: Sequence[str] | None = None, shell: Shell | None = None) -> int:
    args = parser().parse_args(argv)
    # The commands run from the repository root, so paths given relative to here must not be.
    for name, value in vars(args).items():
        if isinstance(value, pathlib.Path):
            setattr(args, name, value.resolve())
    shell = shell or Shell()
    try:
        if args.command == "build":
            digests = build(
                args.out,
                version=args.version or None,
                source_url=args.source_url or None,
                shell=shell,
            )
            for name, digest in digests.items():
                print(f"{name}: {digest}")
        elif args.command == "compare":
            found = differences(read_digests(args.first), read_digests(args.second))
            if found:
                raise ReleaseError("The two builds differ. " + " ".join(found))
            print("Both builds gave the same digests.")
        elif args.command == "verify":
            verify(args.images, read_digests(args.digests))
            print("The archives have the expected digests.")
        elif args.command == "manifest":
            manifest = release_manifest(
                args.version, args.commit, read_digests(args.digests), read_sboms(args.sboms)
            )
            write_json(args.out, manifest)
            print(args.out.read_text(), end="")
        else:
            push(args.images, json.loads(args.manifest.read_text()), shell)
    except ReleaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
