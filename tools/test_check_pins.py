"""Tests for tools/check_pins.py: python3 -m unittest discover -s tools"""

import unittest

import check_pins

PYPROJECT = '[tool.uv]\nrequired-version = ">=0.13.4"\n'


class UvTest(unittest.TestCase):
    def test_a_pin_at_or_above_the_minimum_passes(self) -> None:
        self.assertIsNone(check_pins.uv_problem(PYPROJECT, "uv==0.13.4 \\\n"))
        self.assertIsNone(check_pins.uv_problem(PYPROJECT, "uv==0.14.0 \\\n"))

    def test_a_pin_below_the_minimum_fails(self) -> None:
        problem = check_pins.uv_problem(PYPROJECT, "uv==0.11.32 \\\n")
        self.assertIn("below the 0.13.4", problem or "")

    def test_an_exact_required_version_fails(self) -> None:
        exact = '[tool.uv]\nrequired-version = "==0.13.4"\n'
        self.assertIn("not a '>=' minimum", check_pins.uv_problem(exact, "uv==0.13.4\n") or "")


class NodeTest(unittest.TestCase):
    DOCKERFILE = "FROM node:22.23.5-trixie-slim@sha256:abc AS app\n"

    def test_matching_workflows_pass(self) -> None:
        workflows = {"a.yml": "node-version: 22.23.5\n", "b.yml": "no node here\n"}
        self.assertIsNone(check_pins.node_problem(self.DOCKERFILE, workflows))

    def test_a_different_workflow_version_fails(self) -> None:
        problem = check_pins.node_problem(self.DOCKERFILE, {"a.yml": "node-version: 22.23.6\n"})
        self.assertIn("a.yml sets up 22.23.6", problem or "")

    def test_quoted_versions_are_read_too(self) -> None:
        for value in ('"22.23.6"', "'24.11.0'"):
            problem = check_pins.node_problem(
                self.DOCKERFILE, {"a.yml": f"node-version: {value}\n"}
            )
            self.assertIn("a.yml sets up", problem or "")

    def test_a_node_version_file_fails(self) -> None:
        problem = check_pins.node_problem(self.DOCKERFILE, {"a.yml": "node-version-file: .nvmrc\n"})
        self.assertIn("node-version-file", problem or "")


class PythonTest(unittest.TestCase):
    DOCKERFILE = "FROM python:3.13.18-slim-trixie@sha256:abc AS base\n"

    def test_the_same_minor_version_passes(self) -> None:
        self.assertIsNone(check_pins.python_problem(self.DOCKERFILE, "3.13\n"))

    def test_another_minor_version_fails(self) -> None:
        self.assertIn("says 3.14", check_pins.python_problem(self.DOCKERFILE, "3.14\n") or "")


if __name__ == "__main__":
    unittest.main()
