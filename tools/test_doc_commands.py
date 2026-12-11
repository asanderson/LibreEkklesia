"""Tests for tools/doc_commands.py: python3 -m unittest discover -s tools"""

import pathlib
import re
import unittest

import doc_commands
from doc_commands import GuideError

ROOT = pathlib.Path(__file__).resolve().parent.parent
GUIDE = """# A guide

Some words.

<!-- commands: status -->
```bash
cd /opt/libreekklesia
sudo docker compose ps
```

1. A step in a list:

   <!-- commands: backup -->
   ```bash
   sudo tar --create \\
     --file backup.tar.gz .
   ```

<!-- commands: loose -->
Not a block.
"""


class CommandsTest(unittest.TestCase):
    def test_a_marked_block_is_printed_without_its_fence(self) -> None:
        self.assertEqual(
            doc_commands.commands(GUIDE, "status"),
            "cd /opt/libreekklesia\nsudo docker compose ps\n",
        )

    def test_a_block_inside_a_list_loses_the_lists_indentation(self) -> None:
        self.assertEqual(
            doc_commands.commands(GUIDE, "backup"),
            "sudo tar --create \\\n--file backup.tar.gz .\n",
        )

    def test_a_missing_or_loose_marker_is_an_error(self) -> None:
        with self.assertRaisesRegex(GuideError, "found 0"):
            doc_commands.commands(GUIDE, "restore")
        with self.assertRaisesRegex(GuideError, "not followed by a fenced block"):
            doc_commands.commands(GUIDE, "loose")
        with self.assertRaisesRegex(GuideError, "found 2"):
            doc_commands.commands(GUIDE + GUIDE, "status")

    def test_names_lists_the_markers_in_order(self) -> None:
        self.assertEqual(doc_commands.names(GUIDE), ["status", "backup", "loose"])


class GuidesTest(unittest.TestCase):
    def test_every_marked_block_in_the_guides_can_be_read(self) -> None:
        for guide in sorted((ROOT / "docs").glob("*.md")):
            text = guide.read_text()
            for name in doc_commands.names(text):
                with self.subTest(guide=guide.name, name=name):
                    self.assertTrue(doc_commands.commands(text, name).strip())

    def test_the_bundle_workflow_runs_every_marked_block_of_the_administration_guide(self) -> None:
        marked = doc_commands.names((ROOT / "docs" / "administration.md").read_text())
        workflow = (ROOT / ".github" / "workflows" / "bundle.yml").read_text()
        self.assertIn('tools/doc_commands.py docs/administration.md "$1"', workflow)
        run = re.findall(r"^ +guide ([a-z0-9-]+)$", workflow, re.MULTILINE)
        self.assertTrue(marked)
        self.assertEqual(sorted(set(run)), sorted(marked))


if __name__ == "__main__":
    unittest.main()
