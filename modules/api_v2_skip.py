"""
Skip Intro / Outro : fusion TheIntroDB + SkipDB + AniSkip, cote serveur.

Pourquoi cote serveur : la regle d'architecture Netfly veut que le navigateur
ne voie jamais un ID IMDb. Les trois API de segments en ont besoin. On resout
donc le jeton nf_ ici, on interroge les API, et on ne renvoie au front que des
millisecondes.

Endpoint :
    GET /v2/title/<token>/skip?season=1&episode=1&duration=1320000

Reponse :
    {
      "intro": {"start": 43000, "end": 83000} | null,
      "outro": {"start": 1250000, "end": 1310000} | null,
      "sources": ["IntroDB (Intro)", "SkipDB (Outro)"]
    }

Aucune panne d'API ne doit casser la lecture : toute erreur renvoie
simplement intro/outro a null.
"""

import json
import logging
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, request

from . import imdb_core, source_link

log = logging.getLogger("netfly.v2.skip")
bp = Blueprint("v2_skip", __name__, url_prefix="/v2")
_POOL = ThreadPoolExecutor(max_workers=4)

_TIMEOUT = 6
_UA = "Mozilla/5.0 (compatible; NetflyBot/1.0)"

# Cache memoire : les segments d'un episode ne bougent pas d'une seance a l'autre.
_CACHE = {}
_CACHE_TTL = 24 * 3600
_CACHE_MAX = 2000

# Genres IMDb qui declenchent la recherche d'un identifiant MyAnimeList.
_ANIME_GENRES = {"animation"}
_JP_HINT = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as response:
            if response.status != 200:
                return None
            return json.loads(response.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _cache_get(key):
    hit = _CACHE.get(key)
    if not hit:
        return None
    value, stamp = hit
    if time.time() - stamp > _CACHE_TTL:
        _CACHE.pop(key, None)
        return None
    return value


def _cache_put(key, value):
    if len(_CACHE) >= _CACHE_MAX:
        oldest = sorted(_CACHE.items(), key=lambda kv: kv[1][1])[: _CACHE_MAX // 4]
        for k, _ in oldest:
            _CACHE.pop(k, None)
    _CACHE[key] = (value, time.time())


def _segment(start, end):
    """Normalise un segment et rejette les bornes absurdes."""
    try:
        a = int(start)
        b = int(end)
    except (TypeError, ValueError):
        return None
    if a < 0 or b <= a or (b - a) > 30 * 60 * 1000:
        return None
    return {"start": a, "end": b}


def _introdb(imdb_id, season, episode):
    query = urllib.parse.urlencode({"imdb_id": imdb_id, "season": season, "episode": episode})
    return _get_json("https://api.introdb.app/segments?" + query)


def _skipdb(imdb_id, season, episode, duration_ms):
    query = urllib.parse.urlencode(
        {"imdb_id": imdb_id, "season": season, "episode": episode, "duration": duration_ms}
    )
    return _get_json("https://api.skipdb.tv/api/segments?" + query)


def _aniskip(mal_id, episode, duration_sec):
    url = (
        "https://api.aniskip.com/v2/skip-times/{}/{}"
        "?types[]=op&types[]=ed&episodeLength={}".format(mal_id, episode, duration_sec)
    )
    return _get_json(url)


def _parse_aniskip(data):
    """AniSkip repond en SECONDES : on normalise en millisecondes."""
    out = {"intro": None, "outro": None, "sources": []}
    if not isinstance(data, dict) or not data.get("found"):
        return out
    for result in data.get("results") or []:
        interval = (result or {}).get("interval") or {}
        segment = _segment(
            float(interval.get("startTime", -1)) * 1000,
            float(interval.get("endTime", -1)) * 1000,
        )
        if not segment:
            continue
        if result.get("skipType") == "op":
            out["intro"] = segment
            out["sources"].append("AniSkip (Intro)")
        elif result.get("skipType") == "ed":
            out["outro"] = segment
            out["sources"].append("AniSkip (Outro)")
    return out


def _merge(intro_db, skip_db):
    """Intro : TheIntroDB puis SkipDB. Outro : SkipDB puis TheIntroDB."""
    out = {"intro": None, "outro": None, "sources": []}
    intro_db = intro_db if isinstance(intro_db, dict) else {}
    segments = (skip_db or {}).get("segments") if isinstance(skip_db, dict) else None
    segments = segments if isinstance(segments, dict) else {}

    db_intro = intro_db.get("intro") if not intro_db.get("no_intro") else None
    sk_intro = segments.get("intro")
    # SkipDB signale `out-of-range` quand ses bornes ne collent pas a la duree reelle.
    if isinstance(sk_intro, dict) and sk_intro.get("match") == "out-of-range":
        sk_intro = None

    if isinstance(db_intro, dict):
        candidate = _segment(db_intro.get("start_ms"), db_intro.get("end_ms"))
        if candidate:
            out["intro"] = candidate
            out["sources"].append("IntroDB (Intro)")
    if not out["intro"] and isinstance(sk_intro, dict):
        candidate = _segment(sk_intro.get("start_ms"), sk_intro.get("end_ms"))
        if candidate:
            out["intro"] = candidate
            out["sources"].append("SkipDB (Intro)")

    sk_outro = segments.get("outro")
    db_outro = intro_db.get("outro") if not intro_db.get("no_outro") else None
    if isinstance(sk_outro, dict):
        candidate = _segment(sk_outro.get("start_ms"), sk_outro.get("end_ms"))
        if candidate:
            out["outro"] = candidate
            out["sources"].append("SkipDB (Outro)")
    if not out["outro"] and isinstance(db_outro, dict):
        candidate = _segment(db_outro.get("start_ms"), db_outro.get("end_ms"))
        if candidate:
            out["outro"] = candidate
            out["sources"].append("IntroDB (Outro)")
    return out


def _looks_like_anime(card):
    genres = {str(g).lower() for g in (card.get("genres") or [])}
    if not genres & _ANIME_GENRES:
        return False
    original = card.get("original_title") or ""
    if _JP_HINT.search(original):
        return True
    # Titre original en romaji : pas de caractere japonais, mais pas non plus
    # identique au titre localise (cas frequent des animes).
    return bool(original) and original.lower() != (card.get("title") or "").lower()


def _mal_id(card):
    """Identifiant MyAnimeList via Jikan (API publique, sans cle)."""
    title = card.get("original_title") or card.get("title") or ""
    if not title:
        return None
    key = "mal:" + title.lower()
    cached = _cache_get(key)
    if cached is not None:
        return cached or None
    query = urllib.parse.urlencode({"q": title, "limit": 1, "sfw": "true"})
    data = _get_json("https://api.jikan.moe/v4/anime?" + query)
    mal = None
    try:
        entries = (data or {}).get("data") or []
        if entries:
            mal = entries[0].get("mal_id")
    except Exception:
        mal = None
    _cache_put(key, mal or 0)
    return mal


def _int_arg(name, default, lo, hi):
    try:
        return max(lo, min(int(request.args.get(name, default)), hi))
    except (TypeError, ValueError):
        return default


@bp.get("/title/<token>/skip")
def skip(token):
    ref = source_link.resolve_title(token)
    if not ref:
        return jsonify({"error": "titre introuvable"}), 404

    season = _int_arg("season", 1, 0, 100)
    episode = _int_arg("episode", 1, 0, 10000)
    duration_ms = _int_arg("duration", 0, 0, 24 * 3600 * 1000)

    cache_key = "skip:{}:{}:{}:{}".format(ref["imdb_id"], season, episode, duration_ms // 60000)
    cached = _cache_get(cache_key)
    if cached is not None:
        response = jsonify(cached)
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    result = {"intro": None, "outro": None, "sources": []}
    try:
        card = imdb_core.title(ref["imdb_id"]) or {}
    except Exception:
        log.exception("fiche IMDb indisponible pour skip")
        card = {}

    try:
        if _looks_like_anime(card):
            mal = _mal_id(card)
            if mal:
                seconds = max(1, duration_ms // 1000) if duration_ms else 1440
                result = _parse_aniskip(_aniskip(mal, episode or 1, seconds))
        if not result["intro"] and not result["outro"]:
            intro_future = _POOL.submit(_introdb, ref["imdb_id"], season, episode)
            skip_future = _POOL.submit(_skipdb, ref["imdb_id"], season, episode, duration_ms)
            merged = _merge(intro_future.result(timeout=8), skip_future.result(timeout=8))
            if merged["intro"] or merged["outro"]:
                result = merged
    except Exception:
        # Une API muette ne doit jamais empecher la lecture.
        log.exception("segments skip indisponibles")

    _cache_put(cache_key, result)
    response = jsonify(result)
    response.headers["Cache-Control"] = "public, max-age=3600"
    return response
