"""
Details enrichis d'une fiche IMDb : recompenses, classement, anecdotes,
repliques, box-office, specifications techniques, mots-cles et titres
similaires. Pour les series : createurs, chaine ou plateforme, statut,
annees de diffusion, episode le mieux note, prochain episode, note par saison.

Pourquoi un module separe de imdb_core
--------------------------------------
IMDb refuse certains champs selon l'entitlement du client (deja constate avec
Title.meterRanking). Une requete GraphQL est tout ou rien : un seul champ
refuse fait echouer la requete entiere. On envoie donc un petit bloc par
theme, en parallele. Un bloc qui echoue est simplement absent ; la fiche reste
complete. L'interface masque les sections vides.

Les infos propres aux series viennent de TVmaze (gratuit, sans cle, trouve par
l'ID IMDb) : IMDb n'a presque jamais de box-office pour une serie, et TVmaze
connait la chaine, le statut, le prochain episode et la note de chaque episode.

Cache : 7 jours.
"""

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from . import imdb_core

log = logging.getLogger("netfly.imdb.details")

GRAPHQL_URL = "https://caching.graphql.imdb.com/"
GTX = "https://translate.googleapis.com/translate_a/single"
TVMAZE = "https://api.tvmaze.com"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TTL = 7 * 24 * 3600
_CACHE = {}
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=8)

_EN_HINT = re.compile(
    r"\b(the|and|with|his|her|their|when|after|while|who|was|were|been|of|in|on|for|that|this|from)\b",
    re.I,
)
_FR_HINT = re.compile(
    r"\b(le|la|les|des|une|dans|avec|son|sa|ses|leur|pour|qui|que|est|sont|cette|lors)\b",
    re.I,
)

_CURRENCY = {"USD": "$", "EUR": "\u20ac", "GBP": "\u00a3"}

_STATUS_FR = {
    "Running": "En cours",
    "Ended": "Terminée",
    "To Be Determined": "Avenir incertain",
    "In Development": "En développement",
}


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
      lifetimeGross(boxOfficeArea: WORLDWIDE) { total { amount currency } }
      openingWeekendGross(boxOfficeArea: DOMESTIC) { gross { total { amount currency } } }
    """,
    "specs": """
      countriesOfOrigin { countries { text } }
      spokenLanguages { spokenLanguages { text } }
      filmingLocations(first: 4) { edges { node { text } } }
      production: companyCredits(first: 3, filter: {categories: ["production"]}) {
        edges { node { company { companyText { text } } } }
      }
    """,
    "keywords": """
      keywords(first: 12) { edges { node { text } } }
    """,
    "creators": """
      principalCredits {
        category { id }
        credits { name { id nameText { text } primaryImage { url } } }
      }
    """,
    # Bloc riche : synopsis, genres et duree pour remplir le dos des cartes.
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
            plot { plotText { plainText } }
            genres { genres { text } }
            runtime { seconds }
          }
        }
      }
    """,
    # Bloc minimal de secours si IMDb refuse un champ du bloc riche.
    "similar_lite": """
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
            GRAPHQL_URL, json=payload, headers=imdb_core._headers(lang), timeout=12
        )
        if response.status_code != 200:
            log.info("bloc IMDb HTTP %s (%s)", response.status_code, imdb_id)
            return None
        data = response.json()
        if data.get("errors"):
            log.info("bloc IMDb refuse (%s) : %s", imdb_id, data["errors"][0].get("message"))
        return (data.get("data") or {}).get("title") or None
    except Exception as error:
        log.info("bloc IMDb indisponible (%s) : %s", imdb_id, error)
        return None


def _edges(node, key):
    block = (node or {}).get(key) or {}
    return [edge.get("node") or {} for edge in block.get("edges") or []]


def _money(value):
    if not isinstance(value, dict):
        return None
    amount = value.get("amount")
    if not amount:
        return None
    code = value.get("currency") or "USD"
    symbol = _CURRENCY.get(code, code)
    pretty = "{:,.0f}".format(amount).replace(",", "\u202f")
    return "{} {}".format(pretty, symbol).strip()


def _looks_english(text):
    if not text or len(text) < 24:
        return False
    return len(_EN_HINT.findall(text)) > len(_FR_HINT.findall(text))


def _translate(texts, lang):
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


def _strip_html(text):
    return re.sub(r"<[^>]+>", "", text or "").strip()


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
    if ranking and ranking <= 250:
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


def _parse_creators(node):
    people = []
    for group in node.get("principalCredits") or []:
        if ((group.get("category") or {}).get("id")) not in ("creator", "director"):
            continue
        role = "Création" if (group.get("category") or {}).get("id") == "creator" else "Réalisation"
        for credit in group.get("credits") or []:
            name = credit.get("name") or {}
            text = (name.get("nameText") or {}).get("text")
            if not text:
                continue
            people.append(
                {
                    "name": text,
                    "role": role,
                    "photo": imdb_core.poster_set((name.get("primaryImage") or {}).get("url")).get("card")
                    if (name.get("primaryImage") or {}).get("url")
                    else None,
                }
            )
    return {"creators": people[:4]} if people else {}


def _parse_similar(node):
    cards = []
    for item in _edges(node, "moreLikeThisTitles"):
        imdb_id = item.get("id")
        title = ((item.get("titleText") or {}).get("text"))
        image = ((item.get("primaryImage") or {}).get("url"))
        if not imdb_id or not title or not image:
            continue
        seconds = ((item.get("runtime") or {}).get("seconds"))
        cards.append(
            {
                "imdb_id": imdb_id,
                "kind": imdb_core._kind_from_type((item.get("titleType") or {}).get("id")),
                "title": title,
                "year": ((item.get("releaseYear") or {}).get("year")),
                "rating": ((item.get("ratingsSummary") or {}).get("aggregateRating")),
                "poster": imdb_core.poster_set(image),
                "overview": (((item.get("plot") or {}).get("plotText") or {}).get("plainText")) or None,
                "genres": [g.get("text") for g in ((item.get("genres") or {}).get("genres") or []) if g.get("text")][:3],
                "runtime": int(seconds // 60) if seconds else None,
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
    "creators": _parse_creators,
    "similar": _parse_similar,
    "similar_lite": _parse_similar,
}


def _tvmaze_series(imdb_id):
    """Infos propres aux series, depuis TVmaze. {} si inconnue."""
    try:
        show = requests.get(
            TVMAZE + "/lookup/shows",
            params={"imdb": imdb_id},
            headers={"User-Agent": UA},
            timeout=8,
            allow_redirects=True,
        )
        if show.status_code != 200:
            return {}
        show = show.json() or {}
        sid = show.get("id")
        if not sid:
            return {}
        episodes = requests.get(
            "{}/shows/{}/episodes".format(TVMAZE, sid),
            params={"specials": 0},
            headers={"User-Agent": UA},
            timeout=8,
        )
        episodes = episodes.json() if episodes.status_code == 200 else []
    except Exception as error:
        log.info("TVmaze indisponible (%s) : %s", imdb_id, error)
        return {}

    network = (show.get("network") or {}).get("name") or (show.get("webChannel") or {}).get("name")
    out = {
        "network": network,
        "status": _STATUS_FR.get(show.get("status"), show.get("status")),
        "running": show.get("status") == "Running",
        "premiered": show.get("premiered"),
        "ended": show.get("ended"),
        "official_site": None,  # jamais renvoye au client : lien externe
    }

    today = time.strftime("%Y-%m-%d")
    aired = [e for e in episodes if e.get("airdate") and e["airdate"] <= today]
    upcoming = sorted(
        (e for e in episodes if e.get("airdate") and e["airdate"] > today),
        key=lambda e: e["airdate"],
    )
    out["episodes_total"] = len(episodes) or None
    out["episodes_aired"] = len(aired) or None

    rated = [e for e in aired if ((e.get("rating") or {}).get("average"))]
    if rated:
        best = max(rated, key=lambda e: e["rating"]["average"])
        out["top_episode"] = {
            "season": best.get("season"),
            "episode": best.get("number"),
            "title": best.get("name"),
            "rating": best["rating"]["average"],
            "still": ((best.get("image") or {}).get("original")),
        }
        per_season = {}
        for e in rated:
            per_season.setdefault(e.get("season"), []).append(e["rating"]["average"])
        out["season_ratings"] = [
            {"season": s, "rating": round(sum(v) / len(v), 1), "count": len(v)}
            for s, v in sorted(per_season.items())
            if s
        ]

    if upcoming:
        nxt = upcoming[0]
        out["next_episode"] = {
            "season": nxt.get("season"),
            "episode": nxt.get("number"),
            "title": nxt.get("name"),
            "airdate": nxt.get("airdate"),
            "overview": _strip_html(nxt.get("summary")) or None,
        }

    out.pop("official_site", None)
    out = {k: v for k, v in out.items() if v not in (None, [], "")}
    return {"series": out} if out else {}


def fetch(imdb_id, lang="fr", kind=None):
    """Details enrichis d'un titre. Jamais d'exception : au pire {}."""
    key = "{}|{}|{}".format(imdb_id, lang, kind or "")
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]

    def run(name):
        node = _post(imdb_id, _BLOCKS[name], lang)
        if not node:
            return name, {}
        try:
            return name, _PARSERS[name](node)
        except Exception as error:
            log.info("analyse du bloc %s impossible (%s) : %s", name, imdb_id, error)
            return name, {}

    jobs = [_POOL.submit(run, name) for name in _BLOCKS]
    series_job = _POOL.submit(_tvmaze_series, imdb_id) if kind != "movie" else None

    result = {}
    lite = {}
    for job in jobs:
        name, piece = job.result()
        if name == "similar_lite":
            lite = piece or {}
        else:
            result.update(piece or {})
    if not result.get("similar") and lite.get("similar"):
        result["similar"] = lite["similar"]
    if series_job is not None:
        result.update(series_job.result() or {})

    if lang != "en":
        if result.get("trivia"):
            result["trivia"] = _translate(result["trivia"], lang)
        if result.get("taglines"):
            result["taglines"] = _translate(result["taglines"], lang)
        if result.get("quotes"):
            texts = _translate([q["text"] for q in result["quotes"]], lang)
            for quote, text in zip(result["quotes"], texts):
                quote["text"] = text
        similar = [c for c in result.get("similar") or [] if c.get("overview")]
        if similar:
            texts = _translate([c["overview"] for c in similar], lang)
            for card, text in zip(similar, texts):
                card["overview"] = text
        nxt = ((result.get("series") or {}).get("next_episode") or {})
        if nxt.get("overview"):
            nxt["overview"] = _translate([nxt["overview"]], lang)[0]
        if nxt.get("title"):
            nxt["title"] = _translate([nxt["title"]], lang)[0]
        top = ((result.get("series") or {}).get("top_episode") or {})
        if top.get("title"):
            top["title"] = _translate([top["title"]], lang)[0]

    # Un resultat totalement vide (IMDb indisponible) n'est garde que 10 min.
    ttl = TTL if result else 600
    with _LOCK:
        _CACHE[key] = (now + ttl, result)
        if len(_CACHE) > 600:
            for old in [k for k, v in list(_CACHE.items()) if v[0] <= now]:
                _CACHE.pop(old, None)
    return result
