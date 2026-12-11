"""Look a topic up on Wikipedia, so Jarvis can show a picture, an article or a gallery on the TV.

Danish Wikipedia first, then English. Only Wikipedia's public REST API is used; the TV loads the
pictures itself from Wikimedia, so nothing from Home Assistant leaves the house.
"""

import asyncio
import re
from urllib.parse import quote

from homeassistant.helpers.aiohttp_client import async_get_clientsession

LANGUAGES = ("da", "en")
HEADERS = {"User-Agent": "ha-agent/1.0 (Home Assistant integration; https://github.com/StigCPH/ha-agent)",
           "Accept": "application/json"}
TIMEOUT = 8
WIDTH = 1280
MAX_IMAGES = 4
EXTRACT_LENGTH = 1200
_cache = {}


def wider(url, width=WIDTH):
    """A Wikimedia thumbnail URL at a size that looks sharp on a TV."""
    if not url:
        return url
    if url.startswith("//"):
        url = "https:" + url
    return re.sub(r"/(\d+)px-", f"/{width}px-", url) if "/thumb/" in url else url


def from_summary(summary):
    """The parts of a page summary the TV shows."""
    image = (summary.get("originalimage") or {}).get("source")
    thumb = (summary.get("thumbnail") or {}).get("source")
    original_width = (summary.get("originalimage") or {}).get("width") or 0
    return {
        "title": summary.get("title") or "",
        "text": (summary.get("extract") or "")[:EXTRACT_LENGTH],
        "image": wider(thumb) if thumb and original_width > WIDTH else (image or wider(thumb)),
        "url": ((summary.get("content_urls") or {}).get("desktop") or {}).get("page") or "",
    }


def from_media_list(media, limit=MAX_IMAGES):
    """Pictures from a page's media list, with captions; icons and maps left out."""
    pictures = []
    for item in media.get("items", []):
        if item.get("type") != "image" or not item.get("showInGallery", True):
            continue
        sources = item.get("srcset") or []
        if not sources or (item.get("title") or "").lower().endswith(".svg"):
            continue
        caption = ((item.get("caption") or {}).get("text") or "").strip()
        pictures.append({"src": wider(sources[-1]["src"]), "caption": caption[:120]})
        if len(pictures) >= limit:
            break
    return pictures


async def _get(session, url):
    async with session.get(url, headers=HEADERS, timeout=TIMEOUT) as response:
        if response.status != 200:
            return None
        return await response.json()


async def lookup(hass, topic, pictures=False):
    """The best Wikipedia page for a topic, or None. With pictures, also up to four of its images."""
    key = (topic.strip().casefold(), pictures)
    if key in _cache:
        return _cache[key]
    session = async_get_clientsession(hass)
    found = None
    for language in LANGUAGES:
        base = f"https://{language}.wikipedia.org"
        try:
            search = await _get(session, f"{base}/w/rest.php/v1/search/page?q={quote(topic)}&limit=1")
            pages = (search or {}).get("pages") or []
            if not pages:
                continue
            page = quote(pages[0]["key"], safe="")
            summary = await _get(session, f"{base}/api/rest_v1/page/summary/{page}")
            if not summary or summary.get("type") == "disambiguation":
                continue
            found = from_summary(summary)
            if pictures:
                media = await _get(session, f"{base}/api/rest_v1/page/media-list/{page}") or {}
                found["images"] = from_media_list(media)
            break
        except (asyncio.TimeoutError, OSError, ValueError, KeyError):
            continue
    if found:
        if len(_cache) > 50:
            _cache.clear()
        _cache[key] = found
    return found
