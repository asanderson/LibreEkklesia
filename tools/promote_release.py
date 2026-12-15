"""The pilot and public channels (docs/releasing.md).

- promote: the Promote workflow runs this daily. The pilot follows the newest release that
  carries a signed release.json; a new release is a GitHub pre-release. Once that newest release
  has carried its signed files for 3 days and nobody has pulled it, this checks the signature on
  its release.json with cosign, that its commit is on main, and that the Release workflow's run
  for it finished well, its test install included. Then it makes the release a full release and
  the latest one: the public channel.
- replaced TAG: prints the tags of the older pre-releases that the release of TAG replaces on
  the pilot. The Release workflow marks each with a superseded.json file once TAG's own files
  are attached, so that none of them goes public, even if TAG is pulled later.

Only the pilot's newest release goes public (owner, 10 December 2026), and a public release is
never replaced by an older version.

Needs GITHUB_REPOSITORY and a token in GH_TOKEN; promote also needs cosign, and a token that may
edit releases (contents: write) and read workflow runs (actions: read).
"""

import argparse
import datetime
import json
import os
import pathlib
import re
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import release_images

PILOT_PERIOD = datetime.timedelta(days=3)
MANIFEST, BUNDLE = "release.json", "release.json.sigstore.json"
SUPERSEDED = "superseded.json"
RELEASE_WORKFLOW = "release.yml"
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
PAGE_SIZE = 100

Release = Mapping[str, Any]
Version = tuple[int, int, int]
# method, path and JSON body (or None) to the decoded JSON answer.
Api = Callable[[str, str, Mapping[str, object] | None], Any]
Download = Callable[[str], bytes]


def version(release: Release) -> Version | None:
    tag = release.get("tag_name")
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def moment(value: object) -> datetime.datetime | None:
    return datetime.datetime.fromisoformat(value) if isinstance(value, str) else None


def signed_files(release: Release) -> dict[str, Mapping[str, Any]]:
    """The release's release.json and its signature bundle, by name; empty unless it has both."""
    assets = release.get("assets")
    found = {
        str(asset.get("name")): asset
        for asset in (assets if isinstance(assets, list) else [])
        if isinstance(asset, Mapping) and asset.get("name") in (MANIFEST, BUNDLE)
    }
    return found if sorted(found) == sorted((MANIFEST, BUNDLE)) else {}


def superseded(release: Release) -> bool:
    assets = release.get("assets")
    return any(
        isinstance(asset, Mapping) and asset.get("name") == SUPERSEDED
        for asset in (assets if isinstance(assets, list) else [])
    )


def on_pilot_since(release: Release) -> datetime.datetime | None:
    """When the pilot could first take the release: the later of its publication and the upload
    of its signed files. A re-run of the Release workflow uploads them again, and so restarts
    the 3 days."""
    files = signed_files(release)
    times = [moment(release.get("published_at"))]
    times += [moment(asset.get("created_at")) for asset in files.values()]
    known = [time for time in times if time is not None]
    if not files or len(known) != len(times):
        return None
    return max(known)


def choose(releases: Sequence[Release], now: datetime.datetime) -> Release | None:
    """The release to promote now, if there is one: the pilot's release, if it is still a
    pre-release, a newer release never replaced it, and it has been the pilot's for 3 days."""
    candidates = [
        (found, release)
        for release in releases
        if not release.get("draft")
        and (found := version(release)) is not None
        and signed_files(release)
    ]
    if not candidates:
        return None
    _, newest = max(candidates, key=lambda pair: pair[0])
    since = on_pilot_since(newest)
    if (
        not newest.get("prerelease")
        or superseded(newest)
        or since is None
        or since > now - PILOT_PERIOD
    ):
        return None
    return newest


def replaced(releases: Sequence[Release], tag: str) -> list[str]:
    """The tags of the pre-releases older than tag's release that aren't marked yet."""
    target = version({"tag_name": tag})
    if target is None:
        raise release_images.ReleaseError(f"Release tags look like v1.2.3, not {tag!r}.")
    older = [
        (found, str(release["tag_name"]))
        for release in releases
        if not release.get("draft")
        and release.get("prerelease")
        and not superseded(release)
        and (found := version(release)) is not None
        and found < target
    ]
    return [name for _, name in sorted(older)]


def on_main(api: Api, repository: str, commit: str) -> bool:
    """Whether main contains the commit: compared with it, main is ahead or the same."""
    answer = api("GET", f"/repos/{repository}/compare/{commit}...main", None)
    return isinstance(answer, Mapping) and answer.get("status") in ("ahead", "identical")


def release_run_problem(api: Api, repository: str, tag: str, commit: str) -> str | None:
    """What is wrong with the Release workflow's newest run for this release, or None when it
    finished well: every job of it, the test install included. A re-run of a failed job counts,
    as it is the same run."""
    answer = api(
        "GET",
        f"/repos/{repository}/actions/workflows/{RELEASE_WORKFLOW}/runs"
        f"?event=release&head_sha={commit}&per_page={PAGE_SIZE}",
        None,
    )
    found = answer.get("workflow_runs") if isinstance(answer, Mapping) else None
    runs = [run for run in (found if isinstance(found, list) else []) if isinstance(run, Mapping)]
    # A run started by a release should name the release's tag as its branch. GitHub's
    # documentation does not say so, and no release has run yet to show it. So a run that names
    # no branch at all counts for this release too, while a run that names another tag is
    # another release's and never counts. If GitHub names something else altogether, nothing is
    # promoted, and the message below shows what the runs were called.
    ours = [run for run in runs if run.get("head_branch") == tag] or [
        run for run in runs if not run.get("head_branch")
    ]
    if not ours:
        named = ", ".join(sorted({str(run.get("head_branch")) for run in runs}))
        return "no run was found" + (f" (runs of its commit name {named})" if named else "")
    newest = max(ours, key=lambda run: int(run.get("run_number") or 0))
    if newest.get("status") != "completed":
        return f"run {newest.get('run_number')} is {newest.get('status')}"
    if newest.get("conclusion") != "success":
        return f"run {newest.get('run_number')} ended in {newest.get('conclusion')}"
    return None


def github_api(api_url: str, token: str) -> Api:
    def call(method: str, path: str, body: Mapping[str, object] | None) -> Any:
        request = urllib.request.Request(
            f"{api_url}{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    return call


def download(url: str) -> bytes:
    """A release file, from its public address: no token goes with it."""
    if not url.startswith("https://"):
        raise release_images.ReleaseError(f"Refusing to download {url}.")
    with urllib.request.urlopen(url, timeout=30) as response:
        data: bytes = response.read()
        return data


def list_releases(api: Api, repository: str) -> list[Release]:
    releases: list[Release] = []
    page = 1
    while True:
        batch = api("GET", f"/repos/{repository}/releases?per_page={PAGE_SIZE}&page={page}", None)
        if not isinstance(batch, list):
            raise TypeError(f"GitHub answered the release list with {type(batch).__name__}.")
        releases.extend(release for release in batch if isinstance(release, Mapping))
        if len(batch) < PAGE_SIZE:
            return releases
        page += 1


def check_signed_files(
    release: Release, fetch: Download, shell: release_images.Shell
) -> dict[str, Any]:
    """Check with cosign, as an install would, that the Release workflow signed the release's
    release.json for its tag; return release.json."""
    files = signed_files(release)
    with tempfile.TemporaryDirectory() as folder:
        paths = {name: pathlib.Path(folder) / name for name in (MANIFEST, BUNDLE)}
        for name, path in paths.items():
            path.write_bytes(fetch(str(files[name]["browser_download_url"])))
        return release_images.check_signatures(
            paths[MANIFEST], paths[BUNDLE], str(release["tag_name"]), images=False, shell=shell
        )


def promote(
    api: Api,
    repository: str,
    now: datetime.datetime,
    check: Callable[[Release], dict[str, Any]],
    *,
    dry_run: bool,
) -> int:
    """Promote the pilot's release if it is due; check(release) checks its signed files and
    returns its release.json."""
    release = choose(list_releases(api, repository), now)
    if release is None:
        print("Nothing to promote: the pilot's release is public already, or not 3 days old.")
        return 0
    tag = release["tag_name"]
    try:
        manifest = check(release)
        # The Release workflow checks this too, but from inside the tagged commit's own files.
        if not on_main(api, repository, manifest["commit"]):
            raise release_images.ReleaseError(f"its commit {manifest['commit']} is not on main.")
        # The signed files are attached before the workflow's last job installs the release.
        problem = release_run_problem(api, repository, str(tag), manifest["commit"])
        if problem:
            raise release_images.ReleaseError(
                "the Release workflow's run for it has not finished well, its test install "
                f"included: {problem}. Re-run what failed, or pull the release "
                "(docs/releasing.md)."
            )
    except release_images.ReleaseError as error:
        print(f"error: {tag} stays on the pilot channel: {error}", file=sys.stderr)
        return 1
    if dry_run:
        print(f"Would promote {tag} to the public channel.")
        return 0
    api(
        "PATCH",
        f"/repos/{repository}/releases/{release['id']}",
        {"prerelease": False, "make_latest": "true"},
    )
    print(f"Promoted {tag} to the public channel: a full release, and the latest one.")
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    api: Api | None = None,
    fetch: Download = download,
    shell: release_images.Shell | None = None,
    now: datetime.datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="The pilot and public channels.")
    commands = parser.add_subparsers(dest="command", required=True)
    promote_parser = commands.add_parser(
        "promote", help="move the pilot's release to the public channel, once it is due"
    )
    promote_parser.add_argument("--dry-run", action="store_true", help="check, but change nothing")
    replaced_parser = commands.add_parser(
        "replaced", help="print the older pre-releases that a release replaces"
    )
    replaced_parser.add_argument("tag")
    args = parser.parse_args(argv)
    repository = os.environ["GITHUB_REPOSITORY"]
    if api is None:
        api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        api = github_api(api_url, os.environ["GH_TOKEN"])
    if args.command == "replaced":
        try:
            tags = replaced(list_releases(api, repository), args.tag)
        except release_images.ReleaseError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        for tag in tags:
            print(tag)
        return 0
    runner = shell or release_images.Shell()
    return promote(
        api,
        repository,
        now or datetime.datetime.now(datetime.UTC),
        lambda release: check_signed_files(release, fetch, runner),
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    sys.exit(main())
