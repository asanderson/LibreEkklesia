# Architecture

How LibreEkklesia is built and why. This document describes version 0.1 as it runs, and marks what is planned. The decisions themselves, with their dates and the alternatives that lost, are recorded in [`stack-decisions.md`](stack-decisions.md) and [`scope-decisions.md`](scope-decisions.md); this document explains them and links to them.

In the diagrams, a dashed line or box is planned and not built.

## The system and its surroundings

One install serves one church. It runs on a server the church controls and depends on few outside parties.

```mermaid
flowchart LR
    visitor([Visitor])
    member([Member]):::planned
    staff([Staff and admins]):::planned
    operator([Operator])

    subgraph server["The church's server"]
        le["LibreEkklesia<br/>one install, one church"]
    end

    ca["Certificate authority"]
    ubuntu["Ubuntu's package archive"]
    gh["GitHub<br/>releases and container registry"]
    sig["Sigstore<br/>public record of signatures"]
    mail["The church's mail account"]:::planned
    backup["Backup storage<br/>off the server"]:::planned

    visitor -- "HTTPS" --> le
    member -. "HTTPS: portal" .-> le
    staff -. "HTTPS: staff admin" .-> le
    operator -- "SSH: install and look after" --> server
    le -- "gets its certificate" --> ca
    server -- "Docker and security updates" --> ubuntu
    server -- "installer downloads a release" --> gh
    server -- "installer checks signatures" --> sig
    le -. "sign-in codes and alerts" .-> mail
    le -. "encrypted backups" .-> backup

    classDef planned stroke-dasharray: 5 5
```

| Outside party | Used for | When |
|---|---|---|
| A certificate authority (Let's Encrypt by default) | The site's HTTPS certificate | Built |
| Ubuntu's package archive | Docker, and the server's automatic security updates | Built |
| GitHub | The source, the releases and the container images | Built |
| Sigstore | Proof of who signed a release | Built |
| The church's own mail account | Sign-in codes, invitations and form alerts | Planned (`plan.md`, D1-02) |
| Backup storage chosen by the church | Encrypted backups off the server | Planned (D1-03) |

No analytics service, error tracker, font host or content network is involved, now or in the plan. A visitor's browser talks to the church's server and to nobody else (security rule 3). The planned exception is video, which will load from its host only when the visitor clicks it; a map will be a picture with a link.

## Inside an install

Three containers from two images, started by Docker Compose (`compose.yaml`).

```mermaid
flowchart TB
    internet([Internet]) -- "ports 80 and 443" --> caddy

    subgraph bundle["Docker Compose on the server"]
        caddy["caddy<br/>web server"]
        web["web<br/>Django under Gunicorn"]
        worker["worker<br/>the one task worker"]
        app[/"browser app<br/>files inside the caddy image"/]
        site[("site volume<br/>generated public site")]
        data[("data volume<br/>SQLite database")]
        media[("media volume<br/>uploaded files")]
        certs[("caddy-data volume<br/>certificates and keys")]
    end

    caddy -- "/api/" --> web
    caddy -- "/app/" --> app
    caddy -- "everything else, read-only" --> site
    caddy --- certs
    web --> data
    web --> media
    web -. "writes pages when content is published" .-> site
    worker --> data
    worker --> media
    worker -. "rewrites dated pages on a schedule" .-> site
```

| Part | What it is | What it does |
|---|---|---|
| `caddy` | Caddy, built by the project from Caddy's source, with the built browser app inside its image | Terminates HTTPS and renews the certificate. Serves the public site and the browser app as files. Forwards only `/api/` to Django, after reading the whole request (1 MB at most). The only container with open ports. |
| `web` | Django with Django Ninja, under Gunicorn with two synchronous workers | The REST API. On start it runs Django's deploy check, including a check that SQLite's full-text search works, then the database migrations. |
| `worker` | The same image as `web` | Background and scheduled jobs through Django's Tasks framework; 0.1 has no jobs of its own yet. A lock on the data volume refuses a second worker. |
| Browser app | Vue 3, built by Vite into static files | The member portal and staff admin, under `/app/`. In 0.1 it is a shell with one page. |
| Database | SQLite, one file, in write-ahead-logging mode | The church's records; uploaded files will go to the media volume. In 0.1 it holds only the tables that Django and its two add-ons, for sign-in and for tasks, create for themselves. |

Where a request goes:

| Address | Served by | From |
|---|---|---|
| `/api/…` | Django, reached through Caddy | The application and its database |
| `/app/assets/…` | Caddy | Build files inside the image, cached for a year because their names change with their content |
| `/app/…` | Caddy | The browser app's page; the app then shows the right view |
| Anything else | Caddy | The generated public site on the site volume. Empty in 0.1. |

Every container runs as a user without root rights, on a read-only file system, with all Linux capabilities dropped and no way to gain privileges. The application has no access to Docker. The web server's image holds nothing but Caddy, its settings, the browser app, root certificates and MIME types: no shell, no package manager and no libraries.

## The public site is files, not an application

This is the central design choice, and it is planned work (`plan.md`, D1-09). In 0.1 the separation is in place: the web server serves the site's folder and can reach nothing of the application but `/api/`. There are no pages in that folder yet, and no member data to protect.

```mermaid
flowchart TB
    staff([Staff]):::planned -. "edit in the staff admin" .-> api["Django<br/>API and database"]
    api -. "on publish: write HTML files" .-> site[("site volume")]
    site -- "read-only" --> caddy["Caddy"]
    caddy -- "static pages" --> visitor([Visitor])
    visitor -. "contact form only, held in a review inbox" .-> api

    classDef planned stroke-dasharray: 5 5
```

When staff publish, Django writes plain HTML files. Caddy serves those files and can only read them. A visitor reading the site never reaches Django or the database, so a flaw in a public page cannot leak member data: the data is not there to leak. Security rule 2 is met by structure, not only by permission checks (`stack-decisions.md`, section 1).

Pages that depend on the date, such as upcoming events, are written again by a scheduled job in the worker, so a static site does not go stale. On the public site, the one place a visitor can send anything in is the contact form, and what it receives waits in a review inbox.

## The browser app and the API

- **One origin.** The site, the app and the API share one address. Sign-in sessions will be cookies that scripts cannot read, with protection against cross-site requests. No tokens are kept in browser storage.
- **A typed contract.** Django Ninja describes the API as OpenAPI. The description is committed, the browser app's types are generated from it, and CI fails when the two differ. In 0.1 the API has one operation, `GET /api/health`, and serves its own description at `/api/openapi.json`. The interactive documentation page is off.
- **A short dependency list.** The app may use eight things, by name: Vue, Vue Router, Pinia when needed, the generated API client, native HTML elements before any component library, Vue's own form binding, vue-i18n, and Vite with TypeScript to build (`stack-decisions.md`, section 5). Anything else needs a written reason.
- **Sign-in (planned).** django-allauth in headless mode is installed and not yet wired. Members will sign in with a one-time code sent by email; staff with a passkey or an authenticator code, enforced.
- **Content security policy.** Both Django and Caddy send a policy that allows the site's own origin only. A page cannot load a script, font or frame from anywhere else.

## Data

- **One SQLite file per church,** on the data volume, so the bundle has no database server. The code stays portable to PostgreSQL.
- **One church per install.** Hosting several churches means several isolated installs, each with its own containers, database and backups, not one shared database with a column that tells churches apart.
- **Search (planned)** uses SQLite's built-in full-text search for the portal and admin, inside the same file, and a small index file written at publish time for the public site. No search server.
- **Uploaded files** will live on the media volume, which is empty in 0.1. Video stays with a video host.
- **Backups (planned)** are encrypted with restic and sent off the server, with a restore test in the admin. Until then, [`administration.md`](administration.md) shows a copy by hand.

## From a commit to a church's server

How code becomes something a server will run. [`releasing.md`](releasing.md) is the full account.

```mermaid
sequenceDiagram
    actor Owner
    participant GH as GitHub
    participant RW as Release workflow
    participant REG as Container registry
    participant SIG as Sigstore
    participant SRV as Church's server

    Owner->>GH: push the tag with the release key, publish the release
    GH->>RW: run from the tagged commit
    RW->>GH: make it a pre-release, which is the pilot channel
    RW->>RW: check that the tag is a version and its commit is on main
    RW->>RW: build both images twice and compare them
    RW->>RW: write the bills of materials
    RW->>REG: push the images, named by digest
    RW->>SIG: sign the images and release.json, with no stored key
    RW->>GH: attach release.json, its signature, bills of materials, install kit
    RW->>RW: install the release on a fresh runner, then remove it
    Note over GH: 3 days later, if the whole run passed, the Promote workflow makes it the latest release, the public channel
    SRV->>GH: operator downloads the installer from the repository at the release's tag
    SRV->>GH: installer downloads release.json and its signature
    SRV->>SIG: check who signed, for which tag and commit
    SRV->>GH: download the release's files, check each against its signed hash
    SRV->>REG: check each image's signature
    Note over SRV: every check has passed, and only now does the server change
    SRV->>REG: pull the images by digest
    SRV->>SRV: start the bundle
```

Three properties matter here:

- **Reproducible.** Two builds of one commit give the same images, bit for bit, and every pull request proves it. Anyone can rebuild a release and compare.
- **Signed without a key to steal.** The Release workflow signs with a short-lived identity that names the workflow, the repository, the tag and the commit. A server accepts a release only if all four match.
- **Checked before use.** The installer verifies the release's signature, then the hash of every file and the signature of every image, before it changes anything on the server: its packages, its settings or a running install.
- **A first copy that others cannot change.** The installer cannot check itself, so a new server takes it from the repository at the release's tag, which only the owner's release key can make or move. The files attached to a release are not used for that first copy: anyone who may edit a release can replace one.

Updates on a timer are the next piece (`plan.md`, P0-14):

```mermaid
flowchart TB
    timer["Timer on the server"]:::planned -.-> find["Find the channel's release"]:::planned
    find -.-> verify["Check signatures"]:::planned
    verify -.-> snap["Snapshot the database"]:::planned
    snap -.-> apply["Start the new version"]:::planned
    apply -.-> health{"Healthy?"}:::planned
    health -. "yes" .-> done["Done"]:::planned
    health -. "no" .-> back["Return to the earlier version and snapshot"]:::planned

    classDef planned stroke-dasharray: 5 5
```

The updater will run on the server itself, outside the containers, so the application never gets control of Docker. The "Update now" button in the admin will leave a request file for it, not call a privileged interface.

## How quality and security are checked

Every change goes through a pull request, and these checks run on it. The ruleset on `main` blocks a merge while a required check fails (`stack-decisions.md`, section 10).

| Check | What it does |
|---|---|
| Backend | Lint, strict types and tests for the Python code, the tools and the server scripts. One test compares the committed API description with the API. |
| Browser app | Lint, type check, tests, a build, and a check that the app's API types match the committed API description |
| Dependency audit | Known vulnerabilities in the Python and JavaScript dependencies, also nightly |
| Compose smoke test | Builds the bundle, starts it, and checks it from the outside; then runs the administration guide's commands, with a backup and two restores |
| Installer rehearsal | On a fresh Ubuntu 24.04 runner, runs the installer's own steps after its signature checks, twice, with images built from the commit, then the uninstaller both ways. A release's signatures and the pull by digest need a release, so the Release workflow's own test install covers those. |
| Page checks | Opens every page in a browser. Tests it against the automated WCAG 2.2 A and AA rules at a desktop and a phone width, and checks that it works under the real content security policy and loads nothing from another origin |
| ZAP baseline | A passive security scan of the running bundle |
| Image scan | Fails on a vulnerability rated high or critical for which a fix exists, in either container image. None is set aside: each one is fixed. |
| CodeQL | Static analysis of the Python, the TypeScript and the workflows |
| Reproducible images | Two builds of the same commit must match |

New dependency releases wait about 7 days before the project adopts them, security fixes excepted, and every dependency is pinned with a hash (`stack-decisions.md`, section 2). Every workflow action is pinned by commit (section 10).

## Design decisions

The main choices, with the reason that the record gives for each. Where the record gives none, the row says so. The record has the full reasoning and what was rejected.

| Decision | Why | Record: section of `stack-decisions.md`, unless another document is named |
|---|---|---|
| An API with a single-page app for the portal and admin; a static public site | The public site cannot reach member data, by structure | §1 |
| Django with Django Ninja | Sign-in, sessions, migrations, mail and security middleware come from one maintained project. FastAPI was the first pick. | §3 |
| SQLite, one file per church | The record states no reason. In effect the bundle has no database server to run and patch, and each church's data is one file on its own install. | §1 |
| Vue 3 with an eight-item allowlist | The smallest third-party footprint: Vue maintains its own router and state library. React was the first pick. | §5 |
| Public pages written by Django templates | No Node in production | §6 |
| SQLite full-text search and a static index | A search engine would be a fourth container that needs far more memory than the rest of the bundle | §11, §13 |
| Caddy | The record states no reason and names what Caddy provides: automatic HTTPS. It gets and renews the certificate on its own. | §7 |
| Docker Compose, with the project's own updater | The owner's choice over Podman; seven guardrails cover what Podman's auto-update would have given | §7, §8 |
| Exactly one task worker | Several workers on SQLite can run a job twice | §11 |
| Few dependencies, pinned with hashes, adopted after 7 days | Supply-chain attacks in 2026 came through dependencies and CI actions | §2, §14 |
| Reproducible builds, keyless signatures, a bill of materials | Anyone can rebuild a release and compare it; the pipeline holds no long-lived key or token | §2, §10 |
| Releases reach the pilot first, the public 3 days later | A release can be pulled before other installs take it | §8 |
| Ubuntu 24.04 LTS as the one supported server | Every release is test-installed on the system churches run | §10, §12 |
| Install scripts in Python, standard library only | Tested and type-checked like the rest; nothing to install first | §10 |
| Caddy built by the project from Caddy's source, on an empty image; Debian's fixes taken from a fixed snapshot | Every high or critical advisory with a fix is fixed, even before Caddy or the Python image publishes the fix, and both images stay reproducible. The web server's image has no operating-system package that could carry an advisory. | §2, §7 (19 December 2026) |
| The installer checks everything before it changes the server, and a new server takes it from the repository at the release's tag | A failed check must leave the server as it was. A file attached to a release can be replaced by anyone who may edit the release; a tag cannot be moved without the owner's key. | §10 (15 December 2026) |
| No third-party content on any page | Security rule 3; enforced by the content security policy and checked on every page | `scope-decisions.md` §4 |
| AGPL-3.0 | The record states no reason. What the license requires: whoever runs a changed version for other people must offer them its source, which the app's footer links to. | `scope-decisions.md` §2 |

## The repository

| Folder | Holds |
|---|---|
| `backend/` | The Django project: settings, the API, the task worker, tests |
| `frontend/` | The browser app, its tests and the page checks |
| `deploy/` | The two Dockerfiles, the module Caddy is built from, Caddy's configuration, the smoke test, the install and uninstall scripts, and the rehearsal that CI runs them with |
| `tools/` | Release tooling and checks that run in CI |
| `docs/` | Decisions, the plan and the guides |
| `.github/` | The workflows |
| `compose.yaml` | The bundle, for development, CI and servers alike |

## What 0.1 does not have

No sign-in, no pages, no people, no backups, no automatic updates. [`overview.md`](overview.md) says what is planned and in which order, and [`plan.md`](plan.md) lists the tasks.
