# syntax=docker/dockerfile:1
# Build for Linux x86-64 from the repository root.
FROM python:3.12-slim-trixie
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium fonts-noto-core rclone \
    && apt-get clean
WORKDIR /app
COPY requirements.txt ./
RUN --mount=type=secret,id=build_ca \
    if [ -r /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && python -m pip install --no-cache-dir -r requirements.txt
ENV BHULEKH_CHROMIUM_EXECUTABLE=/usr/bin/chromium
RUN useradd --create-home bhulekh \
    && install -d -o bhulekh -g bhulekh /app/portable_data
COPY --chown=bhulekh:bhulekh main.py launcher.py ./
COPY --chown=bhulekh:bhulekh src/ ./src/
COPY --chown=bhulekh:bhulekh data/ ./data/
COPY --chown=bhulekh:bhulekh cloud/__init__.py cloud/run_scrape.py cloud/checkpoints.py cloud/drive_sync.py cloud/job_control.py cloud/village_exports.py cloud/cloud_run_worker.py ./cloud/
USER bhulekh
RUN python main.py --self-test --self-test-browser
ENTRYPOINT ["python", "-m", "cloud.run_scrape"]
