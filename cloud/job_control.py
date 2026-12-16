"""Authenticated runner calls to the Telegram job coordinator."""
import asyncio
import json
import os
from urllib.request import Request, urlopen


class JobControl:
    def __init__(self, job_id, generation):
        self.job_id = job_id
        self.generation = generation
        self.url = os.environ["BHULEKH_CONTROL_URL"].rstrip("/") + "/runner"
        self.token = os.environ["BHULEKH_CONTROL_TOKEN"]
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

    async def call(self, action, **fields):
        return await asyncio.to_thread(self._request, action, fields)
