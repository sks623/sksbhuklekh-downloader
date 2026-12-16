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
            raise
        raise RuntimeError("The Worker did not reject the diagnostic job ID as expected.")

    async def call(self, action, **fields):
        return await asyncio.to_thread(self._request, action, fields)
