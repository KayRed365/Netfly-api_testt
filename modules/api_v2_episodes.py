"""
Lecture par episode (complement de api_v2, dans un blueprint separe).

  GET /v2/title/<id>/episode/<s>/<e>/sources?title=..&original=..&year=..
  GET /v2/title/<id>/season/<s>/available?title=..&original=..&year=..

Sources : Onyx (flux extraits Uqload, Vidzy... comme le Netfly Player
autonome) en premier, French-Stream en complement. Aucune URL d'hebergeur ne
sort : chaque lien devient un jeton nf_ resolu par /v2/play/<jeton>.
"""

import datetime
import hmac
import logging
import os
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, request

from . import fs_episodes, source_link, sources_onyx

log = logging.getLogger("netfly.v2.episodes")
bp = Blueprint("v2_episodes", __name__, url_prefix="/v2")
_POOL = ThreadPoolExecutor(max_workers=4)


@bp.before_request
def _auth():
    if request.method == "OPTIONS":
        return None
    expected = os.environ.get("API_KEY", "")
    given = request.headers.get("X-API-Key") or request.args.get("key", "")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        return jsonify({"error": "unauthorized"}), 401
    return None


def _meta(token):
    ref = source_link.resolve_title(token)
    if not ref or ref["kind"] != "series":
        return None
    title = (request.args.get("title") or "").strip()[:200]
    if not title:
        return None
    original = (request.args.get("original") or "").strip()[:200] or None
    year = request.args.get("year", type=int)
    return title, original, year, ref["imdb_id"]


def _card(meta):
    return {"kind": "series", "title": meta[0], "original_title": meta[1], "year": meta[2]}


def _onyx_sources(meta, season, episode):
    refs = sources_onyx.find_refs(_card(meta))
    if not refs:
        return []
    return sources_onyx.extract(refs, season, episode)


@bp.get("/title/<token>/episode/<int:season>/<int:episode>/sources")
def episode_sources(token, season, episode):
    meta = _meta(token)
    if not meta:
        return jsonify({"error": "fiche inconnue"}), 404

    onyx_future = _POOL.submit(_onyx_sources, meta, season, episode)
    fs_future = _POOL.submit(fs_episodes.episode_players, meta[0], meta[1], meta[2], season, episode)

    sources = []
    try:
        extracted = onyx_future.result(timeout=30)
    except Exception:
        log.exception("sources Onyx episode en echec")
        extracted = []
    for s in extracted:
        sources.append(
            {
                "id": source_link.source_token(s["url"], "onyx:" + (s.get("type") or "embed")),
                "hoster": s.get("hoster") or "Source",
                "lang": s.get("lang") or "VF",
                "type": s.get("type"),
                "season": season,
                "episode": episode,
            }
        )

    try:
        players = fs_future.result(timeout=25)
    except Exception:
        log.exception("lecteurs French-Stream episode en echec")
        players = []
    have = {(s["hoster"] or "").lower() + "|" + (s["lang"] or "").lower() for s in sources}
    for p in players:
        key = (p["hoster"] or "").lower() + "|" + (p["lang"] or "").lower()
        if key in have:
            continue
        sources.append(
            {
                "id": source_link.source_token(p["url"], "french-stream"),
                "hoster": p["hoster"],
                "lang": p["lang"],
                "type": "embed",
                "season": season,
                "episode": episode,
            }
        )

    return jsonify({"season": season, "episode": episode, "count": len(sources), "sources": sources})


def _aired_numbers(imdb_id, season):
    """Episodes deja diffuses de la saison (IMDb + TVmaze)."""
    from . import imdb_core, tvmaze

    try:
        episodes = imdb_core.episodes(imdb_id, season)
    except Exception:
        episodes = []
    try:
        episodes = tvmaze.fill_episodes(imdb_id, season, episodes)
    except Exception:
        pass
    today = datetime.date.today().isoformat()
    numbers = []
    for ep in episodes:
        date = ep.get("air_date")
        if date and date > today:
            continue
        try:
            numbers.append(int(ep.get("episode")))
        except (TypeError, ValueError):
            continue
    return numbers


@bp.get("/title/<token>/season/<int:season>/available")
def season_available(token, season):
    meta = _meta(token)
    if not meta:
        return jsonify({"error": "fiche inconnue"}), 404

    numbers = set()
    try:
        numbers.update(fs_episodes.available_episodes(meta[0], meta[1], meta[2], season))
    except Exception:
        log.exception("disponibilite French-Stream en echec")

    # Onyx (Frembed...) couvre en general toute la saison diffusee : si la serie
    # y est trouvee, on considere les episodes diffuses comme jouables.
    # L'extraction reelle se fait au clic ; s'il manque un episode, l'erreur
    # est affichee a ce moment-la.
    try:
        if sources_onyx.find_refs(_card(meta)):
            numbers.update(_aired_numbers(meta[3], season))
    except Exception:
        log.exception("disponibilite Onyx en echec")

    return jsonify({"season": season, "episodes": sorted(numbers)})
