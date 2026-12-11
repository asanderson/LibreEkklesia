"""Build the release images reproducibly, and describe, publish and check a release.

docs/releasing.md explains releases. Subcommands:

- build: builds the web and Caddy images from the committed files of HEAD, in the BuildKit
  pinned in .github/release/buildkit.Dockerfile, saves each as an OCI archive and writes their
  digests to digests.json. Every timestamp in the images comes from the commit
  (SOURCE_DATE_EPOCH), and no provenance attestation, which records when the build ran, is
  added. So two builds of one commit give the same digests, on any machine.
- compare: fails unless two digests.json files name the same digests.
- verify: fails unless the archives in a folder have the digests that a digests.json names.
- kit: copies what a release carries for servers into a folder: the compose file and the
  install and uninstall scripts (docs/installation.md).
- manifest: writes release.json, which names the release's version, commit and source, its
  images by digest and the hashes of its bills of materials and of the kit's files. The Release
  workflow signs it.
- push: pushes the archives to the GitHub container registry with skopeo, keeping their digests.
- check-signatures: checks, with cosign 3, that the Release workflow signed release.json, and
  with --images each image it names, for the release of the given tag.

The Release workflow (.github/workflows/release.yml) runs each of them. Build needs git and
Docker with buildx; push needs skopeo, logged in to the registry; check-signatures needs cosign.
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
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILDKIT_PIN = ROOT / ".github" / "release" / "buildkit.Dockerfile"
BUILDER = "libreekklesia-release"
PLATFORM = "linux/amd64"
REPOSITORY = "asanderson/LibreEkklesia"
SOURCE = f"https://github.com/{REPOSITORY}"
WORKFLOW = ".github/workflows/release.yml"
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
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
# What a release carries for servers (docs/installation.md): each file's name on the release,
# and where it is in the repository. The installer checks them against release.json.
KIT = {
    "compose.yaml": "compose.yaml",
    "install.py": "deploy/install.py",
    "uninstall.py": "deploy/uninstall.py",
}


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


def identity(tag: str, commit: str | None = None) -> list[str]:
    """cosign's options that accept only this repository's Release workflow, run for the
    release of this tag, and from this commit if one is given.

    The repository and ref of the run are checked as well as the workflow's own address, so a
    run in another repository that calls the workflow could never pass.
    """
    if not tag.startswith("v"):
        raise ReleaseError(f"Release tags look like v1.2.3, not {tag!r}.")
    check_version(tag.removeprefix("v"))
    options = [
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
    ]
    if commit:
        options += ["--certificate-github-workflow-sha", commit]
    return options


@dataclass(frozen=True)
class Build:
    """What one build of the images is made from."""

    context: pathlib.Path  # the committed files of HEAD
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
        str(build.context / image.dockerfile),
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
    command += [
        "--output",
        f"type=oci,dest={archive},rewrite-timestamp=true",
        str(build.context),
    ]
    return command


def export_head(shell: Shell, folder: pathlib.Path) -> pathlib.Path:
    """Write the committed files of HEAD into folder/source; return that folder.

    A working tree's file modes follow the umask, its line ends can follow core.autocrlf, and it
    can hold files git doesn't track. An export of the commit has none of that, so the build
    context is the same on every machine.
    """
    archive = folder / "source.tar"
    shell.output(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "-c",
            "tar.umask=0022",
            "archive",
            "--format=tar",
            f"--output={archive}",
            "HEAD",
        ]
    )
    source = folder / "source"
    with tarfile.open(archive) as files:
        # The "tar" filter keeps the archive's modes for files and folders alike (the "data"
        # filter would leave folders to the umask) and refuses paths outside the folder.
        files.extractall(source, filter="tar")
    return source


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


def build(out: pathlib.Path, *, version: str | None, shell: Shell) -> dict[str, str]:
    """Build both images from HEAD into out. A release build (with a version) also points the
    browser app's source link at the commit, as release.json's source does."""
    if version:
        check_version(version)
    if shell.output(["git", "status", "--porcelain"]).strip():
        print("Uncommitted changes are left out: this builds the commit, HEAD.", file=sys.stderr)
    epoch = int(shell.output(["git", "log", "-1", "--format=%ct"]).strip())
    revision = shell.output(["git", "rev-parse", "HEAD"]).strip()
    buildkit = buildkit_image(BUILDKIT_PIN.read_text())
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        settings = Build(
            context=export_head(shell, pathlib.Path(folder)),
            epoch=epoch,
            revision=revision,
            version=version,
            source_url=f"{SOURCE}/tree/{revision}" if version else None,
        )
        # A new builder for every run, so no cache from another BuildKit or an earlier build
        # takes part.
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


def copy_kit(out: pathlib.Path) -> None:
    """Copy the kit's files from the repository into out, under their names on a release."""
    out.mkdir(parents=True, exist_ok=True)
    for name, source in KIT.items():
        (out / name).write_bytes((ROOT / source).read_bytes())


def read_kit(folder: pathlib.Path) -> dict[str, bytes]:
    missing = [name for name in KIT if not (folder / name).is_file()]
    if missing:
        raise ReleaseError(f"{folder} lacks {', '.join(missing)}.")
    return {name: (folder / name).read_bytes() for name in KIT}


def hashes(files: Mapping[str, bytes]) -> dict[str, str]:
    return {name: f"sha256:{hashlib.sha256(data).hexdigest()}" for name, data in files.items()}


def release_manifest(
    version: str,
    commit: str,
    digests: Mapping[str, str],
    sboms: Mapping[str, bytes],
    kit: Mapping[str, bytes],
) -> dict[str, object]:
    check_version(version)
    if COMMIT.fullmatch(commit) is None:
        raise ReleaseError(f"{commit!r} is not a full commit hash.")
    if sorted(sboms) != sorted(SBOMS):
        raise ReleaseError(f"Expected the bills of materials {', '.join(SBOMS)}.")
    if sorted(kit) != sorted(KIT):
        raise ReleaseError(f"Expected the kit's files {', '.join(KIT)}.")
    for name, data in sboms.items():
        check_sbom(name, data)
    return {
        "commit": commit,
        "files": hashes(kit),
        "images": {image.name: f"{image.repository}@{digests[image.name]}" for image in IMAGES},
        "sboms": hashes(sboms),
        "schema": MANIFEST_SCHEMA,
        # The commit, not the tag: the link keeps working if the release is pulled.
        "source": f"{SOURCE}/tree/{commit}",
        "tag": f"v{version}",
        "version": version,
    }


def check_manifest(manifest: Any) -> dict[str, Any]:
    """Check that release.json has the shape release_manifest gives it; return it."""
    problem = "release.json doesn't have the expected shape."
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        raise ReleaseError(problem)
    version, commit = manifest.get("version"), manifest.get("commit")
    images, sboms, files = manifest.get("images"), manifest.get("sboms"), manifest.get("files")
    if (
        not isinstance(version, str)
        or VERSION.fullmatch(version) is None
        or manifest.get("tag") != f"v{version}"
        or not isinstance(commit, str)
        or COMMIT.fullmatch(commit) is None
        or manifest.get("source") != f"{SOURCE}/tree/{commit}"
        or not isinstance(images, dict)
        or sorted(images) != sorted(NAMES)
        or not isinstance(sboms, dict)
        or sorted(sboms) != sorted(SBOMS)
        or not isinstance(files, dict)
        or sorted(files) != sorted(KIT)
        or not all(
            isinstance(value, str) and DIGEST.fullmatch(value)
            for value in (*sboms.values(), *files.values())
        )
    ):
        raise ReleaseError(problem)
    for image in IMAGES:
        reference = images[image.name]
        if not isinstance(reference, str) or not reference.startswith(f"{image.repository}@"):
            raise ReleaseError(problem)
        if DIGEST.fullmatch(reference.removeprefix(f"{image.repository}@")) is None:
            raise ReleaseError(problem)
    return manifest


def check_signatures(
    manifest_path: pathlib.Path,
    bundle: pathlib.Path,
    tag: str,
    *,
    images: bool,
    shell: Shell,
) -> dict[str, Any]:
    """Check that the Release workflow signed release.json, and the images it names if asked,
    for the release of this tag and from the commit release.json names; return release.json."""
    manifest = check_manifest(json.loads(manifest_path.read_text()))
    if manifest["tag"] != tag:
        raise ReleaseError(f"release.json is for {manifest['tag']}, not {tag}.")
    options = identity(tag, manifest["commit"])
    commands = [["cosign", "verify-blob", *options, "--bundle", str(bundle), str(manifest_path)]]
    if images:
        commands += [
            ["cosign", "verify", *options, reference] for reference in manifest["images"].values()
        ]
    for command in commands:
        try:
            shell.output(command)
        except subprocess.CalledProcessError as error:
            raise ReleaseError(f"cosign could not verify {command[-1]} for {tag}.") from error
    return manifest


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
        description="Build the release images reproducibly, and describe, publish and check a "
        "release."
    )
    commands = main_parser.add_subparsers(dest="command", required=True)

    build_parser = commands.add_parser("build", help="build the images as OCI archives")
    build_parser.add_argument("--out", type=pathlib.Path, required=True)
    build_parser.add_argument(
        "--version", default="", help="the release's version, for a release build"
    )

    compare_parser = commands.add_parser("compare", help="compare two builds' digests")
    compare_parser.add_argument("first", type=pathlib.Path)
    compare_parser.add_argument("second", type=pathlib.Path)

    verify_parser = commands.add_parser("verify", help="check archives against digests")
    verify_parser.add_argument("--images", type=pathlib.Path, required=True)
    verify_parser.add_argument("--digests", type=pathlib.Path, required=True)

    kit_parser = commands.add_parser("kit", help="copy the kit's files into a folder")
    kit_parser.add_argument("--out", type=pathlib.Path, required=True)

    manifest_parser = commands.add_parser("manifest", help="write release.json")
    manifest_parser.add_argument("--version", required=True)
    manifest_parser.add_argument("--commit", required=True)
    manifest_parser.add_argument("--digests", type=pathlib.Path, required=True)
    manifest_parser.add_argument("--sboms", type=pathlib.Path, required=True)
    manifest_parser.add_argument("--kit", type=pathlib.Path, required=True)
    manifest_parser.add_argument("--out", type=pathlib.Path, required=True)

    push_parser = commands.add_parser("push", help="push the archives that release.json names")
    push_parser.add_argument("--images", type=pathlib.Path, required=True)
    push_parser.add_argument("--manifest", type=pathlib.Path, required=True)

    check_parser = commands.add_parser(
        "check-signatures", help="check release.json's signature (and its images')"
    )
    check_parser.add_argument("--tag", required=True)
    check_parser.add_argument("--manifest", type=pathlib.Path, required=True)
    check_parser.add_argument("--bundle", type=pathlib.Path, required=True)
    check_parser.add_argument(
        "--images", action="store_true", help="check each image's signature too"
    )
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
            digests = build(args.out, version=args.version or None, shell=shell)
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
        elif args.command == "kit":
            copy_kit(args.out)
            print(f"Copied {', '.join(KIT)} into {args.out}.")
        elif args.command == "manifest":
            manifest = release_manifest(
                args.version,
                args.commit,
                read_digests(args.digests),
                read_sboms(args.sboms),
                read_kit(args.kit),
            )
            write_json(args.out, manifest)
            print(args.out.read_text(), end="")
        elif args.command == "push":
            push(args.images, check_manifest(json.loads(args.manifest.read_text())), shell)
        else:
            check_signatures(args.manifest, args.bundle, args.tag, images=args.images, shell=shell)
            what = "release.json and its images" if args.images else "release.json"
            print(f"The Release workflow signed {what} for {args.tag}.")
    except ReleaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
