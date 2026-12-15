# Cloud Setup Guide: Cloudflare Worker + Private GitHub + Google Drive + Telegram

This cloud layer operates the existing **Bhulekh Portable v4.0.0** engine from GitHub Actions and Telegram without modifying any core files under `src/`.

## Architecture Summary
1. **Cloudflare Worker (`cloud/cloudflare/`)**: Always-on Telegram webhook (free tier). Displays all 30 Districts → Tahasils → Searchable Villages (English, Odia, and code), defaults export layout to **Per-Village** (`per_village`, toggleable to `combined`), and dispatches runs to your private GitHub repository.
2. **Private GitHub Repository + Actions (`.github/workflows/scrape.yml`)**: Checks out the minimal ~13 MB repository, installs Linux Playwright Chromium, syncs cached village data from your Google Drive, runs `cloud/run_scrape.py` (which calls `PortableController` + `prepare_exports`), syncs updated `portable_data/` back to Google Drive, and sends the exported Excel/ZIP directly to the Telegram chat.
3. **Google Drive Isolation**: By pinning `rclone` with `scope = drive.file` and `root_folder_id = <FOLDER_ID>`, the cloud worker can access **only** your dedicated `BhulekhPortable` folder and nothing else in your Google Drive. Telegram users only receive exported files in Telegram and never receive Drive credentials.

---

## Step 1: Create Your Private GitHub Repository & Upload Minimal Files
1. Create a **private** repository on GitHub (e.g. `bhulekh-portable-cloud`).
2. Verify `.gitignore` excludes `dist/`, `outputs/`, `build/`, `assets/`, `archive/`, `database/`, `handoff/`, `portable_data/`, `odisha_bhulekh_codes.xlsx`, and `Minimal Village *.png`.
3. Initialize git and push (~13–15 MB total):
   ```powershell
   git init
   git add .
   git commit -m "Initial Bhulekh Portable cloud setup"
   git branch -M main
   git remote add origin https://github.com/<YOUR_USER>/<YOUR_REPO>.git
   git push -u origin main
   ```

---

## Step 2: Create the Telegram Bot
1. Message `@BotFather` on Telegram and run `/newbot` to obtain `TELEGRAM_BOT_TOKEN`.
2. Run `/setinline` in `@BotFather` and enable inline queries for your bot (powers the `🔎 Inline Search` button).

---

## Step 3: Create an Isolated Google Drive Folder & `rclone` Config
1. In Google Drive, create a dedicated folder named **`BhulekhPortable`**, open it, and copy its **Folder ID** from the URL (`https://drive.google.com/drive/folders/<FOLDER_ID>`).
2. Create an `rclone` Google Drive remote locally (`rclone config`) using your own OAuth Client ID/Secret (or `rclone authorize "drive"`), choosing:
   - `scope`: `drive.file` (restricts access strictly to files/folders created by this app/config)
   - `root_folder_id`: `<FOLDER_ID>` (pins the remote root exclusively to `BhulekhPortable`)
3. Optionally seed your existing local `portable_data/` into that Drive folder once:
   ```powershell
   rclone copy "portable_data" "gdrive:portable_data" --exclude ".writer.lock" --exclude "*.tmp*"
   ```
4. Copy the `[gdrive]` section from `rclone config file` (it should look like below) for GitHub Secrets:
   ```ini
   [gdrive]
   type = drive
   scope = drive.file
   root_folder_id = <FOLDER_ID>
   client_id = <YOUR_OAUTH_CLIENT_ID>
   client_secret = <YOUR_OAUTH_CLIENT_SECRET>
   token = {"access_token":"...","token_type":"Bearer","refresh_token":"...","expiry":"..."}
   ```

---

## Step 4: Configure Private GitHub Secrets
In your GitHub repository → **Settings → Secrets and variables → Actions**, add:
- `TELEGRAM_BOT_TOKEN`: Your BotFather token.
- `GDRIVE_RCLONE_CONF`: The complete `[gdrive]` config block from Step 3.
- `GDRIVE_REMOTE_BASE` *(optional)*: Defaults to `gdrive:portable_data`.

Also create a fine-grained GitHub Personal Access Token (`GITHUB_PAT`) scoped **only** to this repository with **Actions: Read and write** permission.

---

## Step 5: Deploy the Cloudflare Worker
1. Install Node.js (v18+) and deploy from `cloud/cloudflare`:
   ```powershell
   cd cloud/cloudflare
   npm install
   npx wrangler kv namespace create BOT_STATE
   ```
2. Paste the returned KV `id` into `cloud/cloudflare/wrangler.toml`.
3. Set encrypted Worker secrets:
   ```powershell
   npx wrangler secret put TELEGRAM_BOT_TOKEN
   npx wrangler secret put TELEGRAM_WEBHOOK_SECRET
   npx wrangler secret put GITHUB_PAT
   npx wrangler secret put GITHUB_OWNER
   npx wrangler secret put GITHUB_REPO
   ```
   *(Generate any random string for `TELEGRAM_WEBHOOK_SECRET`, e.g. `openssl rand -hex 24`.)*
4. Deploy the worker:
   ```powershell
   npx wrangler deploy
   ```
5. Register the Telegram webhook (replace placeholders):
   ```powershell
   curl -X POST "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook" `
     -H "Content-Type: application/json" `
     -d '{"url":"https://<YOUR_WORKER>.workers.dev/webhook","secret_token":"<TELEGRAM_WEBHOOK_SECRET>"}'
   ```

---

## Step 6: Use from Telegram
1. Send `/start` to your bot in Telegram.
2. Tap a **District** → tap a **Tahasil**.
3. Browse pages, tap **🔍 Search in Chat** (or **🔎 Inline Search**) to search by English name, Odia name, or village code, select one or more villages (or **☑️ Select All**), optionally adjust **Workers (1–15, default 7)** or **Mode (Per-Village default / Combined)**, and tap **🚀 Start Download**.
4. The GitHub Actions cloud worker will pull cached data from `BhulekhPortable/portable_data`, scrape missing/expired khatas, save the updated `portable_data/` structure back to Google Drive, and push the Excel/ZIP file straight to Telegram.
