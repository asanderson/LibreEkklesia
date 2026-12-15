# Overview

LibreEkklesia is a free and open source church management website for small churches: a public website, a member portal and a back office in one install that the church owns.

**Status, version 0.1.** A foundation release. It installs with one script and runs over HTTPS. Its releases are signed, and anyone can rebuild one and compare. It has no church features yet. Everything below about pages, people and the portal describes decisions and plans, not what 0.1 does; where a list mixes the two, each item says which it is. [`plan.md`](plan.md) has the tasks; there is no target date.

## Purpose

A small church usually runs on borrowed tools: a free website builder, a shared calendar, a spreadsheet of members, an email list. Each tool holds part of the picture, and nobody owns the whole. Church management services put it in one place, for a monthly fee and on someone else's servers.

LibreEkklesia aims to give such a church one system that it owns:

- **The public website,** filled from the church's own data, so the calendar, announcements and sermons on the site are the ones staff already keep.
- **A member portal,** where members keep their own details and find each other in a directory they chose to be in.
- **A back office** for the people who keep the records.

The aim is that the church runs it on a small server of its own, keeps every record in a form it can export, and pays nobody for a license. The research behind this is in [`feature-landscape.md`](feature-landscape.md): buyers put ease of use, price and trust ahead of feature depth, and the open source projects ask for hosting skills that small churches rarely have.

## Who it is for

- **The church:** small, under about 200 people, run by a volunteer or a part-time administrator. United States first, and built so that other languages and countries can follow.
- **The operator:** someone who can follow one copy-paste guide once. After that, the plan is that updates, backups and health checks happen in the web admin.
- **The first church,** called the pilot in the other documents: Eastside Church of Christ, whose website LibreEkklesia will replace.

It is not aimed at large or multi-campus churches, or at churches that want giving, child check-in and a branded phone app from day one. Those are served well by the products under [How it compares](#how-it-compares).

## Goals, in priority order

These are the project's guiding principles (`scope-decisions.md`, section 1). When two conflict, the one higher in the list wins.

| | Goal | What it means in practice |
|---|---|---|
| 1 | **Security and privacy,** data ownership included | The church controls its data, with full export and a tested restore. Privacy is the default behavior, not a setting. |
| 2 | **Usability and easy operation,** with minimal technical skill | One install guide, then the web admin. Public pages meet WCAG 2.2 at level AA, the web's accessibility standard. |
| 3 | **Modularity** | A small core first. Optional modules later, switched on per church. |
| 4 | **Total cost of ownership** | No license fee and no mandatory paid service. The ceiling for a church of about 150 people is $10 a month, all in. |
| 5 | **Extensibility** | One codebase now. Later, a public interface through which others can add features, each addition reviewed or signed. |
| 6 | **Interoperability** | Work with what the church already uses, such as its mail account, its payment provider and its video host, instead of replacing them. |

Eight security rules are fixed. No administrator can switch them off (`scope-decisions.md`, section 4):

1. Staff and admins sign in with two factors or a passkey.
2. The public site is walled off from member data. What visitors submit waits for review.
3. Public pages load nothing from third parties. Video loads only on a click, and a map is a picture with a link.
4. Security updates install automatically.
5. Backups are automatic and encrypted, and a restore can be tested from the admin.
6. Sensitive data has an audit trail.
7. Children are hidden from the directory and from search, and the directory is opt-in.
8. AI features and connections to outside services stay off until an admin turns them on.

In 0.1, rule 3 holds for every page that exists and is checked on every change, and the signed releases that rule 4 needs are in place. The other rules govern features that are not built yet.

## What it will do, and what it will not

**Planned first: the smallest version that is useful to a church** (the minimum viable product), in two steps (`scope-decisions.md`, section 6). The plan calls them drop 1 and drop 2.

1. **The public site, with no member data.** Themes and structured pages, announcements that expire, news, a sermon library with a podcast feed, a calendar that publishes itself, a contact form with a review inbox, site search, and the core underneath: a setup wizard, staff roles, backups, updates and an audit trail.
2. **People, directory and portal,** after a security review. Profiles and households, sign-in for members by a code sent to their email, self-service edits, an opt-in directory with children hidden, import and export.

**Planned next, as optional modules,** in this order: communications, groups and attendance, follow-up and care, volunteer scheduling, forms and registrations. Later still, unscheduled: giving records, online payments, child check-in, rooms, worship planning and others (`scope-decisions.md`, section 8).

**Never part of the core.** LibreEkklesia connects to these instead of building them (`scope-decisions.md`, section 3):

| Not built | Use instead |
|---|---|
| Accounting, payables and payroll | The church's accounting software |
| Video hosting and streaming | YouTube or Vimeo, embedded so that nothing loads until a visitor clicks |
| Projection | OpenLP or FreeShow |
| Branded store apps and TV apps | The portal, installable as a web app |
| Payment processing | The church's existing giving provider, linked from the site. If an online-payments module comes later, it will pass payments to the church's own Stripe or PayPal account. |
| Email and text delivery | The church's own mail and messaging accounts |
| Ordering background checks | The church's screening provider |
| Sacramental registers and diocesan reporting | The denomination's own systems |

A hosted option is planned to follow the first church: invite-only at first, run by the project's owner (`scope-decisions.md`, section 10).

## How it compares

LibreEkklesia 0.1 has no church features, so today every product below does more. The comparison is of approach: what each asks of a church, and what it gives back. Prices and facts come from the project's research of 15 November 2026 ([`feature-landscape.md`](feature-landscape.md), which links every source); the cells marked † were checked again on 10 December 2026, and a few facts in them were added then. Vendors change prices, so check theirs before you decide.

### Commercial cloud services

The vendor runs everything. The church pays monthly and signs in.

| Service | What it offers | Price found |
|---|---|---|
| Planning Center | A suite of products bought one by one: people, groups, check-in, giving, events, worship planning, a member app † | The people database is free, with unlimited records. Each other product has its own monthly price, which grows with use.† |
| Tithely | Giving, church management (formerly Breeze), a website builder, a custom app, worship planning | Giving has no monthly fee and is paid for through processing fees. Church management is a flat $72 a month for unlimited people; the bundle of everything is $119 a month; a website alone is $19 a month.† |
| ChurchTrac | People, giving, check-in, a website builder, an app and fund accounting in every plan | From $29 a month, priced by the number of people tracked.† |
| ChMeetings | The free tier has people, groups, events, giving records and an app. Bulk messaging, child check-in and paid events need a paid plan. | Free up to 50 people, then $12 a month for 100. |
| ChurchSuite (United Kingdom) | A church management suite | £32.50 a month for the full suite with under 100 contacts. |
| Pushpay ChurchStaq | One of the market-leading suites | By quote only, on contracts of one to three years. |

What they do better: everything is ready on the first day, including giving, child check-in, phone apps and support by people, and nobody at the church looks after a server. For many churches that settles it.

Where LibreEkklesia differs by design:

- **Ownership.** The data sits on the church's server, in a form it can export in full (export is planned). A service can change its price, be bought, or close: Blackbaud's church product was switched off on 22 January 2024, and customers lost their access with it.
- **Cost.** A small server at about $5 to $10 a month, with no price that climbs as the church grows and no module to buy later.
- **One system (planned).** The public website, the portal and the records are one install, so the site shows what the records hold.
- **Privacy by default.** Pages load nothing from other companies, which 0.1 already checks on every page. Member data will stay out of the public site's reach (planned, with the public site).
- **No payment processing.** The church keeps its giving provider. LibreEkklesia earns nothing from gifts.

What LibreEkklesia asks in return: someone must follow the install guide and own the server, and the feature list is shorter on purpose.

### Free and open source projects

The software costs nothing. The church, or a host it pays, runs it.

| Project | License | Runs on | Strength | Catch |
|---|---|---|---|---|
| Rock RMS | Rock Community License; the source is available, but it is not an open source license | Windows Server with SQL Server | The broadest feature set outside the commercial suites | Faith-based nonprofits only, by its license. No Linux or Docker path. A competitor estimates its hosting at $50 to $200 a month. |
| ChurchCRM | MIT | PHP and MySQL | The most-starred church management project on GitHub; a member portal and passkey sign-in arrived in 2026 | No online payments, built-in text messages or workflows yet. Ten security advisories in one week of August 2026. |
| ChurchApps B1 | MIT | A free hosted service; self-hosting with Docker is in beta | Broad: giving, check-in, a website, an app | Nearly all its churches use the hosted service, so self-hosting is the less travelled road. |
| Jethro PMM | GPL-3.0 | PHP and MySQL, or hosted from AUD 29 a month | People, groups, volunteer rosters and service planning | No giving, paid registration or label check-in. |
| Churchit | MIT-0 | Python on the Frappe framework | Check-in, registration, scheduling and a portal already | Before 1.0, with one maintainer. |
| CiviCRM | AGPL-3.0 | PHP, alone or inside WordPress or Drupal | A general nonprofit database, and with Rock RMS one of the two projects here that do not rest on one to three people | Not built for churches: no check-in, rosters or worship planning. |

Most of these have more features today than LibreEkklesia plans for its first two steps. LibreEkklesia's bet is on other things:

- **A volunteer can run it.** One install script on a small Linux server (built), updates that install themselves and go back by themselves when one fails (planned), and backups that are set up before the setup wizard finishes (planned).
- **The website is part of it (planned),** not a second system to keep in step.
- **Security rules are fixed,** not options: two-step sign-in for staff that cannot be switched off (planned), signed releases (built), no third-party content on any page (built, and checked on every change).
- **An open source license without conditions on who may use it:** AGPL-3.0.
- **Accessibility is checked on every change,** against the rules of WCAG 2.2 levels A and AA that a program can test. A check by hand with a keyboard and a screen reader is planned before the first church goes live.

### Free general-purpose tools

A website builder, a shared calendar, a spreadsheet and a mailing list. They cost little or nothing and need no server. The first church's site today is of this kind: a free website builder with an embedded calendar, map and file folder.

The price is paid in other ways. The pieces do not know about each other, so the same change is made in several places and the site goes stale. Embedded calendars, maps and video load from other companies on every visit, so those companies see the church's visitors. A spreadsheet of members cannot hide children, let each member choose what others see, or hold a change until someone approves it. LibreEkklesia's first step replaces the website part of this setup, and its second step the member list. Email to the whole church comes with the communications module, after both.

### Which fits when

- Choose a **commercial service** when nobody can look after a server, or when giving, check-in and a phone app are needed now.
- Choose **Rock RMS** when the church is large, has Windows skills, wants the deepest features and qualifies under its license.
- Choose **ChurchApps B1's hosted service** when free and hosted matters more than owning the server.
- Choose **LibreEkklesia,** once the step you need is out (the website in step 1, the records in step 2), when the church is small, wants its website and records in one place that it owns, and has one person willing to follow a guide.

## Cost of ownership

| Cost | What to expect |
|---|---|
| Software | Free, AGPL-3.0. No per-person or per-module price. |
| Server | A small cloud server, about $5 to $10 a month. |
| Backup storage | Storage off the server, once backups exist. It counts toward the $10 a month ceiling. |
| Domain name | The church's own, as today. |
| Email | The church's existing mail account sends the system's messages (planned). |
| Time | One install from a guide. The plan is that everything after it happens in the web admin. |

## Read more

- [`architecture.md`](architecture.md): how it is built, with diagrams and the reasons.
- [`installation.md`](installation.md), [`administration.md`](administration.md) and [`user-guide.md`](user-guide.md): the three guides for installing, running and using 0.1.
- [`scope-decisions.md`](scope-decisions.md) and [`stack-decisions.md`](stack-decisions.md): every decision, with its date.
- [`plan.md`](plan.md): what is built in which order.
- [`feature-landscape.md`](feature-landscape.md): the research on more than 70 products.

## Sources checked on 10 December 2026

For the cells marked †. Everything else is from `feature-landscape.md`, which links its own sources.

- Planning Center: https://planningcenter.com/pricing
- Tithely: https://support.tithe.ly/hc/en-us/articles/41089447096855 and https://get.tithe.ly/pricing-compare
- ChurchTrac: https://www.churchtrac.com/ and https://www.churchtrac.com/churchtrac-vs-tithely
