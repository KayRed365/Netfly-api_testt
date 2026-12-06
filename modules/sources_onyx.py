"""
Sources extraites par Onyx, rattachees a la fiche canonique IMDb.

Onyx sait deja faire ce que fait le Netfly Player autonome :
  /catalog/search?q=...[&group=anime]  -> entrees (film / tv) avec leurs refs providers
  /catalog/sources?refs=...            -> flux extraits (HLS / MP4 directs, ou embed)

Onyx separe ses fournisseurs en deux groupes : « vod » (Frembed, French-Stream)
et « anime » (Anime-Sama, dont les lecteurs Ansembed). Sans group=anime, les
refs Anime-Sama n'arrivaient jamais ici : Gravity Falls, Black Clover...
perdaient Ansembed et l'Uqload d'Anime-Sama. On interroge donc les DEUX
groupes et on fusionne les refs.

Films Anime-Sama : le site range le film sous la meme fiche que la serie
(/catalogue/black-clover/film/vostfr/) et classe tout en « tv ». Sans
indication, Onyx chargeait /saison1/ et jouait l'episode 1. Quand la fiche
IMDb est un film, les refs du groupe anime partent donc avec kind=movie :
le provider Anime-Sama lit alors le panneau film.

Spin-offs : « Vikings: Valhalla » commence par « Vikings ». L'ancien test de
prefixe les fusionnait, et une source Vidzy de Valhalla s'affichait sur
Vikings S1E1. On ne tolere plus un suffixe que s'il ne designe pas une autre
oeuvre : une fiche qui existe elle-meme au catalogue IMDb (sibling) ou un
titre au format « X: Y » / « X - Y » est rejete. Les variantes localisees
sans sous-titre (« Souvenirs de Gravity Falls ») passent toujours.

On l'interroge cote serveur avec la cle d'Onyx (ONYX_KEY), jamais exposee au
navigateur. Le navigateur ne recoit que des jetons nf_... (voir source_link).

Variables :
  ONYX_BASE  URL d'Onyx (ex. https://onyx-tv-api-production.up.railway.app)
  ONYX_KEY   cle API d'Onyx (meme valeur que API_KEY du Player)
"""

import json
import logging
import os
import re
import time
import unicodedata

import requests

log = logging.getLogger("netfly.onyx")

_BASE = (os.environ.get("ONYX_BASE") or "").rstrip("/")
_KEY = os.environ.get("ONYX_KEY") or ""

# Voe renvoie parfois une video de test au lieu du film : on l'ecarte.
_DECOY = re.compile(r"test-videos\.co\.uk|big_?buck_?bunny", re.I)

_SEARCH_CACHE = {}
_SOURCES_CACHE = {}
_SEARCH_TTL = 6 * 3600
_SOURCES_TTL = 20 * 60  # les flux Uqload/Vidzy expirent en ~4 h, on reste large

_GROUPS = ("vod", "anime")

# Mots vides frequents dans les titres francais : ils ne prouvent aucune
# correspondance a eux seuls (« de », « la », « the »...).
_STOP = {
    "de", "du", "des", "la", "le", "les", "l", "un", "une", "et", "a", "au",
    "aux", "the", "of", "and", "en", "dans", "sur",
}

# Mots qu'un site ajoute sans changer d'oeuvre (« Gravity Falls (2012) »,
# « Vikings saison 1 », « Vikings VF »). Tout autre mot en plus est suspect.
_NEUTRAL_EXTRA = {
    "saison", "season", "serie", "series", "tv", "vf", "vostfr", "vo", "integrale",
    "complete", "hd", "fr", "french", "souvenirs", "la", "le", "les", "de",
}


def enabled():
    return bool(_BASE and _KEY)


def _norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _words(text):
    return [w for w in _norm(text).split() if w and w not in _STOP]


def _has_subtitle(raw, wanted_norm):
    """« Vikings: Valhalla » / « Vikings - Valhalla » apres le titre voulu."""
    raw = (raw or "").strip()
    if not raw:
        return False
    head = re.split(r"\s*[:\u2013\u2014-]\s+|\s*:\s*", raw, maxsplit=1)
    if len(head) < 2:
        return False
    return _norm(head[0]) == wanted_norm and bool(_norm(head[1]))


def _extra_words_ok(site_words, want_words):
    extra = [w for w in site_words if w not in set(want_words)]
    extra = [w for w in extra if not w.isdigit()]
    return all(w in _NEUTRAL_EXTRA for w in extra)


def _titles_match(site_title, wanted_titles, siblings=()):
    """Le titre d'une entree Onyx correspond-il a la fiche IMDb ?

    Onyx indexe les titres tels que les sites les ecrivent. TMDB rend
    « Souvenirs de Gravity Falls » quand IMDb dit « Gravity Falls » : une
    egalite stricte rejetait l'entree. Mais « Vikings: Valhalla » ne doit
    jamais etre pris pour « Vikings ».
    """
    site = _norm(site_title)
    if not site:
        return False
    if site in siblings:
        # Le site renvoie le titre exact d'une AUTRE fiche du catalogue.
        return False

    for wanted in wanted_titles:
        if not wanted:
            continue
        if site == wanted:
            return True
        if _has_subtitle(site_title, wanted):
            return False

    site_words = _words(site_title)
    if not site_words:
        return False
    for wanted in wanted_titles:
        want_words = _words(wanted)
        if not want_words:
            continue
        if not set(want_words).issubset(set(site_words)):
            # Le site est plus court que le titre voulu : seulement si le
            # titre voulu n'ajoute que des mots neutres.
            if set(site_words).issubset(set(want_words)) and _extra_words_ok(want_words, site_words):
                if any(len(w) >= 4 for w in site_words):
                    return True
            continue
        if not _extra_words_ok(site_words, want_words):
            continue
        # Garde-fou : « Elle » inclus dans « Elle et lui » ne doit rien prouver.
        if any(len(w) >= 4 for w in want_words):
            return True
    return False


def _get(path, params, timeout):
    params = dict(params or {})
    params["key"] = _KEY
    response = requests.get(
        _BASE + path,
        params=params,
        headers={"X-API-Key": _KEY},
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def _search(query, group="vod"):
    cache_key = (group, query)
    hit = _SEARCH_CACHE.get(cache_key)
    if hit and time.time() - hit[0] < _SEARCH_TTL:
        return hit[1]
    params = {"q": query}
    if group == "anime":
        params["group"] = "anime"
    data = _get("/catalog/search", params, timeout=12)
    entries = data.get("entries") or []
    # On ne garde pas en cache un resultat vide : une panne passagere d'un
    # miroir ne doit pas priver le titre de ses sources pendant 6 h.
    if entries:
        _SEARCH_CACHE[cache_key] = (time.time(), entries)
    return entries


def _year(value):
    try:
        return int(str(value)[:4])
    except (TypeError, ValueError):
        return None


def find_refs(card):
    """Toutes les refs Onyx correspondant a la fiche (titre + type + annee).

    Plusieurs entrees peuvent correspondre au meme titre (ex. MobLand chez
    Frembed et chez French-Stream, Gravity Falls chez Frembed et Anime-Sama) :
    on fusionne leurs refs. Les deux titres (original et localise) sont
    interroges dans les deux groupes Onyx (vod et anime).

    card["siblings"] (optionnel) : titres normalises d'autres fiches proches
    (ex. « vikings valhalla » quand on cherche « Vikings »). Une entree Onyx
    qui porte exactement l'un de ces titres est ecartee.
    """
    if not enabled() or not card:
        return []
    want_tv = card.get("kind") == "series"
    year = _year(card.get("year"))
    names = {_norm(card.get("title")), _norm(card.get("original_title"))}
    names.discard("")
    siblings = {_norm(s) for s in (card.get("siblings") or [])} - names
    siblings.discard("")

    refs = []
    seen = set()
    queries = []
    for query in [card.get("original_title"), card.get("title")]:
        if query and query not in queries:
            queries.append(query)

    for group in _GROUPS:
        for query in queries:
            try:
                entries = _search(query, group)
            except Exception:
                log.warning("recherche Onyx (%s) en echec pour %r", group, query, exc_info=True)
                continue
            for entry in entries:
                is_tv = (entry.get("kind") or "") != "movie"
                # Anime-Sama classe tout en « tv », y compris les films :
                # on ne filtre pas le type pour le groupe anime.
                if group == "vod" and is_tv != want_tv:
                    continue
                if not _titles_match(entry.get("title"), names, siblings):
                    continue
                entry_year = _year(entry.get("year"))
                # Groupe anime + film : l'annee de la fiche Anime-Sama est
                # celle de la SERIE (Black Clover 2017 pour le film de 2023),
                # elle ne prouve rien. Ailleurs, les series tolerent 8 ans,
                # mais un ecart > 4 ans sur un titre non identique est refuse
                # (Vikings 2013 vs Vikings: Valhalla 2022).
                if not (group == "anime" and not want_tv):
                    if year and entry_year:
                        gap = abs(entry_year - year)
                        exact = _norm(entry.get("title")) in names
                        limit = (8 if exact else 4) if want_tv else 1
                        if gap > limit:
                            continue
                for ref in entry.get("refs") or []:
                    key = (ref.get("provider"), str(ref.get("id")))
                    if key in seen:
                        continue
                    seen.add(key)
                    ref = dict(ref)
                    if group == "anime" and not want_tv:
                        # Le provider Anime-Sama lit alors /film/<langue>/.
                        ref["kind"] = "movie"
                    refs.append(ref)

    if not refs:
        log.info("Onyx : aucune entree pour %r (%s)", queries, "tv" if want_tv else "film")
    return refs


def _rank(source):
    kind = source.get("type")
    base = {"hls": 0, "mp4": 1}.get(kind, 2)
    # A type egal, un flux multi-qualites (master HLS) passe devant.
    return (base, 0 if source.get("multi_quality") else 1)


def _dedupe_key(source):
    """Deux embeds identiques d'un meme hebergeur ne font qu'une source."""
    url = source.get("url") or ""
    m = re.search(r"/(?:e|d|v|f|embed-)?([A-Za-z0-9]{8,})(?:\.html)?(?:[/?#]|$)", url.split("//", 1)[-1].split("/", 1)[-1] if "/" in url else url)
    file_id = m.group(1) if m else url
    return ((source.get("hoster") or "").lower(), (source.get("lang") or ""), file_id, source.get("type"))


def extract(refs, season=1, episode=1):
    """Flux extraits pour des refs. Liste triee : HLS, puis MP4, puis embeds."""
    if not enabled() or not refs:
        return []
    cache_key = json.dumps([refs, season, episode], sort_keys=True)
    hit = _SOURCES_CACHE.get(cache_key)
    if hit and time.time() - hit[0] < _SOURCES_TTL:
        return hit[1]

    try:
        data = _get(
            "/catalog/sources",
            {"refs": json.dumps(refs), "sa": season, "epi": episode},
            timeout=28,
        )
    except Exception:
        log.warning("extraction Onyx en echec", exc_info=True)
        return []

    out = []
    seen = set()
    seen_keys = set()
    for source in data.get("sources") or []:
        url = source.get("url")
        if not url or source.get("success") is False or _DECOY.search(url):
            continue
        if url in seen:
            continue
        seen.add(url)
        item = {
            "url": url,
            "provider": source.get("provider") or "onyx",
            "hoster": source.get("hoster") or "Source",
            "lang": (source.get("lang") or source.get("version") or "").upper() or None,
            "quality": source.get("quality"),
            "type": source.get("type") or "embed",
            # Master HLS : le Player propose les variantes (1080p/720p/...)
            # dans le menu Qualite a partir du manifeste.
            "multi_quality": bool(source.get("multiQuality")) or (
                source.get("type") == "hls" and "master" in url
            ),
            "referer": source.get("referer"),
            "requires_relay": bool(source.get("requiresRelay")),
        }
        key = _dedupe_key(item)
        if item["type"] == "embed" and key in seen_keys:
            continue
        seen_keys.add(key)
        out.append(item)
    out.sort(key=_rank)
    if out:
        _SOURCES_CACHE[cache_key] = (time.time(), out)
    return out


def best_direct(refs, season=1, episode=1):
    """Premier flux directement lisible (HLS ou MP4), sinon le premier embed."""
    sources = extract(refs, season, episode)
    return sources[0] if sources else None
