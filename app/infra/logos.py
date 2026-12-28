from __future__ import annotations

from pathlib import Path

from app.settings import STATIC_DIR

LOGO_DIR = STATIC_DIR / "logos"


def thumb_path_for_slug(slug: str) -> Path:
    return LOGO_DIR / "thumbs" / f"{slug}.webp"


def thumb_url_for_slug(slug: str) -> str | None:
    path = thumb_path_for_slug(slug)
    if path.exists():
        return f"/static/logos/thumbs/{slug}.webp"
    return None


def resolve_logo_src(slug: str, logo_url: str | None = None) -> str:
    if logo_url:
        return logo_url
    for extension in (".png", ".ico", ".webp", ".jpg", ".jpeg", ".svg"):
        path = LOGO_DIR / f"{slug}{extension}"
        if not path.exists():
            continue
        if extension != ".svg":
            thumb = thumb_url_for_slug(slug)
            if thumb:
                return thumb
        return f"/static/logos/{slug}{extension}"
    return f"/static/logos/{slug}.png"
