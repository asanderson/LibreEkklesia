# Installation guide

How to put LibreEkklesia on a server, move it to a newer release, and remove it again. For version 0.1.

**What 0.1 is.** A foundation release. It installs with one script, serves the empty shell of the member portal and staff admin over HTTPS, and can be removed cleanly. It has no church features yet: no pages, no sign-in, no people. [`overview.md`](overview.md) says what is planned.

The install and uninstall scripts each work in two ways: they ask a few questions, or, with `--yes`, they ask nothing and use the options you give and the defaults for the rest.

## What you need

- **A server with Ubuntu 24.04 LTS** on a 64-bit Intel or AMD processor (x86-64). The target is a small cloud server of the kind that costs $5 to $10 a month (`scope-decisions.md`, section 7). Other systems are not supported; see [Other systems](#other-systems).
- **Root access** through `sudo`.
- **A host name that points to the server**, such as `church.example.org`: an A record (and an AAAA record, if the server has an IPv6 address) at your DNS provider. Without one you can still try LibreEkklesia on the server itself, as `localhost`.
- **Open ports:** 80 and 443 (TCP) and 443 (UDP) from the internet to the server, in the server's firewall and in your cloud provider's. The certificate cannot be issued without ports 80 and 443. The server itself needs to reach the internet over HTTPS.

Python 3 comes with Ubuntu. The installer brings everything else.

Set the server's time zone if you want automatic restarts to happen at night where you are, for example `sudo timedatectl set-timezone America/Chicago`. Cloud servers usually keep UTC.

## Install

1. Find the version to install on https://github.com/asanderson/LibreEkklesia/releases: the release marked **Latest**. A newer one marked **Pre-release** is in its first 3 days, on the pilot channel.

2. Log in to the server and download that version's installer. Put the version in place of `0.1.0`:

   ```bash
   VERSION=0.1.0
   curl --fail --location --remote-name "https://raw.githubusercontent.com/asanderson/LibreEkklesia/refs/tags/v$VERSION/deploy/install.py"
   ```

   This address is the project's repository at the release's tag, not the files attached to the release. [Where the installer comes from](#where-the-installer-comes-from) says why that matters.

3. Run it:

   ```bash
   sudo python3 -I install.py --version "$VERSION"
   ```

   With `-I`, Python loads only its own modules and nothing that happens to lie in the folder you are in.

4. Answer its questions. Enter takes the answer shown in brackets.

   | Question | Default | What it means |
   |---|---|---|
   | Site address | `localhost`, or the address of an earlier install | The host name people will type. It must already point to this server. |
   | Restart automatically at 03:00, server time, when an update needs it? | Yes, or an earlier install's choice | Some of Ubuntu's security updates only take effect after a restart of the server. |
   | Install now? | Yes | Nothing has changed before this answer. |

   Without `--version`, the installer also asks for a release channel, public or pilot, and installs that channel's newest release.

5. When it says "LibreEkklesia 0.1.0 is running", open the address it prints, such as `https://church.example.org/app/`. The first visit can take a minute while the certificate is issued.

## Install without questions

With `--yes` the installer asks nothing. Give what differs from the defaults as options:

```bash
sudo python3 -I install.py --yes --version "$VERSION" --host church.example.org
```

| Option | Default | Meaning |
|---|---|---|
| `--host NAME` | An earlier install's address, else `localhost` | The site's host name. |
| `--channel public` or `--channel pilot` | `public` | Install the newest release of this channel. |
| `--version X.Y.Z` | None | Install exactly this version, in place of a channel. |
| `--auto-reboot` or `--no-auto-reboot` | An earlier install's choice, else on | Whether the server restarts on its own when an update needs it. |
| `--reboot-time HH:MM` | An earlier install's choice, else `03:00` | When to restart, in the server's time. |
| `--yes` | Off | Ask nothing. |

Options also work without `--yes`: the installer then asks only for what the options leave open. When nobody is there to answer (no terminal) and `--yes` is missing, it stops without changing anything.

## What the installer does

In this order, and it stops at the first step that fails:

1. Checks that it runs as root on Ubuntu 24.04 LTS, x86-64, and that `/opt/libreekklesia`, if it is there, belongs to root with everything in it, holds nothing but files and folders, and that nobody else can write to any of it or to a folder above it.
2. Settles what to install: the site's address and the release. For a channel it asks GitHub which release that is; for `--version` it asks nothing.
3. Refuses a release older than the one already installed.
4. Downloads cosign, the tool that checks signatures, and checks it against a hash that is fixed in the installer.
5. Downloads the release's `release.json` and checks its signature: this project's Release workflow must have signed it, for this release's tag and commit ([`releasing.md`](releasing.md)).
6. Downloads the release's `compose.yaml`, `install.py` and `uninstall.py` and checks each against its hash in `release.json`. Checks the signature of both container images.
7. Installs `unattended-upgrades` and, unless Docker Compose is there already, Docker and Docker Compose from Ubuntu's own packages (`docker.io`, `docker-compose-v2`). No other package source is added. If the server is busy with an update of its own, as a new server often is, the installer waits for it.
8. Turns on Ubuntu's automatic security updates, with restarts if you chose them, in `/etc/apt/apt.conf.d/52libreekklesia`.
9. Pulls the images by the digests in `release.json`, writes `/opt/libreekklesia/.env` and starts the containers. An earlier install's secret key, address and other settings are kept.
10. Waits until the containers are healthy and the web server answers, then records the release as installed.

The server's packages, settings and containers do not change before step 7. If a signature or a hash does not check out, a first install removes the folder it made, and a running install stays as it was. All that can stay is the cache that cosign keeps in root's home folder (`/root/.sigstore`) and, in an existing install, a newer copy of cosign itself. From step 7 on, the uninstaller is in `/opt/libreekklesia` before anything else changes, so an install that fails at a later step can be taken off again ([Uninstall](#uninstall)).

## Where the installer comes from

The installer checks everything it downloads, but it cannot check itself. So the copy you run has to come from a place that others cannot change:

- **A first install** takes it from the repository at the release's tag, as in [Install](#install). A tag can be made or moved only with the owner's release key ([`releasing.md`](releasing.md)). The files attached to a release are different: anyone who may edit a release can replace one of them, so a first copy never comes from there.
- **Every later run** uses the copy in `/opt/libreekklesia`. The installer put it there only after it had checked the signature on the release's `release.json`, which names the hash of each of the release's files.

To check the installer against the signed release as well, before its first run: on any machine with [cosign](https://github.com/sigstore/cosign) 3 or newer and `jq`, follow "Check a release" in [`releasing.md`](releasing.md), which verifies `release.json`. Then compare the hash that the signed `release.json` names with the hash of the file on the server, the one you are about to run:

```bash
jq -r '.files["install.py"] | ltrimstr("sha256:")' release.json   # on the machine that checked
sha256sum install.py                                             # on the server
```

Both lines must show the same hash.

## Move to a newer release

Until the updater arrives (`plan.md`, P0-14), a newer release is installed by hand. Make a backup first ([`administration.md`](administration.md)), then run the installer that is on the server, with the newer version:

```bash
sudo python3 -I /opt/libreekklesia/install.py --version 0.2.0
```

It checks the newer release, its files and its images before it changes anything, keeps the site's address, its secret key and all data, and stops if the new version does not start. The newer release's installer then takes its place in `/opt/libreekklesia`. If it says that the release needs a newer installer, download that release's installer as in [Install](#install) and run that one.

If the new version does not start, the installer says so and leaves the earlier version on record. Run it again with `--version` and the earlier version to go back to it, and restore your backup if the newer version had already changed the database.

The installer never installs a version older than the one on record.

## Uninstall

The installer leaves the uninstaller on the server:

```bash
sudo python3 -I /opt/libreekklesia/uninstall.py
```

It asks before it removes anything, and both of its questions default to No:

| Question | Default | What Yes does |
|---|---|---|
| Remove LibreEkklesia? | No | Stops and removes the containers, their network and their images, the automatic-update settings the installer wrote, and the files in `/opt/libreekklesia`. |
| Delete the church's data too? This cannot be undone. | No | Also deletes the database, uploaded files, the generated site and the web server's certificates. You must then type `DELETE`. |

Without questions:

```bash
sudo python3 -I /opt/libreekklesia/uninstall.py --yes                # keeps the data
sudo python3 -I /opt/libreekklesia/uninstall.py --yes --delete-data  # deletes the data too
```

| | Data kept (the default) | With `--delete-data` |
|---|---|---|
| Containers, network, images | Removed | Removed |
| `/etc/apt/apt.conf.d/52libreekklesia` | Removed | Removed |
| Database, uploads, generated site, certificates (Docker volumes) | Kept | Deleted |
| `/opt/libreekklesia/.env` (secret key and address) | Kept | Deleted |
| `/opt/libreekklesia/release.json` and its signature (the version the data belongs to) | Kept, so that a later install still refuses an older version | Deleted |
| `/opt/libreekklesia/uninstall.py` | Kept, to delete the data later | Deleted |
| Everything else in `/opt/libreekklesia` | Removed | Removed |
| Docker, Ubuntu's packages and Ubuntu's own update settings | Left alone | Left alone |

A later install on the same server finds the kept data, the kept `.env` and the kept record of the version, and uses them again. To delete kept data later, run the kept script with `--yes --delete-data`.

Docker stays because other software may use it. If nothing else does: `sudo apt-get remove docker.io docker-compose-v2`.

## If something goes wrong

| The installer says | What to do |
|---|---|
| "This installer supports Ubuntu 24.04 LTS on x86-64 only" | Use a server with that system, or see [Other systems](#other-systems). |
| "/opt/libreekklesia must be a real folder that belongs to root, with everything in it …" | The installer trusts what it finds in that folder, so nobody but root may be able to change any of it. The message names the first thing in it that is not root's alone. A link counts as that whoever owns it, since a link can lead to a file that someone else can change. If you know every file in the folder, run the two commands it prints. If you do not, move the folder aside as it says and install afresh. |
| "… is above /opt/libreekklesia, and someone other than root can change it" | Run the two commands it prints: whoever can change that folder could put another one in the install's place. |
| "The package lists could not be updated … Trying again" | Nothing: a new server is often busy with its own first update. The installer tries for about two minutes, then stops. |
| "There is no release on the public channel yet" | Run again with `--channel pilot`, or wait until the release has been out for 3 days. |
| "cosign could not confirm that the Release workflow signed …" | Do not install. Try again later; if it repeats, report it as [`SECURITY.md`](../SECURITY.md) describes. |
| "… has the hash …, not the …" | The same: a downloaded file is not the one the release signed. |
| "… is larger than the … bytes it may be" | The same: a file of the release is not what it should be. |
| "… needs a newer installer than this one" | Download that release's installer, as in [Install](#install), and run it. |
| "The containers did not start" | Read the logs with the command it prints. A common cause is another web server holding port 80 or 443. |
| "The install is unfinished …" | A first install stopped after it had begun to change the server. Fix what the error above it names and run the installer again, or take off what it did so far with the uninstaller, as the message says. |
| "The web server does not answer for … on port 80" | Read Caddy's logs with the command it prints. |
| "Version … is on record for this server" | The release you asked for is older than the one installed, or older than the one whose data an uninstall kept. |

The site answers but the browser warns about the certificate: with `localhost` that is expected, because the certificate comes from the server's own authority. With a real host name, check that the name points to this server and that ports 80 and 443 are open, then read Caddy's logs:

```bash
cd /opt/libreekklesia
sudo docker compose logs caddy
```

## Other systems

Ubuntu 24.04 LTS on x86-64 is the one supported system (`stack-decisions.md`, section 10), because that is where every release is test-installed. The images are built for x86-64 only.

On another Linux system with Docker and Docker Compose you can do by hand what the installer does: check the release as [`releasing.md`](releasing.md) describes, pull the two images by their digests, put the release's `compose.yaml` in a folder with a `.env` file that sets `LIBREEKKLESIA_HOST`, `DJANGO_SECRET_KEY` (at least 50 random characters), `LIBREEKKLESIA_WEB_IMAGE` and `LIBREEKKLESIA_CADDY_IMAGE`, and run `docker compose up --detach --no-build --pull never`. Automatic security updates for the system are then yours to set up. This path is not tested.
