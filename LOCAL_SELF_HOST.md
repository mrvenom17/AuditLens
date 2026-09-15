# Self-hosting AuditLens

How to run the whole stack on hardware you control. Two modes:

| | Mode A — Local only | Mode B — Pilot over the internet |
|---|---|---|
| Who can reach it | Only this machine | Anyone you give the URL and an invite code |
| Transport | `http://localhost` | HTTPS through a Cloudflare Tunnel |
| Compose files | `docker-compose.yml` | `docker-compose.yml` + `docker-compose.prod.yml` |
| Use it for | Trying it out, demos, development | Letting pilot testers use it |
| Cost | $0 | $0 (a domain on Cloudflare is the only prerequisite) |

For development without containers (hot reload, running tests), use the
[README quick start](README.md#quick-start) instead.

> AuditLens is proprietary. Self-hosting it does not change the terms in
> [`LICENSE`](LICENSE).

---

## Contents

1. [What runs](#1-what-runs)
2. [Prerequisites](#2-prerequisites)
3. [Get the code](#3-get-the-code)
4. [Mode A — Local only](#4-mode-a--local-only)
5. [Mode B — Pilot over the internet](#5-mode-b--pilot-over-the-internet)
6. [Onboarding testers](#6-onboarding-testers)
7. [Backups and restore](#7-backups-and-restore)
8. [Updating](#8-updating)
9. [Day-to-day operations](#9-day-to-day-operations)
10. [Security checklist and known gaps](#10-security-checklist-and-known-gaps)
11. [Troubleshooting](#11-troubleshooting)

---

## 1. What runs

```
             browser
                │  HTTPS (Mode B)  /  http://localhost:3000 (Mode A)
                ▼
   ┌───────── tunnel (Mode B only, outbound connection to Cloudflare)
   │   /api/*   ─────────────►  api     FastAPI, port 8000
   │   anything else ────────►  web     Next.js, port 3000 ──► api
   └──────────────────────────────────────────────────────────────
                                api ◄──► db      Postgres 16 + pgvector
                             worker ◄──► db      extraction, OCR, rule engine
                        api, worker ──► evidence volume (uploaded files)
                             backup ──► db      scheduled pg_dump (Mode B only)
```

| Service | Job | Memory limit (Mode B) |
|---|---|---|
| `db` | Postgres 16 with pgvector | none |
| `migrate` | Applies database migrations, then exits | none |
| `api` | HTTP API | 1 GB |
| `worker` | Extracts text and OCR, pulls out facts, runs the rule engine | 4 GB |
| `web` | The frontend | none |
| `tunnel` | Cloudflare Tunnel — the only way in (Mode B) | none |
| `backup` | Scheduled database dump (Mode B) | none |

Data lives in three Docker volumes: `auditlens_db_data` (the database),
`auditlens_evidence_data` (uploaded evidence) and `auditlens_model_cache` (the
embedding model).

## 2. Prerequisites

**Machine**

- 64-bit Linux server (Ubuntu 22.04 or 24.04 is what the stack was built for) or,
  for Mode A, macOS or Windows with Docker Desktop.
- **8 GB RAM** recommended — the worker alone is allowed 4 GB — and 2+ CPU cores.
- **20 GB+ free disk** for images (the worker image carries PyTorch) plus
  evidence, which grows and is never deleted.
- Internet access for building images and the first embedding-model download.
- For Mode B, a machine that stays on. A laptop that sleeps takes the pilot
  offline.

All base images are multi-architecture, so arm64 should work, but only x86-64
has been exercised.

**Software**

- Docker Engine 24+ with **Docker Compose v2.24 or newer**. The production
  overlay uses `!reset`, which older Compose versions reject.
  ```bash
  docker compose version
  ```
- Git.
- Python 3 on the host, only to generate secrets.

**For Mode B only**

- A Cloudflare account (the free plan is enough).
- A domain whose DNS is managed by Cloudflare.

## 3. Get the code

The repository is private; you need access to it.

```bash
git clone https://github.com/mrvenom17/AuditLens.git
cd AuditLens
```

---

## 4. Mode A — Local only

Everything binds to `127.0.0.1`, so nothing is reachable from other machines.
Mode A uses **no** `deploy/.env` — if one exists in this checkout, the commands
below run Mode B instead.

### 4.1 Configure

From the repository root:

```bash
cp backend/.env.example backend/.env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Edit `backend/.env`:

- `SESSION_SECRET` — paste the generated value.
- `LLM_API_KEY` — leave **blank** unless you have an Anthropic key. Never put a
  placeholder there: any non-blank value is used, and every AI call would then
  fail against the real API instead of skipping cleanly.
- `DATABASE_URL` and `FILE_STORAGE_PATH` are overridden inside the containers;
  leave them as they are.

### 4.2 Build and start

```bash
cd deploy
docker compose build                      # the first build takes a while: PyTorch
docker compose up -d db
docker compose run --rm migrate
docker compose up -d api worker web
```

### 4.3 First-time setup

```bash
# Load the 205-control PCI DSS starter set. --embed also downloads the
# embedding model (~130 MB) for evidence discovery; drop it to skip that.
docker compose exec worker python -m app.corpus.loader --embed

# Your admin account. You are prompted for a password (12+ characters).
docker compose exec api python -m app.scripts.seed_admin create \
    --email you@example.com --name "Your Name" --role admin
```

An admin manages accounts and invite codes but cannot create or finalize
audits. To try the audit workflow, also create a reviewer account:

```bash
docker compose exec api python -m app.scripts.seed_admin create \
    --email you+reviewer@example.com --name "Your Name" --role reviewer \
    --clone-starter-corpus
```

Open **http://localhost:3000**.

### 4.4 Stop and start

```bash
docker compose stop          # stop, keep everything
docker compose up -d         # start again
```

Mode A runs with `ENVIRONMENT=local`: cookies are not marked Secure and the API
docs are enabled. **Do not publish these ports to a network.** To let anyone
else in, use Mode B.

---

## 5. Mode B — Pilot over the internet

The production overlay removes every published port, requires real secrets,
turns on log rotation, resource limits and read-only filesystems, and adds the
tunnel and backup services. The machine needs **no inbound firewall ports** —
the tunnel connects outbound to Cloudflare.

### 5.1 Create the tunnel

In the Cloudflare dashboard, open **Zero Trust → Networks → Tunnels**:

1. **Create a tunnel** → type **Cloudflared** → name it (e.g. `auditlens`).
2. On the install screen, copy the **token** — the long string after `--token`
   in the command it shows. You do not run that command; the `tunnel` container
   does it.
3. Add **two public hostname routes** for the same hostname
   (e.g. `auditlens.example.com`), in this order:

   | Order | Path | Service |
   |---|---|---|
   | 1 | `^/api/.*` | `http://api:8000` |
   | 2 | *(empty)* | `http://web:3000` |

   The `/api` route must come first, or the frontend swallows every API call.
   The service hosts are compose service names; the tunnel container resolves
   them on the internal network.

### 5.2 Two env files

Mode B reads **both** files, for different things:

| File | Read by | Put here |
|---|---|---|
| `deploy/.env` | Docker Compose itself, to choose the compose files and fill `${...}` in them | `COMPOSE_FILE`, `POSTGRES_*`, `DATABASE_URL`, `SESSION_SECRET`, `LLM_API_KEY`, `CORS_ALLOWED_ORIGIN`, `TUNNEL_TOKEN`, `BACKUP_*` |
| `backend/.env` | The `api`, `worker` and `migrate` containers, directly | `OCR_*`, `LLM_MODEL`, `EMBEDDING_*`, `MAX_UPLOAD_SIZE_MB`, `RULE_ENGINE_VERSION`, `CONTROL_CORPUS_VERSION`, `SIGNUP_MAX_FAILED_ATTEMPTS`, `SIGNUP_WINDOW_MINUTES` |

For every variable in the first row, the value from `deploy/.env` wins over
anything in `backend/.env`. `backend/.env` **must exist** even if you change
nothing in it — every compose command fails without it.

`deploy/.env` sets `COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml`, so
every plain `docker compose` command run from `deploy/` includes the production
overlay. You never type `-f`, and cannot forget it.

### 5.3 Configure

From the repository root:

```bash
cp backend/.env.example backend/.env
cp deploy/.env.example deploy/.env
chmod 600 backend/.env deploy/.env

# Run twice: one value for SESSION_SECRET, one for POSTGRES_PASSWORD.
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Edit `deploy/.env`:

| Variable | Set to |
|---|---|
| `POSTGRES_PASSWORD` | A generated value |
| `DATABASE_URL` | `postgresql+psycopg://auditlens_app:CHANGE_ME@db:5432/auditlens`, with `CHANGE_ME` replaced by your `POSTGRES_PASSWORD` — user, password and database must match the three `POSTGRES_*` values |
| `SESSION_SECRET` | The other generated value |
| `LLM_API_KEY` | Blank, or your Anthropic key |
| `CORS_ALLOWED_ORIGIN` | `https://auditlens.example.com` — your hostname, `https`, no trailing slash |
| `TUNNEL_TOKEN` | The token from 5.1 |

Generated `token_urlsafe` values are safe inside a URL. If you choose your own
password, avoid `@ : / ? #`, or URL-encode them in `DATABASE_URL`.

In `backend/.env`, choose the OCR provider — see
[OCR providers](README.md#ocr-providers). The default, `tesseract`, is installed
in the worker image and sends nothing anywhere.

### 5.4 Build, migrate, start

```bash
cd deploy
docker compose config --quiet      # validates both files and every required variable
docker compose build
docker compose up -d db
docker compose run --rm migrate    # if this fails, stop and read the error
docker compose up -d
```

Migrations are deliberately a separate step. If `migrate` fails, do not start
the rest of the stack against a half-migrated database.

### 5.5 First-time setup

```bash
docker compose exec worker python -m app.corpus.loader --embed
docker compose exec api python -m app.scripts.seed_admin create \
    --email you@example.com --name "Your Name" --role admin
```

### 5.6 Verify

```bash
docker compose ps                  # everything Up; migrate exited 0

# Readiness from inside the network (no ports are published):
docker compose exec api python -c \
  "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health/ready').read())"

# Through the tunnel. The API route answers with a JSON 401:
curl -s https://auditlens.example.com/api/auth/me

# Nothing is published on the host — expect no output:
docker compose config | grep -A2 'ports:'
```

Then open `https://auditlens.example.com/login` and sign in as your admin.

---

## 6. Onboarding testers

Commands in this and later sections run from `deploy/`, in whichever mode you
set up.

Issue an invite code per channel, so you can see which one converts:

```bash
docker compose exec api python -m app.scripts.seed_admin invite-code create \
    --max-uses 5 --expires-days 30 --note "LinkedIn Sept post"
```

The code is printed **once** — only its hash is stored. Send the tester:

1. `https://auditlens.example.com/signup` and the invite code;
2. the disclosure in [`docs/11_PILOT.md`](docs/11_PILOT.md), before they upload
   anything;
3. a copy of the pilot terms in [`LICENSE`](LICENSE).

Signup always creates a **reviewer** account, and a new user's first screen asks
them to take the starter set or import their own ruleset. Testers cannot see
each other's audits, controls or documents; neither can an admin.

Signups are limited to 10 failed attempts per client IP per 15 minutes. That
limit identifies clients by the `CF-Connecting-IP` header Cloudflare sets —
one more reason the API must never have a published port.

---

## 7. Backups and restore

### What is and is not covered

| Data | Covered by | Where |
|---|---|---|
| Database | The `backup` service, daily by default (`BACKUP_INTERVAL_SECONDS`) | `deploy/backups/*.sql.gz` |
| Uploaded evidence | **Nothing automatic** | `auditlens_evidence_data` volume |
| Embedding model | Nothing needed — it re-downloads | `auditlens_model_cache` volume |

Both backups sit on the same disk as the data until you copy them elsewhere.

### Back up the evidence files

```bash
docker run --rm \
  -v auditlens_evidence_data:/data:ro \
  -v "$PWD/backups":/backups \
  alpine tar czf "/backups/evidence-$(date -u +%Y%m%dT%H%M%SZ).tar.gz" -C /data .
```

Schedule it with cron if testers upload real files.

### Copy backups off the machine

Any tool works — an external drive, `rsync` to another host, or `rclone` to
cloud storage. For example:

```bash
rsync -a backups/ backup-user@other-host:/srv/auditlens-backups/
```

### Test a restore — do this once before inviting testers

Restore into a throwaway database, never production:

```bash
docker run -d --name auditlens-restore-test -e POSTGRES_PASSWORD=test pgvector/pgvector:pg16
until docker exec auditlens-restore-test pg_isready -U postgres >/dev/null 2>&1; do sleep 1; done

gunzip -c backups/auditlens-YYYYMMDDTHHMMSSZ.sql.gz \
  | docker exec -i auditlens-restore-test psql -q -U postgres

docker exec auditlens-restore-test psql -U postgres -c "select count(*) from users"
docker rm -f auditlens-restore-test
```

### Restore production

Only after data loss. Stop the app, restore into an empty database, then start:

```bash
docker compose stop api worker web tunnel backup
docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
gunzip -c backups/auditlens-YYYYMMDDTHHMMSSZ.sql.gz \
  | docker compose exec -T db sh -c 'psql -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

# Evidence, if you backed it up:
docker run --rm -v auditlens_evidence_data:/data -v "$PWD/backups":/backups \
  alpine tar xzf /backups/evidence-YYYYMMDDTHHMMSSZ.tar.gz -C /data

docker compose up -d
```

---

## 8. Updating

```bash
# 1. Back up first. Not every migration can be reversed; a restore is the rollback.
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' \
  | gzip > "backups/pre-update-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"

# 2. Get the new version and rebuild.
git pull
docker compose build

# 3. Migrate, then restart.
docker compose run --rm migrate
docker compose up -d
```

After pulling, compare `backend/.env.example` and `deploy/.env.example` with
your copies; new settings appear there first.

**Rolling back:** check out the previous commit, rebuild, and — if the update
ran a migration — restore the pre-update dump as in
[Restore production](#restore-production).

---

## 9. Day-to-day operations

```bash
docker compose ps                              # status
docker compose logs -f --tail=100 api worker   # follow logs
docker compose restart worker                  # restart one service
docker compose stop                            # stop, keep all data
docker compose up -d                           # start
```

- **After a reboot:** services restart on their own (`restart: unless-stopped`)
  as long as Docker starts at boot — `sudo systemctl enable docker` on Linux.
- **Disk:** watch free space on the disk holding Docker volumes; evidence
  accumulates. `docker system df -v` shows volume sizes.
- **Logs** rotate at 10 MB × 5 files per service, and are not a durable audit
  trail.
- **Deactivating a tester** revokes their sessions immediately: Admin → Users in
  the web app.
- **Removing everything:** `docker compose down` keeps the data volumes.
  `docker compose down -v` **deletes the database and all evidence
  permanently.**

---

## 10. Security checklist and known gaps

Before inviting anyone:

- [ ] `SESSION_SECRET` and `POSTGRES_PASSWORD` are freshly generated, not copied from an example.
- [ ] `CORS_ALLOWED_ORIGIN` is your `https://` hostname.
- [ ] `docker compose config | grep -A2 'ports:'` prints nothing.
- [ ] The host firewall allows no inbound traffic the pilot needs (the tunnel is outbound), and SSH is restricted.
- [ ] A database restore has been tested ([section 7](#test-a-restore--do-this-once-before-inviting-testers)).
- [ ] Backups — database *and* evidence — are copied off the machine.
- [ ] `deploy/.env` and `backend/.env` are readable only by you (`chmod 600`).
- [ ] Testers have received the disclosure and the pilot terms.

Gaps that exist today, so you can disclose them honestly:

- **No encryption at rest.** Evidence and the database are stored unencrypted.
  Use full-disk encryption on the host (LUKS on Linux, FileVault on macOS).
- **The database user is a Postgres superuser.** The image creates
  `POSTGRES_USER` that way, and the first migration needs it to create the
  pgvector extension. A separate least-privilege application role is not yet
  automated.
- **Evidence files are not in the automatic backup** — see section 7.
- **No malware scanning** of uploads; each file is recorded `not_scanned`.
- **Logs are rotated container output**, not a durable audit log.
- **No email verification** on signup; the invite code is the gate.
- **One machine, no redundancy.**

---

## 11. Troubleshooting

**`env file .../backend/.env not found`**
Create it: `cp backend/.env.example backend/.env`. Every compose command needs
it, in both modes.

**`required variable ... is missing a value` / `... must be set`**
A variable in `deploy/.env` is blank or missing. The message names it.

**Compose rejects `!reset`**
Compose is older than v2.24. Upgrade Docker.

**Mode B commands start services with ports published, or `ENVIRONMENT=local`**
They ran without the production overlay — `deploy/.env` is missing, or you ran
compose from a different directory. Run from `deploy/` and check
`COMPOSE_FILE` is set in `deploy/.env`.

**`Invalid production configuration: ...` in the `api` logs**
Startup validation, naming the variable: a default `SESSION_SECRET` or one under
32 characters, a default `DATABASE_URL`, or an `http://` `CORS_ALLOWED_ORIGIN`.

**`migrate` fails with a password or connection error**
`DATABASE_URL` does not match `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB`.
The database keeps the credentials it was *first* created with — changing
`POSTGRES_PASSWORD` later does not change the existing user's password.

**The site loads but sign-in fails / every action errors**
The `/api` tunnel route is missing or below the catch-all. Check that
`curl -s https://auditlens.example.com/api/auth/me` returns JSON, not HTML.

**Cloudflare error 502 / 1033**
The tunnel is up but cannot reach a service, or the tunnel container is down.
`docker compose ps` and `docker compose logs tunnel`.

**Sign-in does not stick when testing Mode B over plain `http`**
Expected: production cookies are Secure and only work over HTTPS.

**`CORPUS_NOT_LOADED` when scoping**
Run the corpus loader from [5.5](#55-first-time-setup) (or 4.3).

**Documents never finish processing / everything is `INSUFFICIENT_EVIDENCE`**
The worker is not running or is being killed. Check `docker compose logs worker`;
if it ran out of memory, raise its limit in `docker-compose.prod.yml`.

**The worker image build fails while downloading PyTorch**
Large downloads over a slow link time out. Re-run `docker compose build`;
completed layers are cached.
