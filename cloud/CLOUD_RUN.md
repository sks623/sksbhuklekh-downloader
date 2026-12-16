# Deploy public Telegram downloads on Cloud Run

Cloud Run mode uses the same Telegram bot and scraper. A separate Cloudflare Durable Object queues requests, limits concurrent executions, and owns a lock for each village. Each execution handles one user's request. It locks one village at a time, so two requests for the same village share the persisted result. No Firestore instance is required. The existing GitHub Actions backend remains available through a Worker setting.

## Prepare Google Cloud

Use a billing-enabled project. Enable Cloud Run, Artifact Registry, Secret Manager, and Cloud Storage. Create:

- A **private**, uniform-access bucket. The job's runtime service account needs `roles/storage.objectAdmin` on that bucket. Use a bucket dedicated to this app.
- A runtime service account. Grant it **Secret Manager Secret Accessor** on the Telegram bot token and the Cloud Run coordinator token secrets.
- A separate dispatcher service account for the Cloudflare Worker. Grant it **Cloud Run Jobs Executor With Overrides** and **Cloud Run Viewer** on the job so it can start and inspect executions. Create a JSON key for this dispatcher if permitted by your organization. Store the complete JSON as the Cloudflare secret `CLOUD_RUN_DISPATCHER_KEY`. Keep the file private and rotate or revoke it through IAM.

Create Secret Manager secrets named `bhulekh-telegram-token` and `bhulekh-cloud-run-token`. The first uses the existing bot token. The second uses a new high-entropy random value. Put the **same** second value in the Worker secret `BHULEKH_CLOUD_RUN_TOKEN`, separate from the existing GitHub runner token.

## Build and create the job

Set these shell variables to your own values before running the commands:

```sh
PROJECT=your-project-id
REGION=asia-south1
REPOSITORY=bhulekh
JOB=bhulekh-download
BUCKET=your-dedicated-private-bucket
WORKER_URL=https://bhulekh-telegram-bot.imsks623.workers.dev
RUNTIME_ACCOUNT="bhulekh-runtime@${PROJECT}.iam.gserviceaccount.com"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPOSITORY}/downloader:cloud-run-v1"

gcloud auth configure-docker "${REGION}-docker.pkg.dev"
docker build --platform linux/amd64 -f cloud/Dockerfile -t "$IMAGE" .
docker push "$IMAGE"

gcloud run jobs deploy "$JOB" --project "$PROJECT" --region "$REGION" \
  --image "$IMAGE" --service-account "$RUNTIME_ACCOUNT" \
  --tasks 1 --parallelism 1 --max-retries 0 --task-timeout 6h \
  --cpu 4 --memory 16Gi \
  --command python --args=-m,cloud.cloud_run_worker \
  --set-env-vars "BHULEKH_CONTROL_URL=${WORKER_URL},BHULEKH_GCS_BUCKET=${BUCKET},BHULEKH_JOB_WORKER_LIMIT=10" \
  --set-secrets "TELEGRAM_BOT_TOKEN=bhulekh-telegram-token:latest,BHULEKH_CLOUD_RUN_TOKEN=bhulekh-cloud-run-token:latest"
```

Create the Artifact Registry Docker repository before pushing. The image already contains Chromium. Google Cloud Storage uses the attached runtime service account. It does not need a Google Drive account or a storage key.

## Switch the Telegram bot

Wait until active GitHub downloads finish before switching. Leave the existing webhook, bot token, and Worker secrets configured. Deploy from `cloud/cloudflare` with authentication to the existing Worker account:

```sh
npx --yes wrangler@3.114.17 deploy --keep-vars \
  --var BHULEKH_BACKEND:cloud-run \
  --var TELEGRAM_PUBLIC_ACCESS:true \
  --var CLOUD_RUN_PROJECT:"$PROJECT" \
  --var CLOUD_RUN_REGION:"$REGION" \
  --var CLOUD_RUN_JOB:"$JOB" \
  --var CLOUD_RUN_CONCURRENT_JOBS:4 \
  --var GITHUB_BRANCH:codex/telegram-download-controls
```

This deploy registers the new Durable Object through the Wrangler migration. Check `GET /health` for `"backend":"cloud-run"` and `"public_downloads":true`. Test from two Telegram accounts with small, different villages. Then request the same village from both accounts to confirm the second execution waits, reuses the Drive-independent Cloud Storage result, and sends the file to its own chat.

The default deployment above permits four concurrent requests, with up to ten browsers per execution. A fifth request waits automatically. A request can include up to 500 villages. If the backlog reaches 500 requests, the next user keeps their selection and can try again later. Users can have one active or queued request each and can stop only their own request. Stops are cooperative so any in-flight storage commit finishes before the lock is released. A village workbook too large for Telegram stays in the private bucket. Multi-village downloads fall back to individual workbooks when the bundle exceeds Telegram's upload limit.

The Cloud Run cache is independent from Drive. Existing Drive files stay available in the GitHub backend. Switch back after active Cloud Run jobs finish by using `--var BHULEKH_BACKEND:github` and preserving the appropriate GitHub branch and public-access settings.
