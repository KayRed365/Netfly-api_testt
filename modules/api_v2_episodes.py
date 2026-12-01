"""
Lecture par episode (complement de api_v2, dans un blueprint separe).

  GET /v2/title/<id>/episode/<s>/<e>/sources?title=..&original=..&year=..
  GET /v2/title/<id>/season/<s>/available?title=..&original=..&year=..

Le front connait deja le titre et l'annee de la fiche : il les renvoie pour
eviter un aller-retour vers IMDb. Le jeton nf_ reste obligatoire et verifie.
Aucune URL d'hebergeur ne sort : chaque lien devient un jeton nf_ que le front
resout ensuite comme pour un film.
"""

import hmac
import os

from flask import Blueprint, jsonify, request

from . import fs_episodes, source_link

bp = Blueprint("v2_episodes", __name__, url_prefix="/v2")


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
    return title, original, year


@bp.get("/title/<token>/episode/<int:season>/<int:episode>/sources")
def episode_sources(token, season, episode):
    meta = _meta(token)
    if not meta:
        return jsonify({"error": "fiche inconnue"}), 404
    players = fs_episodes.episode_players(meta[0], meta[1], meta[2], season, episode)
    sources = [
        {
            "id": source_link.source_token(p["url"], "french-stream"),
            "hoster": p["hoster"],
            "lang": p["lang"],
            "season": season,
            "episode": episode,
        }
        for p in players
    ]
    return jsonify({"season": season, "episode": episode, "count": len(sources), "sources": sources})


@bp.get("/title/<token>/season/<int:season>/available")
def season_available(token, season):
    meta = _meta(token)
    if not meta:
        return jsonify({"error": "fiche inconnue"}), 404
    numbers = fs_episodes.available_episodes(meta[0], meta[1], meta[2], season)
    return jsonify({"season": season, "episodes": numbers})
