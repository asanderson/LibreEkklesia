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

1. Log in to the server and download the installer from the newest release:

   ```bash
   curl --fail --location --remote-name https://github.com/asanderson/LibreEkklesia/releases/latest/download/install.py
   ```

   A new release spends its first 3 days on the pilot channel before GitHub lists it as the latest. To get one of those, or any exact version, name its tag instead:

   ```bash
   curl --fail --location --remote-name https://github.com/asanderson/LibreEkklesia/releases/download/v0.1.0/install.py
   ```

2. Run it:

   ```bash
   sudo python3 install.py
   ```

3. Answer its questions. Enter takes the answer shown in brackets.

   | Question | Default | What it means |
   |---|---|---|
   | Site address | `localhost`, or the address of an earlier install | The host name people will type. It must already point to this server. |
   | Release channel, public or pilot | `public` | Which release to install: the newest one on the public channel, or the newest one on the pilot channel, where every release spends its first 3 days. |
   | Restart automatically at 03:00, server time, when an update needs it? | Yes, or an earlier install's choice | Some of Ubuntu's security updates only take effect after a restart of the server. |
   | Install now? | Yes | Nothing has changed before this answer. |

4. When it says "LibreEkklesia 0.1.0 is running", open the address it prints, such as `https://church.example.org/app/`. The first visit can take a minute while the certificate is issued.

## Install without questions

With `--yes` the installer asks nothing. Give what differs from the defaults as options:

```bash
sudo python3 install.py --yes --host church.example.org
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

1. Checks that it runs as root on Ubuntu 24.04 LTS, x86-64.
2. Settles what to install: the site's address and the release. For a channel it asks GitHub which release that is; for `--version` it asks nothing.
3. Refuses a release older than the one already installed.
4. Installs `unattended-upgrades` and, unless Docker Compose is there already, Docker and Docker Compose from Ubuntu's own packages (`docker.io`, `docker-compose-v2`). No other package source is added.
5. Turns on Ubuntu's automatic security updates, with restarts if you chose them, in `/etc/apt/apt.conf.d/52libreekklesia`.
6. Downloads cosign, the tool that checks signatures, and checks it against a hash that is fixed in the installer.
7. Downloads the release's `release.json` and checks its signature: this project's Release workflow must have signed it, for this release's tag and commit ([`releasing.md`](releasing.md)).
8. Downloads the release's `compose.yaml`, `install.py` and `uninstall.py` and checks each against its hash in `release.json`. Checks the signature of both container images.
9. Pulls the images by the digests in `release.json`, writes `/opt/libreekklesia/.env` and starts the containers. An earlier install's secret key, address and other settings are kept.
10. Waits until the containers are healthy and the web server answers, then records the release as installed.

The containers and files of a running install are not touched before step 9. If a signature or a hash does not check out, nothing is installed.

## Check the installer first (optional)

The installer checks everything it downloads, but it cannot check itself. To check it before you run it, on any machine with [cosign](https://github.com/sigstore/cosign) 3 or newer and `jq`, follow "Check a release" in [`releasing.md`](releasing.md), which verifies `release.json`. Then compare the installer with the hash that the signed `release.json` names:

```bash
jq -r '.files["install.py"] | ltrimstr("sha256:")' release.json
sha256sum install.py
```

Both lines must show the same hash.

## Move to a newer release

Until the updater arrives (`plan.md`, P0-14), a newer release is installed by hand. Make a backup first ([`administration.md`](administration.md)), then download the newer release's installer and run it, as in [Install](#install). It keeps the site's address, its secret key and all data, and it stops if the new version does not start.

If the new version does not start, the installer says so and leaves the earlier version on record. Run the earlier release's installer again with `--version` and the earlier version to go back to it, and restore your backup if the newer version had already changed the database.

The installer never installs a version older than the one on record.

## Uninstall

The installer leaves the uninstaller on the server:

```bash
sudo python3 /opt/libreekklesia/uninstall.py
```

It asks before it removes anything, and both of its questions default to No:

| Question | Default | What Yes does |
|---|---|---|
| Remove LibreEkklesia? | No | Stops and removes the containers, their network and their images, the automatic-update settings the installer wrote, and the files in `/opt/libreekklesia`. |
| Delete the church's data too? This cannot be undone. | No | Also deletes the database, uploaded files, the generated site and the web server's certificates. You must then type `DELETE`. |

Without questions:

```bash
sudo python3 /opt/libreekklesia/uninstall.py --yes                # keeps the data
sudo python3 /opt/libreekklesia/uninstall.py --yes --delete-data  # deletes the data too
```

| | Data kept (the default) | With `--delete-data` |
|---|---|---|
| Containers, network, images | Removed | Removed |
| `/etc/apt/apt.conf.d/52libreekklesia` | Removed | Removed |
| Database, uploads, generated site, certificates (Docker volumes) | Kept | Deleted |
| `/opt/libreekklesia/.env` (secret key and address) | Kept | Deleted |
| `/opt/libreekklesia/uninstall.py` | Kept, to delete the data later | Deleted |
| Everything else in `/opt/libreekklesia` | Removed | Removed |
| Docker, Ubuntu's packages and Ubuntu's own update settings | Left alone | Left alone |

A later install on the same server finds kept data and the kept `.env` and uses them again. To delete kept data later, run the kept script with `--yes --delete-data`.

Docker stays because other software may use it. If nothing else does: `sudo apt-get remove docker.io docker-compose-v2`.

## If something goes wrong

| The installer says | What to do |
|---|---|
| "This installer supports Ubuntu 24.04 LTS on x86-64 only" | Use a server with that system, or see [Other systems](#other-systems). |
| "There is no release on the public channel yet" | Run again with `--channel pilot`, or wait until the release has been out for 3 days. |
| "cosign could not confirm that the Release workflow signed …" | Do not install. Try again later; if it repeats, report it as [`SECURITY.md`](../SECURITY.md) describes. |
| "… has the hash …, not the …" | The same: a downloaded file is not the one the release signed. |
| "The containers did not start" | Read the logs with the command it prints. A common cause is another web server holding port 80 or 443. |
| "The web server does not answer for … on port 80" | Read Caddy's logs with the command it prints. |
| "This server runs version …" | The release you asked for is older than the one installed. |

The site answers but the browser warns about the certificate: with `localhost` that is expected, because the certificate comes from the server's own authority. With a real host name, check that the name points to this server and that ports 80 and 443 are open, then read Caddy's logs:

```bash
cd /opt/libreekklesia
sudo docker compose logs caddy
```

## Other systems

Ubuntu 24.04 LTS on x86-64 is the one supported system (`stack-decisions.md`, section 12), because that is where every release is test-installed. The images are built for x86-64 only.

On another Linux system with Docker and Docker Compose you can do by hand what the installer does: check the release as [`releasing.md`](releasing.md) describes, pull the two images by their digests, put the release's `compose.yaml` in a folder with a `.env` file that sets `LIBREEKKLESIA_HOST`, `DJANGO_SECRET_KEY` (at least 50 random characters), `LIBREEKKLESIA_WEB_IMAGE` and `LIBREEKKLESIA_CADDY_IMAGE`, and run `docker compose up --detach --no-build`. Automatic security updates for the system are then yours to set up. This path is not tested.
