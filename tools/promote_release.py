"""Move the pilot's release to the public channel once it has been there 3 days (docs/releasing.md).

The Promote workflow runs this daily. The pilot follows the newest release that carries a signed
release.json; a new release is a GitHub pre-release. Once that newest release has carried its
signed files for 3 days and nobody has pulled it, this checks the signature on its release.json
with cosign and makes it a full release and the latest one: the public channel.

Only the pilot's newest release goes public. A pre-release that a newer one replaced before its
3 days were up never does, and a public release is never replaced by an older version.

Needs GITHUB_REPOSITORY, a token in GH_TOKEN that may edit releases (contents: write) and cosign.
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
    pre-release and has been the pilot's for 3 days."""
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
    if not newest.get("prerelease") or since is None or since > now - PILOT_PERIOD:
        return None
    return newest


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


def check_signed_files(release: Release, fetch: Download, shell: release_images.Shell) -> None:
    """Check with cosign, as an install would, that the Release workflow signed the release's
    release.json for its tag."""
    files = signed_files(release)
    with tempfile.TemporaryDirectory() as folder:
        paths = {name: pathlib.Path(folder) / name for name in (MANIFEST, BUNDLE)}
        for name, path in paths.items():
            path.write_bytes(fetch(str(files[name]["browser_download_url"])))
        release_images.check_signatures(
            paths[MANIFEST], paths[BUNDLE], str(release["tag_name"]), images=False, shell=shell
        )


def main(
    argv: Sequence[str] | None = None,
    *,
    api: Api | None = None,
    fetch: Download = download,
    shell: release_images.Shell | None = None,
    now: datetime.datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Promote the pilot's release to the public channel."
    )
    parser.add_argument("--dry-run", action="store_true", help="check, but change nothing")
    args = parser.parse_args(argv)
    repository = os.environ["GITHUB_REPOSITORY"]
    if api is None:
        api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        api = github_api(api_url, os.environ["GH_TOKEN"])
    release = choose(list_releases(api, repository), now or datetime.datetime.now(datetime.UTC))
    if release is None:
        print("Nothing to promote: the pilot's release is public already, or not 3 days old.")
        return 0
    tag = release["tag_name"]
    try:
        check_signed_files(release, fetch, shell or release_images.Shell())
    except release_images.ReleaseError as error:
        print(f"error: {tag} stays on the pilot channel: {error}", file=sys.stderr)
        return 1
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
