from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

from app.catalog.apps import AppConfig
from app.ingestion.errors import FetchError
from app.infra.http import get_http_client
from app.models.changelog import ParsedEntry, pick_recent
from app.utils.date_utils import now_utc_naive

logger = logging.getLogger(__name__)

CHARTS_API = "https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/"
_GAME_TYPE = 0
_NEW_RELEASE_DAYS = 30
_SUSTAINED_MAX_AGE_DAYS = 365
_PCT_RE = re.compile(r"(\d+)%")
_NO_REVIEWS = frozenset({"no user reviews", "need more user reviews"})
_CHART_REQUEST = json.dumps(
    {
        "data_request": {"include_basic_info": True, "include_release": True},
        "context": {"language": "english", "country_code": "US"},
    }
)
_STORE_COOKIES = {
    "birthtime": "0",
    "lastagecheckage": "1-0-1990",
    "mature_content": "1",
}


async def parse(app: AppConfig) -> list[ParsedEntry]:
    entries = pick_recent(parse_steam_charts(await fetch_steam_charts()), limit=app.entries_limit)
    ratings = await asyncio.gather(*[_review_rating(entry.external_id) for entry in entries])
    results: list[ParsedEntry] = []
    for entry, rating in zip(entries, ratings, strict=True):
        if rating:
            results.append(replace(entry, highlights=[*entry.highlights, rating]))
        else:
            results.append(entry)
    return results


async def fetch_steam_charts() -> str:
    client = await get_http_client()
    response = await client.get(CHARTS_API, params={"input_json": _CHART_REQUEST})
    if response.status_code >= 400:
        raise FetchError(f"HTTP {response.status_code} for Steam most-played charts")
    return response.text


async def _review_rating(appid: str) -> str | None:
    try:
        client = await get_http_client()
        response = await client.get(
            f"https://store.steampowered.com/app/{appid}/",
            params={"l": "english"},
            cookies=_STORE_COOKIES,
        )
        if response.status_code >= 400:
            return None
        return review_summary_from_html(response.text)
    except Exception:
        logger.warning("Steam review fetch failed for %s", appid)
        return None


def review_summary_from_html(html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    row = soup.select_one("[itemprop=aggregateRating]") or soup.select_one(
        "#appReviewsAll_responsive"
    )
    if row is None:
        return None
    summary = row.select_one(".game_review_summary")
    if summary is None:
        return None
    desc = summary.get_text(" ", strip=True)
    if not desc or desc.lower() in _NO_REVIEWS:
        return None

    blob = " ".join(
        part
        for part in (
            row.get("data-tooltip-html") or "",
            " ".join(
                el.get_text(" ", strip=True)
                for el in row.select(".responsive_reviewdesc, .responsive_reviewdesc_short")
            ),
        )
        if part
    )
    pct = _PCT_RE.search(blob)
    count = _review_count(row)
    text = desc if pct is None else f"{desc} · {pct.group(1)}%"
    if count is not None:
        text = f"{text} ({count:,})"
    return text


def _review_count(row) -> int | None:
    meta = row.select_one("[itemprop=reviewCount]")
    raw = meta.get("content") if meta is not None else None
    if not raw:
        hidden = row.select_one(".responsive_hidden")
        raw = hidden.get_text(strip=True).strip("()") if hidden is not None else ""
    digits = re.sub(r"[^\d]", "", raw or "")
    return int(digits) if digits else None


def parse_steam_charts(content: str, *, now: datetime | None = None) -> list[ParsedEntry]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return []

    response = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(response, dict):
        return []

    ranks = response.get("ranks") or []
    if not isinstance(ranks, list):
        return []

    observed_at = _from_unix(response.get("rollup_date")) or now or now_utc_naive()
    clock = now or now_utc_naive()
    results: list[ParsedEntry] = []
    for row in ranks:
        entry = _entry_from_rank(row, observed_at=observed_at, now=clock)
        if entry is not None:
            results.append(entry)
    return results


def _entry_from_rank(row: object, *, observed_at: datetime, now: datetime) -> ParsedEntry | None:
    if not isinstance(row, dict):
        return None
    item = row.get("item") if isinstance(row.get("item"), dict) else {}
    if item.get("type") != _GAME_TYPE:
        return None

    release = item.get("release") if isinstance(item.get("release"), dict) else {}
    if release.get("is_coming_soon"):
        return None

    released_at = _from_unix(release.get("steam_release_date"))
    if released_at is None or released_at > now:
        return None

    name = (item.get("name") or "").strip()
    appid = row.get("appid") or item.get("appid")
    if not name or appid is None:
        return None

    age = now - released_at
    last_week_rank = row.get("last_week_rank")
    if age <= timedelta(days=_NEW_RELEASE_DAYS):
        reason = "New popular release"
    elif (
        isinstance(last_week_rank, int)
        and last_week_rank > 0
        and age <= timedelta(days=_SUSTAINED_MAX_AGE_DAYS)
    ):
        reason = "Sustained hype"
    else:
        return None

    reason = f"{reason} ({released_at:%d.%m.%Y})"

    return ParsedEntry(
        external_id=str(appid),
        title=name,
        highlights=[reason],
        source_url=f"https://store.steampowered.com/app/{appid}/",
        published_at=observed_at,
    )


def _from_unix(value: object) -> datetime | None:
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return datetime.fromtimestamp(value, timezone.utc).replace(tzinfo=None)
