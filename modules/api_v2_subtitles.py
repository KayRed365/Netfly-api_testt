"""Sous-titres externes Netfly, côté BFF.

Pool de fournisseurs REDONDANT : aucune source gratuite n'est écartée parce
qu'elle n'a pas répondu une fois. Les six fournisseurs sont interrogés EN
PARALLÈLE ; celui qui ne répond pas ne pénalise ni ne bloque les autres, et
n'apparaît simplement pas dans le JSON final.

  1. TheSubtitleDB      — illimité, sans clé
  2. OpenSubtitles REST — legacy rest.opensubtitles.org, sans clé
  3. OpenSubtitles MCP  — mcp.opensubtitles.com, recherche seule, sans compte
  4. Podnapisi          — API XML, sans login ni captcha
  5. Wyzie              — agrégateur, clé optionnelle (WYZIE_API_KEY)
  6. SubDL              — 6M+ fichiers, clé optionnelle (SUBDL_API_KEY)

Le navigateur ne reçoit jamais d'identifiant IMDb ni d'URL fournisseur brute :
chaque piste est renvoyée avec un identifiant signé en HMAC, et le contenu est
téléchargé puis converti en WebVTT côté serveur.
"""
import base64
import gzip
import hashlib
import hmac
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree

from flask import Blueprint, Response, jsonify, request

from . import source_link

bp = Blueprint("v2_subtitles", __name__, url_prefix="/v2")

_TIMEOUT = 8
_UA = "Netfly/2.0 (+https://netfly.app)"
_SECRET = (os.environ.get("SUBTITLE_SIGNING_KEY") or os.environ.get("API_KEY") or "netfly-subs").encode()
_WYZIE_KEY = os.environ.get("WYZIE_API_KEY", "")
_SUBDL_KEY = os.environ.get("SUBDL_API_KEY", "")

# Domaines autorisés pour le proxy de contenu. Toute URL signée doit en venir.
_ALLOWED = re.compile(
    r"(^|\.)("
    r"opensubtitles\.(org|com)|"
    r"thesubtitledb\.(com|org|net)|"
    r"wyzie\.(io|ru)|"
    r"subdl\.com|"
    r"podnapisi\.net|"
    r"addic7ed\.com|"
    r"yifysubtitles\.(org|ch)"
    r")$",
    re.I,
)

_CACHE = {}
_TTL = 6 * 3600
_MAX_CACHE = 400

# Codes de langue acceptés par les différents fournisseurs.
_LANG3 = {"fr": "fre", "en": "eng", "es": "spa", "de": "ger", "it": "ita", "pt": "por", "ja": "jpn", "nl": "dut", "ar": "ara"}
_RELEASE_GROUPS = re.compile(r"-(\w{2,12})$")


# ───────────────────────────── utilitaires réseau ─────────────────────────────

def _fetch(url, headers=None, data=None, timeout=_TIMEOUT):
    """GET/POST tolérant : renvoie les octets, ou None sans jamais lever."""
    hdrs = {"User-Agent": _UA, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    try:
        req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data else "GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                return None
            return r.read(4 * 1024 * 1024)
    except Exception:
        return None


def _get_json(url, headers=None, data=None):
    raw = _fetch(url, headers=headers, data=data)
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None


def _lang(value):
    v = str(value or "").strip().lower()
    if v in ("fre", "fra", "fr", "fr-fr", "french", "français", "francais"):
        return "fr"
    if v in ("eng", "en", "en-us", "en-gb", "english", "anglais"):
        return "en"
    if v in ("spa", "es", "spanish"):
        return "es"
    if v in ("ger", "deu", "de", "german"):
        return "de"
    if v in ("ita", "it", "italian"):
        return "it"
    if v in ("jpn", "ja", "japanese"):
        return "ja"
    return (v[:8] or "und")


def _rows(payload, *keys):
    """Extrait une liste de résultats quelle que soit l'enveloppe du fournisseur."""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for k in keys:
        v = payload.get(k)
        if isinstance(v, list):
            return v
    for v in payload.values():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    return []


def _pick(row, *names):
    for n in names:
        v = row.get(n)
        if v not in (None, "", []):
            return v
    return None


# ───────────────────────────── fournisseurs ─────────────────────────────

def _thesubtitledb(imdb, season, episode, langs, is_episode):
    """Illimité, sans clé. Plusieurs hôtes et formes d'URL sont tentés."""
    out = []
    params = {"imdb_id": imdb, "language": ",".join(langs)}
    if is_episode:
        params["season"] = season
        params["episode"] = episode
    query = urllib.parse.urlencode(params)
    for base in (
        "https://api.thesubtitledb.com/v1/subtitles",
        "https://api.thesubtitledb.com/subtitles",
        "https://thesubtitledb.com/api/v1/subtitles",
    ):
        data = _get_json(base + "?" + query)
        rows = _rows(data, "subtitles", "results", "data", "tracks")
        if not rows:
            continue
        for row in rows[:80]:
            if not isinstance(row, dict):
                continue
            url = _pick(row, "url", "download_url", "download", "link", "file_url")
            if not url:
                continue
            out.append({
                "provider": "TheSubtitleDB",
                "url": url,
                "lang": _lang(_pick(row, "language", "lang", "language_code")),
                "label": str(_pick(row, "release", "release_name", "name", "file_name") or "Sous-titre"),
                "format": str(_pick(row, "format", "type", "ext") or "srt"),
                "downloads": int(_pick(row, "downloads", "download_count") or 0),
                "hearing_impaired": bool(_pick(row, "hearing_impaired", "hi", "sdh")),
                "hash_match": bool(_pick(row, "hash_match", "moviehash_match")),
            })
        if out:
            break
    return out


def _opensubtitles_rest(imdb, season, episode, langs, is_episode):
    """API legacy rest.opensubtitles.org : recherche sans clé ni compte."""
    sublangs = ",".join(sorted({_LANG3.get(l, l) for l in langs}))
    imdb_num = re.sub(r"\D", "", imdb or "")
    if not imdb_num:
        return []
    if is_episode:
        path = "episode-{}/imdbid-{}/season-{}/sublanguageid-{}".format(episode, imdb_num, season, sublangs)
    else:
        path = "imdbid-{}/sublanguageid-{}".format(imdb_num, sublangs)
    data = _get_json("https://rest.opensubtitles.org/search/" + path,
                     headers={"X-User-Agent": "TemporaryUserAgent"})
    out = []
    for row in _rows(data)[:80]:
        if not isinstance(row, dict):
            continue
        url = row.get("SubDownloadLink") or row.get("ZipDownloadLink")
        if not url:
            continue
        out.append({
            "provider": "OpenSubtitles",
            "url": url,
            "lang": _lang(row.get("SubLanguageID") or row.get("ISO639") or row.get("LanguageName")),
            "label": str(row.get("MovieReleaseName") or row.get("SubFileName") or "Sous-titre"),
            "format": str(row.get("SubFormat") or "srt"),
            "downloads": int(row.get("SubDownloadsCnt") or 0),
            "hearing_impaired": str(row.get("SubHearingImpaired") or "0") == "1",
            "hash_match": row.get("MatchedBy") == "moviehash",
        })
    return out


def _opensubtitles_mcp(title, season, episode, langs, is_episode):
    """Serveur MCP officiel : recherche seule, aucun compte ni clé requis."""
    if not title:
        return []
    args = {"query": title, "languages": list(langs)}
    if is_episode:
        args["season_number"] = season
        args["episode_number"] = episode
    body = json.dumps({
        "jsonrpc": "2.0",
        "method": "tools/call",
        "params": {"name": "search_subtitles", "arguments": args},
        "id": 1,
    }).encode()
    data = _get_json("https://mcp.opensubtitles.com/mcp",
                     headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
                     data=body)
    if not isinstance(data, dict):
        return []
    content = (data.get("result") or {}).get("content") or []
    rows = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if isinstance(block.get("json"), (list, dict)):
            rows.extend(_rows(block["json"], "data", "subtitles", "results"))
        text = block.get("text")
        if isinstance(text, str) and text.strip().startswith(("{", "[")):
            try:
                rows.extend(_rows(json.loads(text), "data", "subtitles", "results"))
            except Exception:
                pass
    out = []
    for row in rows[:80]:
        if not isinstance(row, dict):
            continue
        attrs = row.get("attributes") if isinstance(row.get("attributes"), dict) else row
        files = attrs.get("files") if isinstance(attrs.get("files"), list) else []
        file_id = files[0].get("file_id") if files and isinstance(files[0], dict) else None
        url = _pick(attrs, "url", "download_url", "link")
        if not url and file_id:
            # Lien public de la page : le proxy suivra la redirection de téléchargement.
            url = "https://www.opensubtitles.com/download/{}".format(file_id)
        if not url:
            continue
        out.append({
            "provider": "OpenSubtitles MCP",
            "url": url,
            "lang": _lang(_pick(attrs, "language", "lang")),
            "label": str(_pick(attrs, "release", "feature_title", "filename") or "Sous-titre"),
            "format": str(_pick(attrs, "format", "type") or "srt"),
            "downloads": int(_pick(attrs, "download_count", "downloads") or 0),
            "hearing_impaired": bool(_pick(attrs, "hearing_impaired", "hi")),
            "hash_match": bool(_pick(attrs, "moviehash_match")),
        })
    return out


def _podnapisi(title, season, episode, langs, is_episode):
    """API XML Podnapisi : pas de clé, pas de captcha."""
    if not title:
        return []
    params = {"sXML": "1", "sK": title, "sJ": ",".join(sorted({_LANG3.get(l, l) for l in langs}))}
    if is_episode:
        params["sTS"] = season
        params["sTE"] = episode
    raw = _fetch("https://www.podnapisi.net/subtitles/search/old?" + urllib.parse.urlencode(params))
    if not raw:
        return []
    try:
        root = ElementTree.fromstring(raw.decode("utf-8", "replace"))
    except Exception:
        return []
    out = []
    for node in root.iter("subtitle"):
        def text(tag):
            el = node.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""
        url = text("url") or text("urlDownload") or text("link")
        if url and url.startswith("/"):
            url = "https://www.podnapisi.net" + url
        if not url:
            continue
        flags = text("flags").lower()
        out.append({
            "provider": "Podnapisi",
            "url": url,
            "lang": _lang(text("languageId") or text("language")),
            "label": text("release") or text("title") or "Sous-titre",
            "format": text("format") or "srt",
            "downloads": int(re.sub(r"\D", "", text("downloads")) or 0),
            "hearing_impaired": "n" in flags and "hearing" in flags,
            "hash_match": False,
        })
    return out[:80]


def _wyzie(imdb, season, episode, langs, is_episode):
    """Agrégateur rapide. Tenté sans clé d'abord : la clé n'est ajoutée que si elle existe."""
    params = {"id": imdb, "language": ",".join(langs)}
    if is_episode:
        params.update({"season": season, "episode": episode})
    attempts = [dict(params)]
    if _WYZIE_KEY:
        attempts.append({**params, "key": _WYZIE_KEY})
    out = []
    for attempt in attempts:
        data = _get_json("https://sub.wyzie.io/search?" + urllib.parse.urlencode(attempt))
        rows = _rows(data, "subtitles", "results", "data")
        for row in rows[:80]:
            if not isinstance(row, dict):
                continue
            url = _pick(row, "url", "download", "link")
            if not url:
                continue
            out.append({
                "provider": "Wyzie",
                "url": url,
                "lang": _lang(_pick(row, "language", "lang", "display")),
                "label": str(_pick(row, "display", "release", "name") or "Sous-titre"),
                "format": str(_pick(row, "format", "type") or "srt"),
                "downloads": int(_pick(row, "downloads") or 0),
                "hearing_impaired": bool(_pick(row, "hearing_impaired", "isHearingImpaired", "hi")),
                "hash_match": False,
            })
        if out:
            break
    return out


def _subdl(imdb, season, episode, langs, is_episode):
    """6M+ fichiers. Clé gratuite optionnelle."""
    if not _SUBDL_KEY:
        return []
    params = {"api_key": _SUBDL_KEY, "imdb_id": imdb, "languages": ",".join(l.upper() for l in langs), "subs_per_page": 30}
    if is_episode:
        params.update({"season_number": season, "episode_number": episode})
    data = _get_json("https://api.subdl.com/api/v1/subtitles?" + urllib.parse.urlencode(params))
    out = []
    for row in _rows(data, "subtitles", "results")[:80]:
        if not isinstance(row, dict):
            continue
        url = _pick(row, "url", "download_url")
        if url and str(url).startswith("/"):
            url = "https://dl.subdl.com" + url
        if not url:
            continue
        out.append({
            "provider": "SubDL",
            "url": url,
            "lang": _lang(_pick(row, "lang", "language")),
            "label": str(_pick(row, "release_name", "name") or "Sous-titre"),
            "format": str(_pick(row, "type", "format") or "srt"),
            "downloads": 0,
            "hearing_impaired": bool(_pick(row, "hi", "hearing_impaired")),
            "hash_match": False,
        })
    return out


# ───────────────────────────── scoring & signature ─────────────────────────────

def _release_group(label):
    m = _RELEASE_GROUPS.search(re.sub(r"\.(srt|ass|ssa|vtt|zip|gz)$", "", str(label or "").strip(), flags=re.I))
    return (m.group(1).lower() if m else "")


def _score(item, wanted, release_hint):
    """Release-Quality Score 0-100, pondérations de la spec Netfly."""
    score = 0
    if item.get("hash_match"):
        score += 40          # synchronisation garantie
    if item.get("embedded"):
        score += 30          # piste locale, synchro par définition
    group = _release_group(item.get("label"))
    if group and release_hint and group == release_hint:
        score += 20          # même release que la vidéo
    fmt = str(item.get("format") or "").lower()
    if fmt in ("srt", "vtt", "ass", "ssa"):
        score += 15          # texte, pas une piste image PGS/VobSub
    score += min(10, int(item.get("downloads") or 0) // 500)
    if _lang(item.get("lang")) == wanted:
        score += 5           # langue exacte demandée
    if item.get("hearing_impaired"):
        score -= 3           # SME : utile, mais pas le défaut
    return max(0, min(100, score))


def _sign(url):
    raw = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    sig = hmac.new(_SECRET, raw.encode(), hashlib.sha256).hexdigest()[:32]
    return raw + "." + sig


def _unsign(token):
    if "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    good = hmac.new(_SECRET, raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, good):
        return None
    try:
        url = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    except Exception:
        return None
    host = urllib.parse.urlparse(url).hostname or ""
    return url if _ALLOWED.search(host) else None


# ───────────────────────────── conversion WebVTT ─────────────────────────────

def _ass_time(value):
    parts = str(value).strip().split(":")
    try:
        return "%02d:%02d:%06.3f" % (int(parts[-3]), int(parts[-2]), float(parts[-1]))
    except Exception:
        return "00:00:00.000"


def _to_vtt(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    if text.lstrip().startswith("WEBVTT"):
        return text
    if "Dialogue:" in text:
        cues = []
        for line in text.splitlines():
            if not line.startswith("Dialogue:"):
                continue
            parts = line.split(",", 9)
            if len(parts) != 10:
                continue
            body = re.sub(r"\{[^}]*\}", "", parts[9]).replace("\\N", "\n").replace("\\n", "\n").strip()
            if body:
                cues.append("{} --> {}\n{}".format(_ass_time(parts[1]), _ass_time(parts[2]), body))
        return "WEBVTT\n\n" + "\n\n".join(cues) + "\n"
    text = re.sub(
        r"(?m)^(\d{1,3}:\d{2}:\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,3}:\d{2}:\d{2})[,.](\d{1,3})",
        r"\1.\2 --> \3.\4",
        text,
    )
    return "WEBVTT\n\n" + text


# ───────────────────────────── endpoints ─────────────────────────────

@bp.get("/title/<token>/subtitles")
def subtitles(token):
    ref = source_link.resolve_title(token)
    if not ref:
        return jsonify({"error": "titre introuvable", "tracks": [], "providers": []}), 404

    try:
        season = max(0, min(100, int(request.args.get("season", 1))))
        episode = max(0, min(10000, int(request.args.get("episode", 1))))
    except ValueError:
        season, episode = 1, 1

    wanted = [_lang(x) for x in request.args.get("languages", "fr,en").split(",") if x.strip()][:4] or ["fr"]
    release_hint = _release_group(request.args.get("release", ""))
    imdb = str(ref.get("imdb_id") or "")
    title = str(ref.get("title") or ref.get("name") or "")
    is_episode = bool(request.args.get("season")) or str(ref.get("type") or "").lower() in ("series", "tv", "episode")

    key = (imdb, title, season, episode, tuple(wanted), is_episode)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return jsonify(hit[1])

    jobs = {
        "TheSubtitleDB": lambda: _thesubtitledb(imdb, season, episode, wanted, is_episode),
        "OpenSubtitles": lambda: _opensubtitles_rest(imdb, season, episode, wanted, is_episode),
        "OpenSubtitles MCP": lambda: _opensubtitles_mcp(title, season, episode, wanted, is_episode),
        "Podnapisi": lambda: _podnapisi(title, season, episode, wanted, is_episode),
        "Wyzie": lambda: _wyzie(imdb, season, episode, wanted, is_episode),
        "SubDL": lambda: _subdl(imdb, season, episode, wanted, is_episode),
    }

    rows, failed = [], []
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(fn) for name, fn in jobs.items()}
        for name, fut in futures.items():
            try:
                result = fut.result(timeout=_TIMEOUT + 4) or []
            except Exception:
                result = []
            if result:
                rows.extend(result)
            else:
                failed.append(name)

    seen, clean = set(), []
    for row in rows:
        lang = _lang(row.get("lang"))
        if wanted and lang not in wanted and lang != "und":
            continue
        signature = (lang, re.sub(r"\W+", "", str(row.get("label") or "").lower())[:60])
        if signature in seen:
            continue
        seen.add(signature)
        url = row.pop("url")
        row["lang"] = lang
        row["score"] = _score(row, wanted[0], release_hint)
        clean.append({"id": _sign(url), **row})

    clean.sort(key=lambda x: (-x["score"], -int(x.get("downloads") or 0)))
    best = clean[0]["score"] if clean else 0
    payload = {
        "tracks": clean[:40],
        "providers": sorted({x["provider"] for x in clean}),
        "unavailable": sorted(failed),
        "best_score": best,
        "low_confidence": bool(clean) and best < 50,
    }

    if len(_CACHE) > _MAX_CACHE:
        _CACHE.clear()
    _CACHE[key] = (time.time(), payload)
    return jsonify(payload)


@bp.get("/subtitles/content/<path:signed_id>")
def subtitle_content(signed_id):
    url = _unsign(signed_id)
    if not url:
        return jsonify({"error": "lien invalide"}), 403
    raw = _fetch(url, timeout=12)
    if not raw:
        return jsonify({"error": "sous-titre indisponible"}), 502
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        elif raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                names = [n for n in archive.namelist() if re.search(r"\.(srt|vtt|ass|ssa)$", n, re.I)]
                if not names:
                    return jsonify({"error": "archive sans sous-titre"}), 502
                raw = archive.read(names[0])
        text = raw.decode("utf-8", "replace")
        if len(text.strip()) < 16:
            return jsonify({"error": "sous-titre vide"}), 502
        return Response(_to_vtt(text), mimetype="text/vtt",
                        headers={"Cache-Control": "public, max-age=86400", "Access-Control-Allow-Origin": "*"})
    except Exception:
        return jsonify({"error": "sous-titre illisible"}), 502
