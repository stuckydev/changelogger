from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from bs4 import BeautifulSoup

from app.catalog.apps import AppConfig
from app.ingestion.errors import FetchError
from app.ingestion.normalize import is_noise_line
from app.infra.http import get_http_client
from app.models.changelog import ParsedEntry
from app.utils.date_utils import parse_datetime, parse_datetime_or_now

_RC_RE = re.compile(r"(?:^|[-._\s])rc\d*(?:$|[-._\s])", re.I)
_MD_BULLET_RE = re.compile(r"^[-*+]\s+(.+)$")
_MD_HEADING_RE = re.compile(r"^#{1,3}\s+(.*)$")
_MD_ANY_HEADING_RE = re.compile(r"^#{1,6}\s*(.*)$")
_MD_REF_RE = re.compile(r"^\[[^\]]+\]:\s+\S+")
_IMAGE_ONLY_RE = re.compile(r"^!\[[^\]]*\]\([^)]+\)$")
_HTML_IMAGE_RE = re.compile(r"^<img\b", re.I)
_POWERTOYS_SKIP_HEADINGS = frozenset({"", "highlights", "installer hashes"})
_GITHUB_NOISE_RE = re.compile(
    r"(update sponsors readme|chore:\s*update sponsors|github-actions\[bot\]|"
    r"please watch it on youtube|see the announcement on x|"
    r"microsoft store updates can sometimes lag|flathub|"
    r"ad blocker|preventing the video|watch the demo|"
    r"join the |waitlist|"
    r"^download\s*:|^sha-?256\s*:|^checksum\s*:|"
    r"https?://\S+\.iso\b|iso\.omarchy\.(?:org|cn)|"
    r"full changelog\s*:|made their first contribution|"
    r"release notes:|"
    r"install on new machines|you can upgrade existing machines|"
    r"update existing installations using|always take a backup|"
    r"watch the full introduction)",
    re.I,
)


@dataclass(frozen=True)
class GitHubReleaseDraft:
    tag_name: str
    title: str
    body: str
    html_url: str
    published_at: datetime
    external_id: str


async def parse(app: AppConfig) -> list[ParsedEntry]:
    repo = app.github_repo
    if not repo:
        raise ValueError(f"App '{app.slug}': github_releases requires github_repo")
    releases = await fetch_github_releases(repo)
    drafts = [draft for release in releases if (draft := draft_from_release(release))]
    if app.slug == "powertoys":
        return [powertoys_entry_from_draft(draft) for draft in drafts]
    return parse_github_releases(drafts)


async def fetch_github_releases(github_repo: str, *, per_page: int = 30) -> list[dict]:
    client = await get_http_client()
    response = await client.get(
        f"https://api.github.com/repos/{github_repo}/releases",
        params={"per_page": per_page},
        headers={"Accept": "application/vnd.github+json"},
    )
    if response.status_code >= 400:
        raise FetchError(
            f"HTTP {response.status_code} for GitHub releases API ({github_repo})"
        )
    data = response.json()
    if not isinstance(data, list):
        message = data.get("message") if isinstance(data, dict) else type(data).__name__
        raise FetchError(f"GitHub releases API ({github_repo}) returned {message}")
    return data


def draft_from_release(release: dict) -> GitHubReleaseDraft | None:
    if release.get("prerelease") or release.get("draft"):
        return None
    tag_name = (release.get("tag_name") or "").strip()
    html_url = (release.get("html_url") or "").strip()
    title = (release.get("name") or tag_name or "Release").strip()
    if not tag_name and not html_url:
        return None
    if _RC_RE.search(tag_name) or _RC_RE.search(title):
        return None
    published = parse_datetime(release.get("published_at")) or parse_datetime_or_now(
        release.get("created_at")
    )
    external_id = str(release.get("id") or html_url or tag_name)
    return GitHubReleaseDraft(
        tag_name=tag_name,
        title=title,
        body=release.get("body") or "",
        html_url=html_url or f"https://github.com/releases/tag/{tag_name}",
        published_at=published,
        external_id=external_id,
    )


def is_github_noise(text: str) -> bool:
    return is_noise_line(text) or bool(_GITHUB_NOISE_RE.search(text))


def parse_github_releases(drafts: list[GitHubReleaseDraft]) -> list[ParsedEntry]:
    return [entry_from_draft(draft) for draft in drafts]


def entry_from_draft(draft: GitHubReleaseDraft) -> ParsedEntry:
    lines = extract_body_lines(draft.body)
    highlights = lines if lines else [draft.title]
    return ParsedEntry(
        external_id=draft.external_id,
        title=draft.title,
        highlights=highlights,
        source_url=draft.html_url,
        published_at=draft.published_at,
    )


def powertoys_entry_from_draft(draft: GitHubReleaseDraft) -> ParsedEntry:
    summary = extract_powertoys_summary(draft.body)
    if summary:
        return ParsedEntry(
            external_id=draft.external_id,
            title=draft.title,
            highlights=[summary],
            source_url=draft.html_url,
            published_at=draft.published_at,
        )
    return entry_from_draft(draft)


def extract_powertoys_summary(body: str) -> str | None:
    if not body.strip():
        return None
    if "<p" in body.lower() and "<li" not in body.lower():
        soup = BeautifulSoup(body, "html.parser")
        for paragraph in soup.find_all("p"):
            text = paragraph.get_text(" ", strip=True)
            if _is_powertoys_summary(text):
                return text
        return None

    parts: list[str] = []

    def take() -> str | None:
        if not parts:
            return None
        text = " ".join(parts).strip()
        parts.clear()
        return text if _is_powertoys_summary(text) else None

    for raw in body.replace("\r\n", "\n").splitlines():
        stripped = raw.strip()
        if not stripped:
            found = take()
            if found:
                return found
            continue
        heading = _MD_ANY_HEADING_RE.match(stripped)
        if heading:
            found = take()
            if found:
                return found
            if heading.group(1).strip().lower() in _POWERTOYS_SKIP_HEADINGS:
                continue
            return None
        if (
            _MD_REF_RE.match(stripped)
            or stripped.startswith("|")
            or _IMAGE_ONLY_RE.match(stripped)
            or _HTML_IMAGE_RE.match(stripped)
            or stripped.lower().startswith("hero image")
            or stripped in {"---", "***"}
        ):
            found = take()
            if found:
                return found
            continue
        if _MD_BULLET_RE.match(stripped):
            found = take()
            return found
        parts.append(stripped)
    return take()


def _is_powertoys_summary(text: str) -> bool:
    cleaned = text.strip()
    return (
        len(cleaned) >= 24
        and not cleaned.lower().startswith("hero image")
        and not is_github_noise(cleaned)
    )


def extract_body_lines(body: str) -> list[str]:
    if not body.strip():
        return []
    if "<li" in body.lower() or "<p" in body.lower():
        return _extract_html_lines(body)
    return _extract_markdown_lines(body)


def _extract_html_lines(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    lines = [
        li.get_text(" ", strip=True)
        for li in soup.find_all("li")
        if li.get_text(" ", strip=True) and not is_github_noise(li.get_text(" ", strip=True))
    ]
    if lines:
        return lines
    return [
        p.get_text(" ", strip=True)
        for p in soup.find_all("p")
        if p.get_text(" ", strip=True) and not is_github_noise(p.get_text(" ", strip=True))
    ]


def _extract_markdown_lines(body: str) -> list[str]:
    lines: list[str] = []
    parts: list[str] = []

    def flush() -> None:
        if not parts:
            return
        text = " ".join(parts).strip()
        parts.clear()
        if text and not is_github_noise(text):
            lines.append(text)

    for raw in body.splitlines():
        stripped = raw.strip()
        match = _MD_BULLET_RE.match(stripped)
        if match:
            flush()
            parts.append(match.group(1).strip())
            continue
        if parts and raw[:1].isspace() and stripped and not _IMAGE_ONLY_RE.match(stripped):
            parts.append(stripped)
    flush()
    if lines:
        return lines
    return [
        line.strip()
        for line in body.splitlines()
        if len(line.strip()) >= 24
        and not _MD_HEADING_RE.match(line.strip())
        and not is_github_noise(line.strip())
    ]
