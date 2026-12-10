"""Move a release from the pilot channel to the public channel after 3 days (docs/releasing.md).

A new release is a GitHub pre-release: the pilot channel, which the pilot install follows. The
Promote workflow runs this daily. Once the newest pre-release has been out for 3 days, and
nobody has pulled it by deleting it, it becomes a full release and the latest one: the public
channel. Only a release that the Release workflow finished, with a signed release.json, is
promoted, and promotion never goes back to a version older than the current public release.

Needs GITHUB_REPOSITORY and a token in GH_TOKEN that may edit releases (contents: write).
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from typing import Any

PILOT_PERIOD = datetime.timedelta(days=3)
SIGNED_FILES = frozenset({"release.json", "release.json.sigstore.json"})
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
PAGE_SIZE = 100

Release = Mapping[str, Any]
Version = tuple[int, int, int]
# method, path and JSON body (or None) to the decoded JSON answer.
Api = Callable[[str, str, Mapping[str, object] | None], Any]


def version(release: Release) -> Version | None:
    tag = release.get("tag_name")
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def published(release: Release) -> datetime.datetime | None:
    value = release.get("published_at")
    return datetime.datetime.fromisoformat(value) if isinstance(value, str) else None


def signed(release: Release) -> bool:
    assets = release.get("assets")
    names = {
        asset.get("name")
        for asset in (assets if isinstance(assets, list) else [])
        if isinstance(asset, Mapping)
    }
    return SIGNED_FILES <= names


def choose(releases: Sequence[Release], now: datetime.datetime) -> Release | None:
    """The pre-release to promote now, if there is one."""
    public = [
        found
        for release in releases
        if not release.get("draft")
        and not release.get("prerelease")
        and (found := version(release)) is not None
    ]
    ready: list[tuple[Version, Release]] = []
    for release in releases:
        found, when = version(release), published(release)
        if (
            found is not None
            and when is not None
            and release.get("prerelease")
            and not release.get("draft")
            and signed(release)
            and when <= now - PILOT_PERIOD
        ):
            ready.append((found, release))
    if not ready:
        return None
    newest, release = max(ready, key=lambda pair: pair[0])
    if public and newest <= max(public):
        return None
    return release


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


def main(
    argv: Sequence[str] | None = None,
    *,
    api: Api | None = None,
    now: datetime.datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Promote a release to the public channel.")
    parser.add_argument("--dry-run", action="store_true", help="say what would happen, only")
    args = parser.parse_args(argv)
    repository = os.environ["GITHUB_REPOSITORY"]
    if api is None:
        api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        api = github_api(api_url, os.environ["GH_TOKEN"])
    release = choose(list_releases(api, repository), now or datetime.datetime.now(datetime.UTC))
    if release is None:
        print(
            "Nothing to promote: no signed pre-release newer than the public release is 3 days old."
        )
        return 0
    tag = release["tag_name"]
    if args.dry_run:
        print(f"Would promote {tag} to the public channel.")
        return 0
    api(
        "PATCH",
        f"/repos/{repository}/releases/{release['id']}",
        {"prerelease": False, "make_latest": "true"},
    )
    print(f"Promoted {tag} to the public channel: a full release, and the latest one.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
