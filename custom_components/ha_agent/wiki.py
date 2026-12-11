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


COMMONS = "https://commons.wikimedia.org/w/api.php"


def from_commons(data, limit=MAX_IMAGES):
    """Pictures from a Wikimedia Commons file search, best match first; tiny files left out."""
    pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    pictures = []
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or info.get("url")
        if not url or max(info.get("width") or 0, info.get("height") or 0) < 300:
            continue
        mime = info.get("mime") or ""
        title = (page.get("title") or "").split(":", 1)[-1].rsplit(".", 1)[0].replace("_", " ")
        pictures.append({"src": url, "caption": title[:120],
                         "diagram": mime in ("image/svg+xml", "image/png", "image/gif")})
    # Photos and paintings before diagrams: a drawing of a test tube looks like an old slide on a TV.
    pictures.sort(key=lambda picture: picture["diagram"])
    return pictures[:limit]


async def pictures_of(hass, query, limit=MAX_IMAGES):
    """Pictures for a search (best in English, e.g. 'nuclear fusion diagram') from Wikimedia Commons."""
    key = ("commons", query.strip().casefold(), limit)
    if key in _cache:
        return _cache[key]
    url = (f"{COMMONS}?action=query&format=json&generator=search&gsrnamespace=6&gsrlimit={max(12, limit * 3)}"
           f"&gsrsearch={quote(query + ' filetype:bitmap|drawing')}&prop=imageinfo&iiprop=url|size|mime"
           f"&iiurlwidth={WIDTH}")
    try:
        found = from_commons(await _get(async_get_clientsession(hass), url) or {}, limit)
    except (asyncio.TimeoutError, OSError, ValueError, KeyError):
        found = []
    if found:
        _cache[key] = found
    return found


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
