"""Authenticated runner calls to the Telegram job coordinator."""
import asyncio
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def control_failure(exc):
    if isinstance(exc, HTTPError):
        return {
            401: "Cloudflare rejected the runner token. Check that BHULEKH_CONTROL_TOKEN matches in GitHub and Cloudflare.",
            403: "Cloudflare refused the runner request. Check Worker access rules.",
            404: "The runner route was not found. Check BHULEKH_CONTROL_URL and the deployed Worker.",
            405: "The configured Worker does not accept runner requests. Check the deployed Worker version.",
            409: "The runner could not claim this Telegram job. Start a fresh job from Telegram.",
        }.get(exc.code, f"Cloudflare coordinator returned HTTP {exc.code}.")
    if isinstance(exc, ValueError):
        return str(exc)
    return "Could not reach the Cloudflare coordinator. Check BHULEKH_CONTROL_URL and Worker availability."


RUNNER_USER_AGENT = "BhulekhDownloader/1.0 (GitHub Actions)"
DEFAULT_WORKER_HOST = "bhulekh-telegram-bot.imsks623.workers.dev"


def coordinator_rejection(exc):
    """Recognize common edge errors without logging a response or any credentials."""
    body = exc.read(8192).decode(errors="replace").lower()
    if "cf-mitigated" in exc.headers or "just a moment" in body:
        return "Cloudflare issued a browser challenge."
    if "cloudflare access" in body or "cloudflareaccess.com" in body:
        return "Cloudflare Access intercepted the runner request."
    if "1010" in body or "browser integrity check" in body:
        return "Cloudflare Browser Integrity Check blocked the runner."
    if "1020" in body or "access denied" in body:
        return "A Cloudflare security rule denied the runner request."
    return "Cloudflare returned HTTP 403 before the Worker accepted the runner request."


class JobControl:
    def __init__(self, job_id, generation):
        self.job_id = job_id
        self.generation = generation
        base = os.environ.get("BHULEKH_CONTROL_URL", "").strip().rstrip("/")
        if not base:
            raise ValueError("GitHub Actions variable BHULEKH_CONTROL_URL is missing.")
        try:
            address = urlsplit(base)
            valid_url = (address.scheme == "https" and address.hostname and not address.username
                         and not address.password and not address.query and not address.fragment
                         and not address.path)
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ValueError("BHULEKH_CONTROL_URL must be the HTTPS base URL of the Worker.")
        self.base = base
        self.hostname = address.hostname
        self.url = base + "/runner"
        self.token = os.environ.get("BHULEKH_CONTROL_TOKEN", "").strip()
        if not self.token:
            raise ValueError("GitHub Actions secret BHULEKH_CONTROL_TOKEN is missing.")
        self.run_id = os.environ["GITHUB_RUN_ID"]
        self.run_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")

    def _request(self, action, fields):
        payload = dict(fields, action=action, id=self.job_id, generation=self.generation,
                       run_id=self.run_id, run_attempt=self.run_attempt)
        request = Request(self.url, data=json.dumps(payload).encode(), headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
            "User-Agent": RUNNER_USER_AGENT,
        })
        with urlopen(request, timeout=12) as response:
            return json.load(response)

    def verify_access(self):
        # An authenticated poll for a deliberately unknown job has no side effects.
        try:
            self._request("poll", {})
        except HTTPError as exc:
            if exc.code == 409 and json.load(exc).get("error") == "Download session not found.":
                return
            if exc.code == 403:
                health = Request(self.base + "/health", headers={"User-Agent": RUNNER_USER_AGENT})
                try:
                    with urlopen(health, timeout=12) as response:
                        health_status = str(response.status)
                except HTTPError as health_error:
                    health_status = str(health_error.code)
                except OSError:
                    health_status = "unreachable"
                host_note = ("the published bot host" if self.hostname == DEFAULT_WORKER_HOST
                             else "a different host from the documented bot Worker")
                detail = coordinator_rejection(exc)
                raise RuntimeError(f"{detail} /health returned {health_status}. "
                                   f"BHULEKH_CONTROL_URL points to {host_note}.") from None
            raise
        raise RuntimeError("The Worker did not reject the diagnostic job ID as expected.")

    async def call(self, action, **fields):
        return await asyncio.to_thread(self._request, action, fields)
