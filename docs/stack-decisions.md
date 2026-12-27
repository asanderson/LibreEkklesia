# LibreEkklesia — technology stack decisions

**Status:** signed off by the owner on 23 November 2026, at the close of the stack interview. Sections 1 to 10 record the owner's answers. Section 11 records six defaults Claude proposed and the owner accepted, with search changed by the owner.

Companion to `scope-decisions.md` (principles, scope, security rules), `feature-catalog.md` and `plan.md` (delivery phases). Principle and rule numbers below refer to the scope document. If the two documents disagree, the scope document wins.

Source of truth: the `docs/` folder of https://github.com/asanderson/LibreEkklesia. Copies elsewhere, such as the claude.ai project, may lag behind.

## Summary

| Layer | Decision |
|---|---|
| Shape | API backend plus a single-page app for the member portal and staff admin. Public site is static HTML generated at publish time. |
| Backend | Django 6.1 now, 6.2 at its release, with Django Ninja for the REST API |
| Sign-in | django-allauth in headless mode. Members: emailed one-time code. Staff: passkey or authenticator code. |
| Database | SQLite, one file per church, code kept portable to PostgreSQL |
| Hosting model | One isolated instance per church |
| Browser app | Vue 3 with a fixed eight-item allowlist, no server rendering |
| Content | Own structured content in the own admin app, Trix for rich text |
| Public site | Django templates write static HTML. No Node in production. |
| Search | Public site: static index written at publish. Portal and admin: SQLite full-text search (FTS5). One search interface in project code. |
| Bundle | Docker Compose: Caddy, Django under Gunicorn, one task worker |
| Updates | Own updater on the host, signed images, snapshot, health check, automatic rollback |
| Backups | restic to an off-server destination chosen in the setup wizard, plus a local copy |
| Code host | GitHub: public repository asanderson/LibreEkklesia, Actions and container registry |

## 1. Architecture

1. **Language.** Any language was acceptable. The stack was chosen against the six guiding principles, not by language preference.
2. **Shape.** An API backend plus a single-page app. The single-page app covers the member portal and the staff admin only.
3. **Public site.** Static pages, generated when content is published. The public files hold no member data and need no session. This is how security rule 2 (public site walled off from member data) is met by structure, not only by permission checks.
4. **Sessions.** Everything is served from one origin. Sessions are cookies that scripts cannot read, with cross-site request protection. No tokens are kept in browser storage. Bearer tokens are reserved for outside API clients, later.
5. **API.** REST with an OpenAPI description. The browser app talks to it through a typed client generated from that description.
6. **Database.** SQLite, one database file per church, on that instance's data volume. Code stays portable to PostgreSQL.
7. **Hosting model.** One isolated instance per church. "Ready for multi-church hosting" is met by isolation (each church has its own containers, database file and backups), not by tenant columns in a shared database.

## 2. Dependency policy

Five rules. They apply to the backend, the browser app, build tools and the release pipeline.

1. The dependency list is short. Every addition needs a written reason.
2. Exact versions are pinned with hashes. New releases wait about 7 days before adoption. Security fixes are the exception.
3. Frontend files are vendored. No package registry is contacted at install time or at runtime.
4. Builds are reproducible, releases are signed, and a bill of materials is published with each release.
5. The release pipeline is isolated and holds no long-lived publish tokens.

**Tools (settled by spike P0-05, 26 November 2026).**

- **Python: uv.** `backend/pyproject.toml` holds version ranges and `backend/uv.lock` pins exact versions with hashes, so the lockfile is the pin. `add-bounds = "minor"` makes `uv add` cap each new range below the next minor version. `exclude-newer = "7 days"` holds back new uploads, and the lockfile keeps that setting relative. `no-build = true` installs wheels only, so no package's build code runs during an install (P0-12 review). uv itself has a minimum version through `required-version` (owner, 29 November 2026), so Dependabot's own, newer uv can update the lockfile. CI and the web image install exactly the version in `deploy/requirements-uv.txt`, from hashes, and `tools/check_pins.py` keeps it at or above the minimum.
- **Browser app: pnpm.** `frontend/package.json` pins exact versions (`saveExact`) and `frontend/pnpm-lock.yaml` adds integrity hashes. `minimumReleaseAge: 10080` (7 days) holds back new releases. pnpm is pinned through `packageManager`, and `onlyBuiltDependencies: []` keeps dependency install scripts off unless a package is allowed by name.
- **Vendored frontend files.** The browser app is built into the release image, so a church's server never contacts a package registry. Build output (`dist/`) is not committed.
- **Security-fix exception.** Python: add the package to `exclude-newer-package` in `backend/pyproject.toml`, with a cutoff just after the fix's upload. Browser app: add it to `minimumReleaseAgeExclude` in `frontend/pnpm-workspace.yaml`. Name the advisory in the pull request, and remove the exception once the release is older than 7 days.
- **Container images.** The Dockerfiles in `deploy/` pin base images by digest, chosen from the history in docker-library's repo-info records at least 7 days old. Inside the builds, uv is installed from hashes (`deploy/requirements-uv.txt`) and Corepack checks pnpm against the hash in `packageManager`. The browser app's build, which runs its packages' own code, gets no network (P0-12 review).
- **Caddy, built from source** (owner, 19 December 2026). The Caddy image builds Caddy itself, the way Caddy's own releases are built (its `.goreleaser.yml`): `deploy/caddy/main.go` is Caddy's `cmd/caddy/main.go`, unchanged, in a module named `caddy`, compiled without cgo, with `-trimpath`, the tags `nobadger`, `nomysql` and `nopgx`, and `-s -w`. `deploy/caddy/go.mod` names Caddy's release and the module versions its release uses, and `go.sum` holds their hashes, which `go` checks on every download; the compile step itself gets no network. The Go toolchain is the official Go image, pinned by digest. A module goes above the version Caddy's release names only for a security fix, by hand, with `go get` and `go mod tidy` in `deploy/caddy`. Dependabot's version updates propose Caddy's own releases, the one direct requirement (`gomod`), and the Go image's (`docker`); its security updates cover every module.
- **Debian's fixes in the web image** (owner, 19 December 2026). The Python image is rebuilt with Debian's security fixes days or weeks after Debian publishes them. The web image's base stage takes every update that `snapshot.debian.org` held at one fixed time, named in `deploy/web.Dockerfile`, so every build installs the same packages, now or later; moving that time forward, by hand, takes later fixes. The hashes of the snapshot's three InRelease files, which sign every package list, pin what it answers, and a failed download stops the build instead of skipping updates. A build, and the rebuild of a release, then needs `snapshot.debian.org`.
- **Dependabot.** `.github/dependabot.yml` proposes version updates once a release is 7 days old (the cooldown), and every update must pass the required checks. Security updates skip the cooldown for npm and the backend. A backend fix younger than 7 days still needs an `exclude-newer-package` entry by hand, because uv applies `exclude-newer` to Dependabot too. Docker has no security updates: refreshed base images arrive as version updates after the cooldown, and so do the CI scanners' images (`.github/scans/scanners.Dockerfile`). Dependabot's npm security updates resolve with pnpm's release-age setting off, so check the ages of what such an update adds before merging it. CodeQL's two actions, `init` and `analyze`, move together in one group, since CodeQL refuses to run two releases at once. Actions, pinned by commit, get no security updates either: a fix arrives as a version update, after the cooldown.
- **Advisories with no fix yet.** When an advisory blocks every pull request and no fixed release exists, ignore that advisory by its ID, with a reason and an end date (pip-audit's `--ignore-vuln` in `.github/workflows/audit.yml`, pnpm's `auditConfig.ignoreGhsas`). Never remove the required check instead. The image scan skips advisories that have no fixed release on its own (owner, 8 December 2026): base images carry many that Debian never fixes or rates minor.
- **Advisories with a fix** (owner, 19 December 2026). None is set aside. Every HIGH or CRITICAL advisory that the image scan finds with a fixed release is fixed, by upgrading or patching, even when no base image or upstream release carries the fix yet: Debian's fixes come from the snapshot, Go's and the modules' through Caddy's own build (both above). `.github/scans/trivyignore.yaml`, which set such advisories aside until a dated end, is gone.
- **Check.** `tools/check_release_age.py` takes the newest release younger than 7 days on each side and tries to add it. It passes only when both are refused because of their age, fails when either is accepted, and reports inconclusive when nothing young enough exists.

## 3. Backend

- **Framework.** Django with Django Ninja for the REST API and its OpenAPI description. FastAPI was the owner's first pick. The choice moved to Django to keep the batteries-included rule: sign-in, sessions, migrations, mail, templates and security middleware come from one maintained project.
- **Versions.** Django 6.1 now. Move to 6.2 when it is released (due April 2027). After that, follow Django's yearly releases.
- **Built-in admin.** Django's built-in admin is switched off in production. The staff admin is the project's own Vue app, using the same API as everything else.
- **Background jobs.** Django's Tasks framework. The backend for it is default 1 in section 11.

## 4. Sign-in

- django-allauth in headless mode, which exposes sign-in as an API for the Vue app.
- **Members:** an emailed one-time code. No passwords.
- **Staff and admins:** a passkey, or a second step with an authenticator-app code. One of the two is enforced (security rule 1).

**Refinement of the scope document.** The scope document first said members use a "passwordless email link". The stack interview settled on an emailed one-time code instead. The idea is the same (no password, proof of access to the mailbox); only the delivery differs. The scope document was updated to match on 23 November 2026.

## 5. Browser app (member portal and staff admin)

Selection rule: smallest third-party footprint, with agent familiarity as the tie-break. React was the owner's first pick. The choice moved to Vue after review. Main reason recorded: Vue's router and state library are maintained by the Vue project itself, which keeps the third-party list shorter.

The allowlist. Anything not on it needs a written reason.

1. Vue 3, stable line, in the browser only. No server rendering, no Nuxt, no Vapor mode until it is stable.
2. Vue Router, on the 4.x line while it gets fixes. Version 5 adds a file-based routing build plugin, with its dependencies, that the app does not use.
3. Pinia, only when shared state outgrows plain composables.
4. The generated OpenAPI client: types generated by openapi-typescript from the backend's OpenAPI description, called through openapi-fetch, a typed wrapper over plain `fetch` whose only dependency, openapi-typescript-helpers, holds types (settled by P0-07). No data-fetching library.
5. Native HTML elements first (dialog, popover, details, date input). Reka UI only where native elements fall short, such as a combobox or menu.
6. Forms through Vue's built-in binding and native validation.
7. One translation library: vue-i18n.
8. Build tools: Vite with its official Vue plugin, TypeScript and vue-tsc only. TypeScript stays on 5.9 until vue-tsc and openapi-typescript support TypeScript 7, which drops the JavaScript compiler API they use. While vue-i18n 11's declarations need a type from Vue 3.6, the type check skips every declaration file (`skipLibCheck`), so project files stay `.ts` to remain checked.

Accessibility target is WCAG 2.2 AA (principle 2), checked automatically on every page (section 10).

## 6. Content and public site

- **Content model.** The project's own structured content, edited inside its own admin app: fixed page types, announcements, events and sermons. Version history, scheduling and expiry are plain features of that model, not a separate content management product.
- **Publishing.** Django templates write static HTML at publish time. A theme is a set of templates plus a stylesheet. No Node runs in production. The owner's first pick was pre-rendering with the frontend framework; it was changed to keep Node out of production.
- **Rich text.** Trix in the admin. The server cleans submitted HTML against an allowlist of tags and attributes; the editor is never trusted.
- **Consequence: time-dependent pages.** Upcoming events and expiring announcements (the self-updating rows `CAL-12`, `WEB-05`, `WEB-12`, `WEB-20`) are kept current by regenerating the affected pages from a scheduled job. The site stays static and does not go stale.
- **Implementation note.** A content security policy that allows only the site's own origin enforces security rule 3 (nothing loaded from third parties) on both the static pages and the app.

## 7. Bundle

Docker Compose, with three processes from two images.

1. **Caddy.** Automatic HTTPS. Serves the generated public site and the built admin and portal files. Forwards only API calls to Django.
2. **Django under Gunicorn**, with synchronous workers.
3. **One worker process** for queued and scheduled jobs, from the same image as Django. Exactly one.

**As built (P0-09, 28 November 2026).** `compose.yaml` at the repository root; images from `deploy/web.Dockerfile` (Python 3.13 slim on Debian trixie, running as a non-root user) and `deploy/caddy.Dockerfile` (Caddy on Alpine, with the browser app built in a Node stage). The web container runs the deploy check, SQLite's full-text search included, and the migrations before Gunicorn starts; Gunicorn runs two synchronous workers. The worker takes a lock on the data volume, so a second one refuses to start. Volumes: the database, media and the generated public site, which Caddy mounts read-only, plus Caddy's certificates. Only Caddy publishes ports. Every container runs as a non-root user with a read-only file system, no capabilities and no way to gain privileges. Caddy reads a whole API request body (1 MB at most) before Gunicorn's synchronous workers see it, and cuts off clients that send headers or bodies slowly.

**As changed (19 December 2026).** The Caddy image no longer starts from Caddy's official image (Alpine). It holds only what the web server runs with: Caddy, built by the project from Caddy's source (section 2), its settings, the browser app, and Debian's root certificates and MIME types, taken from the Go image, on `scratch`, the empty image. No shell, package manager or library is left in it, and Caddy still runs as its own user (10002). The web image's base stage takes Debian's updates from a fixed snapshot (section 2).

Podman with its built-in auto-update and rollback was the alternative. The owner chose Docker Compose, and the guardrails in section 8 were adopted to cover what that feature would have provided.

Operator experience stays as locked in the scope document: one copy-paste guide once, then everything in the web admin. Pilot runs on a small cloud server inside the $10 per month ceiling.

## 8. Updates

These seven guardrails implement security rule 4 (automatic security updates) and the signed update channel. All seven were adopted.

1. The updater runs on the host as a systemd timer. The web app never gets access to the Docker socket.
2. The release pipeline signs every image without stored keys (Sigstore) and publishes a signed list of image digests.
3. The updater verifies signature and digest before it applies anything.
4. A database snapshot is taken before the update and a health check runs after it. If the check fails, the updater returns to the previous digest and snapshot on its own.
5. The "Update now" button and the update status in the admin work through a request file, not a privileged API.
6. Staged rollout: the pilot gets each release first. The public channel follows 3 days later unless the release is pulled.
7. The install script turns on the host operating system's automatic security patches.

Guardrails 2 and 6 are built (P0-12, section 10): `releasing.md` describes the release, its channels and how an install checks it. Guardrail 7 and the checks of guardrail 3 are in the installer (P0-15, section 10); applying updates on a timer, with a snapshot and a rollback, is P0-14.

## 9. Backups

Implements security rule 5 (encrypted automatic backups with a restore test from the admin).

- restic, to a destination chosen in the setup wizard: S3-compatible storage or SFTP. A local copy is kept as well.
- The wizard does not finish without an off-server destination. Its cost counts toward the $10 per month ceiling.
- The recovery key is shown once, is printable, and is to be recorded by two people.

## 10. Code host, tests and releases

- **Code host.** GitHub: the public repository https://github.com/asanderson/LibreEkklesia (chosen 25 November 2026), with Actions and the GitHub container registry.
- **Pipeline hardening.** Every Action pinned by commit hash. Least-privilege tokens. No long-lived publish secrets.
- **Releases.** Reproducible builds, images signed through Sigstore without stored keys, a signed digest list and a published bill of materials (dependency rule 4, update guardrails 2 and 3).

Test and scan set. All of it is development-only, pinned, and none of it ships in the product.

| Purpose | Tools |
|---|---|
| Backend tests and checks | pytest with its Django plugin, ruff, strict type checking (mypy with django-stubs) |
| Browser app tests and checks | Vitest, ESLint (with eslint-plugin-vue and typescript-eslint), vue-tsc |
| End-to-end and accessibility | Playwright with axe checks on every page (the WCAG 2.2 AA gate) |
| Dependency audit | pip-audit and npm audit on every change and nightly (the browser app runs `pnpm audit`, which reads npm's advisory data) |
| Static analysis | CodeQL for Python and JavaScript |
| Dynamic scan | ZAP baseline on every change; full active scan per release against a test deployment |
| Image scan | Container image scan, with the scanner itself pinned by digest |

This set is the "automated scans on every change" item of the security review gate in the scope document.

**As built (P0-10, 29 November 2026).** The Checks, Audit and Bundle workflows in `.github/workflows/` run on every pull request and on `main`, and the `main` ruleset requires four of their jobs to pass before a merge: Backend, Browser app, Dependency audit and Compose smoke test. The nightly Release-age delay job is not required. The Audit workflow also runs nightly, together with `tools/check_release_age.py`. Dependabot proposes version updates once a release is 7 days old, and security updates per ecosystem, as section 2 describes (`.github/dependabot.yml`). Every Action is pinned by commit hash, and every workflow's token can only read the repository, with one exception that P0-11 added (below).

**As built (P0-11, 7 December 2026).** Two more workflows run on every pull request, on `main` and weekly. The `main` ruleset requires their Page checks, ZAP baseline and Image scan jobs, and its code scanning rule requires CodeQL's results, with no new alerts of high severity or above.

- **CodeQL** (`codeql.yml`) analyzes the Python and the JavaScript/TypeScript code, and the workflows themselves, with the `security-extended` queries. Its job is the one exception to read-only tokens: it may upload findings to the repository's code scanning alerts (`security-events: write`; owner, 7 December 2026, chosen over GitHub's default setup so the action stays pinned and visible in the repository).
- **Page checks** (`scans.yml`) run Playwright Test (`frontend/e2e/`, `pnpm run e2e`) in the runner's Chrome against the running bundle. A crawl starts at `/` and `/app/` and follows every same-origin link, so a page is checked as soon as a link leads to it; views no link reaches, such as the not-found view, are listed in the tests. Each HTML page gets axe with the WCAG 2.0, 2.1 and 2.2 A and AA rules plus best practices at 1280 and 320 px, and, under the real content security policy, checks for its skip link, reflow at 320 px, policy violations, console errors and requests to other origins. Linked plain-text files, such as the license notices, are fetched but not checked by axe. Pages behind sign-in need a signed-in crawl (`plan.md`, D1-05).
- **ZAP baseline** (`scans.yml`) scans the running bundle passively, twice: starting from the browser app and from the API. Both crawl the whole host. The Ajax spider starts at the site's root, so until D1-09 publishes a site, the job gives the root a one-link page that leads it into the browser app, which it runs in Firefox. Every alert fails the job unless `.github/scans/zap-rules.tsv` sets its rule to INFO or IGNORE, with a reason. A level covers a rule on every address both scans crawl, so headers that matter on some addresses only, such as `no-store` on API responses (#42), are checked by the smoke test. With `-silent`, the baseline skips the run that would update ZAP's add-ons from its live feed, so the rules are the pinned image's plus the beta passive rules from their release file, checked against the hash in ZAP's add-on feed (version and hash in `scans.yml`, updated by hand). The job fails if a beta rule is missing from a scan's output, as it would be if ZAP couldn't load the add-on. ZAP reaches the bundle through Docker's host gateway, not the runner's own network. The job's bundle answers to `libreekklesia.localhost`, because ZAP runs on Java, which sends no server name (SNI) for a host without a dot.
- **Image scan** (`scans.yml`): Trivy (owner, 7 December 2026) scans the saved web and Caddy images and fails on HIGH or CRITICAL advisories that have a fixed release. Since 19 December 2026 none is set aside (section 2). It reads the images from files, runs without capabilities and skips its own update check. The web image no longer carries pip, which never ran there.
- ZAP and Trivy are pinned by digest in `.github/scans/scanners.Dockerfile`, which Dependabot keeps current, and `tools/check_pins.py` fails when any image there or in `deploy/` lacks a digest. Before each image scan, cosign (its release binary, checked against its hash) confirms that Trivy's release workflow, run in Trivy's own repository for that version's tag, signed the pinned digest. Trivy's own GitHub Action is not used (section 14, supply-chain incidents). cosign's version and hash sit in `.github/actions/cosign/action.yml` (moved there from `scans.yml` by P0-12), out of Dependabot's sight: update both by hand from the release's `cosign_checksums.txt`.

**As built (P0-12, 10 December 2026).** The Release and Promote workflows (`release.yml`, `promote.yml`). `releasing.md` explains them for the owner and for anyone checking a release.

- **Reproducible images.** `tools/release_images.py` builds both images from the committed files of HEAD, exported so that the umask, line-end settings and untracked files make no difference, in the BuildKit pinned by digest in `.github/release/buildkit.Dockerfile`, which Dependabot keeps current. Every timestamp in the images comes from the commit (`SOURCE_DATE_EPOCH`, rewritten into every new file), and no provenance attestation is added, since it records when the build ran. The images write their users straight into `/etc/passwd` and `/etc/group`, because `useradd` and `adduser` record the day of the build. Every pull request builds both images twice, on separate runners one after the other, and the "Reproducible images" job fails unless the digests agree.
- **Bills of materials.** SPDX JSON from the pinned, signature-checked Trivy: one per image, and one for the browser app's packages, which the Caddy image carries bundled into one script.
- **Release tags** (owner, 10 December 2026). Only a deploy key kept on the owner's computer may create, move or delete `v` tags (a tag ruleset), because agent sessions act on GitHub as the owner. Pulling a release deletes its tag too, and a version is never used twice.
- **Publication.** When the owner publishes a GitHub release whose tag points into `main`, one job makes it a pre-release at once. Another pushes the first build's images to the GitHub container registry by digest, after checking them against the second build's digests; signs them and `release.json` (version, tag, commit, the images by digest and the bills of materials' hashes) with cosign, without stored keys; checks the signatures as an install would, with the workflow, repository, tag and commit; checks that the images can be pulled without signing in; and only then attaches `release.json`, its Sigstore bundle and the bills of materials. The browser app's source link names the commit. The images are for x86-64 only.
- **Channels** (section 8, guardrail 6; owner, 10 December 2026). GitHub's release flags: the pilot follows the newest release with a signed `release.json`, a pre-release at first. Once it has carried its signed files for 3 days, the Promote workflow checks the signature on its `release.json` and that its commit is on `main`, and makes it a full release and the latest one, the public channel. Only the pilot's newest release goes public: the Release workflow marks the pre-releases a new release replaces (`superseded.json`), and a marked release never goes public, not even after the newer one is pulled.
- **Token exceptions** (owner, 10 December 2026, with the channels). The job that marks a new release as a pre-release and the Promote job may write contents; the publishing job may write contents, packages and id-token. They run only for a published release or on the daily schedule, and none of them builds anything or runs a dependency's code; the jobs that build can only read. No job holds a long-lived secret.
- cosign's install and Trivy's signature check are local composite actions in `.github/actions/`, which the image scan, the release and the promotion share.

**As built (P0-15, 10 December 2026).** The first installer, ahead of D1-25 at the owner's request. `installation.md` and `administration.md` are its guides.

- **Supported server** (owner, 10 December 2026; settles spike P0-13 d): Ubuntu 24.04 LTS on x86-64, and nothing else. It is the system the CI runners use, so every release is test-installed where churches run it. Docker and Docker Compose come from Ubuntu's own archive (`docker.io`, `docker-compose-v2`); no other package source is added to a server.
- **Scripts** (owner, 10 December 2026): `deploy/install.py` and `deploy/uninstall.py`, Python with the standard library only, for the Python that Ubuntu ships (3.12). Each asks its questions, or with `--yes` asks nothing and uses options and defaults. They are tested like the tools: unit tests against a faked server, strict types and lint.
- **Install kit** (owner, 10 December 2026): every release carries `install.py`, `uninstall.py` and `compose.yaml`, with their hashes in the signed `release.json`. `compose.yaml` is the one bundle definition for development, CI and servers: it takes the two image names from the environment, and the installer sets them to the release's digests.
- **What the installer does.** It checks the release as `releasing.md` describes, with a cosign pinned by hash (the same pin as the workflows; `tools/check_pins.py` keeps them equal), before it touches a running install. It turns on Ubuntu's automatic security updates (update guardrail 7), keeps an earlier install's secret key and settings, refuses an older version than the one installed, and records a release as installed only once it has started. Everything lives in `/opt/libreekklesia` and in Docker volumes.
- **Proposed by the builder, for the owner to confirm with the pull request:** automatic restarts when an update needs one are on by default, at 03:00 server time, and can be turned off (`--no-auto-reboot`); the uninstaller keeps the church's data unless told otherwise, and deleting it takes the typed word DELETE when it asks.
- **Tests on real machines.** The Release workflow installs each release from its own kit on a fresh runner, installs it again over itself and uninstalls it. The Bundle workflow runs the administration guide's marked commands, a backup and a restore among them, against the running bundle (`tools/doc_commands.py`).

**Changed after review (15 December 2026).** #53 was merged before its security and code reviews had reported. Both then asked for changes (#58), and the installer became stricter:

- **Check first, change after.** Every signature and hash is checked before the server's packages, settings or containers change. After a failed check a first install removes the folder it made, and a running install is as it was; all that can stay is cosign's own cache in root's home folder and, in an existing install, a newer copy of cosign. `release.json` counts only once its signature has been checked; before that, the installer takes nothing from it but the commit, which only narrows which signature cosign accepts.
- **Where the first installer comes from.** A new server downloads `install.py` from the repository at the release's tag, which only the owner's release key can make or move. It no longer comes from the files attached to the release, which anyone who may edit a release can replace. The Release workflow's test install fetches it the same way and compares it with the file of its own commit before it runs it as root. Later runs use the copy in `/opt/libreekklesia`, which the installer checked against the signed `release.json`. The install kit stays as the owner chose it.
- **The scripts protect themselves.** They are run with `python3 -I`, and drop their own folder from Python's module search path when started without it. `/opt/libreekklesia` must be root's alone, with everything in it and every folder above it, and may hold nothing but files and folders, so that no link leads elsewhere. The copy of cosign that runs is always a new file, whose hash was taken as it was written, and what the installer writes there is root's alone from its first moment, to read as well as to change: it sets its own umask, makes each file for root alone under another name and moves it into place once it is whole, and takes off its folder any permissions that the folder above hands down (a default ACL), which would outrank the umask. Only apt's settings file is for every user to read, as apt needs. Every command gets a small, fixed environment, the same however the script was started: root's home, Ubuntu's search path for sudo, and of the caller's own settings only the language, the terminal and a proxy. So nothing in the caller's environment outranks the checked files or picks another `docker`, and Compose is told its two files by name. Downloads have a size and a time limit. Once the checks have passed, the uninstaller is put in place before anything else changes, so that an install that fails later can be taken off again.
- **Kept with the data:** `release.json` and its signature stay when an uninstall keeps the data, so a later install still refuses an older version.
- **Promotion.** The Promote workflow makes a release public only when the Release workflow's run for it finished well, the test install included.
- **Rehearsal.** Every pull request now runs the installer's steps after the signature checks, and both ways of uninstalling, on a fresh Ubuntu 24.04 runner with images built from its commit (`deploy/rehearsal.py`, "Installer rehearsal" in the Bundle workflow). The images are built there, not pulled by digest, and are named apart from `compose.yaml`'s fallback names, so the start also shows that Compose takes the names the installer wrote. The first real run is no longer the release itself.
- **Second review (15 December 2026).** A security reviewer and a code reviewer then went through these changes, and both approved them. What they still found is in the same pull request (#59): the ownership check covers everything in `/opt/libreekklesia` and the folders above it, not the top folder alone; commands get a fixed environment instead of one with a list of names removed; the uninstaller is in place before a first install changes the server; the by-hand restore takes each volume's files into that volume's own folder, so a backup file that was changed on the way cannot write elsewhere; Promote says what it found when it holds a release back; and the rehearsal names its images apart from `compose.yaml`'s fallbacks.
- **Proposed by the builder, for the owner to confirm with the pull request:** the by-hand backup in `administration.md` stops every container and then copies the volumes as files. Section 12 rules out a plain file copy of the database; that rule is for a running site, where the write-ahead log makes a copy incomplete. With everything stopped the copy is whole, and the restore now empties the volumes first. D1-03's backups still go through SQLite's backup API.
- **Left as it was, with the reason:** `compose.yaml` still falls back to the names `libreekklesia-web:dev` and `libreekklesia-caddy:dev` when `.env` names no image, which keeps one file for development, CI and servers. Those names can only match an image that was built on the same machine, and the installer starts the bundle with `--pull never`.

**Changed (24 December 2026).** GitHub's own `outbound-proxy` listens on 127.0.0.2:443 on some of its runners, and Linux then refuses Docker's bind of 0.0.0.0:443 for Caddy, so jobs that start the bundle failed at random (#77, actions/runner-images#15496). Each of them now has Docker publish ports on one address that its checks reach, which does not clash: 127.0.0.1, or for ZAP the default bridge's gateway, which ZAP still reaches through Docker's host gateway (`.github/actions/publish-ports`; the Release workflow's install job, which has no checkout, repeats its steps). `compose.yaml` keeps Docker's default, every address, for servers.

## 11. Defaults proposed by Claude (accepted 23 November 2026)

These were not asked as interview questions. Claude proposed each from a locked rule. The owner accepted 1 and 3 to 6 as proposed and changed 2 (search).

1. **Job queue.** django-tasks-db as the backend for Django's Tasks framework, run by its database worker. Exactly one worker process, because the project has warned that several workers on SQLite can run the same job twice. The same worker wakes on a timer for scheduled jobs, such as scheduled publishing and expiry.
2. **Search.** The owner first asked for self-hosted Elasticsearch or OpenSearch. After review (section 13), the owner chose this instead:
   - **Public site:** a small search index file written at publish time from published public content only, and a small script served from the same origin. No outside search service (security rule 3) and no live query path from anonymous visitors.
   - **Member portal and staff admin:** SQLite's built-in full-text search (FTS5), inside the church's database file. Stemming, relevance ranking and prefix matching, with no new dependency.
   - **One small search interface** in the project's code, so the engine behind it can change (PostgreSQL full-text search after a move to PostgreSQL, or a later search module) without touching the code that calls it.
   - **Later:** a search engine module for large installs goes to the later pool, OpenSearch preferred.
   - **Consequences of locked rules:** results pass the same permission checks as the records themselves. Children never appear in member-facing search (security rule 7). Index changes happen in the same transaction as the record change, so a deleted or hidden record leaves search at once. The index sits inside the database file, so backups and encryption cover it with no extra step.
3. **Media files.** Sermon audio and images live on a local volume and are included in backups. Video hosting stays outside the core, as the scope document's outer wall says.
4. **Email.** Sent through the church's own mail account over SMTP, using Django's built-in mail support. Transactional email only in the MVP.
5. **Monitoring.** No third-party error tracking or analytics. Logs stay on the server. A health page in the admin reports system status.
6. **Public input.** The contact form is the only place an anonymous visitor can submit content. It is rate-limited and spam-guarded without a third-party CAPTCHA, and submissions wait in the review inbox (security rule 2).

## 12. Deferred to spikes or later

Named so that nothing is silently assumed. Each is settled by a small prototype or at the point of use.

| Item | When |
|---|---|
| Python lockfile tool and frontend package manager that support the release-age delay | Settled 26 November 2026 by P0-05: uv and pnpm (section 2) |
| Check that the chosen base image's SQLite has FTS5 compiled in | Settled 28 November 2026 by P0-09: SQLite 3.46.1 in `python:3.13.18-slim-trixie` has FTS5 with the porter tokenizer, and the web container refuses to start without it (system check `core.E001`) |
| OpenAPI client generator | Settled 26 November 2026 by P0-07: openapi-typescript and openapi-fetch (section 5) |
| HTML sanitizer library for the server-side allowlist | Before the rich-text editor ships (drop 1) |
| Trix keyboard and screen-reader behaviour | Spike before drop 1 commits to it |
| Public site search script: own small script or a vendored library, under the dependency rule | Drop 1 |
| Updater prototype (verify, snapshot, health check, rollback) | Before the pilot install |
| One supported server distribution for the installer | Settled 10 December 2026 by the owner, with P0-15: Ubuntu 24.04 LTS on x86-64 (section 10) |
| Google Workspace mail relay details for the pilot | Before the pilot install |
| Restore drill | Security review gate, before drop 2 |
| Which process runs restic and holds the backup credentials, and whether the destination can be made append-only | Threat model and restore drill, before drop 2 |
| PDF library for the printed directory | Drop 2 |
| SQLite runs in WAL mode (P0-06), so backups and update snapshots must copy the database through SQLite's backup API, never as a plain file copy. (The by-hand backup of 0.1 stops every container first; see section 10, 15 December 2026.) | D1-03 backups, P0-14 updater |
| Search tokenizer for languages other than English (Porter stemming covers English only) | When translation work starts |

## 13. Considered and not chosen

- **FastAPI.** Owner's first pick for the backend. Not kept because it breaks the batteries-included rule: as found in November 2026 it was still on 0.x versions and its usual sign-in add-on was being superseded, so sign-in would have been assembled from parts.
- **React.** Owner's first pick for the browser app. Replaced by Vue under the smallest-footprint rule (section 5).
- **Pre-rendering public pages with the frontend framework.** Owner's first pick. Replaced by Django templates to keep Node out of production.
- **Elasticsearch or OpenSearch in the core bundle.** Owner's first pick for search. Kept out of the core for four reasons. (1) The Java engine needs far more memory than the rest of the bundle; at DigitalOcean prices that pushes the server past the $10 per month ceiling, though this reason depends on the provider. (2) It adds a fourth container with its own security patches, plus a host kernel setting the installer would have to change. (3) Public search would need a live, anonymous query path from the public site into the backend; today the public site's only path into the app is the contact form. (4) It would be the largest dependency in the stack, for a few hundred pages of content. Moved to the later pool as an optional module. OpenSearch is preferred if it comes in: it is a Linux Foundation project, while only part of the Elasticsearch source carries an AGPL option.
- **Podman with built-in auto-update.** Considered. Owner chose Docker Compose with the section 8 guardrails.
- **Watchtower** (automatic container updates for Docker). Rejected: the project was archived on 17 December 2025.
- **Tiptap and Markdown-only editing.** Not chosen for rich text. Tiptap has a larger dependency footprint; Markdown is harder for non-technical editors. Trix has one dependency.
- **ASP.NET Core with Angular, and Laravel.** Reviewed as batteries-included alternatives. Not chosen.

## 14. Evidence checked (November 2026)

Facts looked up by web search during the interview. Sources were cited in the interview conversation. Version numbers go stale: check again before relying on one.

- **Django.** 5.2 is the long-term support line with security fixes to April 2028. 6.0 (3 December 2025) added built-in content security policy support and the Tasks framework. 6.1 was released on 5 August 2026. 6.2 is due in April 2027. A yearly release cycle starts in 2028.
- **Django Ninja.** 1.8.0, tested against Django 5.2, 6.0 and 6.1.
- **django-allauth.** Offers login by emailed code, a headless API and Django Ninja support.
- **Base images (P0-09).** Checked on 28 November 2026 in docker-library's repo-info history: `python:3.13.18-slim-trixie` as published on 7 November, `caddy:2.11.9-alpine` on 13 November and `node:22.23.5-trixie-slim` on 11 November. Newer rebuilds of the Python and Node images (24 November) were inside the 7-day delay. Both now pin those rebuilds: Dependabot moved the Node image, and the Python image was re-pinned by hand on 7 December 2026 (#29), bringing OpenSSL 3.5.9-1~deb13u1 and zlib's 1:1.3.dfsg+really1.3.1-1+deb13u1 fix.
- **uv 0.13.4.** Released 20 October 2026. Checked on 29 November 2026 in the GitHub advisory: it fixes [GHSA-hq85-5cpj-mr62](https://github.com/advisories/GHSA-hq85-5cpj-mr62), rated critical. Earlier versions' bundled certificate store trusted the emSign ECC Root CA - G3, and eight intermediate certificates under it have compromised private keys. Our assessment: installs from `uv.lock` check package hashes, but resolution (`uv lock`, `uv add`), `uv self update` and Python downloads relied on that trust.
- **Gunicorn.** 27.0.1, uploaded on 12 November 2026, with no dependencies of its own.
- **django-tasks-db.** Provides the database worker (`db_worker`). An older warning says several workers on SQLite risk running a job twice.
- **FastAPI.** 0.163.0 on 14 November 2026, still a 0.x version. FastAPI Users was being superseded.
- **Vue.** Stable line is 3.5.x. 3.6 with Vapor mode was still a release candidate. Vue 4 is planned without breaking API changes. Vue Router and Pinia are official projects.
- **Reka UI.** v2.11.0, follows WAI-ARIA patterns, and pulls in one TanStack virtual-list package.
- **React.** React2Shell (CVE-2025-55182, 3 December 2025, severity score 10) affected server components.
- **Angular.** 22 was released on 3 June 2026, supported to June 2028, with yearly major versions.
- **.NET.** 10 is the long-term support line, to 14 November 2028.
- **Laravel.** 13 was released on 17 March 2026 with first-party passkeys.
- **Supply-chain incidents in 2026.** axios (31 March), the TanStack build pipeline (11 May), PyPI packages including LiteLLM and durabletask, and the Trivy GitHub Action (19 March). These motivated the dependency policy and the Action pinning.
- **Container updates.** Podman's auto-update rolls back by default. Watchtower was archived on 17 December 2025.
- **Caddy.** v2.11.4. Version 2.11.1 in February 2026 fixed six security advisories.
- **restic.** 0.19.1. Repositories are always encrypted.
- **Trix.** v2.1.18, MIT licence, one dependency.
- **cosign (Sigstore).** v3.1.4 at the interview; CI uses 3.1.6 (25 November 2026) since P0-11.
- **ZAP.** 2.17.0 at the interview; CI pins 2.17.1 (released 20 November 2026, image built 29 November) since P0-11. Now "ZAP by Checkmarx", Apache-2.0 licence. The baseline scan is passive.
- **Scan tools (P0-11).** Checked on 7 December 2026: Trivy 0.76.2 (5 November; 0.77.0 from 1 December was inside the 7-day delay), whose image signature from Aqua's release workflow cosign verified; the CodeQL action 4.39.5 (24 November); Playwright 1.65.1 (13 November; 1.65.2 from 1 December was inside the delay); axe-core 4.14.1 (16 November); @types/node 22.20.7 (26 November). The first image scan found HIGH advisories with fixes in the Debian and Alpine packages of both base images, in Caddy's golang.org/x/net and in the packages pip bundles. The Python image's 24 November rebuild fixed zlib's; the rest waited for rebuilt images or a Caddy release (`.github/scans/trivyignore.yaml`, until 19 December 2026), and pip left the web image.
- **Release tools (P0-12).** Checked on 10 December 2026: BuildKit v0.35.1 (tagged 19 November; its image's digest from Docker Hub), actions/upload-artifact 7.0.2 and actions/download-artifact 8.0.2 (7 October). The first two builds of one commit, on separate runners, gave the same digests for both images.
- **Server distribution (P0-15).** Checked on 10 December 2026: Ubuntu 24.04 LTS is security-maintained until 31 May 2029 ([release notes](https://documentation.ubuntu.com/release-notes/24.04/index.html.md)). Its archive carries `docker.io` 29.1.3 and `docker-compose-v2` 2.40.3 in universe, with builds in the security pocket ([packages.ubuntu.com](https://packages.ubuntu.com/noble/docker.io)), and Ubuntu has a standing policy of bringing newer Docker releases to its supported versions ([container stack updates](https://documentation.ubuntu.com/project/SRU/reference/exception-Docker-Updates/)). Debian 13 was the alternative: it carries `docker-compose` 2.26.1, and Debian's tracker listed open security issues for its `docker.io` package ([tracker](https://tracker.debian.org/pkg/docker-cli)).
- **Image fixes (19 December 2026).** Caddy 2.11.9 is still Caddy's newest release, and its official image, `caddy:2.11.9-alpine`, is unchanged since 5 November: Alpine 3.24.4 with BusyBox 1.37.0-r31, and a Caddy binary built with Go 1.27.3, golang.org/x/net 0.60.0 and klauspost/compress 1.20.1. The newest `python:3.13-slim-trixie` image for x86-64 was built on 24 November and `debian:trixie-slim` on 23 November, both with shadow 1:4.17.4-2, OpenSSL 3.5.9-1~deb13u1, zstd 1.5.7+dfsg-1 and glibc 2.41-12+deb13u5 (docker-library's repo-info records). Debian's security tracker lists the fixes in trixie-security: shadow 1:4.17.5-0+deb13u1 (DSA-6714-1) and OpenSSL 3.5.10-1~deb13u1 (DSA-6682-1); the scan names zstd 1.5.7+dfsg-1+deb13u1 and glibc 2.41-12+deb13u6. Go 1.27.5 was released on 4 December, and the `golang:1.27.5-trixie` image for x86-64 was built on 8 December, with Debian's ca-certificates 20250419+deb13u1 and media-types 13.0.0. golang.org/x/net 0.64.0 requires x/crypto 0.60.0, x/sys 0.50.0, x/term 0.48.0 and x/text 0.44.0, and x/text 0.44.0 requires x/sync 0.25.0, above the 0.57.0, 0.48.0, 0.46.0, 0.42.0 and 0.23.0 of Caddy 2.11.9, so those rise with it. x/net 0.62.0 fixed CVE-2026-78661 only; 0.64.0 also fixes CVE-2026-97044 and CVE-2026-97047. Caddy's own release build is its `.goreleaser.yml` at v2.11.9.
- **GitHub.** Code scanning, secret protection, artifact attestations and private vulnerability reporting are free for public repositories.
- **SQLite full-text search.** Checked in the work environment on 23 November 2026: SQLite 3.53.1 with FTS5 compiled in. Porter stemming, prefix queries, the bm25 ranking function and the trigram tokenizer all worked. The product's base image still needs the same check (section 12).
- **Elasticsearch and OpenSearch.** Both projects' Docker Desktop guides ask for at least 4 GB of memory (a desktop setup figure, not a server minimum). OpenSearch defaults to a 1 GB Java heap. OpenSearch needs the host's `vm.max_map_count` at 262144 or more even under Docker; Elasticsearch's production Docker guide asks for 1048576. OpenSearch is a Linux Foundation project. In 2024 Elastic added AGPL as a licence option for part of the Elasticsearch source, next to SSPL and the Elastic License.
- **Server prices.** DigitalOcean Basic plans: 1 GB for $6, 2 GB for $12 and 4 GB for $24 a month (third-party price lists, 2026). Other providers price differently.
- **uv and pnpm.** Checked on 26 November 2026: uv 0.11.32 accepts a relative `exclude-newer` such as "7 days" and stores it as a span in `uv.lock`, so `uv lock --locked` stays stable. uv 0.13.4 keeps the same lockfile unchanged (checked 29 November 2026). pnpm 10.28.0 enforces `minimumReleaseAge`. In the check, uv refused boto3 1.44.12 (17 hours old) and pnpm refused TypeScript 7.1.0-dev.20261126.1 (5 hours old); with both delays removed, the same check failed on both sides.
- **OpenAPI client tools.** Checked on 26 November 2026 by counting the packages each candidate adds to the browser app: openapi-typescript with openapi-fetch 33 (2 at runtime, with no further dependencies), @hey-api/openapi-ts 72, swagger-typescript-api 92, orval 111. TypeScript's latest release, 7.0.2, is the native port and has no JavaScript compiler API; vue-tsc and openapi-typescript (peer `^5.x`) need one, so TypeScript is pinned to 5.9.3.
- **Vue Router.** Checked on 28 November 2026: 5.5.1 has 16 direct dependencies, most of them for its file-based routing build plugin; 4.6.5 (13 November 2026) has one. Moving the app from 5.5.1 to 4.6.5 removed 37 of 177 packages from the browser app's lockfile.
- **vue-i18n and Vue 3.6.** Checked on 28 November 2026: the type declarations of every vue-i18n 11 release tried (11.3.2, 11.4.0, 11.4.12 and 11.4.23) import `GenericComponentInstance` from Vue, and so does 11.4.24 (26 November). Vue's 3.6 release candidate (3.6.0-rc.17, 27 November) exports it; the stable 3.5.45 does not.

## 15. Still open

- The spikes in section 12.
- Items the scope document lists as open (its section 14).
- Delivery phases and per-phase tasks: see `plan.md`.

## Change log

- 22 November 2026: first version, written for the read-back at the close of the stack interview.
- 23 November 2026: owner accepted defaults 1 and 3 to 6 and changed search (section 11, item 2; section 13). Status set to signed off. Scope document aligned: member sign-in wording, search module in the later pool, pointer to this document.
- 24 November 2026: open items now point to the scope document's list instead of repeating it (the owner dropped the MVP target date).
- 25 November 2026: moved into the repository's `docs/` folder. Cross-references use file names, the code host names the development repository, and the next step points to `plan.md`.
- 26 November 2026: spike P0-05 settled the dependency tools: uv for Python and pnpm for the browser app, with the release-age delay, the security-fix exception and a check script (section 2).
- 26 November 2026: spike P0-07 settled the OpenAPI client: openapi-typescript generates the types and openapi-fetch calls the API. TypeScript is pinned to 5.9 (section 5).
- 28 November 2026: P0-08 built the frontend skeleton. Vue Router stays on the 4.x line, Vite's official Vue plugin is named in the build tools, and type checks skip declaration files until Vue 3.6, because of vue-i18n 11 (sections 5 and 14).
- 28 November 2026: P0-09 built the bundle skeleton (section 7): pinned base images, Gunicorn, the single-worker lock and the start-up check for SQLite's full-text search (sections 2, 12 and 14).
- 29 November 2026: uv moved from 0.11.32 to 0.13.4 for a critical advisory in its bundled certificate store (section 14). Dependabot's security update had already moved the web image's uv; `required-version` now matches it.
- 29 November 2026: P0-10 named the check tools (mypy with django-stubs for strict typing; ESLint with eslint-plugin-vue and typescript-eslint; `pnpm audit` for the npm audit) and made the Backend, Browser app, Dependency audit and Compose smoke test checks required on `main`, with nightly audits and Dependabot (sections 2 and 10).
- 29 November 2026: the owner made uv's `required-version` a minimum (`>=0.13.4`) instead of an exact pin, so Dependabot can update the backend lockfile. CI and the web image still install one exact, hashed uv (section 2).
- 7 December 2026: the web image's Python base moved to its 24 November rebuild, as the Node image already had (section 14).
- 7 December 2026: the owner chose CodeQL as a workflow in the repository, whose job alone may upload findings (`security-events: write`), over GitHub's default setup, and Trivy for the image scan (section 10).
- 7 December 2026: P0-11 added CodeQL (the code and the workflows), the page checks (Playwright with axe on every page), the ZAP baseline and the image scan, with the scanners pinned by digest and Trivy's signature checked. The web image no longer carries pip (sections 2, 10 and 14).
- 8 December 2026: the owner agreed that the image scan skips advisories with no fixed release on its own, instead of listing each by ID with a reason and an end date as the audits do (section 2).
- 10 December 2026: the owner chose semantic versioning from 0.1.0, releases cut by publishing a GitHub release, and GitHub's pre-release and latest flags as the pilot and public channels: promoted daily after 3 days, pulled by deleting the release. The jobs that mark, publish and promote releases are the new exceptions to read-only tokens (section 10).
- 10 December 2026: after P0-12's security review, the owner chose a deploy key on the owner's computer as the only way to create, move or delete release tags, because agent sessions act on GitHub as the owner, and that only the pilot's newest release goes public. Pulling a release now deletes its tag too (section 10).
- 10 December 2026: P0-12 built the release pipeline: reproducible images in a pinned BuildKit, bills of materials, keyless signing, a signed `release.json`, publication to the GitHub container registry and daily promotion. Its review added wheels-only Python installs and an offline browser-app build (sections 2, 8, 10 and 14; `releasing.md`).
- 10 December 2026: the owner asked for an installer and a documentation set before v0.1.0, and chose Ubuntu 24.04 LTS as the one supported server system (settling spike P0-13 d), Python with the standard library for the install and uninstall scripts, and an install kit that every release carries with its hashes in the signed `release.json` (sections 8, 10, 12 and 14; `installation.md`, `administration.md`).
- 10 December 2026: P0-15 built the installer and uninstaller, added the install kit to releases, and made each release install itself in its Release run. Two defaults are the builder's proposals: automatic restarts on, and data kept on uninstall (section 10).
- 15 December 2026: the security and code reviews of P0-15, which finished after #53 was merged, asked for changes. The installer now checks everything before it changes the server, a new server takes its installer from the repository at the release's tag, both scripts guard against a planted module, a stray environment and a folder that is not root's, Promote waits for the Release run's test install, and every pull request rehearses an install on a runner. One point is the builder's proposal: the by-hand backup as a cold copy of the stopped volumes (section 10; `installation.md`, `administration.md`, `releasing.md`).
- 19 December 2026: the owner decided that no HIGH or CRITICAL advisory with a fix is set aside: each one is fixed, by upgrading or patching. The Caddy image now builds Caddy from source with Go 1.27.5 and the fixed modules, on the empty image, and the web image takes Debian's fixes from a fixed snapshot; `.github/scans/trivyignore.yaml` is gone (sections 2, 7, 10 and 14).
- 19 December 2026: CodeQL's two actions move in one Dependabot group (section 2), after #62 and #63 proposed one release as two pull requests that could not pass.
- 24 December 2026: the jobs that start the bundle have Docker publish ports on one address, because GitHub's own proxy on 127.0.0.2:443 made Docker's bind of 0.0.0.0:443 fail on some runners (section 10).
