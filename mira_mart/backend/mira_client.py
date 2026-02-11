"""HTTP client for main Mira backend API."""
import logging
import os
from typing import Any, Dict, Optional

import requests

logger = logging.getLogger(__name__)

MIRA_BACKEND_URL = os.getenv("MIRA_BACKEND_URL", "https://api.mirafashion.com")
TIMEOUT = 10


class MiraClient:
    def __init__(self, auth_token: str):
        self.headers = {"Authorization": f"Bearer {auth_token}"}

    def get_closet_items(self) -> list:
        resp = requests.get(
            f"{MIRA_BACKEND_URL}/closet/items",
            headers=self.headers,
            timeout=TIMEOUT
        )
        resp.raise_for_status()
        return resp.json()["data"]

    def get_closet_count(self) -> int:
        items = self.get_closet_items()
        return len(items)

    def get_gaps(self) -> Dict[str, Any]:
        resp = requests.get(
            f"{MIRA_BACKEND_URL}/closet/gaps",
            headers=self.headers,
            timeout=TIMEOUT
        )
        resp.raise_for_status()
        return resp.json()["data"]

    def get_enriched_gaps(self) -> Dict[str, Any]:
        resp = requests.get(
            f"{MIRA_BACKEND_URL}/closet/gaps/enriched",
            headers=self.headers,
            timeout=TIMEOUT
        )
        resp.raise_for_status()
        return resp.json()["data"]

    def score_integration(self, hypothetical_item: Dict[str, Any], target_outfit_count: int = 5) -> Dict[str, Any]:
        resp = requests.post(
            f"{MIRA_BACKEND_URL}/closet/integration-score",
            headers=self.headers,
            json={
                "hypotheticalItem": hypothetical_item,
                "targetOutfitCount": target_outfit_count
            },
            timeout=TIMEOUT
        )
        resp.raise_for_status()
        return resp.json()["data"]
