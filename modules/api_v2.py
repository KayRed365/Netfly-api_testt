"""
API v2 de Netfly : le catalogue part d'IMDb, les sites scrapes ne sont plus que
des fournisseurs de liens.

Tous les endpoints exigent X-API-Key (comme la v1). Aucune reponse ne contient
d'ID IMDb ni d'URL de site source : uniquement des jetons Netfly (nf_...).

  GET /v2/trending?kind=movie|series&limit=24
  GET /v2/charts?name=popular_movies|popular_series|top_movies|top_series
  GET /v2/search?q=...&kind=movie|series
  GET /v2/title/<id>
  GET /v2/title/<id>/seasons
  GET /v2/title/<id>/season/<n>
  GET /v2/title/<id>/sources
"""

import hmac
import logging
import os
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, request

from . import imdb_core, imdb_extra, source_link, sources_fs, tvmaze

log = logging.getLogger("netfly.v2")
bp = Blueprint("v2", __name__, url_prefix="/v2")
_POOL = ThreadPoolExecutor(max_workers=6)

# Types IMDb bannis des resultats de recherche. C'est la source des "resultats
# bizarres" signales : des courts-metrages de 1908 et des clips remontaient au
# meme niveau que les films et series.
_JUNK_TYPES = {"short", "video", "videoGame", "musicVideo", "tvSpecial"}


@bp.before_request
def _auth():
    if request.method == "OPTIONS":
        return None
    expected = os.environ.get("API_KEY", "")
    given = request.headers.get("X-API-Key") or request.args.get("key") or ""
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        return jsonify({"error": "unauthorized"}), 401
    return None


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


@bp.get("/trending")
def trending():
    kind = _kind_arg() or "movie"
    try:
        limit = int(request.args.get("limit", 24))
    except ValueError:
        limit = 24
    try:
        cards = imdb_core.trending(kind, limit=limit)
    except Exception:
        log.exception("trending IMDb en echec")
        return jsonify({"error": "classement indisponible"}), 502
    items = source_link.remember_titles(cards)
    return _cached(jsonify({"kind": kind, "count": len(items), "items": items}), 1800)


@bp.get("/charts")
def charts():
    """Classements IMDb pour la page Explorateur.

    Remplace les "top" French-Stream : le classement ne depend plus d'un site
    scrape qui impose ses propres choix editoriaux et change de domaine.
    """
    name = (request.args.get("name") or "popular_movies").lower()
    try:
        limit = int(request.args.get("limit", 40))
    except ValueError:
        limit = 40
    try:
        cards = imdb_extra.chart(name, limit=limit)
    except ValueError:
        return (
            jsonify(
                {
                    "error": "classement inconnu",
                    "available": sorted(imdb_extra.CHARTS),
                }
            ),
            400,
        )
    except Exception:
        log.exception("chart IMDb en echec")
        return jsonify({"error": "classement indisponible"}), 502
    items = source_link.remember_titles(cards)
    return _cached(jsonify({"name": name, "count": len(items), "items": items}), 3600)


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

    # 1. On ecarte le bruit (courts-metrages, clips, jeux).
    cards = [
        card
        for card in cards
        if (card.get("type_label") or "").lower() not in _JUNK_TYPES
    ]

    # 2. On ecarte les fiches sans affiche : une carte sans visuel casse la
    #    grille et n'apporte rien a l'utilisateur.
    cards = [card for card in cards if (card.get("poster") or {}).get("card")]

    # 3. On complete note, genres, synopsis et duree, sinon la carte retournee
    #    est vide et la recherche parait moins bonne que l'accueil.
    try:
        cards = imdb_extra.enrich_cards(cards[:20])
    except Exception:
        log.exception("enrichissement de la recherche en echec")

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
    if details.get("kind") == "series":
        try:
            payload["seasons"] = imdb_core.seasons(ref["imdb_id"])
        except Exception:
            log.exception("saisons IMDb en echec")
            payload["seasons"] = []
        if not payload["seasons"]:
            # Repli TVmaze : certaines series recentes n'exposent pas encore
            # displayableSeasons chez IMDb.
            try:
                payload["seasons"] = sorted(
                    tvmaze.episodes_by_season(ref["imdb_id"]).keys()
                )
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

    # IMDb laisse tres souvent l'image d'episode a null : on complete avec
    # TVmaze plutot que d'afficher une rangee de cartes vides.
    try:
        episodes = tvmaze.fill_episodes(ref["imdb_id"], number, episodes)
    except Exception:
        log.exception("repli TVmaze en echec")

    if not episodes:
        return jsonify({"error": "episodes indisponibles"}), 502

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
    """Liens de lecture rattaches a la fiche.

    Etape actuelle : French-Stream pour les films. Les autres fournisseurs
    (Onyx/Frembed, Torrentio, CloudStream) se brancheront ici sans changer le
    contrat de reponse.
    """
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
        # Les liens par episode arrivent a l'etape suivante : on expose deja
        # quelles saisons sont disponibles chez ce fournisseur.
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
    """Jeton de source -> lien de lecture, au moment du clic uniquement.

    Le lien n'apparait jamais dans les pages ni dans les URL de l'application.
    """
    source = source_link.resolve_source(token)
    if not source:
        return jsonify({"error": "source introuvable"}), 404
    response = jsonify({"url": source["url"], "provider": source["provider"]})
    response.headers["Cache-Control"] = "no-store"
    return response
