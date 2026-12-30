from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.catalog.apps import AppConfig
from app.ingestion.errors import FetchError
from app.infra.http import get_http_client
from app.models.changelog import ParsedEntry
from app.utils.date_utils import now_utc_naive

CHARTS_API = "https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/"
_GAME_TYPE = 0
_NEW_RELEASE_DAYS = 30
_SUSTAINED_MAX_AGE_DAYS = 365
_CHART_REQUEST = json.dumps(
    {
        "data_request": {"include_basic_info": True, "include_release": True},
        "context": {"language": "english", "country_code": "US"},
    }
)


async def parse(app: AppConfig) -> list[ParsedEntry]:
    return parse_steam_charts(await fetch_steam_charts())


async def fetch_steam_charts() -> str:
    client = await get_http_client()
    response = await client.get(CHARTS_API, params={"input_json": _CHART_REQUEST})
    if response.status_code >= 400:
        raise FetchError(f"HTTP {response.status_code} for Steam most-played charts")
    return response.text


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
