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


class DigestTest(unittest.TestCase):
    DIGEST = "sha256:" + "0" * 64

    def test_pinned_images_and_earlier_stages_pass(self) -> None:
        text = (
            f"FROM python:3.13.18-slim-trixie@{self.DIGEST} AS base\n"
            "FROM base AS build\n"
            f"FROM --platform=linux/amd64 ghcr.io/aquasecurity/trivy:0.76.2@{self.DIGEST}\n"
        )
        self.assertIsNone(check_pins.digest_problem({"a.Dockerfile": text}))

    def test_a_tag_without_a_digest_fails(self) -> None:
        problem = check_pins.digest_problem(
            {"a.Dockerfile": "FROM ghcr.io/zaproxy/zaproxy:2.17.1 AS zap\n"}
        )
        self.assertIn("a.Dockerfile uses ghcr.io/zaproxy/zaproxy:2.17.1", problem or "")

    def test_a_digest_without_a_tag_fails(self) -> None:
        problem = check_pins.digest_problem({"a.Dockerfile": f"FROM caddy@{self.DIGEST}\n"})
        self.assertIn("lacks a tag and a sha256 digest", problem or "")

    def test_the_empty_image_needs_no_pin(self) -> None:
        text = f"FROM golang:1.27.5-trixie@{self.DIGEST} AS caddy\nFROM scratch\n"
        self.assertIsNone(check_pins.digest_problem({"a.Dockerfile": text}))

    def test_a_stage_named_only_later_is_an_image(self) -> None:
        text = f"FROM build AS test\nFROM python:3.13.18-slim@{self.DIGEST} AS build\n"
        self.assertIn("uses build", check_pins.digest_problem({"a.Dockerfile": text}) or "")

    def test_a_wrapped_from_line_fails(self) -> None:
        for wrapped in (
            "FROM ubuntu:latest \\\n    AS build\n",
            "# escape=`\nFROM ubuntu:latest `\n    AS build\n",
        ):
            problem = check_pins.digest_problem({"a.Dockerfile": wrapped})
            self.assertIn("keep on one line", problem or "")


class CosignTest(unittest.TestCase):
    ACTION = "        COSIGN_VERSION: v3.1.6\n        COSIGN_SHA256: abc123\n"

    def test_the_same_version_and_hash_pass(self) -> None:
        installer = 'COSIGN_VERSION = "v3.1.6"\nCOSIGN_SHA256 = "abc123"\n'
        self.assertIsNone(check_pins.cosign_problem(self.ACTION, installer))

    def test_a_different_version_or_hash_fails(self) -> None:
        for installer in (
            'COSIGN_VERSION = "v3.1.7"\nCOSIGN_SHA256 = "abc123"\n',
            'COSIGN_VERSION = "v3.1.6"\nCOSIGN_SHA256 = "def456"\n',
        ):
            problem = check_pins.cosign_problem(self.ACTION, installer)
            self.assertIn("but deploy/install.py downloads", problem or "")

    def test_a_missing_pin_fails(self) -> None:
        problem = check_pins.cosign_problem(self.ACTION, 'COSIGN_VERSION = "v3.1.6"\n')
        self.assertIn("pins no version and hash", problem or "")

    def test_the_repositorys_pins_agree(self) -> None:
        root = check_pins.ROOT
        self.assertIsNone(
            check_pins.cosign_problem(
                (root / ".github" / "actions" / "cosign" / "action.yml").read_text(),
                (root / "deploy" / "install.py").read_text(),
            )
        )


if __name__ == "__main__":
    unittest.main()
