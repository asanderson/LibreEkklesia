"""Print a marked block of commands from a guide, so that CI runs what the guide says.

A guide marks a block with a comment on the line before its code fence:

    <!-- commands: backup -->
    ```bash
    sudo docker compose stop
    ```

The Bundle workflow runs the administration guide's marked blocks against the running bundle:

    python3 tools/doc_commands.py docs/administration.md backup | bash -euxo pipefail

So a command in a marked block that stops working fails CI, instead of failing an administrator.
"""

import pathlib
import re
import sys

MARKER = re.compile(r"^<!-- commands: ([a-z][a-z0-9-]*) -->$")
FENCE = re.compile(r"^```")


class GuideError(Exception):
    """The guide has no such block, or the block isn't a fenced one."""


def names(text: str) -> list[str]:
    """The name of every marked block, in the guide's order."""
    return [match.group(1) for line in text.splitlines() if (match := MARKER.match(line.strip()))]


def commands(text: str, name: str) -> str:
    """The lines inside the fenced block that follows the marker for name."""
    lines = text.splitlines()
    starts = [
        index
        for index, line in enumerate(lines)
        if (match := MARKER.match(line.strip())) and match.group(1) == name
    ]
    if len(starts) != 1:
        raise GuideError(f"Expected one block marked {name!r}, found {len(starts)}.")
    opening = starts[0] + 1
    if opening >= len(lines) or FENCE.match(lines[opening].strip()) is None:
        raise GuideError(f"The marker for {name!r} is not followed by a fenced block.")
    block: list[str] = []
    for line in lines[opening + 1 :]:
        if FENCE.match(line.strip()):
            return "\n".join(block) + "\n"
        # A block inside a list is indented with the list; the commands are not.
        block.append(line.strip())
    raise GuideError(f"The block marked {name!r} never closes.")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: doc_commands.py GUIDE NAME", file=sys.stderr)
        return 2
    try:
        print(commands(pathlib.Path(argv[0]).read_text(), argv[1]), end="")
    except (GuideError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
