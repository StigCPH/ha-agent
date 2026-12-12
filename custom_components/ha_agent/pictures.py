"""Real pictures for what Jarvis presents: films, series and people from TMDB, everything else from Wikimedia.

Jarvis only writes a search; the pictures are looked up here, all at once, while he starts talking.
The TV loads them itself from TMDB's or Wikimedia's servers.
"""

import asyncio
from urllib.parse import quote

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import wiki

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMAGES = "https://image.tmdb.org/t/p/"
TIMEOUT = 8
SOURCES = ("wikipedia", "tmdb")
_cache = {}


def tmdb_request(key, path):
    """The URL and headers for a TMDB call: a v4 read access token goes in a header, a v3 key in the URL."""
    key = (key or "").strip()
    if key.startswith("eyJ"):
        return f"{TMDB_API}{path}", {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    joiner = "&" if "?" in path else "?"
    return f"{TMDB_API}{path}{joiner}api_key={quote(key)}", {"Accept": "application/json"}


def from_tmdb(data):
    """The best picture in a TMDB multi search: a wide still of a film or series, else a person's portrait."""
    for item in (data or {}).get("results", []):
        name = item.get("title") or item.get("name") or ""
        if item.get("media_type") in ("movie", "tv") and item.get("backdrop_path"):
            return {"src": f"{TMDB_IMAGES}w1280{item['backdrop_path']}", "credit": f"TMDB · {name}", "wide": True}
        if item.get("media_type") == "person" and item.get("profile_path"):
            return {"src": f"{TMDB_IMAGES}h632{item['profile_path']}", "credit": f"TMDB · {name}", "wide": False}
    for item in (data or {}).get("results", []):
        if item.get("poster_path"):
            name = item.get("title") or item.get("name") or ""
            return {"src": f"{TMDB_IMAGES}w780{item['poster_path']}", "credit": f"TMDB · {name}", "wide": False}
    return None


async def tmdb_picture(hass, key, search):
    url, headers = tmdb_request(key, f"/search/multi?include_adult=false&language=da-DK&query={quote(search)}")
    try:
        async with async_get_clientsession(hass).get(url, headers=headers, timeout=TIMEOUT) as response:
            if response.status != 200:
                return None
            return from_tmdb(await response.json())
    except (asyncio.TimeoutError, OSError, ValueError):
        return None


async def commons_picture(hass, search):
    found = await wiki.pictures_of(hass, search, 1)
    if found:
        return {"src": found[0]["src"], "credit": f"Wikimedia · {found[0]['caption']}"[:90], "wide": True}
    page = await wiki.lookup(hass, search)
    if page and page.get("image"):
        return {"src": page["image"], "credit": f"Wikipedia · {page['title']}", "wide": True}
    return None


async def find(hass, search, source="wikipedia", tmdb_key=None):
    """One picture for a search, or None. TMDB for films, series and people when asked and there is a key;
    a general topic searched on TMDB would only find a film with that name."""
    search = (search or "").strip()
    if not search:
        return None
    key = (search.casefold(), source, bool(tmdb_key))
    if key in _cache:
        return _cache[key]
    picture = None
    if tmdb_key and source == "tmdb":
        picture = await tmdb_picture(hass, tmdb_key, search)
    if picture is None:
        picture = await commons_picture(hass, search)
    if picture:
        if len(_cache) > 100:
            _cache.clear()
        _cache[key] = picture
    return picture
