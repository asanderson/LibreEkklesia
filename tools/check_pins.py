"""Check that a version pinned in two places agrees.

The web image installs uv from deploy/requirements-uv.txt, and the required-version in
backend/pyproject.toml makes every uv run refuse any other version. An update that moves only
one of them breaks the image build, as Dependabot's uv security update did (#26), so the Checks
workflow runs this. Exit 1 on a mismatch.
"""

import pathlib
import re
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main() -> int:
    pyproject = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text())
    required = pyproject["tool"]["uv"]["required-version"]
    requirements = (ROOT / "deploy" / "requirements-uv.txt").read_text()
    match = re.search(r"^uv==(\S+)", requirements, re.MULTILINE)
    pinned = match.group(1) if match else None
    if required != f"=={pinned}":
        print(
            f"uv: backend/pyproject.toml requires {required!r}, "
            f"but deploy/requirements-uv.txt installs {pinned!r}. Move both together."
        )
        return 1
    print(f"uv {pinned}: backend/pyproject.toml and deploy/requirements-uv.txt agree.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
