# Deploying the bot to a VPS (Ubuntu) from scratch

[Українська версія](DEPLOY.uk.md)

Goal: the bot runs 24/7 without your computer and restarts itself after a crash or a server reboot.

## Before you start

- Stop the bot on your computer when you start it on the server. Two instances with the same token cannot run at once (you will get a `Conflict` error).
- The `.env` file contains the bot token. Do not show it to anyone. If the token has ever leaked, create a new one in @BotFather with `/revoke`.

## 1. Create an SSH key (instead of a password)

Some servers (for example with Ubuntu 26.04) accept only SSH keys. A key is a pair of files: a **public** one (you may give it to the provider) and a **private** one (never show it or upload it anywhere).

In **PowerShell** on your computer:

```
ssh-keygen -t ed25519
```

Press Enter at every question (default folder; a passphrase is optional). Then print the public key:

```
type $env:USERPROFILE\.ssh\id_ed25519.pub
```

You will see one long line starting with `ssh-ed25519`. Copy it **completely**. Never send the file `id_ed25519` (without `.pub`) to anyone.

## 2. Rent a server

1. Pick a VPS provider (the smallest plan is enough: 1 CPU, 1 GB RAM, 10 GB disk).
2. Template: **Ubuntu Server 24.04 or 26.04 LTS** (Docker supports both).
3. Under Login Method choose **SSH keys**, press **Add new**, name the key (for example `my-pc`) and paste the copied line. Save it and select this key for the server.
4. Leave the Initialization script field empty.
5. After creation find the server's **IP address** and the **user name** to log in (usually `root` or `ubuntu`, see the provider's hint).

## 3. Connect to the server

In PowerShell (use your own IP and user name):

```
ssh root@123.45.67.89
```

At `Are you sure you want to continue connecting` type `yes`. It will not ask for a password because you log in with the key. All commands of steps 4-7 are run **on the server**. If the user name is not `root`, add `sudo` before the Docker installation commands.

## 4. Install Docker

```
curl -fsSL https://get.docker.com | sh
```

Check: `docker --version` should print a version.

## 5. First check that the server IP is not blocked

This is the most important step. Vinted blocks data-center IPs more often than home ones, so before configuring anything find out whether this server is let in at all.

Create the folder and leave the server to upload the files:

```
mkdir -p /opt/vinted-bot
exit
```

Now **on your computer** (PowerShell), in the bot folder:

```
cd C:\path\to\VintedBot
scp -r app tools requirements.txt Dockerfile docker-compose.yml .dockerignore .env root@123.45.67.89:/opt/vinted-bot/
```

(Use your own IP.) Then connect again (`ssh root@IP`) and run:

```
cd /opt/vinted-bot
touch proxies.txt
docker compose build
docker compose run --rm --no-deps bot python /app/probe_403.py none
```

Look at the output:

- The line "Direct request from the server for comparison" ends with `HTTP 200`: **all good, go to step 6.**
- `HTTP 403` or `429`: this IP is blocked. Options: recreate the server in another data center or at another provider and repeat the check, or use proxies (see "Proxies" below).

## 6. Start the bot

```
cd /opt/vinted-bot
docker compose up -d
```

Check:

```
docker compose ps                    # state: should be "running"
docker compose logs -f --tail 50     # live logs (exit: Ctrl+C, the bot keeps running)
```

The logs should contain `Start polling` and `Mode: fast API`. Send `/status` to the bot in Telegram.

The bot now starts automatically after a server reboot.

## 7. Moving your searches

The easiest way: add your searches again by sending the links. The bot marks the old listings as seen by itself, so there will be no spam.

## Everyday commands (on the server, in `/opt/vinted-bot`)

| What | Command |
|---|---|
| View logs | `docker compose logs -f --tail 100` |
| Restart | `docker compose restart` |
| Stop | `docker compose down` |
| State | `docker compose ps` |

## Updating the code

On your computer upload the changed files (an example for two files):

```
scp app\client.py app\monitor.py root@123.45.67.89:/opt/vinted-bot/app/
```

Then on the server:

```
cd /opt/vinted-bot
docker compose up -d --build
```

The database (searches and the list of seen listings) is **kept**.

## Manual database copy

```
cd /opt/vinted-bot
docker compose cp bot:/data/vinted.db ./vinted-backup.db
```

## If something goes wrong

- **`Conflict: terminated by other getUpdates request`**: another instance of the bot is still running somewhere (for example on your computer). Stop it.
- **Constant `403` / `429` in the logs**: Vinted limits this IP. Raise `CHECK_INTERVAL` in `.env` (for example to 3) and run `docker compose up -d`, or switch to proxies.
- **The bot does not answer**: `docker compose logs --tail 100`, check the token in `.env`.
- **You changed `.env`**: run `docker compose up -d` to apply it (it recreates the container).

## Backups and restoring

Once a day the bot creates a copy of the database, keeps the last 7 on the server (in the `/data/backups` volume) and sends the file `vinted-....db.gz` to the admin in Telegram. You can also make one by hand: "🛠 Admin panel → 💾 Backup".

**Save the files from Telegram on your computer.** Copies on the server itself will not help if you lose the server.

### How to restore the database from a copy

1. Unpack `vinted-....db.gz` (7-Zip on Windows) to get a `.db` file. Rename it to `vinted.db`.
2. Upload it to the server: `scp vinted.db root@IP:/opt/vinted-bot/`
3. On the server:
```
cd /opt/vinted-bot
docker compose down
docker compose run --rm -v /opt/vinted-bot/vinted.db:/restore.db bot sh -c "cp /restore.db /data/vinted.db"
docker compose up -d
```
After that all users, searches and plans return to the state at the time of the copy.

## Proxies (for fast checks)

1. Copy `proxies.example.txt` to `proxies.txt` in `/opt/vinted-bot`, next to `docker-compose.yml`. One proxy per line: `http://login:password@host:port`, `login:password@host:port`, `host:port:login:password` or `host:port` (if the proxy authorizes by the server IP).
2. `docker-compose.yml` mounts it into the container. The file never goes into the image, and passwords are never printed to the log.
3. If the file has proxies, **all** requests to Vinted go through them only (in turn). An IP that got a 429/403 is disabled for a while, the others keep working.
4. Pool state: `/status` from the admin (the line "Proxies: N active of M").
5. Check a list of proxies before using it (the bot keeps running; the working proxies are saved to `proxies.ok.txt`):
```
cd /opt/vinted-bot
docker compose run --rm --no-deps --user root -v /opt/vinted-bot:/out -v /opt/vinted-bot/proxies.txt:/proxies.txt:ro bot python /app/probe_proxy.py /proxies.txt
```
If proxies answer `HTTP 403`, Cloudflare blocks their address ranges: ask the provider for addresses from other ranges ("residential" or "mobile").
6. Speed: `CHECK_INTERVAL=0.1` in `.env` and a plan interval from 0.1 s in the admin panel.

## Interface language

The bot speaks English and Ukrainian. New users get the language of their Telegram client (Ukrainian if it is Ukrainian, otherwise English). A user can change it in "⚙️ Settings → 🌐 Language" or with `/lang`; the choice is stored per user. All texts live in one file, `app/i18n.py`: to add another language, add its code to `LANGS` and one more translation to every entry.
