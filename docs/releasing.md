# Releases

How LibreEkklesia is released, how a release reaches installs, and how anyone can check one. The rules behind it are in `stack-decisions.md`: dependency rules 4 and 5 (section 2), the update guardrails (section 8) and section 10. Task P0-12 built it.

A release is:

- two container images in the GitHub container registry, `ghcr.io/asanderson/libreekklesia-web` (Django, Gunicorn and the task worker) and `ghcr.io/asanderson/libreekklesia-caddy` (Caddy with the browser app), for x86-64 Linux;
- `release.json`, which names the release's version, commit and source, its images by digest and the hashes of its bills of materials, attached to the GitHub release with its Sigstore signature bundle, `release.json.sigstore.json`;
- three bills of materials in SPDX JSON, also attached: `web.spdx.json`, `caddy.spdx.json` and `browser-app.spdx.json` (the browser app's packages, which the Caddy image carries bundled into one script).

## Versions

Semantic versioning from 0.1.0 (owner, 10 December 2026). Versions stay at 0.x through the pilot; 1.0.0 comes when other churches can install LibreEkklesia. From then on a major version marks a change an admin must act on. Tags are `v` and the version, such as `v0.1.0`, with no suffix: channels, not version names, say how far a release has been tried.

## Cut a release

The owner cuts every release. The tag ruleset (below) lets nobody else create a `v` tag.

1. Make sure everything for the release is merged into `main` and its checks are green.
2. On GitHub, open Releases and choose "Draft a new release". Create a new tag such as `v0.1.0` on `main`, add a title and notes, and publish.
3. The Release workflow runs for about a quarter of an hour. It checks that the tag points into `main`, builds the images twice and compares them, pushes them, signs them, makes the release a pre-release (the pilot channel) and attaches `release.json`, its signature and the bills of materials.

If the workflow fails, installs see nothing, because they act only on releases with a signed `release.json`. Re-run it for a passing fault, such as a network error. Otherwise fix the cause on `main` and release the next patch version: a release always runs the workflow from its own tagged commit.

## Channels

- **Pilot:** the newest release, pre-release or not, that has a signed `release.json`. The pilot install follows it.
- **Public:** the release GitHub marks as latest. Every other install follows it.

A new release starts as a pre-release. The Promote workflow runs daily: once the newest signed pre-release has been out for 3 days, and is newer than the current public release, it becomes a full release and the latest one. Promotion never goes back to an older version.

- **Pull a release:** delete it on GitHub (Releases, the release, Delete) before it is promoted. Its images stay in the registry, but no install looks for them. The pilot may already run it: release a fixed version.
- **Rush a release,** such as an urgent security fix: once the Release workflow has finished, edit the release, untick "Set as a pre-release" and tick "Set as the latest release".

Keep GitHub's immutable releases setting off: the workflow attaches its files after the release is published.

## What the pipeline guarantees

- **Reproducible images.** Every pull request builds both images twice, on separate runners, and the "Reproducible images" check fails unless the digests agree. The builds run in the BuildKit pinned in `.github/release/buildkit.Dockerfile`. Every timestamp in the images comes from the commit (`SOURCE_DATE_EPOCH`), and no provenance attestation, which records when a build ran, is added. A release publishes its first build's images only after checking them against its second build.
- **Isolation.** The build jobs can only read the repository. The one job that may write (`Sign and publish`: push packages, sign through Sigstore, edit the release) runs only for a published release, builds nothing and runs no dependency's code. No job holds a long-lived secret: the registry and GitHub accept the workflow's own short-lived token, and Sigstore its OIDC token.
- **Signatures.** cosign signs each image by digest and `release.json` without stored keys. Each signature's certificate names the workflow file and the tag it ran for, and Sigstore's public transparency log records it. Before attaching anything, the workflow checks the signatures exactly as an install would.

## Check a release

Anyone can check a release with cosign, curl and jq. For `v0.1.0`:

```sh
TAG=v0.1.0
BASE=https://github.com/asanderson/LibreEkklesia/releases/download/$TAG
for file in release.json release.json.sigstore.json web.spdx.json caddy.spdx.json browser-app.spdx.json; do
  curl --fail --location --remote-name "$BASE/$file"
done
IDENTITY=(
  --certificate-identity "https://github.com/asanderson/LibreEkklesia/.github/workflows/release.yml@refs/tags/$TAG"
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
  --certificate-github-workflow-trigger release
)
cosign verify-blob "${IDENTITY[@]}" --bundle release.json.sigstore.json release.json
jq -e --arg tag "$TAG" '.tag == $tag' release.json
for ref in $(jq -r '.images[]' release.json); do cosign verify "${IDENTITY[@]}" "$ref" > /dev/null; done
jq -r '.sboms | to_entries[] | "\(.value | ltrimstr("sha256:"))  \(.key)"' release.json | sha256sum --check
```

Every command must succeed. The `jq -e` line matters: the signature ties `release.json` to its tag, so a `release.json` copied from an older release fails it.

To rebuild a release's images and compare them with `release.json`, on an x86-64 machine with Docker and buildx:

```sh
git checkout v0.1.0
python3 tools/release_images.py build --out /tmp/images --version 0.1.0 \
  --source-url https://github.com/asanderson/LibreEkklesia/tree/v0.1.0
```

The digests it prints should match the ones in `release.json`. If they don't, please report it through `SECURITY.md`.

## How an install takes a release

The updater (P0-14) follows these steps:

1. Find the channel's release: for the public channel, GitHub's latest release (`GET /repos/asanderson/LibreEkklesia/releases/latest`); for the pilot, the newest release with a `v` tag and both `release.json` files.
2. Download `release.json` and `release.json.sigstore.json`, check the signature with the identity above for that release's tag, and check that `release.json` names the same tag.
3. Refuse a version that isn't newer than the installed one. Only the updater's own rollback goes back.
4. Pull each image by the digest in `release.json`, and check its signature with the same identity before using it.

## One-time settings (owner)

- **Tag ruleset:** in the repository's settings, Rules, Rulesets, add a tag ruleset for `refs/tags/v*` that restricts creations, updates and deletions, with Repository admin as the only bypass. Then only the owner can create a release tag, or move or delete one.
- **Required check:** add "Reproducible images" to the `main` ruleset's required checks.
- **Package visibility:** after the first release, open each package (`libreekklesia-web`, `libreekklesia-caddy`) and check that it is public, so installs can pull without signing in. The workflow warns when one isn't.
- **Scheduled runs:** GitHub turns off scheduled workflows in a repository without activity for 60 days. If the Promote workflow is off, turn it back on in the Actions tab.

## Maintaining the pipeline

- The BuildKit pin is updated by Dependabot. A newer BuildKit may give different digests for commits from then on, never for earlier ones.
- cosign's version and hash sit in `.github/actions/cosign/action.yml`, and Trivy's image in `.github/scans/scanners.Dockerfile`. The Release workflow and the image scan share both.
- When "Reproducible images" fails, something in an image depends on when or where it was built. Find what differs between the two builds' archives, such as a file's time, an order or a generated value, and make it come from the commit instead.
