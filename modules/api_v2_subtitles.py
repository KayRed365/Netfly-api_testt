"""Sous-titres externes Netfly, côté BFF.

Pool de fournisseurs REDONDANT : aucune source gratuite n'est écartée parce
qu'elle n'a pas répondu une fois. Les six fournisseurs sont interrogés EN
PARALLÈLE ; celui qui ne répond pas ne pénalise ni ne bloque les autres, et
apparaît simplement dans `unavailable` du JSON final.

  1. TheSubtitleDB      — illimité en recherche, sans clé
                          GET api.thesubtitledb.org/v1/by-imdb/<tt>
                              [/season/<n>/episode/<n>]?lang=fr,en&limit=100
                          -> body.subtitles.items  |  download: /get/<id>
  2. OpenSubtitles REST — legacy rest.opensubtitles.org, sans clé
                          GET /search/episode-<e>/imdbid-<n>/season-<s>/
                              sublanguageid-fre,eng
  3. OpenSubtitles MCP  — mcp.opensubtitles.com/mcp, recherche seule, sans compte
  4. Podnapisi          — GET /ppodnapisi/search?sI=<num>&sJ=<iso639-2>
                              &sTS=<s>&sTE=<e>&sXML=1  (XML, sans login)
  5. Wyzie              — GET sub.wyzie.io/search?id=tt..&season=&episode=
                              &language=&source=all  (tableau plat)
  6. SubDL              — api.subdl.com/api/v1/subtitles (clé gratuite)

Le navigateur ne reçoit jamais d'identifiant IMDb ni d'URL fournisseur brute :
chaque piste porte un identifiant signé en HMAC, et le contenu est téléchargé
puis converti en WebVTT côté serveur.
"""
import base64
import gzip
import hashlib
import hmac
import io
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree

from flask import Blueprint, Response, jsonify, request

from . import imdb_core, source_link

log = logging.getLogger("netfly.v2.subs")
bp = Blueprint("v2_subtitles", __name__, url_prefix="/v2")

_TIMEOUT = 9
_UA = "Netfly/2.0 (+https://netfly.app)"
_SECRET = (os.environ.get("SUBTITLE_SIGNING_KEY") or os.environ.get("API_KEY") or "netfly-subs").encode()
_WYZIE_KEY = os.environ.get("WYZIE_API_KEY", "")
_SUBDL_KEY = os.environ.get("SUBDL_API_KEY", "")

_ALLOWED = re.compile(
    r"(^|\.)("
    r"opensubtitles\.(org|com)|"
    r"thesubtitledb\.(org|com|net)|"
    r"wyzie\.(io|ru)|"
    r"subdl\.com|"
    r"podnapisi\.net|"
    r"yifysubtitles\.(org|ch)"
    r")$",
    re.I,
)

_CACHE = {}
_TTL = 6 * 3600
_MAX_CACHE = 400

# ISO 639-1 -> 639-2/B, attendu par OpenSubtitles legacy et Podnapisi.
_LANG3 = {
    "fr": "fre", "en": "eng", "es": "spa", "de": "ger", "it": "ita",
    "pt": "por", "ja": "jpn", "nl": "dut", "ar": "ara", "ru": "rus",
}
_GROUP_RE = re.compile(r"-(\w{2,12})$")


# ───────────────────────────── réseau ─────────────────────────────

def _fetch(url, headers=None, data=None, timeout=_TIMEOUT, limit=4 * 1024 * 1024):
    """GET/POST tolérant : renvoie des octets, ou None. Ne lève jamais."""
    hdrs = {"User-Agent": _UA, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    try:
        req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data else "GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                return None
            return r.read(limit)
    except Exception as exc:
        log.debug("fournisseur muet %s : %s", urllib.parse.urlparse(url).hostname, exc)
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
    if v in ("spa", "es", "spanish", "espagnol"):
        return "es"
    if v in ("ger", "deu", "de", "german", "allemand"):
        return "de"
    if v in ("ita", "it", "italian", "italien"):
        return "it"
    if v in ("jpn", "ja", "japanese", "japonais"):
        return "ja"
    if v in ("por", "pt", "pb", "portuguese"):
        return "pt"
    return v[:8] or "und"


def _rows(payload, *keys):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for k in keys:
        node = payload
        for part in k.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, list):
            return node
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
    """Illimité en recherche, sans clé. Endpoint confirmé : /v1/by-imdb/<tt>."""
    if not imdb:
        return []
    path = "/v1/by-imdb/" + urllib.parse.quote(imdb.lower())
    if is_episode:
        path += "/season/{}/episode/{}".format(int(season), int(episode))
    query = urllib.parse.urlencode({"lang": ",".join(langs), "limit": 100})
    data = _get_json("https://api.thesubtitledb.org" + path + "?" + query,
                     headers={"Accept": "application/json"})
    out = []
    for row in _rows(data, "subtitles.items", "subtitles", "items")[:100]:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("id") or "").strip()
        if not sid.isdigit():
            continue
        out.append({
            "provider": "TheSubtitleDB",
            "url": "https://api.thesubtitledb.org/get/" + sid,
            "lang": _lang(row.get("language")),
            "label": str(row.get("release_name") or "Sous-titre").splitlines()[0][:120],
            "format": str(row.get("format") or "srt").lower(),
            "downloads": int(row.get("downloads") or 0),
            "hearing_impaired": row.get("hearing_impaired") is True,
            "machine": row.get("ai_transcribed") is True or row.get("ai") == "translated",
            "hash_match": False,
        })
    return out


def _opensubtitles_rest(imdb, season, episode, langs, is_episode):
    """API legacy rest.opensubtitles.org : recherche sans clé ni compte."""
    imdb_num = re.sub(r"\D", "", imdb or "")
    if not imdb_num:
        return []
    sub = ",".join(sorted({_LANG3.get(l, l) for l in langs}))
    if is_episode:
        path = "episode-{}/imdbid-{}/season-{}/sublanguageid-{}".format(int(episode), imdb_num, int(season), sub)
    else:
        path = "imdbid-{}/sublanguageid-{}".format(imdb_num, sub)
    data = _get_json("https://rest.opensubtitles.org/search/" + path,
                     headers={"X-User-Agent": "TemporaryUserAgent"})
    out = []
    for row in _rows(data)[:100]:
        if not isinstance(row, dict):
            continue
        url = row.get("SubDownloadLink") or row.get("ZipDownloadLink")
        if not url:
            continue
        out.append({
            "provider": "OpenSubtitles",
            "url": url,
            "lang": _lang(row.get("SubLanguageID") or row.get("ISO639")),
            "label": str(row.get("MovieReleaseName") or row.get("SubFileName") or "Sous-titre")[:120],
            "format": str(row.get("SubFormat") or "srt").lower(),
            "downloads": int(row.get("SubDownloadsCnt") or 0),
            "hearing_impaired": str(row.get("SubHearingImpaired") or "0") == "1",
            "machine": str(row.get("MachineTranslated") or "0") == "1",
            "hash_match": row.get("MatchedBy") == "moviehash",
        })
    return out


def _opensubtitles_mcp(title, season, episode, langs, is_episode):
    """Serveur MCP officiel : recherche seule, sans compte ni clé."""
    if not title:
        return []
    args = {"query": title, "languages": list(langs)}
    if is_episode:
        args["season_number"] = int(season)
        args["episode_number"] = int(episode)
    body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "search_subtitles", "arguments": args},
    }).encode()
    raw = _fetch("https://mcp.opensubtitles.com/mcp", data=body, headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    })
    if not raw:
        return []
    text = raw.decode("utf-8", "replace")
    # Le transport streamable-http peut répondre en SSE : on garde les lignes data:.
    chunks = [text] if text.lstrip().startswith(("{", "[")) else [
        line[5:].strip() for line in text.splitlines() if line.startswith("data:")
    ]
    rows = []
    for chunk in chunks:
        try:
            payload = json.loads(chunk)
        except Exception:
            continue
        content = (payload.get("result") or {}).get("content") or []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if isinstance(block.get("json"), (list, dict)):
                rows.extend(_rows(block["json"], "data", "subtitles", "results"))
            inner = block.get("text")
            if isinstance(inner, str) and inner.strip().startswith(("{", "[")):
                try:
                    rows.extend(_rows(json.loads(inner), "data", "subtitles", "results"))
                except Exception:
                    pass
    out = []
    for row in rows[:100]:
        if not isinstance(row, dict):
            continue
        attrs = row.get("attributes") if isinstance(row.get("attributes"), dict) else row
        url = _pick(attrs, "url", "download_url", "link")
        files = attrs.get("files") if isinstance(attrs.get("files"), list) else []
        if not url and files and isinstance(files[0], dict) and files[0].get("file_id"):
            url = "https://www.opensubtitles.com/download/{}".format(files[0]["file_id"])
        if not url:
            continue
        out.append({
            "provider": "OpenSubtitles MCP",
            "url": url,
            "lang": _lang(_pick(attrs, "language", "lang")),
            "label": str(_pick(attrs, "release", "feature_title", "filename") or "Sous-titre")[:120],
            "format": str(_pick(attrs, "format", "type") or "srt").lower(),
            "downloads": int(_pick(attrs, "download_count", "downloads") or 0),
            "hearing_impaired": bool(_pick(attrs, "hearing_impaired", "hi")),
            "machine": bool(_pick(attrs, "machine_translated", "ai_translated")),
            "hash_match": bool(_pick(attrs, "moviehash_match")),
        })
    return out


def _podnapisi(imdb, title, season, episode, langs, is_episode):
    """API XML Podnapisi : sans clé, sans login, sans captcha."""
    imdb_num = re.sub(r"\D", "", imdb or "")
    langs3 = ",".join(sorted({_LANG3.get(l, l) for l in langs}))
    params = {"sJ": langs3, "sXML": "1"}
    if imdb_num:
        params["sI"] = imdb_num
    elif title:
        params["sK"] = title
    else:
        return []
    if is_episode:
        params["sTS"] = int(season)
        params["sTE"] = int(episode)
    raw = _fetch("https://www.podnapisi.net/ppodnapisi/search?" + urllib.parse.urlencode(params))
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
        pid = text("pid") or text("id")
        url = "https://www.podnapisi.net/subtitles/{}/download".format(pid) if pid else (text("url") or "")
        if url.startswith("/"):
            url = "https://www.podnapisi.net" + url
        if not url:
            continue
        flags = text("flags").lower()
        out.append({
            "provider": "Podnapisi",
            "url": url,
            "lang": _lang(text("languageId") or text("language")),
            "label": (text("release") or text("title") or "Sous-titre")[:120],
            "format": text("format").lower() or "srt",
            "downloads": int(re.sub(r"\D", "", text("downloads")) or 0),
            "hearing_impaired": "n" in flags.split(",") if flags else False,
            "machine": False,
            "hash_match": False,
        })
    return out[:100]


def _wyzie(imdb, season, episode, langs, is_episode):
    """Agrégateur rapide. Tenté sans clé, puis avec la clé si elle existe."""
    if not imdb:
        return []
    base = {"id": imdb, "language": ",".join(langs), "source": "all"}
    if is_episode:
        base.update({"season": int(season), "episode": int(episode)})
    attempts = [base] + ([{**base, "key": _WYZIE_KEY}] if _WYZIE_KEY else [])
    for attempt in attempts:
        data = _get_json("https://sub.wyzie.io/search?" + urllib.parse.urlencode(attempt),
                         headers={"Accept": "application/json"})
        rows = _rows(data, "subtitles", "results", "data")
        out = []
        for row in rows[:100]:
            if not isinstance(row, dict) or not row.get("url"):
                continue
            out.append({
                "provider": "Wyzie",
                "url": row["url"],
                "lang": _lang(_pick(row, "language", "display")),
                "label": str(_pick(row, "release", "display", "media") or "Sous-titre")[:120],
                "format": str(row.get("format") or "srt").lower(),
                "downloads": int(row.get("downloads") or 0),
                "hearing_impaired": bool(row.get("isHearingImpaired") or row.get("hi")),
                "machine": str(row.get("source") or "").lower() == "ai",
                "hash_match": False,
            })
        if out:
            return out
    return []


def _subdl(imdb, season, episode, langs, is_episode):
    """6M+ fichiers. Clé gratuite, optionnelle."""
    if not _SUBDL_KEY or not imdb:
        return []
    params = {
        "api_key": _SUBDL_KEY, "imdb_id": imdb,
        "languages": ",".join(l.upper() for l in langs), "subs_per_page": 30,
    }
    if is_episode:
        params.update({"season_number": int(season), "episode_number": int(episode)})
    data = _get_json("https://api.subdl.com/api/v1/subtitles?" + urllib.parse.urlencode(params))
    out = []
    for row in _rows(data, "subtitles", "results")[:100]:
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
            "label": str(_pick(row, "release_name", "name") or "Sous-titre")[:120],
            "format": str(_pick(row, "type", "format") or "srt").lower(),
            "downloads": 0,
            "hearing_impaired": bool(_pick(row, "hi", "hearing_impaired")),
            "machine": False,
            "hash_match": False,
        })
    return out


# ───────────────────────────── scoring & signature ─────────────────────────────

def _group(label):
    clean = re.sub(r"\.(srt|ass|ssa|vtt|zip|gz)$", "", str(label or "").strip(), flags=re.I)
    m = _GROUP_RE.search(clean)
    return m.group(1).lower() if m else ""


def _score(item, wanted, release_hint):
    """Release-Quality Score 0-100 (pondérations de la spec Netfly)."""
    score = 0
    if item.get("hash_match"):
        score += 40                     # synchronisation garantie
    if item.get("embedded"):
        score += 30                     # piste locale, synchro par définition
    if release_hint and _group(item.get("label")) == release_hint:
        score += 20                     # même release que la vidéo
    if str(item.get("format") or "").lower() in ("srt", "vtt", "ass", "ssa"):
        score += 15                     # texte, pas une piste image PGS/VobSub
    score += min(10, int(item.get("downloads") or 0) // 500)
    if _lang(item.get("lang")) == wanted:
        score += 5                      # langue exacte demandée
    if item.get("hearing_impaired"):
        score -= 3                      # SME utile, mais pas le choix par défaut
    if item.get("machine"):
        score -= 8                      # traduction automatique
    return max(0, min(100, score))


def _sign(url):
    raw = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    return raw + "." + hmac.new(_SECRET, raw.encode(), hashlib.sha256).hexdigest()[:32]


def _unsign(token):
    if "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, hmac.new(_SECRET, raw.encode(), hashlib.sha256).hexdigest()[:32]):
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
        r"\1.\2 --> \3.\4", text,
    )
    return "WEBVTT\n\n" + text


# ───────────────────────────── endpoints ─────────────────────────────

@bp.get("/title/<token>/subtitles")
def subtitles(token):
    ref = source_link.resolve_title(token)
    if not ref:
        return jsonify({"error": "titre introuvable", "tracks": [], "providers": []}), 404

    try:
        season = max(1, min(100, int(request.args.get("season", 1))))
        episode = max(1, min(10000, int(request.args.get("episode", 1))))
    except ValueError:
        season, episode = 1, 1

    wanted = [_lang(x) for x in request.args.get("languages", "fr,en").split(",") if x.strip()][:4] or ["fr"]
    release_hint = _group(request.args.get("release", ""))
    imdb = str(ref.get("imdb_id") or "")
    is_episode = bool(request.args.get("season")) or ref.get("kind") == "series"

    key = (imdb, season, episode, tuple(wanted), is_episode, release_hint)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return jsonify(hit[1])

    # Titre : nécessaire au MCP OpenSubtitles et au repli Podnapisi par nom.
    title = ""
    try:
        card = imdb_core.title(imdb) or {}
        title = str(card.get("title") or card.get("original_title") or "")
    except Exception:
        log.debug("titre IMDb indisponible pour %s", imdb)

    jobs = {
        "TheSubtitleDB": lambda: _thesubtitledb(imdb, season, episode, wanted, is_episode),
        "OpenSubtitles": lambda: _opensubtitles_rest(imdb, season, episode, wanted, is_episode),
        "OpenSubtitles MCP": lambda: _opensubtitles_mcp(title, season, episode, wanted, is_episode),
        "Podnapisi": lambda: _podnapisi(imdb, title, season, episode, wanted, is_episode),
        "Wyzie": lambda: _wyzie(imdb, season, episode, wanted, is_episode),
        "SubDL": lambda: _subdl(imdb, season, episode, wanted, is_episode),
    }

    rows, failed = [], []
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(fn) for name, fn in jobs.items()}
        for name, future in futures.items():
            try:
                result = future.result(timeout=_TIMEOUT + 4) or []
            except Exception:
                result = []
            if result:
                rows.extend(result)
            else:
                failed.append(name)

    seen, clean = set(), []
    for row in rows:
        lang = _lang(row.get("lang"))
        if lang not in wanted and lang != "und":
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
    raw = _fetch(url, timeout=14)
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
        if len(text.strip()) < 16 or re.match(r"^\s*<(?:!doctype\s+html|html\b)", text, re.I):
            return jsonify({"error": "sous-titre vide"}), 502
        return Response(_to_vtt(text), mimetype="text/vtt", headers={
            "Cache-Control": "public, max-age=86400",
            "Access-Control-Allow-Origin": "*",
        })
    except Exception:
        log.exception("conversion WebVTT en echec")
        return jsonify({"error": "sous-titre illisible"}), 502
