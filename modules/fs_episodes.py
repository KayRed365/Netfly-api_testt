"""
Liens de lecture par episode, cote fournisseur French-Stream.

La fiche reste IMDb : on part du titre canonique (titre FR, titre original,
annee), on retrouve la page de la saison chez le fournisseur avec le meme
rapprochement que pour les films (sources_fs.match), puis on lit l'endpoint
episodes_api.php qui renvoie les lecteurs par version et par episode.
"""

import logging
import re
import time

import requests

from . import sources_fs

log = logging.getLogger("netfly.sources.fs.episodes")

_TTL = 600
_CACHE = {}
_ID_RE = re.compile(r"/(\d+)-")
_NEWSID_RE = re.compile(r"data-newsid=\"(\d+)\"")
_VERSIONS = (("vf", "VF"), ("vostfr", "VOSTFR"), ("vo", "VO"))


def _cache_get(key):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]
    return None


def _cache_set(key, value):
    if len(_CACHE) > 500:
        _CACHE.clear()
    _CACHE[key] = (time.time(), value)
    return value


def season_url(title, original_title, year, season):
    """URL de la page saison chez le fournisseur, ou None."""
    key = ("season", title, original_title, year, int(season))
    cached = _cache_get(key)
    if cached is not None:
        return cached or None

    card = {
        "title": title,
        "original_title": original_title,
        "year": year,
        "kind": "series",
    }
    found = ""
    try:
        for item in sources_fs.match(card):
            seasons = item.get("seasons") or []
            for entry in seasons:
                try:
                    if int(entry.get("season")) == int(season):
                        found = entry.get("url") or ""
                        break
                except (TypeError, ValueError):
                    continue
            if not found and not seasons and int(season) == 1:
                found = item.get("url") or ""
            if found:
                break
    except Exception as error:  # noqa: BLE001 - une source morte ne casse pas la fiche
        log.warning("rapprochement saison en echec : %s", error)
    _cache_set(key, found)
    return found or None


def _serie_id(url):
    match = _ID_RE.search(url)
    if match:
        return match.group(1)
    page = requests.get(url, headers=sources_fs.HEADERS, timeout=12)
    page.raise_for_status()
    match = _NEWSID_RE.search(page.text)
    return match.group(1) if match else None


def _season_payload(url):
    cached = _cache_get(("payload", url))
    if cached is not None:
        return cached
    serie_id = _serie_id(url)
    if not serie_id:
        return _cache_set(("payload", url), {})
    response = requests.get(
        sources_fs.BASE_URL + "/engine/ajax/episodes_api.php",
        params={"id": serie_id},
        headers={
            **sources_fs.HEADERS,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
        },
        timeout=15,
    )
    response.raise_for_status()
    payload = response.json()
    return _cache_set(("payload", url), payload if isinstance(payload, dict) else {})


def episode_players(title, original_title, year, season, episode):
    """Lecteurs d'un episode : [{hoster, lang, url}]."""
    url = season_url(title, original_title, year, season)
    if not url:
        return []
    try:
        payload = _season_payload(url)
    except Exception as error:  # noqa: BLE001
        log.warning("episodes_api en echec pour %s : %s", url, error)
        return []

    out = []
    for key, label in _VERSIONS:
        block = payload.get(key)
        if not isinstance(block, dict):
            continue
        players = block.get(str(int(episode)))
        if not isinstance(players, dict):
            continue
        for hoster, link in players.items():
            if isinstance(link, str) and link.startswith("http"):
                out.append({"hoster": hoster, "lang": label, "url": link})
    return out


def available_episodes(title, original_title, year, season):
    """Numeros d'episodes ayant au moins un lecteur pour cette saison."""
    url = season_url(title, original_title, year, season)
    if not url:
        return []
    try:
        payload = _season_payload(url)
    except Exception:  # noqa: BLE001
        return []
    numbers = set()
    for key, _ in _VERSIONS:
        block = payload.get(key)
        if isinstance(block, dict):
            for number in block.keys():
                if str(number).isdigit():
                    numbers.add(int(number))
    return sorted(numbers)
