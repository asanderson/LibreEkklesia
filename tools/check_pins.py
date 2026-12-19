"""Check that versions pinned in more than one place agree, and that images are pinned.

- uv: the web image and CI install the version in deploy/requirements-uv.txt from hashes;
  backend/pyproject.toml sets the lowest version any uv run accepts (required-version).
  Dependabot's uv security update once moved only the first (#26).
- Node: the Caddy image builds the browser app with the version its Dockerfile names, and the
  workflows set up the same version.
- Python: the web image's Python has the minor version that backend/.python-version gives CI
  and development.
- Images: every FROM line in deploy/*.Dockerfile, .github/scans/scanners.Dockerfile and
  .github/release/*.Dockerfile names a tag and a sha256 digest, apart from a build stage named
  earlier and scratch, the empty image, so neither the deploy images, the CI scanners nor the
  release's BuildKit can change under a tag.

- cosign: the installer (deploy/install.py) downloads the same release, with the same hash, as
  the workflows do (.github/actions/cosign/action.yml).

The Checks workflow runs this. Exit 1 when any pair disagrees.
"""

import pathlib
import re
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def uv_problem(pyproject: str, requirements: str) -> str | None:
    required = str(tomllib.loads(pyproject)["tool"]["uv"]["required-version"])
    match = re.search(r"^uv==(\S+)", requirements, re.MULTILINE)
    if match is None:
        return "uv: deploy/requirements-uv.txt pins no uv version."
    pinned = match.group(1)
    floor = re.fullmatch(r">=\s*(\S+)", required)
    if floor is None:
        return f"uv: required-version {required!r} in backend/pyproject.toml is not a '>=' minimum."
    if version_tuple(pinned) < version_tuple(floor.group(1)):
        return (
            f"uv: deploy/requirements-uv.txt installs {pinned}, below the {floor.group(1)} "
            "that backend/pyproject.toml requires."
        )
    return None


def node_problem(dockerfile: str, workflows: dict[str, str]) -> str | None:
    match = re.search(r"^FROM node:(\d+\.\d+\.\d+)-", dockerfile, re.MULTILINE)
    if match is None:
        return "Node: deploy/caddy.Dockerfile names no exact Node version."
    image = match.group(1)
    for name, text in sorted(workflows.items()):
        if "node-version-file:" in text:
            return f"Node: {name} reads node-version-file; set node-version: {image} instead."
        for found in re.findall(r"node-version:\s*[\"']?([^\"'\s#]+)", text):
            if found != image:
                return f"Node: {name} sets up {found}, but the Caddy image builds with {image}."
    return None


def python_problem(dockerfile: str, python_version: str) -> str | None:
    match = re.search(r"^FROM python:(\d+\.\d+)\.\d+-", dockerfile, re.MULTILINE)
    if match is None:
        return "Python: deploy/web.Dockerfile names no exact Python version."
    if match.group(1) != python_version.strip():
        return (
            f"Python: the web image runs {match.group(1)}, but backend/.python-version "
            f"says {python_version.strip()}."
        )
    return None


def cosign_problem(action: str, installer: str) -> str | None:
    pins = []
    for text, pattern in (
        (action, r"^\s*COSIGN_{}: (\S+)$"),
        (installer, r'^COSIGN_{} = "(\S+)"$'),
    ):
        found = [
            re.search(pattern.format(name), text, re.MULTILINE) for name in ("VERSION", "SHA256")
        ]
        if None in found:
            return "cosign: the workflows' action or deploy/install.py pins no version and hash."
        pins.append(tuple(match.group(1) for match in found if match))
    if pins[0] != pins[1]:
        return (
            f"cosign: the workflows install {' '.join(pins[0])}, but deploy/install.py "
            f"downloads {' '.join(pins[1])}."
        )
    return None


# A registry path, a tag, and a sha256 digest: the tag for Dependabot and readers, the digest
# for what runs.
DIGEST_PIN = re.compile(r"[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}")
FROM_LINE = re.compile(
    r"\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?\s*$", re.IGNORECASE
)
FROM_START = re.compile(r"\s*FROM\s", re.IGNORECASE)


def digest_problem(dockerfiles: dict[str, str]) -> str | None:
    for name, text in sorted(dockerfiles.items()):
        stages: set[str] = set()
        for line in text.splitlines():
            match = FROM_LINE.match(line)
            if match is None:
                if FROM_START.match(line):
                    # A FROM line wrapped onto the next one: Docker joins them, this check can't.
                    return f"Images: {name} has a FROM line to keep on one line: {line.strip()}"
                continue
            image, stage = match.group(1), match.group(2)
            # scratch is the empty image, built into Docker: there is nothing to pin.
            known = stages | {"scratch"}
            if image.lower() not in known and DIGEST_PIN.fullmatch(image) is None:
                return f"Images: {name} uses {image}, which lacks a tag and a sha256 digest."
            if stage:
                stages.add(stage.lower())
    return None


def main() -> int:
    workflows = {
        str(path.relative_to(ROOT)): path.read_text()
        for path in (ROOT / ".github" / "workflows").glob("*.yml")
    }
    dockerfiles = {
        str(path.relative_to(ROOT)): path.read_text()
        for path in [
            *(ROOT / "deploy").glob("*.Dockerfile"),
            ROOT / ".github" / "scans" / "scanners.Dockerfile",
            *(ROOT / ".github" / "release").glob("*.Dockerfile"),
        ]
    }
    problems = [
        problem
        for problem in (
            uv_problem(
                (ROOT / "backend" / "pyproject.toml").read_text(),
                (ROOT / "deploy" / "requirements-uv.txt").read_text(),
            ),
            node_problem((ROOT / "deploy" / "caddy.Dockerfile").read_text(), workflows),
            python_problem(
                (ROOT / "deploy" / "web.Dockerfile").read_text(),
                (ROOT / "backend" / ".python-version").read_text(),
            ),
            digest_problem(dockerfiles),
            cosign_problem(
                (ROOT / ".github" / "actions" / "cosign" / "action.yml").read_text(),
                (ROOT / "deploy" / "install.py").read_text(),
            ),
        )
        if problem
    ]
    for problem in problems:
        print(problem)
    if not problems:
        print(
            "uv, Node, Python and cosign versions agree across the images, CI, the installer "
            "and the project, and every image is pinned by digest."
        )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
