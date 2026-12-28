from __future__ import annotations

from app.ingestion.errors import FetchError
from app.infra.http import get_http_client


async def fetch_text(url: str) -> str:
    client = await get_http_client()
    response = await client.get(url)
    if response.status_code >= 400:
        raise FetchError(f"HTTP {response.status_code} for {url}")
    return response.text
