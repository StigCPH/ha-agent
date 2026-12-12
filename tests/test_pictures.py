"""Tests for picking real pictures for presentations."""

from custom_components.ha_agent import pictures


def test_tmdb_request_uses_a_header_for_tokens_and_the_url_for_keys():
    url, headers = pictures.tmdb_request("eyJabc", "/search/multi?query=x")
    assert headers["Authorization"] == "Bearer eyJabc" and "api_key" not in url
    url, headers = pictures.tmdb_request("abc123", "/search/multi?query=x")
    assert url.endswith("&api_key=abc123") and "Authorization" not in headers


def test_from_tmdb_prefers_a_wide_still_then_a_portrait_then_a_poster():
    data = {"results": [{"media_type": "movie", "title": "Stargate", "poster_path": "/p.jpg"},
                        {"media_type": "tv", "name": "Stargate SG-1", "backdrop_path": "/b.jpg"}]}
    assert pictures.from_tmdb(data) == {"src": "https://image.tmdb.org/t/p/w1280/b.jpg",
                                        "credit": "TMDB · Stargate SG-1", "wide": True}
    person = {"results": [{"media_type": "person", "name": "Richard Dean Anderson", "profile_path": "/r.jpg"}]}
    assert pictures.from_tmdb(person)["src"].endswith("h632/r.jpg")
    assert pictures.from_tmdb({"results": [{"media_type": "movie", "title": "X", "poster_path": "/p.jpg"}]})["wide"] is False
    assert pictures.from_tmdb({"results": []}) is None
