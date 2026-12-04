"""Sous-titres externes Netfly, côté BFF.

Le navigateur ne reçoit jamais d'identifiant IMDb ni d'URL fournisseur brute.
Recherche : OpenSubtitles legacy (sans clé), puis Wyzie/SubDL si leurs clés sont
configurées. Les résultats sont normalisés, dédupliqués et notés. Le contenu est
signé, téléchargé côté serveur et converti en WebVTT avant d'être rendu au Player.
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

from flask import Blueprint, Response, jsonify, request

from . import source_link

bp = Blueprint("v2_subtitles", __name__, url_prefix="/v2")
_TIMEOUT = 8
_UA = "TemporaryUserAgent-Netfly v1"
_SECRET = (os.environ.get("SUBTITLE_SIGNING_KEY") or os.environ.get("API_KEY") or "").encode()
_WYZIE_KEY = os.environ.get("WYZIE_API_KEY", "")
_SUBDL_KEY = os.environ.get("SUBDL_API_KEY", "")
_ALLOWED = re.compile(r"(^|\.)(opensubtitles\.(org|com)|wyzie\.(io|ru)|subdl\.com)$", re.I)
_CACHE = {}
_TTL = 6 * 3600


def _json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace")) if r.status == 200 else None
    except Exception:
        return None


def _lang(value):
    v = str(value or "").lower()
    if v in ("fre", "fra", "fr", "french", "français"): return "fr"
    if v in ("eng", "en", "english", "anglais"): return "en"
    return v[:8] or "und"


def _score(item, wanted):
    score = 0
    if _lang(item.get("lang")) == wanted: score += 35
    if item.get("hash_match"): score += 40
    fmt = str(item.get("format") or "").lower()
    if fmt in ("srt", "vtt", "ass", "ssa"): score += 15
    score += min(10, int(item.get("downloads") or 0) // 1000)
    if item.get("hearing_impaired") and wanted == "fr": score -= 2
    return max(0, min(100, score))


def _sign(url):
    raw = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    sig = hmac.new(_SECRET, raw.encode(), hashlib.sha256).hexdigest()[:32]
    return raw + "." + sig


def _unsign(token):
    if not _SECRET or "." not in token: return None
    raw, sig = token.rsplit(".", 1)
    good = hmac.new(_SECRET, raw.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, good): return None
    try:
        url = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
        host = urllib.parse.urlparse(url).hostname or ""
        return url if _ALLOWED.search(host) else None
    except Exception:
        return None


def _open_search(imdb, season, episode, languages):
    imdb_num = imdb[2:]
    path = "episode-{}/imdbid-{}/season-{}/sublanguageid-{}".format(episode, imdb_num, season, ",".join(languages))
    data = _json("https://rest.opensubtitles.org/search/" + path) or []
    out = []
    for row in data[:80] if isinstance(data, list) else []:
        url = row.get("SubDownloadLink") or row.get("ZipDownloadLink")
        if not url: continue
        out.append({"provider":"OpenSubtitles", "url":url, "lang":_lang(row.get("SubLanguageID") or row.get("LanguageName")),
                    "label":row.get("MovieReleaseName") or row.get("SubFileName") or "Sous-titre",
                    "format":row.get("SubFormat") or "srt", "downloads":row.get("SubDownloadsCnt") or 0,
                    "hearing_impaired":bool(row.get("SubHearingImpaired")), "hash_match":bool(row.get("MatchedBy") == "moviehash")})
    return out


def _wyzie_search(imdb, season, episode, languages):
    if not _WYZIE_KEY: return []
    q = urllib.parse.urlencode({"id":imdb, "season":season, "episode":episode, "language":",".join(languages), "key":_WYZIE_KEY})
    data = _json("https://sub.wyzie.io/search?" + q) or []
    out = []
    for row in data[:80] if isinstance(data, list) else []:
        url = row.get("url") or row.get("download")
        if not url: continue
        out.append({"provider":"Wyzie", "url":url, "lang":_lang(row.get("language")), "label":row.get("display") or row.get("release") or "Sous-titre", "format":row.get("format") or "srt", "downloads":row.get("downloads") or 0, "hearing_impaired":bool(row.get("hearing_impaired"))})
    return out


def _subdl_search(imdb, season, episode, languages):
    if not _SUBDL_KEY: return []
    q = urllib.parse.urlencode({"api_key":_SUBDL_KEY, "imdb_id":imdb, "season_number":season, "episode_number":episode, "languages":",".join(languages)})
    data = _json("https://api.subdl.com/api/v1/subtitles?" + q) or {}
    out = []
    for row in data.get("subtitles", [])[:80] if isinstance(data, dict) else []:
        url = row.get("url")
        if url and url.startswith("/"): url = "https://dl.subdl.com" + url
        if not url: continue
        out.append({"provider":"SubDL", "url":url, "lang":_lang(row.get("lang")), "label":row.get("release_name") or "Sous-titre", "format":row.get("type") or "srt", "downloads":0, "hearing_impaired":bool(row.get("hi"))})
    return out


def _srt_vtt(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    if text.startswith("WEBVTT"): return text
    # ASS/SSA : transforme les lignes Dialogue en cues VTT simples.
    if "[Events]" in text and "Dialogue:" in text:
        cues = []
        def ts(v):
            p = v.strip().split(":"); sec = float(p[-1]); return "%02d:%02d:%06.3f" % (int(p[-3]), int(p[-2]), sec)
        for line in text.splitlines():
            if not line.startswith("Dialogue:"): continue
            parts = line.split(",", 9)
            if len(parts) == 10:
                body = re.sub(r"\{[^}]*\}", "", parts[9]).replace("\\N", "\n")
                cues.append("{} --> {}\n{}".format(ts(parts[1]), ts(parts[2]), body))
        return "WEBVTT\n\n" + "\n\n".join(cues) + "\n"
    text = re.sub(r"(?m)^(\d{1,2}:\d{2}:\d{2})[,.](\d{3})\s+-->\s+(\d{1,2}:\d{2}:\d{2})[,.](\d{3})", r"\1.\2 --> \3.\4", text)
    return "WEBVTT\n\n" + text


@bp.get("/title/<token>/subtitles")
def subtitles(token):
    ref = source_link.resolve_title(token)
    if not ref: return jsonify({"error":"titre introuvable"}), 404
    try:
        season = max(0, min(100, int(request.args.get("season", 1))))
        episode = max(0, min(10000, int(request.args.get("episode", 1))))
    except ValueError:
        season, episode = 1, 1
    wanted = [_lang(x) for x in request.args.get("languages", "fr,en").split(",") if x][:4]
    key = (ref["imdb_id"], season, episode, tuple(wanted))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL: return jsonify(hit[1])
    rows = _open_search(ref["imdb_id"], season, episode, wanted) + _wyzie_search(ref["imdb_id"], season, episode, wanted) + _subdl_search(ref["imdb_id"], season, episode, wanted)
    seen, clean = set(), []
    for row in rows:
        sig = (row["lang"], re.sub(r"\W+", "", row["label"].lower()))
        if sig in seen: continue
        seen.add(sig); row["score"] = _score(row, wanted[0] if wanted else "fr")
        clean.append({"id":_sign(row.pop("url")), **row})
    clean.sort(key=lambda x: (-x["score"], -int(x.get("downloads") or 0)))
    payload = {"tracks":clean[:40], "providers":sorted(set(x["provider"] for x in clean))}
    _CACHE[key] = (time.time(), payload)
    return jsonify(payload)


@bp.get("/subtitles/content/<path:signed_id>")
def subtitle_content(signed_id):
    url = _unsign(signed_id)
    if not url: return jsonify({"error":"lien invalide"}), 403
    try:
        req = urllib.request.Request(url, headers={"User-Agent":_UA, "Accept":"*/*"})
        with urllib.request.urlopen(req, timeout=12) as r: data = r.read(8 * 1024 * 1024)
        if data[:2] == b"\x1f\x8b": data = gzip.decompress(data)
        elif data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [n for n in z.namelist() if re.search(r"\.(srt|vtt|ass|ssa)$", n, re.I)]
                if not names: raise ValueError("archive sans sous-titre")
                data = z.read(names[0])
        text = data.decode("utf-8", "replace")
        return Response(_srt_vtt(text), mimetype="text/vtt", headers={"Cache-Control":"public, max-age=86400"})
    except Exception:
        return jsonify({"error":"sous-titre indisponible"}), 502
