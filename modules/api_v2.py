"""
API v2 de Netfly : le catalogue part d'IMDb, les sites scrapes ne sont plus que
des fournisseurs de liens.

Tous les endpoints exigent X-API-Key (comme la v1). Aucune reponse ne contient
d'ID IMDb ni d'URL de site source : uniquement des jetons Netfly (nf_...).

  GET /v2/trending?kind=movie|series&limit=24
  GET /v2/charts?name=popular_movies|popular_series|top_movies|top_series
  GET /v2/search?q=...&kind=movie|series
  GET /v2/suggestions                (mots-cles chauds pour la recherche)
  GET /v2/title/<id>
  GET /v2/title/<id>/seasons
  GET /v2/title/<id>/season/<n>
  GET /v2/title/<id>/sources

Parametre commun optionnel : lang=fr|en|es|de|it (defaut fr). Les textes restes
en anglais (titres et resumes d'episodes, synopsis) sont traduits
automatiquement dans cette langue.
"""

import datetime
import hmac
import logging
import os
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, request

from . import imdb_core, imdb_extra, source_link, sources_fs, translate, tvmaze

log = logging.getLogger("netfly.v2")
bp = Blueprint("v2", __name__, url_prefix="/v2")
_POOL = ThreadPoolExecutor(max_workers=6)

_JUNK_TYPES = {"short", "video", "videoGame", "musicVideo", "tvSpecial"}
_LANGS = {"fr", "en", "es", "de", "it"}


@bp.before_request
def _auth():
    if request.method == "OPTIONS":
        return None
    expected = os.environ.get("API_KEY", "")
    given = request.headers.get("X-API-Key") or request.args.get("key") or ""
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        return jsonify({"error": "unauthorized"}), 401
    return None


def _lang():
    lang = (request.args.get("lang") or "fr").lower()[:2]
    return lang if lang in _LANGS else "fr"


def _kind_arg():
    kind = (request.args.get("kind") or "").lower()
    return kind if kind in ("movie", "series") else None


def _cached(response, seconds):
    response.headers["Cache-Control"] = "public, max-age={}".format(seconds)
    return response


def _title_or_404(token):
    ref = source_link.resolve_title(token)
    if not ref:
        return None, (jsonify({"error": "titre introuvable"}), 404)
    return ref, None


def _limit(default):
    try:
        return int(request.args.get("limit", default))
    except ValueError:
        return default


@bp.get("/trending")
def trending():
    kind = _kind_arg() or "movie"
    try:
        cards = imdb_core.trending(kind, limit=_limit(24))
    except Exception:
        log.exception("trending IMDb en echec")
        return jsonify({"error": "classement indisponible"}), 502
    translate.translate_fields(cards, ["synopsis"], _lang())
    items = source_link.remember_titles(cards)
    return _cached(jsonify({"kind": kind, "count": len(items), "items": items}), 1800)


@bp.get("/charts")
def charts():
    name = (request.args.get("name") or "popular_movies").lower()
    try:
        cards = imdb_extra.chart(name, limit=_limit(40))
    except ValueError:
        return jsonify({"error": "classement inconnu", "available": sorted(imdb_extra.CHARTS)}), 400
    except Exception:
        log.exception("chart IMDb en echec")
        return jsonify({"error": "classement indisponible"}), 502
    translate.translate_fields(cards, ["synopsis"], _lang())
    items = source_link.remember_titles(cards)
    return _cached(jsonify({"name": name, "count": len(items), "items": items}), 3600)


@bp.get("/suggestions")
def suggestions():
    """Mots-cles chauds pour la page Recherche : titres courts les plus populaires
    du moment, films et series melanges. Remplace l'ancienne liste figee."""
    try:
        movies = imdb_core.trending("movie", limit=12)
        series = imdb_core.trending("series", limit=12)
    except Exception:
        log.exception("suggestions en echec")
        return jsonify({"items": []})
    mixed = []
    for pair in zip(movies, series):
        mixed.extend(pair)
    words = []
    for card in mixed:
        label = (card.get("title") or "").split(":")[0].strip()
        if label and len(label) <= 28 and label not in words:
            words.append(label)
    return _cached(jsonify({"items": words[:12]}), 3600)


@bp.get("/search")
def search():
    query = (request.args.get("q") or "").strip()
    if len(query) < 2:
        return jsonify({"error": "q requis (2 caracteres minimum)"}), 400
    try:
        cards = imdb_core.search(query, kind=_kind_arg(), limit=30)
    except Exception:
        log.exception("recherche IMDb en echec")
        return jsonify({"error": "recherche indisponible"}), 502

    cards = [c for c in cards if (c.get("type_label") or "").lower() not in _JUNK_TYPES]
    cards = [c for c in cards if (c.get("poster") or {}).get("card")]
    try:
        cards = imdb_extra.enrich_cards(cards[:20])
    except Exception:
        log.exception("enrichissement de la recherche en echec")
    translate.translate_fields(cards, ["synopsis"], _lang())

    items = source_link.remember_titles(cards)
    return _cached(jsonify({"query": query, "count": len(items), "items": items}), 600)


@bp.get("/title/<token>")
def title(token):
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        details = imdb_core.title(ref["imdb_id"])
    except Exception:
        log.exception("fiche IMDb en echec")
        return jsonify({"error": "fiche indisponible"}), 502
    if not details:
        return jsonify({"error": "titre introuvable"}), 404
    payload = source_link.strip_title(details)
    translate.translate_fields([payload], ["synopsis"], _lang())
    if details.get("kind") == "series":
        try:
            payload["seasons"] = imdb_core.seasons(ref["imdb_id"])
        except Exception:
            log.exception("saisons IMDb en echec")
            payload["seasons"] = []
        try:
            maze = sorted(tvmaze.episodes_by_season(ref["imdb_id"]).keys())
            payload["seasons"] = sorted(set(payload["seasons"]) | set(maze))
        except Exception:
            log.exception("saisons TVmaze en echec")
    return _cached(jsonify(payload), 3600)


@bp.get("/title/<token>/seasons")
def seasons(token):
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        numbers = imdb_core.seasons(ref["imdb_id"])
    except Exception:
        log.exception("saisons IMDb en echec")
        return jsonify({"error": "saisons indisponibles"}), 502
    return _cached(jsonify({"seasons": numbers}), 3600)


def _mark_status(episodes):
    """Ajoute status = aired | upcoming | announced a chaque episode."""
    today = datetime.date.today().isoformat()
    for ep in episodes:
        date = ep.get("air_date")
        if not date:
            ep["status"] = "announced"
        elif date > today:
            ep["status"] = "upcoming"
        else:
            ep["status"] = "aired"
    return episodes


@bp.get("/title/<token>/season/<int:number>")
def season(token, number):
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        episodes = imdb_core.episodes(ref["imdb_id"], number)
    except Exception:
        log.exception("episodes IMDb en echec")
        episodes = []

    # TVmaze complete images, resumes et dates. Il connait aussi les episodes
    # programmes mais pas encore diffuses : une saison en cours affiche donc
    # ses prochains episodes avec titre, date et parfois image.
    try:
        episodes = tvmaze.fill_episodes(ref["imdb_id"], number, episodes)
    except Exception:
        log.exception("repli TVmaze en echec")

    if not episodes:
        # Saison annoncee sans aucun episode publie : on le dit au lieu d'une 502.
        return _cached(
            jsonify({"season": number, "count": 0, "episodes": [], "announced": True}),
            1800,
        )

    _mark_status(episodes)
    translate.translate_fields(episodes, ["title", "synopsis"], _lang())

    return _cached(
        jsonify(
            {
                "season": number,
                "count": len(episodes),
                "episodes": source_link.strip_episodes(episodes),
            }
        ),
        3600,
    )


@bp.get("/title/<token>/sources")
def sources(token):
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        card = imdb_core.title(ref["imdb_id"])
    except Exception:
        log.exception("fiche IMDb en echec")
        return jsonify({"error": "fiche indisponible"}), 502
    if not card:
        return jsonify({"error": "titre introuvable"}), 404

    matches = sources_fs.match(card)
    status = {"french-stream": "no_match" if not matches else "matched"}
    links = []

    if card.get("kind") == "movie" and matches:
        best = matches[0]
        try:
            for player in sources_fs.players(best["url"]):
                links.append(
                    {
                        "id": source_link.source_token(player["url"], player["provider"]),
                        "provider": player["provider"],
                        "hoster": player["hoster"],
                        "lang": player["lang"],
                        "confidence": best["confidence"],
                    }
                )
        except Exception:
            log.exception("lecteurs French-Stream en echec")
            status["french-stream"] = "error"
    elif card.get("kind") == "series" and matches:
        best = matches[0]
        status["french-stream"] = "matched_seasons"
        links = [
            {"season": s["season"], "provider": "french-stream"}
            for s in best.get("seasons", [])
            if s.get("season")
        ]

    return jsonify({"count": len(links), "sources": links, "status": status})


@bp.get("/play/<token>")
def play(token):
    source = source_link.resolve_source(token)
    if not source:
        return jsonify({"error": "source introuvable"}), 404
    response = jsonify({"url": source["url"], "provider": source["provider"]})
    response.headers["Cache-Control"] = "no-store"
    return response
