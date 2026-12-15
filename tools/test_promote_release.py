"""Tests for tools/promote_release.py: python3 -m unittest discover -s tools"""

import contextlib
import datetime
import io
import json
import os
import subprocess
import unittest
from collections.abc import Mapping, Sequence
from typing import Any
from unittest import mock

import promote_release
import release_images

NOW = datetime.datetime(2026, 12, 10, 9, 0, tzinfo=datetime.UTC)
COMMIT = "0123456789abcdef0123456789abcdef01234567"
DOWNLOADS = "https://github.com/asanderson/LibreEkklesia/releases/download"


def ago(days: float) -> str:
    return (NOW - datetime.timedelta(days=days)).isoformat().replace("+00:00", "Z")


def release(
    tag: str, *, days_ago: float = 4, prerelease: bool = True, **fields: object
) -> dict[str, Any]:
    """A release as GitHub lists it, published and signed days_ago days ago, unless fields say
    otherwise."""
    assets = [
        {
            "name": name,
            "created_at": ago(days_ago),
            "browser_download_url": f"{DOWNLOADS}/{tag}/{name}",
        }
        for name in (promote_release.MANIFEST, promote_release.BUNDLE)
    ]
    return {
        "id": 1,
        "tag_name": tag,
        "prerelease": prerelease,
        "draft": False,
        "published_at": ago(days_ago),
        "assets": assets,
        **fields,
    }


class ChooseTest(unittest.TestCase):
    def chosen(self, *releases: dict[str, Any]) -> str | None:
        found = promote_release.choose(list(releases), NOW)
        return None if found is None else str(found["tag_name"])

    def test_the_pilots_release_goes_public_after_3_days(self) -> None:
        self.assertEqual(self.chosen(release("v0.1.0", days_ago=3)), "v0.1.0")
        self.assertIsNone(self.chosen(release("v0.1.0", days_ago=2.9)))

    def test_the_3_days_count_from_the_upload_of_the_signed_files(self) -> None:
        rerun = release("v0.1.0", days_ago=5)
        rerun["assets"][0]["created_at"] = ago(1)
        self.assertIsNone(self.chosen(rerun))

    def test_a_pre_release_that_a_newer_one_replaced_never_goes_public(self) -> None:
        self.assertIsNone(self.chosen(release("v0.1.0", days_ago=5), release("v0.1.1", days_ago=1)))
        self.assertEqual(
            self.chosen(release("v0.1.0", days_ago=8), release("v0.1.1", days_ago=4)), "v0.1.1"
        )

    def test_a_replaced_pre_release_stays_off_the_public_channel_after_a_pull(self) -> None:
        marked = release("v0.2.0", days_ago=5)
        marked["assets"].append({"name": promote_release.SUPERSEDED})
        # v0.2.1 replaced v0.2.0 and was then pulled: v0.2.0 is the newest again, but marked.
        self.assertIsNone(self.chosen(marked))

    def test_unsigned_and_draft_releases_are_not_on_the_pilot(self) -> None:
        failed = release("v0.2.0", days_ago=1, assets=[])
        draft = release("v0.3.0", days_ago=1, draft=True, published_at=None)
        self.assertEqual(self.chosen(release("v0.1.0"), failed, draft), "v0.1.0")
        self.assertIsNone(self.chosen(failed, draft))

    def test_a_public_newest_release_needs_nothing(self) -> None:
        self.assertIsNone(self.chosen(release("v0.1.0", prerelease=False)))
        self.assertIsNone(self.chosen(release("v0.2.0", prerelease=False), release("v0.1.0")))

    def test_versions_compare_as_numbers_and_other_tags_are_ignored(self) -> None:
        self.assertEqual(self.chosen(release("v0.9.0"), release("v0.10.0")), "v0.10.0")
        self.assertIsNone(self.chosen(release("test"), release("v1.2"), release("v01.2.3")))


class ReplacedTest(unittest.TestCase):
    def test_older_unmarked_pre_releases_are_named_oldest_first(self) -> None:
        marked = release("v0.1.5")
        marked["assets"].append({"name": promote_release.SUPERSEDED})
        releases = [
            release("v0.1.10"),
            release("v0.1.9"),
            marked,
            release("v0.1.0", prerelease=False),
            release("v0.1.8", draft=True),
            release("v0.3.0"),
            release("v0.2.0"),
        ]
        self.assertEqual(promote_release.replaced(releases, "v0.2.0"), ["v0.1.9", "v0.1.10"])

    def test_a_tag_that_is_not_a_version_is_refused(self) -> None:
        with self.assertRaises(release_images.ReleaseError):
            promote_release.replaced([], "latest")


def run(tag: str, number: int = 1, conclusion: str | None = "success") -> dict[str, Any]:
    """A run of the Release workflow for a release, as GitHub lists it."""
    return {
        "head_branch": tag,
        "head_sha": COMMIT,
        "run_number": number,
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
    }


class FakeApi:
    def __init__(
        self,
        releases: list[dict[str, Any]],
        *,
        on_main: bool = True,
        runs: list[dict[str, Any]] | None = None,
    ) -> None:
        self.releases = releases
        self.status = "ahead" if on_main else "diverged"
        # Unless a test says otherwise, every release's run of the workflow finished well.
        self.runs = [run(str(each["tag_name"])) for each in releases] if runs is None else runs
        self.calls: list[tuple[str, str, Mapping[str, object] | None]] = []

    def __call__(self, method: str, path: str, body: Mapping[str, object] | None) -> Any:
        self.calls.append((method, path, body))
        if method == "GET" and "/compare/" in path:
            return {"status": self.status}
        if method == "GET" and "/actions/workflows/release.yml/runs?" in path:
            return {"total_count": len(self.runs), "workflow_runs": self.runs}
        if method == "GET":
            page = int(path.rsplit("page=", 1)[1])
            size = promote_release.PAGE_SIZE
            return self.releases[(page - 1) * size : page * size]
        return {}


class FakeShell(release_images.Shell):
    def __init__(self, *, verifies: bool = True) -> None:
        self.commands: list[list[str]] = []
        self.verifies = verifies

    def output(self, command: Sequence[str]) -> str:
        self.commands.append(list(command))
        if not self.verifies:
            raise subprocess.CalledProcessError(1, list(command))
        return ""


def fetch_for(version: str) -> promote_release.Download:
    """Serves a well-formed release.json for version, and a bundle."""
    digests = {"web": "sha256:" + "a" * 64, "caddy": "sha256:" + "b" * 64}
    sbom = json.dumps({"spdxVersion": "SPDX-2.3", "packages": [{}, {}]}).encode()
    sboms = dict.fromkeys(release_images.SBOMS, sbom)
    kit = dict.fromkeys(release_images.KIT, b"a file")
    manifest = release_images.release_manifest(version, COMMIT, digests, sboms, kit)

    def fetch(url: str) -> bytes:
        if url.endswith("/release.json"):
            return json.dumps(manifest).encode()
        return b"{}"

    return fetch


@mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "asanderson/LibreEkklesia"})
class MainTest(unittest.TestCase):
    def run_main(
        self, api: FakeApi, *argv: str, shell: FakeShell | None = None, version: str = "0.1.0"
    ) -> tuple[int, str]:
        with (
            contextlib.redirect_stdout(io.StringIO()) as output,
            contextlib.redirect_stderr(output),
        ):
            status = promote_release.main(
                list(argv or ["promote"]),
                api=api,
                fetch=fetch_for(version),
                shell=shell or FakeShell(),
                now=NOW,
            )
        return status, output.getvalue()

    def test_the_checked_release_becomes_the_latest_full_release(self) -> None:
        api, shell = FakeApi([release("v0.1.0", id=42)]), FakeShell()
        status, output = self.run_main(api, shell=shell)
        self.assertEqual(status, 0)
        self.assertIn("Promoted v0.1.0 to the public channel", output)
        (verify,) = shell.commands
        self.assertEqual(verify[:2], ["cosign", "verify-blob"])
        self.assertIn("refs/tags/v0.1.0", verify)
        self.assertEqual(
            api.calls[-1],
            (
                "PATCH",
                "/repos/asanderson/LibreEkklesia/releases/42",
                {"prerelease": False, "make_latest": "true"},
            ),
        )

    def test_a_release_whose_signature_fails_stays_on_the_pilot(self) -> None:
        api = FakeApi([release("v0.1.0")])
        status, output = self.run_main(api, shell=FakeShell(verifies=False))
        self.assertEqual(status, 1)
        self.assertIn("v0.1.0 stays on the pilot channel", output)
        self.assertEqual([call[0] for call in api.calls], ["GET"])

    def test_a_release_json_for_another_version_stays_on_the_pilot(self) -> None:
        api = FakeApi([release("v0.2.0")])
        status, output = self.run_main(api, version="0.1.0")
        self.assertEqual(status, 1)
        self.assertIn("is for v0.1.0, not v0.2.0", output)

    def test_a_release_whose_commit_is_not_on_main_stays_on_the_pilot(self) -> None:
        api = FakeApi([release("v0.1.0")], on_main=False)
        status, output = self.run_main(api)
        self.assertEqual(status, 1)
        self.assertIn(f"its commit {COMMIT} is not on main", output)
        self.assertEqual(
            api.calls[-1][:2], ("GET", f"/repos/asanderson/LibreEkklesia/compare/{COMMIT}...main")
        )

    def test_a_release_whose_test_install_failed_stays_on_the_pilot(self) -> None:
        for runs, why, found in (
            ([run("v0.1.0", conclusion="failure")], "a failed job", "run 1 ended in failure"),
            ([run("v0.1.0", conclusion=None)], "still running", "run 1 is in_progress"),
            (
                [run("v0.1.0", 1), run("v0.1.0", 2, "failure")],
                "published again, and that failed",
                "run 2 ended in failure",
            ),
            (
                [run("v0.0.9")],
                "another release's run",
                "no run was found (runs of its commit name v0.0.9)",
            ),
            (
                [run("v0.1.0", 1, "failure"), {**run("v0.1.0", 2), "head_branch": None}],
                "a run that names it failed, and one that names nothing passed",
                "run 1 ended in failure",
            ),
            ([], "no run at all", "no run was found."),
        ):
            with self.subTest(why=why):
                api = FakeApi([release("v0.1.0")], runs=runs)
                status, output = self.run_main(api)
                self.assertEqual(status, 1)
                self.assertIn("v0.1.0 stays on the pilot channel", output)
                self.assertIn("has not finished well, its test install included", output)
                self.assertIn(found, output)
                self.assertEqual({call[0] for call in api.calls}, {"GET"})
                self.assertEqual(
                    api.calls[-1][1],
                    "/repos/asanderson/LibreEkklesia/actions/workflows/release.yml/runs"
                    f"?event=release&head_sha={COMMIT}&per_page=100",
                )

    def test_a_run_that_names_no_branch_counts_for_the_release(self) -> None:
        # Should GitHub leave the branch of a release's run empty, the release still goes public.
        unnamed = {**run("v0.1.0", 2), "head_branch": None}
        api = FakeApi([release("v0.1.0", id=42)], runs=[run("v0.0.9", 1, "failure"), unnamed])
        status, output = self.run_main(api)
        self.assertEqual(status, 0, output)
        self.assertEqual(api.calls[-1][0], "PATCH")

    def test_a_failed_job_that_was_run_again_and_passed_lets_the_release_through(self) -> None:
        api = FakeApi(
            [release("v0.1.0", id=42)],
            runs=[run("v0.1.0", 1, "failure"), run("v0.1.0", 2), run("v0.0.9", 3, "failure")],
        )
        status, output = self.run_main(api)
        self.assertEqual(status, 0, output)
        self.assertEqual(api.calls[-1][0], "PATCH")

    def test_replaced_prints_the_tags_to_mark(self) -> None:
        api = FakeApi([release("v0.1.0"), release("v0.2.0")])
        self.assertEqual(self.run_main(api, "replaced", "v0.2.0"), (0, "v0.1.0\n"))

    def test_a_dry_run_checks_but_changes_nothing(self) -> None:
        api, shell = FakeApi([release("v0.1.0")]), FakeShell()
        status, output = self.run_main(api, "promote", "--dry-run", shell=shell)
        self.assertEqual((status, output), (0, "Would promote v0.1.0 to the public channel.\n"))
        self.assertEqual(len(shell.commands), 1)
        self.assertEqual([call[0] for call in api.calls], ["GET", "GET", "GET"])

    def test_every_page_of_releases_is_read(self) -> None:
        old = [release(f"v0.0.{n}", prerelease=False) for n in range(150)]
        api = FakeApi([*old, release("v0.1.0", id=7)])
        self.assertEqual(self.run_main(api)[0], 0)
        self.assertEqual([call[0] for call in api.calls], ["GET", "GET", "GET", "GET", "PATCH"])

    def test_nothing_to_promote_is_said_plainly(self) -> None:
        api = FakeApi([release("v0.1.0", days_ago=1)])
        status, output = self.run_main(api)
        self.assertEqual(status, 0)
        self.assertIn("Nothing to promote", output)
        self.assertEqual([call[0] for call in api.calls], ["GET"])


if __name__ == "__main__":
    unittest.main()
