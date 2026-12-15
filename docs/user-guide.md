# User guide

For the people who use a church's LibreEkklesia site: visitors, members, and the staff and volunteers who keep it up to date. For version 0.1.

**What 0.1 is.** A foundation release. It has one page and nothing to sign in to. This guide describes that page, and then what is planned for each kind of user, with every planned item marked as planned. Whoever looks after the server wants [`administration.md`](administration.md) instead.

## What is there in 0.1

In the addresses below, put your church's address in place of `church.example.org`.

| Address | What you see |
|---|---|
| `https://church.example.org/app/` | The welcome page |
| Any other address under `/app/` | "Page not found", with a link to the welcome page |
| `https://church.example.org/` and every other page address | Nothing yet: the browser reports that there is no page. The public site will live here (planned, step 1). |

### The welcome page

- A header with the name "LibreEkklesia" and a menu with one entry, **Home**.
- The heading "Welcome" and the line "The member portal and staff admin will appear here."
- A status line, which says whether the page can reach its server:

  | The line says | What it means | What to do |
  |---|---|---|
  | "Checking the server…" | The page is asking. | Wait a moment. |
  | "The server is reachable." | Everything works. | Nothing. |
  | "The server can't be reached right now." | The page loaded, but the application behind it did not answer. | Load the page again in a minute. If the line stays, tell whoever looks after the site. |

- A footer with the line "Free and open source church management." and three links:

  | Link | Where it goes |
  |---|---|
  | **Source code** | The program's source code. A church that runs a changed version points this link at its own published source, as the license requires. |
  | **License: AGPL-3.0** | The text of the license, on gnu.org. |
  | **Third-party licenses** | The licenses of the software built into the page, as plain text. |

There is nothing to fill in and no account to create.

## Using the pages

These hold for every page of 0.1, and automatic tests check nearly all of them on every change to the project.

- **Keyboard.** Everything works without a mouse. The first press of Tab shows a "Skip to main content" link; Enter on it jumps past the header. The link or button that has focus gets a thick blue outline.
- **Screen readers.** Each page has a title of its own, such as "Home · LibreEkklesia", one main heading, and named regions: a header, a navigation region called "Main", the main content and a footer. After you follow a link inside the app, focus moves to the new page's content, so the screen reader starts there. The status line announces its changes.
- **Small screens and zoom.** The pages fit a screen 320 pixels wide without sideways scrolling, which also covers a desktop browser zoomed to 400%.
- **Color.** Text and links have the contrast that WCAG 2.2, the web's accessibility standard, asks for at its level AA. There is one color scheme, light.
- **Standard checked.** The pages are tested against the rules of WCAG 2.2 levels A and AA that a program can test, at a desktop width and a phone width. Such rules cannot find every barrier. If you meet one, please report it (see [Questions and problems](#questions-and-problems)).

**Language.** English only. The text of the pages is kept apart from the program code, so that translations can be added later; none exists yet.

**Browsers.** A current version of any major browser should work. The page checks run in Chrome only, and no list of supported browsers has been decided yet.

## Your privacy

What a visit to a 0.1 site does and does not do:

- **Nothing about you is stored.** There is no account, no form and no sign-in, so the site holds no personal data of yours, apart from the error records described below.
- **No cookies.** The pages set none, and they keep nothing in the browser's storage. Your browser keeps its usual copy of the page's files, so that the next visit loads faster.
- **No other companies.** A page loads only from the church's own address: no outside fonts, scripts, maps, video or visitor counters. A test checks this on every page. The footer's links to the source code and the license lead to other sites, which see you only if you click.
- **No list of visits.** The server keeps no log of who opened which page. When something fails, it records the error, and such a record can include the network address the request came from. These records stay on the church's server and are overwritten as they fill up.
- **Encrypted in transit.** The site is served over HTTPS. An address typed with plain `http://` is sent on to HTTPS.

When sign-in arrives (planned), it will use cookies: one that keeps you signed in, which the page's scripts cannot read, and one that guards against forged requests. No sign-in token will be kept in the browser's storage. This section will then say exactly what is stored and why.

## What is planned

None of this exists in 0.1. It is the first complete version that LibreEkklesia is being built toward, in two steps, followed by optional modules. The plan calls the steps "drop 1" and "drop 2" ([`plan.md`](plan.md)); there is no target date. [`overview.md`](overview.md) gives the wider picture.

### Step 1: the public site (planned)

| If you are | You will be able to |
|---|---|
| A visitor | Read the church's pages, announcements and news, with a news feed to subscribe to. Browse sermons by series, speaker, topic and book of the Bible, listen to them, and subscribe to them as a podcast. See the calendar and event pages, and add the calendar to your own. Search the site. Write to the church through a contact form. Video loads only when you click it, and a map is a picture with a link. |
| An editor | Write and change pages from ready-made page types. Schedule content to appear, and announcements to expire. Bring back an earlier version of a page. |
| Staff or an admin | Set the site up with a wizard. Sign in with a passkey, or in two steps with a code from an authenticator app; one of the two is required. Invite staff, approve each new account and give it a role. Set up encrypted backups that leave the server, and test a restore. See the site's health and install updates. Read an audit trail of sign-ins, approvals and changes. Get a list of pages that have gone stale. Read what arrives through the contact form in a review inbox, with an alert by email. |

### Step 2: people, directory and portal (planned)

Member data goes in only after a security review (`scope-decisions.md`, section 11): a written account of what could go wrong and what prevents it, an audit of the core by a separate reviewer, automated scans on every change, a backup restored on a clean machine as a drill, and a published way to report security problems.

| If you are | You will be able to |
|---|---|
| A member | Sign in with a code sent to your email address, with no password. An admin approves each new account. Keep your own details and your household's up to date; changes wait for approval. Choose whether you appear in the member directory, and which of your details other members see. Children never appear in the directory or in search. Read members-only pages. Put the portal on your phone's home screen like an app. Get the photo directory as a PDF. Ask for a copy of what the church holds about you, and delete your account. |
| Staff or an admin | Keep records of people and households, with the church's own fields, tags and saved lists. Merge duplicates. Archive records that are no longer current. Record consents and emergency contacts. Import people from a file, with a test run and an undo, and export everything. Answer a person's request to see or erase their data. |

### After that: optional modules (planned)

In this order, each switched on per church: communications (bulk email with unsubscribe, and a weekly digest), groups and attendance, follow-up and care, volunteer scheduling, forms and registrations. Giving records, child check-in and others are in a later, unscheduled pool (`scope-decisions.md`, section 8).

## Questions and problems

| What | Where to go |
|---|---|
| The church's site is down or shows an error | Whoever looks after the site at your church. [`administration.md`](administration.md) is their guide. |
| Something in LibreEkklesia itself is wrong or hard to use, including an accessibility barrier | Report it on the project's issue list: https://github.com/asanderson/LibreEkklesia/issues |
| A security problem | Report it privately, as [`SECURITY.md`](../SECURITY.md) describes. Please do not open a public issue. |
