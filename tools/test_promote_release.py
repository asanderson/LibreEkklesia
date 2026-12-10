"""Tests for tools/promote_release.py: python3 -m unittest discover -s tools"""

import contextlib
import datetime
import io
import os
import unittest
from collections.abc import Mapping
from typing import Any
from unittest import mock

import promote_release

NOW = datetime.datetime(2026, 12, 10, 9, 0, tzinfo=datetime.UTC)
SIGNED = [{"name": "release.json"}, {"name": "release.json.sigstore.json"}]


def release(
    tag: str, *, days_ago: float = 4, prerelease: bool = True, **fields: object
) -> dict[str, Any]:
    """A release as GitHub lists it, signed and out for days_ago days unless fields say else."""
    published = NOW - datetime.timedelta(days=days_ago)
    return {
        "id": 1,
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": False,
        "published_at": published.isoformat().replace("+00:00", "Z"),
        "assets": SIGNED,
        **fields,
    }


class ChooseTest(unittest.TestCase):
    def chosen(self, *releases: dict[str, Any]) -> str | None:
        found = promote_release.choose(list(releases), NOW)
        return None if found is None else str(found["tag_name"])

    def test_a_signed_pre_release_out_for_3_days_is_promoted(self) -> None:
        self.assertEqual(self.chosen(release("v0.1.0", days_ago=3)), "v0.1.0")

    def test_a_younger_pre_release_waits(self) -> None:
        self.assertIsNone(self.chosen(release("v0.1.0", days_ago=2.9)))

    def test_an_unsigned_or_draft_release_is_never_promoted(self) -> None:
        self.assertIsNone(self.chosen(release("v0.1.0", assets=[{"name": "release.json"}])))
        self.assertIsNone(self.chosen(release("v0.1.0", draft=True, published_at=None)))

    def test_tags_that_are_not_versions_are_ignored(self) -> None:
        self.assertIsNone(self.chosen(release("test"), release("v1.2"), release("v01.2.3")))

    def test_the_newest_ready_pre_release_is_promoted(self) -> None:
        chosen = self.chosen(
            release("v0.2.0", days_ago=5),
            release("v0.10.0", days_ago=4),
            release("v0.11.0", days_ago=1),
            release("v0.9.0", days_ago=6),
        )
        self.assertEqual(chosen, "v0.10.0")

    def test_promotion_never_goes_below_the_public_release(self) -> None:
        public = release("v0.3.0", prerelease=False)
        self.assertIsNone(self.chosen(public, release("v0.2.0")))
        self.assertIsNone(self.chosen(public, release("v0.3.0", id=2)))
        self.assertEqual(self.chosen(public, release("v0.3.1")), "v0.3.1")


class FakeApi:
    def __init__(self, releases: list[dict[str, Any]]) -> None:
        self.releases = releases
        self.calls: list[tuple[str, str, Mapping[str, object] | None]] = []

    def __call__(self, method: str, path: str, body: Mapping[str, object] | None) -> Any:
        self.calls.append((method, path, body))
        if method == "GET":
            page = int(path.rsplit("page=", 1)[1])
            size = promote_release.PAGE_SIZE
            return self.releases[(page - 1) * size : page * size]
        return {}


@mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "asanderson/LibreEkklesia"})
class MainTest(unittest.TestCase):
    def run_main(self, api: FakeApi, *argv: str) -> str:
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(promote_release.main(list(argv), api=api, now=NOW), 0)
        return output.getvalue()

    def test_the_chosen_release_becomes_the_latest_full_release(self) -> None:
        api = FakeApi([release("v0.1.0", id=42)])
        self.assertIn("Promoted v0.1.0", self.run_main(api))
        self.assertEqual(
            api.calls[-1],
            (
                "PATCH",
                "/repos/asanderson/LibreEkklesia/releases/42",
                {"prerelease": False, "make_latest": "true"},
            ),
        )

    def test_a_dry_run_changes_nothing(self) -> None:
        api = FakeApi([release("v0.1.0")])
        self.assertIn("Would promote v0.1.0", self.run_main(api, "--dry-run"))
        self.assertEqual([call[0] for call in api.calls], ["GET"])

    def test_every_page_of_releases_is_read(self) -> None:
        old = [release(f"v0.0.{n}", prerelease=False) for n in range(150)]
        api = FakeApi([*old, release("v0.1.0", id=7)])
        self.assertIn("Promoted v0.1.0", self.run_main(api))
        self.assertEqual([call[0] for call in api.calls], ["GET", "GET", "PATCH"])

    def test_nothing_to_promote_is_said_plainly(self) -> None:
        api = FakeApi([release("v0.1.0", days_ago=1)])
        self.assertIn("Nothing to promote", self.run_main(api))
        self.assertEqual([call[0] for call in api.calls], ["GET"])


if __name__ == "__main__":
    unittest.main()
