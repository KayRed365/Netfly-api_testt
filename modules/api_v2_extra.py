"""
Endpoint des details enrichis d'une fiche.

  GET /v2/title/<token>/extra?lang=fr

Charge separement de la fiche pour ne jamais la ralentir : l'interface affiche
la fiche immediatement, puis complete les sections quand cette reponse arrive.
Comme partout en v2, aucun ID IMDb ne sort d'ici : les titres similaires et la
franchise sont renvoyes avec des jetons Netfly.
"""

import hmac
import logging
import os

from flask import Blueprint, jsonify, request

from . import imdb_details, imdb_parity, source_link

log = logging.getLogger("netfly.v2.extra")
bp = Blueprint("v2_extra", __name__, url_prefix="/v2")

_LANGS = {"fr", "en", "es", "de", "it"}


@bp.before_request
def _auth():
    if request.method == "OPTIONS":
        return None
    expected = os.environ.get("API_KEY") or ""
    given = request.headers.get("X-API-Key") or request.args.get("key") or ""
    if not expected or not hmac.compare_digest(given, expected):
        return jsonify({"error": "unauthorized"}), 401
    return None


def _lang():
    value = (request.args.get("lang") or "fr").lower()
    return value if value in _LANGS else "fr"


@bp.route("/title/<token>/extra", methods=["GET"])
def title_extra(token):
    reference = source_link.resolve_title(token)
    if not reference:
        return jsonify({"error": "introuvable"}), 404

    imdb_id = reference["imdb_id"]
    kind = reference.get("kind")
    lang = _lang()
    try:
        data = imdb_details.fetch(imdb_id, lang, kind)
    except Exception:
        log.exception("details enrichis indisponibles")
        data = {}
    try:
        data = imdb_parity.augment(data, imdb_id, lang, kind)
    except Exception:
        log.exception("parite film/serie indisponible")

    data = dict(data)
    if data.get("similar"):
        data["similar"] = source_link.remember_titles(data["similar"])

    franchise = (data.get("glance") or {}).get("franchise")
    if franchise:
        cards = [c for c in (franchise.get("previous"), franchise.get("next")) if c]
        tokens = source_link.remember_titles(cards) if cards else []
        mapped = {id(c): t for c, t in zip(cards, tokens)}
        glance = dict(data["glance"])
        glance["franchise"] = {
            "previous": mapped.get(id(franchise.get("previous"))) if franchise.get("previous") else None,
            "next": mapped.get(id(franchise.get("next"))) if franchise.get("next") else None,
        }
        data["glance"] = glance

    return jsonify(data)
