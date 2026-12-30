"""One-off helper to download official app logos into app/static/logos/.

Needs Pillow: pip install Pillow
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.infra.logos import thumb_path_for_slug
from app.settings import HTTP_TIMEOUT, STATIC_DIR, USER_AGENT

LOGO_DIR = STATIC_DIR / "logos"
HEADERS = {"User-Agent": USER_AGENT}
THUMB_SIZE = 48
RASTER_EXTENSIONS = {".png", ".ico", ".webp", ".jpg", ".jpeg", ".gif"}

SOURCES = {
    "todoist": {
        "url": "https://www.todoist.com/static/apple-touch-icon.png",
        "filename": "todoist.png",
        "source_note": "todoist.com apple-touch-icon",
    },
    "1password": {
        "url": "https://1password.com/img/favicon/apple-touch-icon-v2.png",
        "filename": "1password.png",
        "source_note": "1password.com apple-touch-icon",
    },
    "dockhand": {
        "url": "https://raw.githubusercontent.com/Finsys/dockhand/master/static/apple-touch-icon.png",
        "filename": "dockhand.png",
        "source_note": "Finsys/dockhand official apple-touch-icon",
    },
    "winutil": {
        "url": "https://github.com/ChrisTitusTech.png",
        "filename": "winutil.png",
        "source_note": "ChrisTitusTech GitHub organization avatar",
    },
    "cursor": {
        "url": "https://cursor.com/apple-touch-icon.png",
        "filename": "cursor.png",
        "source_note": "cursor.com apple-touch-icon",
    },
    "mtgarena": {
        "url": "https://cdn.cloudflare.steamstatic.com/steam/apps/2141910/logo.png",
        "filename": "mtgarena.png",
        "source_note": "Steam MTG Arena logo",
    },
    "powertoys": {
        "url": "https://raw.githubusercontent.com/microsoft/PowerToys/main/src/settings-ui/Settings.UI/Assets/Settings/icon.ico",
        "filename": "powertoys.ico",
        "source_note": "microsoft/PowerToys official settings icon",
    },
    "omarchy": {
        "url": "https://raw.githubusercontent.com/omacom/omarchy/master/icon.png",
        "filename": "omarchy.png",
        "source_note": "omacom/omarchy official icon.png",
    },
    "cachyos": {
        "url": "https://github.com/CachyOS.png",
        "filename": "cachyos.png",
        "source_note": "CachyOS GitHub organization avatar",
    },
    "hitgame": {
        "url": "https://store.steampowered.com/public/shared/images/responsive/share_steam_logo.png",
        "filename": "hitgame.png",
        "source_note": "Steam official share logo",
    },
}


def _write_thumb(source: Path, target: Path) -> None:
    with Image.open(source) as image:
        image = image.convert("RGBA")
        image.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target, format="WEBP", quality=82, method=4)


def ensure_thumb(source: Path, slug: str) -> Path | None:
    if source.suffix.lower() not in RASTER_EXTENSIONS:
        return None

    target = thumb_path_for_slug(slug)
    try:
        if target.exists() and target.stat().st_mtime >= source.stat().st_mtime:
            return target
        _write_thumb(source, target)
        return target
    except Exception:
        print(f"Could not create logo thumbnail for {slug}", file=sys.stderr)
        return None


def main() -> None:
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=True, headers=HEADERS) as client:
        for slug, meta in SOURCES.items():
            response = client.get(meta["url"])
            response.raise_for_status()
            target = LOGO_DIR / meta["filename"]
            target.write_bytes(response.content)
            thumb = ensure_thumb(target, slug)
            thumb_note = f", thumb {thumb.stat().st_size} bytes" if thumb else ""
            print(
                f"OK {slug}: {len(response.content)} bytes -> {target.name}{thumb_note} "
                f"({meta['source_note']})"
            )


if __name__ == "__main__":
    main()
