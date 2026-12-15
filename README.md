# LibreEkklesia

Free and open source church management website for small churches: a public website, a member portal and a back office in one install that the church owns.

**Status:** pre-alpha. Version 0.1 is a foundation release: it installs with one script, runs over HTTPS and is signed, and it has no church features yet. [`docs/overview.md`](docs/overview.md) says what is planned and how LibreEkklesia compares with the alternatives.

## Principles

In priority order: security and privacy (including data ownership), usability and easy operation, modularity, total cost of ownership, extensibility, and interoperability. The full record is in [`docs/scope-decisions.md`](docs/scope-decisions.md).

## Install it on a server

On Ubuntu 24.04 LTS, one script installs a release, and another removes it: [`docs/installation.md`](docs/installation.md). [`docs/administration.md`](docs/administration.md) covers looking after an install.

## Run it locally

With Docker and Docker Compose: copy `.env.example` to `.env`, set `DJANGO_SECRET_KEY` to at least 50 random characters, and run `docker compose up --build`. The app answers at https://localhost/app/ and the API's health check at https://localhost/api/health; the certificate comes from Caddy's local authority, so the browser warns once. The public site at https://localhost/ stays empty until publishing arrives in drop 1.

## Docs

- [`docs/overview.md`](docs/overview.md): purpose, goals in priority order, and a comparison with other church software.
- [`docs/architecture.md`](docs/architecture.md): how it is built, with diagrams and the reasons.
- [`docs/installation.md`](docs/installation.md), [`docs/administration.md`](docs/administration.md) and [`docs/user-guide.md`](docs/user-guide.md): the three guides for installing, running and using it.
- [`docs/plan.md`](docs/plan.md): delivery phases, tasks and the definition of done.
- [`docs/README.md`](docs/README.md): index of every document, decisions included.

## Security

Report vulnerabilities privately, as described in [`SECURITY.md`](SECURITY.md).

## License

[AGPL-3.0](LICENSE).
