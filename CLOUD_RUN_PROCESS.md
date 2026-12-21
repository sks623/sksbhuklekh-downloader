# Bhulekh Downloader — Complete Cloud Run + Telegram + Google Drive Process Documentation

**Last Updated:** 2026-12-21  
**Branch:** `codex/telegram-download-controls` (`https://github.com/sks623/sksbhuklekh-downloader`)  
**Telegram Bot:** `@sksbhuklekh_downloader_bot` (`https://t.me/sksbhuklekh_downloader_bot`)  
**Cloudflare Worker:** `https://bhulekh-telegram-bot.imsks623.workers.dev`  

---

## 1. Current Production Architecture

```text
Telegram User (private chat only; public access enabled)
   │  Sends "SKS" (case-insensitive; /start and /districts are ignored)
   ▼
Cloudflare Worker (`bhulekh-telegram-bot.imsks623.workers.dev`)
   ├─ KV Namespace: `BOT_STATE` (5718d9033f4e4b83ac2a90699089cb3a) — menu state
   ├─ Durable Objects:
   │    ├─ `CLOUD_JOBS` (`CloudJobs`) — queues up to 10 concurrent Cloud Run jobs + per-village locks
   │    └─ `JOBS` (`Jobs`) — legacy GitHub Actions backend coordinator
   ├─ Variables:
   │    ├─ `BHULEKH_BACKEND = cloud-run`
   │    ├─ `TELEGRAM_PUBLIC_ACCESS = true`
   │    ├─ `CLOUD_RUN_PROJECT = bhulekh-cloud-run-44718`
   │    ├─ `CLOUD_RUN_REGION = asia-south1`
   │    ├─ `CLOUD_RUN_JOB = bhulekh-download`
   │    ├─ `CLOUD_RUN_CONCURRENT_JOBS = 10`
   │    └─ `GITHUB_BRANCH = codex/telegram-download-controls`
   └─ Calls Cloud Run Jobs API using `CLOUD_RUN_DISPATCHER_KEY`
   ▼
Google Cloud Run Job (`bhulekh-download`, project `bhulekh-cloud-run-44718`, region `asia-south1`)
   ├─ Image: `asia-south1-docker.pkg.dev/bhulekh-cloud-run-44718/bhulekh/downloader:cloud-run-v6`
   ├─ Compute per execution: `4 vCPUs`, `16 GiB RAM`, `--tasks 1`, `--parallelism 1`, `--max-retries 0`, `--task-timeout 6h`
   ├─ Max concurrent executions: `10` (up to `40 vCPUs` / `160 GiB RAM` regional quota if all 10 run at once)
   ├─ Browser workers per execution: up to `10` (`BHULEKH_JOB_WORKER_LIMIT=10`)
   ├─ Runtime Service Account: `bhulekh-runtime@bhulekh-cloud-run-44718.iam.gserviceaccount.com`
   ├─ Dispatcher Service Account: `bhulekh-dispatcher@bhulekh-cloud-run-44718.iam.gserviceaccount.com`
   │    └─ Roles on job: `roles/run.jobsExecutorWithOverrides`, `roles/run.viewer`
   ├─ Entrypoint: `python -m cloud.cloud_run_worker`
   └─ Storage: Dedicated Google Drive (`dsksvibe@gmail.com`) via `rclone` (`scope = drive.file`)
        └─ Per-village path: `gdrive:BhulekhPortable/portable_data/villages/<d>/<t>/<v>`
```

### Why Core Code Is Unchanged
All Bhulekh scraping, scheduling, browser management, identity validation, 3-calendar-month IST freshness, JSONL durability, and Excel formatting remain inside the unmodified core modules (`src/`). Only the cloud wrapper (`cloud/cloud_run_worker.py`) and Cloudflare Worker (`cloud/cloudflare/src/worker.js`) were extended.

---

## 2. Google Cloud & Secret Inventory (Names Only — No Secret Values)

### Google Cloud Resources (`bhulekh-cloud-run-44718`, Project Number `17836153697`)
- **Enabled APIs:** `run.googleapis.com`, `artifactregistry.googleapis.com`, `secretmanager.googleapis.com`, `storage.googleapis.com`, `iam.googleapis.com`, `cloudbuild.googleapis.com`.
- **Artifact Registry Repo:** `asia-south1-docker.pkg.dev/bhulekh-cloud-run-44718/bhulekh` (Docker image built via Google Cloud Build from `cloud/Dockerfile`, Linux x86-64, Chromium self-test verified).
- **Private GCS Bucket (fallback/backup):** `gs://bhulekh-cloud-run-44718-data` (region `asia-south1`, uniform bucket-level access, public access prevention enabled; `bhulekh-runtime` has `roles/storage.objectAdmin`).
- **Secret Manager Secrets (accessible by `bhulekh-runtime` via `roles/secretmanager.secretAccessor`):**
  1. `bhulekh-telegram-token` — Existing BotFather token for `@sksbhuklekh_downloader_bot`.
  2. `bhulekh-cloud-run-token` — Dedicated random bearer token shared with Cloudflare Worker (`BHULEKH_CLOUD_RUN_TOKEN`).
  3. `bhulekh-gdrive-rclone-conf` — Complete `[gdrive]` rclone config authorized for `dsksvibe@gmail.com` (`personal-mode-app` Desktop OAuth client, `scope = drive.file`, Personal mode — no 7-day Testing token expiry).

### Cloudflare Worker Secrets (`bhulekh-telegram-bot`)
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_WEBHOOK_SECRET`
- `TELEGRAM_ALLOWED_CHAT_IDS` (kept as a secret rather than public `wrangler.toml`)
- `GITHUB_OWNER` / `GITHUB_REPO` / `GITHUB_PAT` (for GitHub fallback backend)
- `BHULEKH_CONTROL_TOKEN` (GitHub coordinator token)
- `BHULEKH_CLOUD_RUN_TOKEN` (Cloud Run coordinator token — matches `bhulekh-cloud-run-token`)
- `CLOUD_RUN_DISPATCHER_KEY` (JSON key for `bhulekh-dispatcher`)

### GitHub Actions Secrets & Variables (`sks623/sksbhuklekh-downloader`)
- **Secrets:** `TELEGRAM_BOT_TOKEN`, `BHULEKH_CONTROL_TOKEN`, `GDRIVE_BOT_RCLONE_CONF`
- **Variables:** `BHULEKH_CONTROL_URL = https://bhulekh-telegram-bot.imsks623.workers.dev`, `GDRIVE_BOT_REMOTE_BASE = gdrive:BhulekhPortable/portable_data`

---

## 3. Operational Behavior & Key Features

1. **Keyword-Only Trigger (`SKS`):**
   - Only sending **`SKS`** (case-insensitive, e.g. `SKS`, `sks`, ` sKs `) in a **private chat** opens the 30-district picker.
   - `/start`, `/districts`, and stray messages outside active village search / `/pick` are ignored without opening the menu.
2. **Public Multi-User Queue (Up to 10 Concurrent Jobs):**
   - Up to **10 independent Cloud Run executions** run simultaneously (`CLOUD_RUN_CONCURRENT_JOBS=10`); the 11th request queues automatically in the `CLOUD_JOBS` Durable Object.
   - Each user can have one active or queued request at a time and can stop only their own request.
   - **Per-village locking:** Cloudflare acquires an exclusive lock per village (`acquire` / `release`). Two users requesting the **same** village never collide; the second waits and reuses the saved result.
3. **Same Dedicated Google Drive (`dsksvibe@gmail.com`):**
   - Cloud Run uses `BHULEKH_DRIVE_REMOTE_BASE=gdrive:BhulekhPortable/portable_data` with `GDRIVE_RCLONE_CONF` from Secret Manager.
   - Per-village storage prefix: `gdrive:BhulekhPortable/portable_data/villages/<d>/<t>/<v>/` — each village has its own `checkpoint-index-v1.json`, `checkpoint-blobs-v1/`, `records/`, `manifests/`, `indexes/`, `sessions/`, and exports so up to 10 concurrent Cloud Run jobs never overwrite each other's index.
   - Existing legacy GitHub Actions files directly under `gdrive:BhulekhPortable/portable_data/` (`checkpoint-index-v1.json`, `checkpoint-blobs-v1/`, `generated-exports/`, `village-workbooks/`) remain untouched.
4. **CPU-Seconds & Billable Compute Reporting:**
   - Every finished, paused, stopped, or failed Cloud Run execution reports:
     - **Billed vCPU-seconds** (`elapsed_seconds × 4`)
     - **Billed GiB-seconds** (`elapsed_seconds × 16`)
     - **Wall elapsed seconds**
     - **Actual CPU-seconds** (`RUSAGE_SELF + RUSAGE_CHILDREN` on Linux)
   - Printed both as a structured JSON line (`{"event": "cloud_run_usage", ...}`) in Cloud Run logs and appended directly to the final Telegram status card.
5. **Startup CPU Boost Note:**
   - Google Cloud Run's **Startup CPU Boost** (`--cpu-boost`) applies only to **Cloud Run Services** (HTTP-serving containers, boosting 1–2 vCPU containers for the first ~10s of serving). **Cloud Run Jobs** (`bhulekh-download`) already run with their full **`4 vCPUs`** allocated from container start to exit without request throttling, so `--cpu-boost` is not supported or needed on Jobs.

---

## 4. Verification, Testing & Rollback Commands

### Health & Executions Check
```sh
# Check live Worker status (should show backend:"cloud-run", public_downloads:true)
curl -fsS "https://bhulekh-telegram-bot.imsks623.workers.dev/health"

# List active and recent Cloud Run executions
gcloud run jobs executions list --job bhulekh-download --region asia-south1 --project bhulekh-cloud-run-44718

# Inspect Cloud Run logs (including {"event": "cloud_run_usage", ...})
gcloud logging read 'resource.type="cloud_run_job" AND resource.labels.job_name="bhulekh-download"' \
  --project bhulekh-cloud-run-44718 --limit 30 --format="value(textPayload)"
```

### Automated Tests
```sh
python -m pytest tests/test_cloud_run_worker.py tests/test_cloud_telegram.py -q
node --check cloud/cloudflare/src/worker.js
node --test cloud/cloudflare/src/cloud_jobs.test.js cloud/cloudflare/src/jobs.test.js
```

### Switch Back to GitHub Actions Backend (If Needed)
Wait for active Cloud Run jobs to finish, then from `cloud/cloudflare`:
```sh
npx --yes wrangler@3.114.17 deploy --keep-vars \
  --var BHULEKH_BACKEND:github \
  --var TELEGRAM_PUBLIC_ACCESS:true \
  --var GITHUB_BRANCH:codex/telegram-download-controls
```

### Quota Note for 10 Concurrent Jobs
At `4 vCPUs / 16 GiB RAM` per execution, **10 simultaneous executions** can request up to **40 vCPUs and 160 GiB RAM** in `asia-south1`. Check **IAM & Admin → Quotas & System Limits** in Google Cloud Console for `asia-south1` Cloud Run CPU/Memory limits if launching all 10 jobs at once.
