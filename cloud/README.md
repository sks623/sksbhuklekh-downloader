# Bhulekh cloud downloads

Telegram is the interface. A Cloudflare Worker receives commands, a Durable Object coordinates one Drive writer, and GitHub Actions runs the existing portable Playwright scraper. Google Drive stores the durable library. The public repository uses a standard Ubuntu 24.04 runner. Cloud downloads default to ten browser workers and share one writer.

## Configure Drive and the bot

1. Create a dedicated private Drive folder. Create a personal OAuth client for rclone, select `drive.file` where suitable and configure `root_folder_id` for the dedicated folder. Confirm that the app can access the folder. If migrating older records, copy the existing `portable_data` files into the configured remote base before the first run. Records require their JSONL files with identity and timestamp metadata.
2. In GitHub Actions secrets set `GDRIVE_BOT_RCLONE_CONF` to the rclone remote config authorized by the dedicated bot account and `TELEGRAM_BOT_TOKEN` to the BotFather token. Optionally set the Actions variable `GDRIVE_BOT_REMOTE_BASE` to override `gdrive:portable_data`. The updated workflow reads its Drive authorization from `GDRIVE_BOT_RCLONE_CONF`. Remove the old `GDRIVE_RCLONE_CONF` Actions secret if present. The runner tests both read and write access before scraping and uses the existing three-calendar-month expiry logic in IST. Keep the Drive folder private.
3. In `cloud/cloudflare`, update the existing KV binding if necessary. The `jobs-v1` Wrangler migration creates the SQLite-backed `JOBS` Durable Object. For a restricted bot, set the Worker secret `TELEGRAM_ALLOWED_CHAT_IDS` to a comma-separated list of private operator chat IDs. Configure `GITHUB_OWNER`, `GITHUB_REPO`, `GITHUB_PAT` (this repository, Actions read/write), `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_WEBHOOK_SECRET` using Worker secrets.
4. Set `BHULEKH_CONTROL_TOKEN` to the same random secret in both Worker and GitHub Actions secret settings. Set the GitHub Actions variable `BHULEKH_CONTROL_URL` to the Worker base HTTPS URL. Set `GDRIVE_BOT_EXPORT_FOLDER_URL` as an optional Actions variable for the private Drive folder URL. Its Google sharing permissions still apply.
5. Deploy the Worker and its migration with `npx wrangler deploy` from `cloud/cloudflare`. Register the Telegram webhook at the Worker's `/webhook` path with the Webhook secret. Enable bot inline mode through BotFather if using inline search.
6. With a small village selection, wait for successful export, repeat the selection, and check the second card reports **Already up to date**. Tap **Get files** to retrieve the cached export. Test **Stop**, **Resume**, and **Force stop** before launching a large selection.

## Enable public Telegram downloads

From `cloud/cloudflare`, deploy to the existing Worker with the public flag and the branch that runs the cloud scraper:

```sh
npx wrangler deploy --keep-vars \
  --var GITHUB_BRANCH:codex/telegram-download-controls \
  --var TELEGRAM_PUBLIC_ACCESS:true
```

Keep `TELEGRAM_WEBHOOK_SECRET` configured on both the Worker and the Telegram webhook. Public mode overrides the operator allowlist. Anyone can use the bot in a private chat, and only the requesting user can control their job. The Drive folder remains private. The shared worker runs one job at a time and preserves the next user's village selection if it is busy. To restore restricted mode, set `TELEGRAM_PUBLIC_ACCESS` to `false`.

## Downloads and recovery

- **Start Download** clears the submitted selection for the next job. Both **Start Download** and **Get files** deliver the saved village workbooks when the last successful portal check is less than 10 days old and all known records remain current. Otherwise, they discover the current list and fetch missing, expired or unverified khatas. Verified records retain the three-calendar-month refresh rule.
- Excel files live at `village-workbooks/<district>/<tahasil>/<village>/Bhulekh.xlsx` in the private Drive base. The bot updates these workbooks in place from verified records. Keep any manual edits in a separate copy. A failed village check leaves its previous workbook available.
- **Stop** requests a graceful stop, then saves the checkpoint. **Force stop** requests cancellation of the identified GitHub run and can lose everything since the last confirmed checkpoint. **Resume** continues the stopped queue from its saved checkpoint. **Start again** uses the same villages with a fresh queue and reuses any saved records. **New session** clears the stopped queue and opens the village picker with an empty selection. Saved Drive records are available to all subsequent sessions. **Retry unresolved** reopens a partial completion.
- The runner checkpoints settled sessions about every 30 minutes and queues another GitHub job after 325 minutes. There is one active writer per Drive library. When an outage, storage error, or unexpected termination interrupts work, check the GitHub run summary and use Resume if a confirmed checkpoint exists. A manual GitHub dispatch without a coordinator pauses at the cutoff and needs an explicit resume dispatch.
- Checkpoints use `checkpoint-index-v1.json` and immutable files in `checkpoint-blobs-v1`. Back up both together. Do not edit them while jobs are active. Old checkpoint blobs are retained and count toward Drive storage. Combined exports, ZIPs and delivery fallbacks go under `generated-exports/<id>`. Use the workflow’s `prune` operation to remove archive files older than 30 days independently of delivery. The village workbooks are outside that cleanup. The records are retained independently. An oversized export is available in the private Drive folder. The public repository does not publish exports as workflow artifacts.

## Cloud Run for simultaneous Telegram downloads

See [Cloud Run deployment](CLOUD_RUN.md) for the parallel public backend.

## Standalone Cloud Run pilot

Build from the repository root with `docker build -f cloud/Dockerfile -t bhulekh-cloud-pilot .`. The Linux x86-64 image uses Debian Chromium with a Playwright 1.58 browser self-test during build. Use a Cloud Run **Job** with one task, Linux x86-64, and zero platform retries during the pilot. Supply Drive settings through Secret Manager, and point the pilot to a **separate Drive remote base**. A separate base avoids concurrent writes and makes repeatable comparisons possible. The pilot runs the same CLI without Telegram coordination.

For a pilot start with 4 vCPUs and 16 GiB at seven workers. Use the same village sets and equivalent initial snapshots to compare 7, 15, and 20; use 8 vCPUs and 16 GiB for the 20-worker run. Supply CLI args as separate arguments, for example `--villages`, `6/3/503`, `--workers`, `20`, `--experimental-workers`. Compare elapsed time, saved khatas per minute, CPU, memory, throttling, and unresolved counts. Set a job timeout appropriate for the test and inspect the charges before increasing it. Keep Telegram dispatch on GitHub until the pilot demonstrates a benefit and Cloud Run is wired into the same coordinator. The image alone does not route bot commands to Cloud Run.

## Local checks

```sh
python -m pytest tests/test_portable.py tests/test_portable_processes.py tests/test_presentation.py tests/test_web_upload.py tests/test_cloud_telegram.py -q
node --check cloud/cloudflare/src/worker.js
node --test cloud/cloudflare/src/jobs.test.js
```
