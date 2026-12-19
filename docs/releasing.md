# Releases

How LibreEkklesia is released, how a release reaches installs, and how anyone can check one. The rules behind it are in `stack-decisions.md`: dependency rules 4 and 5 (section 2), the update guardrails (section 8) and section 10. Task P0-12 built it.

A release is:

- two container images in the GitHub container registry, `ghcr.io/asanderson/libreekklesia-web` (Django, Gunicorn and the task worker) and `ghcr.io/asanderson/libreekklesia-caddy` (Caddy with the browser app), for x86-64 Linux;
- `release.json`, which names the release's version, tag, commit and source, its images by digest and the hashes of its bills of materials and of its install kit, attached to the GitHub release with its Sigstore signature bundle, `release.json.sigstore.json`;
- three bills of materials in SPDX JSON, also attached: `web.spdx.json`, `caddy.spdx.json` and `browser-app.spdx.json` (the browser app's packages, which the Caddy image carries bundled into one script).
- the install kit, also attached: `install.py`, `uninstall.py` and `compose.yaml`, which put the release on a server and take it off again ([`installation.md`](installation.md)). An installer takes these files only after it has checked the signature on `release.json`. The first copy of `install.py` on a new server comes from the repository at the release's tag instead: an attached file can be replaced by anyone who may edit the release, and a tag cannot.

## Versions

Semantic versioning from 0.1.0 (owner, 10 December 2026). Versions stay at 0.x through the pilot; 1.0.0 comes when other churches can install LibreEkklesia. From then on a major version marks a change an admin must act on. Tags are `v` and the version, such as `v0.1.0`, with no suffix. A version is never used twice, not even for a pulled release.

## Release tags

A release tag is what gets images signed for every install, and it is where a new server gets its installer from, so only the owner can create, move or delete one (owner, 10 December 2026). Agent sessions act on GitHub as the owner, so being the repository's admin is not enough: the tag ruleset lets only the release key through, a deploy key kept on the owner's computer. Agents never create, move or delete tags or releases.

## Cut a release

1. Make sure everything for the release is merged into `main` and its checks are green, and read what changed since the last release: everything on `main` goes out.
2. Tag the commit and push the tag with the release key (setup below):

   ```bash
   git fetch origin
   git tag v0.1.0 origin/main
   git push release v0.1.0
   ```

3. On GitHub, open Releases, choose "Draft a new release", pick the existing tag `v0.1.0`, add a title and notes, tick "Set as a pre-release", and publish. Never publish a draft release you didn't write.
4. The Release workflow runs for about a quarter of an hour. It makes the release a pre-release, checks that the tag points into `main`, builds the images twice and compares them, pushes and signs them, checks the signatures as an install would, attaches `release.json`, its signature, the bills of materials and the install kit, and marks the pre-releases it replaces. Last, it installs the release on a fresh runner, with the installer fetched as an operator fetches it, and removes it again.

If the workflow fails, installs see nothing, because they act only on releases with a signed `release.json`. Re-run it for a passing fault, such as a network error. Otherwise pull the release (below), fix the cause on `main` and release the next patch version: a release always runs the workflow from its own tagged commit.

The last job, "Install the release", runs after the files are attached. If it is the one that fails, the pilot can already see the release: pull it, unless the fault is plainly the runner's and a re-run of the job passes. Until the whole run has passed, the Promote workflow leaves the release on the pilot channel.

The first release stops at "Check that installs can pull the images without signing in": the registry creates both packages as private. Open each package (`libreekklesia-web`, `libreekklesia-caddy`) from the repository's Packages list, make it public in its settings, then re-run the failed job.

## Channels

- **Pilot:** the newest release with a signed `release.json`. The pilot install follows it.
- **Public:** the release GitHub marks as latest. Every other install follows it.

The Promote workflow runs daily. Once the pilot's release has carried its signed files for 3 days and is still a pre-release, it checks the signature on `release.json`, that its commit is on `main` and that the Release workflow's run for it finished well, its test install included, and makes the release a full release and the latest one. Only the pilot's newest release goes public (owner, 10 December 2026): when a release's files are attached, the Release workflow marks every older pre-release with a `superseded.json` file, and a marked release never goes public. So releases less than 3 days apart hold the public channel back. A re-run of the Release workflow attaches the files again and restarts the 3 days.

- **Pull a release** before it goes public: delete the release on GitHub (Releases, the release, Delete), then its tag with the release key (`git push release --delete v0.1.0`, and `git tag -d v0.1.0` locally). Both go, because anyone who can edit releases could otherwise publish the tag again. The release it replaced stays marked, so the public channel waits for the next release. The pilot may already run the pulled version, so release a fixed one with the next number.
- **Rush a release,** such as an urgent security fix: once the Release workflow has finished, edit the release, untick "Set as a pre-release" and tick "Set as the latest release".

Keep GitHub's immutable releases setting off: the workflow attaches its files after the release is published.

## What the pipeline guarantees, and what it doesn't

- **Reproducible images.** Every pull request builds both images twice, on separate runners one after the other, and the "Reproducible images" check fails unless the digests agree. The builds use the committed files of HEAD, the BuildKit pinned in `.github/release/buildkit.Dockerfile`, timestamps from the commit (`SOURCE_DATE_EPOCH`) and no provenance attestation, which records when a build ran. A release publishes its first build's images only after checking them against its second build.
- **Isolation.** The build jobs can only read the repository, and the browser app's build runs without network. Two jobs may write, and only for a published release: one makes the release a pre-release, and `Sign and publish` pushes packages, signs through Sigstore, attaches files and marks the pre-releases the release replaces. Neither builds anything or runs a dependency's code. No job holds a long-lived secret: the registry and GitHub accept the workflow's own short-lived token, and Sigstore its OIDC token.
- **Signatures.** cosign signs each image by digest and `release.json` without stored keys. Each signature's certificate names the workflow file, the repository, the tag and the commit it ran for, and Sigstore's public transparency log records it.
- **Installable.** Every release is installed by its own Release run: the installer is downloaded from the repository at the release's tag, as the guide tells operators to, compared byte for byte with the file of the commit the run was started for, run on Ubuntu 24.04, run a second time over itself from the copy the install left, and removed with the uninstaller, first keeping the data and then deleting it. The runner has Docker already, so installing Docker from Ubuntu's packages is the one step this does not cover. Before a release exists, every pull request rehearses the same steps with images built from its commit (`deploy/rehearsal.py`, in the Bundle workflow), apart from the signature checks and the pull of the images by digest, which need a release.
- **Limits.** A compromised dependency would run the same way in both builds, so their digests would still agree: pins, hashes and the 7-day delay are the defence there. Both builds also share GitHub's runners and the pinned BuildKit; a rebuild on another machine (below) is the check against those. The registry's version tags, such as `:0.1.0`, can be moved by any workflow in this repository that asks to write packages, so installs and checks always pull by the digests in `release.json`.

## Check a release

Anyone can check a release with bash, cosign 3 or newer, curl and jq. The pipeline signs with cosign 3, and older versions may not find its image signatures. For `v0.1.0`:

```bash
set -euo pipefail
TAG=v0.1.0
BASE=https://github.com/asanderson/LibreEkklesia/releases/download/$TAG
for file in release.json release.json.sigstore.json web.spdx.json caddy.spdx.json browser-app.spdx.json compose.yaml install.py uninstall.py; do
  curl --fail --location --remote-name "$BASE/$file"
done
IDENTITY=(
  --certificate-identity "https://github.com/asanderson/LibreEkklesia/.github/workflows/release.yml@refs/tags/$TAG"
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
  --certificate-github-workflow-trigger release
  --certificate-github-workflow-repository asanderson/LibreEkklesia
  --certificate-github-workflow-ref "refs/tags/$TAG"
  --certificate-github-workflow-sha "$(jq -r .commit release.json)"
)
cosign verify-blob "${IDENTITY[@]}" --bundle release.json.sigstore.json release.json
jq -e --arg tag "$TAG" '.tag == $tag and .version == ($tag | ltrimstr("v"))' release.json
refs=$(jq -r '.images[]' release.json)
for ref in $refs; do
  cosign verify "${IDENTITY[@]}" "$ref" > /dev/null
done
jq -r '.sboms + .files | to_entries[] | "\(.value | ltrimstr("sha256:"))  \(.key)"' release.json | sha256sum --check
```

The script stops at the first check that fails. The `jq -e` line matters: the signature ties `release.json` to its tag, so a `release.json` copied from another release fails there.

To rebuild a release's images and compare them with `release.json`, on an x86-64 machine with git, Python 3.12 or newer, and Docker with buildx, which can reach the places the builds take their pinned parts from: Docker Hub, PyPI, npm's registry, Go's module proxy and `snapshot.debian.org`:

```bash
git clone https://github.com/asanderson/LibreEkklesia.git && cd LibreEkklesia
git checkout v0.1.0
python3 tools/release_images.py build --out /tmp/images --version 0.1.0
```

The build uses the committed files of the tag, so local changes, line-end settings and the umask make no difference. The digests it prints should match the ones in `release.json`. If they don't, please report it through `SECURITY.md`.

## How an install takes a release

What the installer (`deploy/install.py`) does today, in steps 1 to 4, and what P0-14's updater builds on. GitHub's release flags are unsigned hints: anyone who can edit releases can change them, so every decision rests on what the signatures prove.

1. Find the candidate: for the pilot, the highest version whose signed files verify; for the public channel, GitHub's latest release (`GET /repos/asanderson/LibreEkklesia/releases/latest`), verified the same way. P0-14 decides whether the public channel also requires `release.json`'s time in the transparency log to be 3 days old.
2. Check `release.json`'s signature with every option in the check above: workflow, issuer, trigger, repository, the release's tag as ref, and `release.json`'s own commit. Check that `release.json` names that tag and its version.
3. Refuse a version older than the installed one. The same version may be installed again, which is how a setting such as the site's address is changed. Only the updater's own rollback goes back.
4. Check the kit's files against their hashes in `release.json`, and each image's signature with the same options, before using any of them. Nothing on the server changes until every check has passed. Then pull each image by the digest in `release.json`.
5. Tell the admin when no newer verified release has appeared for weeks: a deleted or altered release must not stop security updates without anyone noticing.

## One-time setup (owner)

1. **Release key.** On your computer (in Git Bash on Windows), make a key with a passphrase: `ssh-keygen -t ed25519 -f ~/.ssh/libreekklesia-release -C "LibreEkklesia releases"`. In the repository's settings, Deploy keys, add the contents of `~/.ssh/libreekklesia-release.pub` with "Allow write access" ticked. Then add this to `~/.ssh/config`:

   ```
   Host libreekklesia-release
     HostName github.com
     User git
     IdentityFile ~/.ssh/libreekklesia-release
     IdentitiesOnly yes
   ```

   and, in your clone, `git remote add release libreekklesia-release:asanderson/LibreEkklesia.git`. Keep it the repository's only deploy key with write access, since the ruleset lets every such key through, and don't add it to an SSH agent, which on Windows keeps keys across restarts. A key on a hardware security key (`ssh-keygen -t ed25519-sk`, a touch per push) is stronger, if GitHub accepts it as a deploy key.
2. **Tag ruleset.** In the repository's settings, Rules, Rulesets, add a tag ruleset named "Release tags": enforcement Active, target tags matching `v*`, rules "Restrict creations", "Restrict updates" and "Restrict deletions", and "Deploy keys" as the only entry in the bypass list. Then try to publish a release with a new tag from GitHub's form: it must be refused. Also check that `git ls-remote --tags origin 'v*'` prints nothing: a `v` tag made before the ruleset could still get a release.
3. **Required checks.** Add "Reproducible images" and "Installer rehearsal" to the `main` ruleset's required checks.
4. **Scheduled runs.** GitHub turns off scheduled workflows in a repository without activity for 60 days. If the Promote workflow is off, turn it back on in the Actions tab.

## Maintaining the pipeline

- The BuildKit pin is updated by Dependabot. A newer BuildKit may give different digests for commits from then on, never for earlier ones.
- cosign's version and hash sit in `.github/actions/cosign/action.yml`, and Trivy's image in `.github/scans/scanners.Dockerfile`. The Release workflow, the Promote workflow and the image scan share them. The installer pins the same cosign in `deploy/install.py`; `tools/check_pins.py` fails when the two differ.
- `tools/release_images.py` holds the signing identity that the workflows check. Its tests check that the check above uses every option, and that no other workflow can call the Release workflow.
- When the image scan fails on an advisory with a fix, fix it; none is set aside (`stack-decisions.md`, section 2). The web image takes Debian's fixes when the snapshot time in `deploy/web.Dockerfile` moves forward, together with the hashes of the snapshot's three InRelease files: `curl --fail --location --silent --output InRelease https://snapshot.debian.org/archive/debian/<time>/dists/trixie/InRelease && sha256sum InRelease`, and the same for `debian/<time>/dists/trixie-updates` and `debian-security/<time>/dists/trixie-security`. Caddy takes a fixed module with `go get <module>@<version>` and `go mod tidy` in `deploy/caddy`, and a fixed Go with a newer Go image in `deploy/caddy.Dockerfile`. A fixed Python image, Caddy release or Go image also comes as a Dependabot update.
- When "Reproducible images" fails, something in an image depends on when or where it was built. Find what differs between the two builds' archives, such as a file's time, an order or a generated value, and make it come from the commit instead.
- Sigstore's transparency log is public: the owner can watch it for signatures made with this workflow's identity, to spot a release that shouldn't exist.
