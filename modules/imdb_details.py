"""
Details enrichis d'une fiche IMDb : recompenses, classement, anecdotes,
repliques, box-office, specifications techniques, mots-cles et titres
similaires.

Pourquoi un module separe de imdb_core
--------------------------------------
IMDb refuse certains champs selon l'« entitlement » du client (on l'a deja
constate avec Title.meterRanking, rejete en DENY). Or une requete GraphQL est
tout ou rien : un seul champ refuse fait echouer la requete entiere. Si on
ajoutait ces champs a la requete de fiche existante, un refus casserait la
fiche complete.

On envoie donc un petit bloc par theme, en parallele. Un bloc qui echoue est
simplement absent de la reponse ; la fiche reste complete pour le reste.
Aucun de ces champs n'est necessaire a la lecture : l'interface masque les
sections vides.

Cache : 7 jours. Ces donnees bougent tres peu.
"""

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

log = logging.getLogger("netfly.imdb.details")

GRAPHQL_URL = "https://caching.graphql.imdb.com/"
GTX = "https://translate.googleapis.com/translate_a/single"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TTL = 7 * 24 * 3600
_CACHE = {}
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=8)

_LANG_MAP = {
    "fr": ("fr-FR", "FR"),
    "en": ("en-US", "US"),
    "es": ("es-ES", "ES"),
    "de": ("de-DE", "DE"),
    "it": ("it-IT", "IT"),
}

_EN_HINT = re.compile(
    r"\b(the|and|with|his|her|their|when|after|while|who|was|were|been|of|in|on|for|that|this|from)\b",
    re.I,
)
_FR_HINT = re.compile(
    r"\b(le|la|les|des|une|dans|avec|son|sa|ses|leur|pour|qui|que|est|sont|ete|cette|lors)\b",
    re.I,
)

_CURRENCY = {"USD": "$", "EUR": "\u20ac", "GBP": "\u00a3"}


def _headers(lang="fr"):
    user_lang, user_country = _LANG_MAP.get(lang, _LANG_MAP["fr"])
    return {
        "Content-Type": "application/json",
        "User-Agent": UA,
        "Origin": "https://www.imdb.com",
        "Referer": "https://www.imdb.com/",
        "x-imdb-client-name": "imdb-web-next-localized",
        "x-imdb-user-language": user_lang,
        "x-imdb-user-country": user_country,
    }


# --------------------------------------------------------------------------
# Blocs GraphQL. Chacun part dans sa propre requete.
# --------------------------------------------------------------------------

_BLOCKS = {
    "awards": """
      prestigiousAwardSummary { wins nominations award { text } }
      ratingsSummary { topRanking { rank } }
      metacritic { metascore { score } }
    """,
    "taglines": """
      taglines(first: 1) { edges { node { text } } }
    """,
    "trivia": """
      trivia(first: 6, filter: {spoilers: EXCLUDE_SPOILERS}) {
        edges { node { text { plainText } } }
      }
    """,
    "quotes": """
      quotes(first: 4, filter: {spoilers: EXCLUDE_SPOILERS}) {
        edges { node { lines { characters { character } text } } }
      }
    """,
    "boxoffice": """
      productionBudget { budget { amount currency } }
      lifetimeGross { total { amount currency } }
      openingWeekendGross { gross { total { amount currency } } }
    """,
    "specs": """
      countriesOfOrigin { countries { text } }
      spokenLanguages { spokenLanguages { text } }
      filmingLocations(first: 4) { edges { node { text } } }
      production(first: 3) { edges { node { company { companyText { text } } } } }
    """,
    "keywords": """
      keywords(first: 12) { edges { node { text } } }
    """,
    "similar": """
      moreLikeThisTitles(first: 14) {
        edges {
          node {
            id
            titleText { text }
            titleType { id }
            releaseYear { year }
            ratingsSummary { aggregateRating }
            primaryImage { url }
          }
        }
      }
    """,
}

_QUERY = "query NetflyExtra($id: ID!) { title(id: $id) { %s } }"


def _post(imdb_id, body, lang):
    payload = {"query": _QUERY % body, "variables": {"id": imdb_id}}
    try:
        response = requests.post(
            GRAPHQL_URL, json=payload, headers=_headers(lang), timeout=12
        )
        if response.status_code != 200:
            return None
        data = response.json()
        if data.get("errors"):
            log.info("bloc IMDb refuse (%s) : %s", imdb_id, data["errors"][0].get("message"))
        return (data.get("data") or {}).get("title") or None
    except Exception as error:  # reseau, JSON, timeout
        log.info("bloc IMDb indisponible (%s) : %s", imdb_id, error)
        return None


# --------------------------------------------------------------------------
# Utilitaires
# --------------------------------------------------------------------------


def _edges(node, key):
    block = (node or {}).get(key) or {}
    return [edge.get("node") or {} for edge in block.get("edges") or []]


def _money(value):
    if not isinstance(value, dict):
        return None
    amount = value.get("amount")
    if not amount:
        return None
    symbol = _CURRENCY.get(value.get("currency") or "USD", value.get("currency") or "")
    pretty = "{:,.0f}".format(amount).replace(",", "\u202f")
    return "{} {}".format(pretty, symbol).strip()


def _poster_set(url):
    if not url:
        return None
    base = re.sub(r"\._V1_.*?\.jpg$", "", url)
    if base == url:
        base = url.rsplit(".jpg", 1)[0]
    return {
        "thumb": base + "._V1_QL75_UX300_.jpg",
        "card": base + "._V1_QL80_UX500_.jpg",
        "full": base + "._V1_QL85_UX780_.jpg",
        "original": url,
    }


def _kind(type_id):
    value = (type_id or "").lower()
    if "series" in value or "episode" in value or value in ("tvminiseries",):
        return "series"
    return "movie"


def _looks_english(text):
    if not text or len(text) < 24:
        return False
    return len(_EN_HINT.findall(text)) > len(_FR_HINT.findall(text))


def _translate(texts, lang):
    """Traduit une liste de textes anglais. Renvoie l'original en cas d'echec."""
    if lang == "en" or not texts:
        return texts

    def one(text):
        if not _looks_english(text):
            return text
        try:
            response = requests.get(
                GTX,
                params={"client": "gtx", "sl": "en", "tl": lang, "dt": "t", "q": text},
                headers={"User-Agent": UA},
                timeout=8,
            )
            if response.status_code != 200:
                return text
            parts = json.loads(response.text)[0] or []
            out = "".join(piece[0] for piece in parts if piece and piece[0])
            return out.strip() or text
        except Exception:
            return text

    return list(_POOL.map(one, texts))


# --------------------------------------------------------------------------
# Analyse de chaque bloc
# --------------------------------------------------------------------------


def _parse_awards(node):
    out = {}
    summary = node.get("prestigiousAwardSummary") or {}
    wins = summary.get("wins") or 0
    nominations = summary.get("nominations") or 0
    if wins or nominations:
        out["awards"] = {
            "wins": wins,
            "nominations": nominations,
            "highlight": ((summary.get("award") or {}).get("text")) or None,
        }
    ranking = ((node.get("ratingsSummary") or {}).get("topRanking") or {}).get("rank")
    if ranking:
        out["ranking"] = {"rank": ranking, "label": "Top 250 IMDb"}
    score = ((node.get("metacritic") or {}).get("metascore") or {}).get("score")
    if score:
        out["metascore"] = score
    return out


def _parse_taglines(node):
    lines = [item.get("text") for item in _edges(node, "taglines") if item.get("text")]
    return {"taglines": lines} if lines else {}


def _parse_trivia(node):
    facts = []
    for item in _edges(node, "trivia"):
        text = ((item.get("text") or {}).get("plainText") or "").strip()
        if 30 < len(text) < 600:
            facts.append(text)
    return {"trivia": facts[:5]} if facts else {}


def _parse_quotes(node):
    quotes = []
    for item in _edges(node, "quotes"):
        lines = item.get("lines") or []
        if not lines:
            continue
        first = lines[0] or {}
        characters = first.get("characters") or []
        speaker = (characters[0] or {}).get("character") if characters else None
        text = (first.get("text") or "").strip()
        if 20 < len(text) < 320:
            quotes.append({"character": speaker, "text": text})
    return {"quotes": quotes[:3]} if quotes else {}


def _parse_boxoffice(node):
    box = {}
    budget = _money(((node.get("productionBudget") or {}).get("budget")))
    worldwide = _money(((node.get("lifetimeGross") or {}).get("total")))
    opening = _money(
        (((node.get("openingWeekendGross") or {}).get("gross") or {}).get("total"))
    )
    if budget:
        box["budget"] = budget
    if worldwide:
        box["worldwide"] = worldwide
    if opening:
        box["opening"] = opening
    return {"box_office": box} if box else {}


def _parse_specs(node):
    specs = {}
    countries = [
        item.get("text")
        for item in ((node.get("countriesOfOrigin") or {}).get("countries") or [])
        if item.get("text")
    ]
    languages = [
        item.get("text")
        for item in ((node.get("spokenLanguages") or {}).get("spokenLanguages") or [])
        if item.get("text")
    ]
    locations = [item.get("text") for item in _edges(node, "filmingLocations") if item.get("text")]
    companies = []
    for item in _edges(node, "production"):
        name = (((item.get("company") or {}).get("companyText") or {}).get("text"))
        if name:
            companies.append(name)
    if countries:
        specs["countries"] = countries[:3]
    if languages:
        specs["languages"] = languages[:3]
    if locations:
        specs["locations"] = locations[:3]
    if companies:
        specs["companies"] = companies[:3]
    return {"specs": specs} if specs else {}


def _parse_keywords(node):
    words = [item.get("text") for item in _edges(node, "keywords") if item.get("text")]
    return {"keywords": words[:10]} if words else {}


def _parse_similar(node):
    cards = []
    for item in _edges(node, "moreLikeThisTitles"):
        imdb_id = item.get("id")
        title = ((item.get("titleText") or {}).get("text"))
        image = ((item.get("primaryImage") or {}).get("url"))
        if not imdb_id or not title or not image:
            continue
        cards.append(
            {
                "imdb_id": imdb_id,
                "kind": _kind((item.get("titleType") or {}).get("id")),
                "title": title,
                "year": ((item.get("releaseYear") or {}).get("year")),
                "rating": ((item.get("ratingsSummary") or {}).get("aggregateRating")),
                "poster": _poster_set(image),
            }
        )
    return {"similar": cards[:12]} if cards else {}


_PARSERS = {
    "awards": _parse_awards,
    "taglines": _parse_taglines,
    "trivia": _parse_trivia,
    "quotes": _parse_quotes,
    "boxoffice": _parse_boxoffice,
    "specs": _parse_specs,
    "keywords": _parse_keywords,
    "similar": _parse_similar,
}


# --------------------------------------------------------------------------
# Point d'entree
# --------------------------------------------------------------------------


def fetch(imdb_id, lang="fr"):
    """Renvoie les details enrichis d'un titre. Jamais d'exception : au pire {}."""
    key = "{}|{}".format(imdb_id, lang)
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]

    def run(name):
        node = _post(imdb_id, _BLOCKS[name], lang)
        if not node:
            return {}
        try:
            return _PARSERS[name](node)
        except Exception as error:
            log.info("analyse du bloc %s impossible (%s) : %s", name, imdb_id, error)
            return {}

    result = {}
    for piece in _POOL.map(run, list(_BLOCKS)):
        result.update(piece or {})

    # Les anecdotes, repliques et accroches sont presque toujours en anglais.
    if lang != "en":
        if result.get("trivia"):
            result["trivia"] = _translate(result["trivia"], lang)
        if result.get("taglines"):
            result["taglines"] = _translate(result["taglines"], lang)
        if result.get("quotes"):
            texts = _translate([q["text"] for q in result["quotes"]], lang)
            for quote, text in zip(result["quotes"], texts):
                quote["text"] = text

    with _LOCK:
        _CACHE[key] = (now + TTL, result)
        if len(_CACHE) > 600:
            for old in [k for k, v in list(_CACHE.items()) if v[0] <= now]:
                _CACHE.pop(old, None)
    return result
