"""
API v2 de Netfly : le catalogue part d'IMDb, les sites scrapes ne sont plus que
des fournisseurs de liens.

Tous les endpoints exigent X-API-Key (comme la v1). Aucune reponse ne contient
d'ID IMDb ni d'URL de site source : uniquement des jetons Netfly (nf_...).

  GET /v2/trending?kind=movie|series&limit=24
  GET /v2/charts?name=popular_movies|popular_series|top_movies|top_series
  GET /v2/search?q=...&kind=movie|series
  GET /v2/suggestions                (mots-cles chauds, avec niveau ultra/hot)
  GET /v2/title/<id>
  GET /v2/title/<id>/seasons
  GET /v2/title/<id>/season/<n>
  GET /v2/title/<id>/season/<n>/sources   (lecteurs par episode)
  GET /v2/title/<id>/sources
  GET /v2/play/<jeton>

Sources : Onyx (flux extraits Uqload, Vidzy... en HLS/MP4 directs, comme le
Netfly Player autonome) en premier, French-Stream en complement.

Parametre commun optionnel : lang=fr|en|es|de|it (defaut fr).
"""

import datetime
import hmac
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, request

from . import imdb_core, imdb_extra, source_link, sources_fs, sources_onyx, translate, tvmaze

log = logging.getLogger("netfly.v2")
bp = Blueprint("v2", __name__, url_prefix="/v2")
_POOL = ThreadPoolExecutor(max_workers=6)

_JUNK_TYPES = {"short", "video", "videoGame", "musicVideo", "tvSpecial"}
_LANGS = {"fr", "en", "es", "de", "it"}

# Fournisseur « paresseux » : l'extraction Onyx d'un episode n'est faite qu'au
# moment du clic (une extraction par episode de toute une saison serait trop lente).
_LAZY = "onyx-lazy"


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


def _onyx_link(source):
    """Source Onyx extraite -> entree publique (jeton, sans URL)."""
    return {
        "id": source_link.source_token(source["url"], "onyx:" + source.get("type", "embed")),
        "provider": source.get("provider") or "onyx",
        "hoster": source.get("hoster"),
        "lang": source.get("lang"),
        "quality": source.get("quality"),
        "type": source.get("type"),
        "direct": source.get("type") in ("hls", "mp4"),
    }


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
    """Mots-cles chauds pour la page Recherche (3 premiers « ultra », suite « hot »)."""
    try:
        movies = imdb_core.trending("movie", limit=12)
        series = imdb_core.trending("series", limit=12)
    except Exception:
        log.exception("suggestions en echec")
        return jsonify({"items": [], "keywords": []})

    ranked = []
    for index, pair in enumerate(zip(movies, series)):
        for card in pair:
            ranked.append((index, card))

    keywords = []
    seen = set()
    for index, card in ranked:
        label = (card.get("title") or "").split(":")[0].strip()
        if not label or len(label) > 28 or label.lower() in seen:
            continue
        seen.add(label.lower())
        keywords.append({"label": label, "heat": "ultra" if index < 3 else "hot"})
        if len(keywords) >= 14:
            break

    return _cached(
        jsonify({"items": [k["label"] for k in keywords], "keywords": keywords}),
        3600,
    )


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


def _season_episodes(imdb_id, number):
    try:
        episodes = imdb_core.episodes(imdb_id, number)
    except Exception:
        log.exception("episodes IMDb en echec")
        episodes = []
    try:
        episodes = tvmaze.fill_episodes(imdb_id, number, episodes)
    except Exception:
        log.exception("repli TVmaze en echec")
    return episodes


@bp.get("/title/<token>/season/<int:number>")
def season(token, number):
    ref, error = _title_or_404(token)
    if error:
        return error
    episodes = _season_episodes(ref["imdb_id"], number)

    if not episodes:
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


def _fs_episode_players(card, number):
    matches = sources_fs.match(card)
    season_url = None
    for item in matches:
        for entry in item.get("seasons") or []:
            try:
                if int(entry.get("season") or 0) == int(number):
                    season_url = entry.get("url")
                    break
            except (TypeError, ValueError):
                continue
        if season_url:
            break
    if not season_url:
        return []
    return sources_fs.episode_players(season_url)


@bp.get("/title/<token>/season/<int:number>/sources")
def season_sources(token, number):
    """Lecteurs disponibles pour chaque episode d'une saison.

    Reponse : {season, episodes: {"1": [{id, hoster, lang}], ...}, status}.
    Onyx : une entree « Netfly » par episode diffuse, extraite au clic
    (/v2/play/<jeton>). French-Stream : les lecteurs de la page saison.
    """
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        card = imdb_core.title(ref["imdb_id"])
    except Exception:
        log.exception("fiche IMDb en echec")
        return jsonify({"error": "fiche indisponible"}), 502
    if not card or card.get("kind") != "series":
        return jsonify({"season": number, "episodes": {}, "status": "not_series"})

    onyx_future = _POOL.submit(sources_onyx.find_refs, card)
    fs_future = _POOL.submit(_fs_episode_players, card, number)

    by_episode = {}
    status = {}

    try:
        refs = onyx_future.result(timeout=25)
    except Exception:
        log.exception("refs Onyx en echec")
        refs = []
    if refs:
        today = datetime.date.today().isoformat()
        for ep in _season_episodes(ref["imdb_id"], number):
            date = ep.get("air_date")
            if date and date > today:
                continue
            try:
                ep_number = int(ep.get("episode"))
            except (TypeError, ValueError):
                continue
            lazy = json.dumps({"refs": refs, "s": int(number), "e": ep_number})
            by_episode.setdefault(str(ep_number), []).append(
                {
                    "id": source_link.source_token(lazy, _LAZY),
                    "provider": "netfly",
                    "hoster": "Netfly",
                    "lang": "VF",
                    "auto": True,
                }
            )
        status["onyx"] = "matched"
    else:
        status["onyx"] = "no_match" if sources_onyx.enabled() else "disabled"

    try:
        fs_players = fs_future.result(timeout=25)
    except Exception:
        log.exception("lecteurs French-Stream en echec")
        fs_players = []
    for player in fs_players:
        by_episode.setdefault(str(player["episode"]), []).append(
            {
                "id": source_link.source_token(player["url"], player["provider"]),
                "provider": player["provider"],
                "hoster": player["hoster"],
                "lang": player["lang"],
            }
        )
    status["french-stream"] = "matched" if fs_players else "no_match"

    overall = "matched" if by_episode else "empty"
    return _cached(
        jsonify({"season": number, "episodes": by_episode, "status": overall, "providers": status}),
        600,
    )


def _fs_movie_links(card):
    matches = sources_fs.match(card)
    if not matches:
        return [], "no_match"
    best = matches[0]
    links = []
    for player in sources_fs.players(best["url"]):
        links.append(
            {
                "id": source_link.source_token(player["url"], player["provider"]),
                "provider": player["provider"],
                "hoster": player["hoster"],
                "lang": player["lang"],
                "confidence": best["confidence"],
                "type": "embed",
                "direct": False,
            }
        )
    return links, "matched"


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

    status = {}
    links = []

    if card.get("kind") == "movie":
        def onyx_movie():
            refs = sources_onyx.find_refs(card)
            return refs, sources_onyx.extract(refs) if refs else []

        onyx_future = _POOL.submit(onyx_movie)
        fs_future = _POOL.submit(_fs_movie_links, card)

        try:
            refs, extracted = onyx_future.result(timeout=30)
        except Exception:
            log.exception("sources Onyx en echec")
            refs, extracted = [], []
        links.extend(_onyx_link(s) for s in extracted)
        status["onyx"] = "matched" if extracted else ("no_stream" if refs else "no_match")

        try:
            fs_links, fs_status = fs_future.result(timeout=25)
        except Exception:
            log.exception("lecteurs French-Stream en echec")
            fs_links, fs_status = [], "error"
        # Les flux Onyx couvrent deja les lecteurs French-Stream extraits : on
        # n'ajoute que les hebergeurs French-Stream absents.
        have = {(l.get("hoster") or "").lower() + "|" + (l.get("lang") or "").lower() for l in links}
        for link in fs_links:
            key = (link.get("hoster") or "").lower() + "|" + (link.get("lang") or "").lower()
            if key not in have:
                links.append(link)
        status["french-stream"] = fs_status
    else:
        try:
            matches = sources_fs.match(card)
        except Exception:
            matches = []
        status["french-stream"] = "matched_seasons" if matches else "no_match"
        status["onyx"] = "matched" if sources_onyx.find_refs(card) else "no_match"
        if matches:
            links = [
                {"season": s["season"], "provider": "french-stream"}
                for s in matches[0].get("seasons", [])
                if s.get("season")
            ]

    response = jsonify({"count": len(links), "sources": links, "status": status})
    return _cached(response, 300)


@bp.get("/play/<token>")
def play(token):
    source = source_link.resolve_source(token)
    if not source:
        return jsonify({"error": "source introuvable"}), 404

    provider = source["provider"]
    url = source["url"]
    kind = "embed"

    if provider == _LAZY:
        try:
            spec = json.loads(url)
            best = sources_onyx.best_direct(spec["refs"], spec.get("s", 1), spec.get("e", 1))
        except Exception:
            log.exception("extraction episode Onyx en echec")
            best = None
        if not best:
            return jsonify({"error": "aucun flux pour cet episode"}), 404
        url, provider, kind = best["url"], "onyx", best.get("type", "embed")
    elif provider.startswith("onyx:"):
        kind = provider.split(":", 1)[1]
        provider = "onyx"

    response = jsonify({"url": url, "provider": provider, "type": kind})
    response.headers["Cache-Control"] = "no-store"
    return response
