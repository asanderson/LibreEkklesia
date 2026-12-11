# LibreEkklesia docs

Decision records, plans and guides for LibreEkklesia, a free and open source church management website. This folder is the source of truth; copies elsewhere may lag behind.

New here? Start with [`overview.md`](overview.md).

## Decisions and plans

| Document | What it holds | Status |
|---|---|---|
| [`scope-decisions.md`](scope-decisions.md) | Guiding principles, foundations, security rules, MVP, roadmap and hosted option | Signed off 18 November 2026 |
| [`stack-decisions.md`](stack-decisions.md) | Technology stack, dependency policy, updates, backups, tests and scans | Signed off 23 November 2026 |
| [`plan.md`](plan.md) | Delivery phases from foundations to the later pool, with tasks and exit criteria | Draft for owner review |
| [`name-check.md`](name-check.md) | Trademark, domain and account screen for the name, and the decision to keep it | Decided 25 November 2026 |
| [`feature-catalog.md`](feature-catalog.md) | 396 features in 24 areas with stable IDs such as `GIV-04` | Reference |
| [`feature-landscape.md`](feature-landscape.md) | Research report on commercial and open source church software behind the catalog | Reference, 15 November 2026 |

## Guides

Written for version 0.1. Planned features are marked as planned.

| Guide | For | What it holds |
|---|---|---|
| [`overview.md`](overview.md) | Anyone deciding whether LibreEkklesia fits | Purpose, goals in priority order, and a comparison with commercial services and other free software |
| [`architecture.md`](architecture.md) | Contributors and reviewers | How it is built, with diagrams, and the reason for each design decision |
| [`installation.md`](installation.md) | Whoever sets up the server | Install, move to a newer release, uninstall; every question and option with its default |
| [`administration.md`](administration.md) | Whoever runs the install | What is where, everyday commands, updates, backup and restore by hand |
| [`user-guide.md`](user-guide.md) | Visitors, members and staff | What the site shows in 0.1, accessibility and privacy, and what is planned for each kind of user |
| [`releasing.md`](releasing.md) | The owner, and anyone checking a release | How a release is cut, signed, checked and rebuilt |

## Which document wins

1. `scope-decisions.md` wins over everything else.
2. `stack-decisions.md` comes next.
3. `plan.md` follows both. A plan that contradicts them is wrong, not a new decision.
4. The guides describe what is built, and follow all three.

Changes to a signed-off decision need the owner's sign-off and a dated entry in that document.
