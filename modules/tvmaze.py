"""
Repli TVmaze pour les episodes de series.

Pourquoi : IMDb laisse tres souvent primaryImage a null sur les episodes, et
parfois aussi le synopsis. Les cartes d'episodes apparaissaient donc vides dans
l'application, alors que les donnees existent ailleurs.

TVmaze convient exactement a ce besoin :
  - gratuit, sans cle, sans quota contraignant (environ 20 appels / 10 s) ;
  - indexe par ID IMDb, donc aucun matching par titre a faire ;
  - fournit image paysage, resume et note pour chaque episode.

Teste le 2026-12-01 : lookup par tt10946316 puis 16 episodes avec images.

Limite connue : les resumes TVmaze sont en anglais. On ne les utilise donc que
lorsque IMDb n'a rien fourni, pour ne jamais remplacer du francais par de
l'anglais.
"""

import logging
import re

import requests

from . import imdb_core

log = logging.getLogger("netfly.tvmaze")

BASE = "https://api.tvmaze.com"
TIMEOUT = 10
_TAGS = re.compile(r"<[^>]+>")


def _text(html):
    if not html:
        return None
    return _TAGS.sub("", html).replace("&amp;", "&").strip() or None


def _get(path, params=None):
    response = requests.get(
        BASE + path,
        params=params,
        headers={"User-Agent": imdb_core.UA, "Accept": "application/json"},
        timeout=TIMEOUT,
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def show_id(imdb_id):
    """ID TVmaze correspondant a un ID IMDb, ou None."""
    cache_key = "tvmaze:show:{}".format(imdb_id)
    cached = imdb_core._cache_get(cache_key)
    if cached is not None:
        return cached or None

    try:
        data = _get("/lookup/shows", {"imdb": imdb_id})
    except Exception:
        log.exception("lookup TVmaze en echec pour %s", imdb_id)
        return None

    value = (data or {}).get("id")
    # On memorise aussi l'absence de correspondance, pour ne pas re-interroger
    # TVmaze a chaque ouverture d'une serie qu'il ne connait pas.
    imdb_core._cache_set(cache_key, value or 0, ttl=24 * 3600)
    return value


def episodes_by_season(imdb_id):
    """{saison: {numero: {still, synopsis, title, rating}}} depuis TVmaze."""
    cache_key = "tvmaze:eps:{}".format(imdb_id)
    cached = imdb_core._cache_get(cache_key)
    if cached is not None:
        return cached

    identifier = show_id(imdb_id)
    if not identifier:
        imdb_core._cache_set(cache_key, {}, ttl=12 * 3600)
        return {}

    try:
        rows = _get("/shows/{}/episodes".format(identifier)) or []
    except Exception:
        log.exception("episodes TVmaze en echec pour %s", imdb_id)
        return {}

    out = {}
    for row in rows:
        season = row.get("season")
        number = row.get("number")
        if season is None or number is None:
            continue
        image = row.get("image") or {}
        out.setdefault(int(season), {})[int(number)] = {
            "title": row.get("name"),
            "synopsis": _text(row.get("summary")),
            "still": image.get("original") or image.get("medium"),
            "rating": (row.get("rating") or {}).get("average"),
            "air_date": row.get("airdate"),
            "runtime_minutes": row.get("runtime"),
        }

    imdb_core._cache_set(cache_key, out, ttl=12 * 3600)
    return out


def fill_episodes(imdb_id, season, episodes):
    """Complete les episodes IMDb avec TVmaze, champ par champ.

    IMDb reste prioritaire (francais). TVmaze ne sert que pour les trous.
    """
    episodes = episodes or []
    missing_still = sum(1 for e in episodes if not e.get("still"))
    if episodes and missing_still == 0:
        return episodes

    table = episodes_by_season(imdb_id).get(int(season)) or {}
    if not table:
        return episodes

    # IMDb n'a rien renvoye du tout : on construit la saison depuis TVmaze.
    if not episodes:
        built = []
        for number in sorted(table):
            row = table[number]
            built.append(
                {
                    "episode": number,
                    "season": int(season),
                    "title": row.get("title"),
                    "synopsis": row.get("synopsis"),
                    "still": row.get("still"),
                    "air_date": row.get("air_date"),
                    "rating": row.get("rating"),
                    "source": "tvmaze",
                }
            )
        return built

    for episode in episodes:
        row = table.get(int(episode.get("episode") or 0))
        if not row:
            continue
        if not episode.get("still") and row.get("still"):
            episode["still"] = row["still"]
        if not episode.get("synopsis") and row.get("synopsis"):
            episode["synopsis"] = row["synopsis"]
        if not episode.get("title") and row.get("title"):
            episode["title"] = row["title"]
        if episode.get("rating") is None and row.get("rating") is not None:
            episode["rating"] = row["rating"]
        if not episode.get("air_date") and row.get("air_date"):
            episode["air_date"] = row["air_date"]

    return episodes
