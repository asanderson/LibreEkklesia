# Administration guide

How to run a LibreEkklesia install day to day. For version 0.1, and for the person who installed it with [`installation.md`](installation.md).

**What 0.1 is.** A foundation release with no church features yet, so there are no accounts, no pages and no church data to administer. This guide covers what exists: the server side. The plan is that everything after the install happens in the web admin (`scope-decisions.md`, section 2); [What the web admin will take over](#what-the-web-admin-will-take-over) lists what is planned and where each part stands.

Commands in this guide are run on the server. The blocks marked "checked" are run by the project's tests on every change, word for word, so they are known to work.

## What is installed where

| Where | What |
|---|---|
| `/opt/libreekklesia` | The install's folder. Its files are root's alone to read and to change, so commands that read them start with `sudo`. |
| `/opt/libreekklesia/compose.yaml` | The release's description of the three containers. Do not edit it: the next install replaces it. |
| `/opt/libreekklesia/.env` | The site's address, its secret key and the two container images, named by digest. Readable by root only. Keep it secret. |
| `/opt/libreekklesia/release.json` and `release.json.sigstore.json` | The installed release and its signature. |
| `/opt/libreekklesia/install.py` and `uninstall.py` | The installed release's scripts. |
| `/opt/libreekklesia/bin/cosign` | The tool the installer checks signatures with. |
| `/etc/apt/apt.conf.d/52libreekklesia` | The installer's settings for Ubuntu's automatic security updates. |
| Docker volume `libreekklesia_data` | The database, one SQLite file. |
| Docker volume `libreekklesia_media` | Uploaded files. Empty in 0.1. |
| Docker volume `libreekklesia_site` | The generated public site. Empty in 0.1. |
| Docker volumes `libreekklesia_caddy-data` and `libreekklesia_caddy-config` | The web server's certificates and keys. |

The three containers, by the names their commands use:

| Name | What it does |
|---|---|
| `caddy` | The web server. The only one that listens on the network: ports 80 and 443. It gets and renews the HTTPS certificate on its own. |
| `web` | The application (Django under Gunicorn). Only `caddy` can reach it. |
| `worker` | Runs background jobs. Exactly one may run. |

`docker compose` commands take these names, as in `logs caddy`. Docker's own lists, such as `docker ps`, show them in full: `libreekklesia-caddy-1`, `libreekklesia-web-1` and `libreekklesia-worker-1`.

Docker starts the containers again after a restart of the server, and after a crash. A container that you stopped yourself stays stopped until you start it.

## Everyday commands

Checked:

<!-- commands: status -->
```bash
cd /opt/libreekklesia
sudo docker compose ps
sudo docker compose logs --tail 50
sudo docker compose exec -T web python healthcheck.py && echo "The application answers."
```

- `ps` lists the containers. `web` should be "healthy" and all three "running".
- `logs` shows the last lines each container wrote. Add a name, such as `logs caddy`, for one container, and `--follow` to keep watching.
- The last line runs the application's own health check inside its container.

From any other machine, `https://church.example.org/api/health` (with your site's address) answers `{"status": "ok"}` when the web server and the application are both up.

To stop and start everything, or restart it:

```bash
cd /opt/libreekklesia
sudo docker compose stop
sudo docker compose start
sudo docker compose restart
```

The logs stay on the server and are kept small: Docker keeps the last 30 MB for each container. Nothing is sent to an outside service.

## Updates

**LibreEkklesia.** 0.1 does not update itself. Automatic updates with a snapshot and a rollback are the next piece of work (`plan.md`, P0-14); until they arrive, move to a newer release by hand, as "Move to a newer release" in [`installation.md`](installation.md) describes. To hear about releases, open https://github.com/asanderson/LibreEkklesia, choose Watch, then Custom, then Releases.

**Ubuntu.** The installer turned on Ubuntu's automatic security updates. If you chose automatic restarts, the server restarts at the time you gave when an update needs it, and the site is away briefly. Without them, restart the server yourself now and then (`sudo reboot`), or kernel updates never take effect. To change the choice, run the installer again with `--auto-reboot`, `--no-auto-reboot` or `--reboot-time`, as under [Change the site's address](#change-the-sites-address).

**Docker.** It comes from Ubuntu's own packages. Ubuntu publishes security fixes for Docker itself (`docker.io`) where the automatic updates pick them up; when Docker is updated, the containers restart. Docker Compose (`docker-compose-v2`) and other packages get their ordinary updates only when you ask for them, so do that now and then:

```bash
sudo apt-get update
sudo apt-get upgrade
```

## Back up and restore by hand

0.1 has no backup feature, and it holds no church data yet. Automatic, encrypted backups with a restore test in the web admin are planned with the public site, the plan's drop 1 (`plan.md`, D1-03). Until then, this is how to copy an install's data and bring it back. The site is away while the copy is made.

Back up. Checked:

<!-- commands: backup -->
```bash
cd /opt/libreekklesia
sudo docker compose stop
sudo install --mode 600 /dev/null "$HOME/libreekklesia-backup.tar.gz"
sudo tar --create --gzip --numeric-owner --file "$HOME/libreekklesia-backup.tar.gz" --directory /var/lib/docker/volumes libreekklesia_data libreekklesia_media libreekklesia_site libreekklesia_caddy-data libreekklesia_caddy-config
sudo docker compose start
```

The `install` line makes the backup file first, readable by root only: the backup is not encrypted, and it holds the database and the certificate keys. Also keep a copy of `/opt/libreekklesia/.env`. Move both files off the server, encrypt them before they go anywhere you do not control, and delete the server's copy of the backup once it is safe elsewhere.

Restore, on the same server or on a new one where the same release is installed. **It replaces everything the site holds** with what the backup held: whatever was added after the backup is gone. Checked:

<!-- commands: restore -->
```bash
cd /opt/libreekklesia
sudo docker compose stop
for volume in libreekklesia_data libreekklesia_media libreekklesia_site libreekklesia_caddy-data libreekklesia_caddy-config; do
  sudo find "/var/lib/docker/volumes/$volume/_data" -mindepth 1 -delete
  sudo tar --extract --gzip --numeric-owner --file "$HOME/libreekklesia-backup.tar.gz" --directory "/var/lib/docker/volumes/$volume/_data" --strip-components 2 "$volume/_data"
done
sudo docker compose start
```

For each of the five volumes, the `find` line empties it first. Without that the backup would be laid over what is there, and files newer than the backup would stay: pages that the restored database no longer knows, or helper files of the database that is being replaced. The `tar` line then takes that volume's files out of the backup, and nothing else, and puts them inside the volume's own folder. So a backup file that someone has changed on the way cannot write anywhere else on the server. Restore only a backup that you made yourself and kept safe all the same: what it holds becomes the site.

For a new server: put the saved `.env` in place before you run the installer, so that it keeps the old secret key and address. Then restore as above.

```bash
sudo install --directory --mode 755 /opt/libreekklesia
sudo install --mode 600 .env /opt/libreekklesia/.env
```

The containers must be stopped while the copy is made. The database runs in a mode (write-ahead logging) in which a copy taken from a running site can be incomplete; with everything stopped, a plain copy of the volume is whole.

## Change the site's address

Point the new host name to the server, then run the installer again with the new name. It keeps the installed version and all data:

```bash
sudo python3 -I /opt/libreekklesia/install.py --yes --version 0.1.0 --host new.example.org
```

Give the version that is installed, so that nothing else changes; `sudo grep '"version"' /opt/libreekklesia/release.json` shows it. The same command with another option in place of `--host` changes that setting.

## Certificates

The web server gets a certificate for the site's address from a public certificate authority (Let's Encrypt by default) and renews it without help. This needs the host name to point to the server and ports 80 and 443 to be open. With the address `localhost`, the certificate comes from the server's own authority instead, and browsers warn about it.

## Security notes

- Keep ports 80 and 443 (TCP) and 443 (UDP) open to the internet, and nothing else except your own way in (SSH). No other part of LibreEkklesia listens on the network.
- `/opt/libreekklesia/.env` holds the site's secret key, which signs the site's security tokens. Anyone who reads it could forge them. It is readable by root only; keep it that way.
- The containers run without root rights, with a read-only file system and no extra privileges. The application cannot reach Docker.
- Every release is signed, and the installer installs nothing whose signature does not check out. [`releasing.md`](releasing.md) says how to check a release yourself.
- 0.1 has no accounts, so there is no password or sign-in to manage yet.
- Report a security problem privately, as [`SECURITY.md`](../SECURITY.md) describes.

## If something is wrong

| What you see | What to check |
|---|---|
| The browser cannot connect | Is the server up? `sudo docker compose ps` in `/opt/libreekklesia`. Are ports 80 and 443 open in the cloud provider's firewall? |
| A certificate warning | Does the host name point to this server? `sudo docker compose logs caddy` shows why a certificate was refused. |
| `web` is not "healthy" | `sudo docker compose logs web`. The application refuses to start when its settings in `.env` are missing or wrong. |
| "Another task worker holds …" in the worker's log | Two workers were started. Run `sudo docker compose up --detach --no-build --pull never --remove-orphans` to return to one of each container. |
| The disk is full | `df -h`. Earlier releases' images take space: `sudo docker image prune --all` removes every image that no container uses, after asking. |

When you ask for help or report a bug, include the version from `/opt/libreekklesia/release.json` (read it with `sudo`) and the output of the checked commands under [Everyday commands](#everyday-commands). Leave out `.env`.

## What the web admin will take over

None of this exists in 0.1. Each line is a decision already made (`scope-decisions.md`, section 6) with the task that will build it (`plan.md`).

| Planned | Task |
|---|---|
| A setup wizard that creates the first admin, who must register a passkey or an authenticator | D1-01 |
| Email through the church's own mail account, with a test message | D1-02 |
| Automatic, encrypted backups to storage off the server | D1-03 |
| A restore test from the admin | D1-04 |
| Staff accounts by invitation, approved by an admin, with a second factor enforced | D1-05 |
| An audit trail of sensitive actions | D1-06 |
| A health page and the update status, with an "Update now" button | D1-07 |
| Automatic updates with a snapshot and a rollback | P0-14, D1-25 |

## Remove LibreEkklesia

See "Uninstall" in [`installation.md`](installation.md).
