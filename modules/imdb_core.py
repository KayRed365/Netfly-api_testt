"""
Noyau IMDb de Netfly.

IMDb est la source de vérité du catalogue : classements « du moment », recherche,
fiches, saisons et épisodes. Les sites scrapés (French-Stream et consorts) ne
servent plus qu'à fournir des liens de lecture rattachés à une fiche IMDb.

Deux points d'entrée publics sont utilisés, tous deux gratuits et sans clé :
  - https://caching.graphql.imdb.com/   (GraphQL, localisable en fr-FR)
  - https://v3.sg.media-imdb.com/suggestion/  (recherche rapide par titre)

Testé en conditions réelles le 2026-12-01 depuis Railway : les deux répondent 200.
Le champ Title.meterRanking est refusé par les entitlements IMDb (DENY) mais
chartTitles renvoie déjà currentRank, qui suffit au classement.

CHANTIER TOP ENFANT v3 (2026-12-13) : les cartes de classement portent désormais
leurs certifications (sans requête supplémentaire), et une troisième opération
GraphQL `advancedTitleSearch` alimente le pool Enfant — tri par popularité
(POPULARITY ASC, l'équivalent exact du `sort=moviemeter,asc` du site), filtre
genres Animation + Family. Les certifications arrivent donc DANS la carte : la
barrière Enfant devient déterministe et gratuite pour les rangées kids_*.

Avertissement : IMDb interdit l'usage commercial de ces données. Usage personnel
uniquement, cache obligatoire pour limiter les appels.
"""

import json
import logging
import threading
import time
import urllib.parse

import requests

log = logging.getLogger("netfly.imdb")

GRAPHQL_URL = "https://caching.graphql.imdb.com/"
SUGGEST_URL = "https://v3.sg.media-imdb.com/suggestion/x/{q}.json?includeVideos=0"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _headers(lang="fr"):
    mapping = {
        "fr": ("fr-FR", "FR"),
        "en": ("en-US", "US"),
        "es": ("es-ES", "ES"),
        "de": ("de-DE", "DE"),
        "it": ("it-IT", "IT"),
    }
    user_lang, user_country = mapping.get(lang, ("fr-FR", "FR"))
    return {
        "Content-Type": "application/json",
        "Origin": "https://www.imdb.com",
        "Referer": "https://www.imdb.com/",
        "x-imdb-client-name": "imdb-web-next-localized",
        "x-imdb-user-language": user_lang,
        "x-imdb-user-country": user_country,
        "User-Agent": UA,
    }


# ----------------------------------------------------------------------------
# Cache mémoire simple, partagé par worker. Les classements changent lentement :
# un TTL généreux évite de marteler IMDb et garde la page d'accueil instantanée.
# ----------------------------------------------------------------------------

_CACHE = {}
_CACHE_LOCK = threading.Lock()
_MAX_ENTRIES = 400


def _cache_get(key):
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        expires_at, value = hit
        if time.time() > expires_at:
            _CACHE.pop(key, None)
            return None
        return value


def _cache_set(key, value, ttl):
    with _CACHE_LOCK:
        if len(_CACHE) >= _MAX_ENTRIES:
            _CACHE.pop(next(iter(_CACHE)), None)
        _CACHE[key] = (time.time() + ttl, value)


def clear_cache():
    with _CACHE_LOCK:
        _CACHE.clear()


def _gql(query, variables=None, lang="fr", timeout=15):
    payload = {"query": query, "variables": variables or {}}
    response = requests.post(
        GRAPHQL_URL, json=payload, headers=_headers(lang), timeout=timeout
    )
    response.raise_for_status()
    data = response.json()
    if data.get("errors"):
        raise RuntimeError(data["errors"][0].get("message", "erreur GraphQL IMDb"))
    return data.get("data") or {}


# ----------------------------------------------------------------------------
# Images : IMDb sert des JPG énormes par défaut (jusqu'à 12000 px de haut).
# Le suffixe _V1_ accepte des directives de redimensionnement : on demande donc
# la taille utile, ce qui règle à la fois les covers floues (on monte en qualité)
# et le poids des pages (on ne charge plus du 8K pour une vignette).
# ----------------------------------------------------------------------------

def _img(url, width=None, height=None):
    if not url:
        return None
    if "._V1_" not in url:
        return url
    base, _, ext = url.rpartition(".")
    head = base.split("._V1_")[0]
    if width and height:
        directive = "._V1_QL85_UX{}_CR0,0,{},{}_.".format(width, width, height)
    elif width:
        directive = "._V1_QL85_UX{}_.".format(width)
    else:
        directive = "._V1_QL90_."
    return "{}{}{}".format(head, directive, ext)


def poster_set(url):
    """Jeu d'affiches prêt à l'emploi : vignette, carte, fiche."""
    if not url:
        return {}
    return {
        "thumb": _img(url, 300),
        "card": _img(url, 780),
        "full": _img(url, 1280),
        "original": url,
    }


def _certs_from_node(node):
    """Liste « US:PG », « FR:Tous publics »... lue directement sur un noeud
    Title de chart/search : plus aucune requête par carte pour la barrière."""
    certs = []
    for edge in ((node.get("certificates") or {}).get("edges")) or []:
        n = edge.get("node") or {}
        rating = n.get("rating")
        country = ((n.get("country") or {}).get("id") or "").upper()
        if rating:
            certs.append("{}:{}".format(country, rating))
    return certs


# ----------------------------------------------------------------------------
# Requêtes GraphQL
# ----------------------------------------------------------------------------

CHART_QUERY = """
query Chart($type: ChartTitleType!, $first: Int!) {
  chartTitles(first: $first, chart: {chartType: $type}) {
    edges {
      currentRank
      node {
        id
        titleText { text }
        originalTitleText { text }
        titleType { id }
        releaseYear { year }
        runtime { seconds }
        primaryImage { url width height }
        ratingsSummary { aggregateRating voteCount }
        plot { plotText { plainText } }
        genres { genres { text } }
        # CHANTIER TOP ENFANT v3 : certifications sur la carte (marche primaire
        # US + preuve adulte multi-pays, cf. kids_gate). Chart et search n'ont
        # plus à re-télécharger la fiche complète pour filtrer un profil Enfant.
        certificates(first: 250) { edges { node { rating country { id } } } }
      }
    }
  }
}
"""

# Recherche avancée IMDb : le pool Enfant du Top Tendance.
#  - sort POPULARITY ASC : le tri « moviemeter » du site (popularité réelle,
#    recalculée chaque jour) ;
#  - genreConstraint.anyGenreIds : les genres Animation (16) et Famille
#    (10751) — l'API les attend en NOMS CAPITALISÉS ("Animation", "Family") ;
#  - chaque noeud porte ses certifications : le filtre « certificates=US:G,
#    US:PG » (+ équivalents TV) est appliqué côté serveur par kids_gate, sans
#    requête supplémentaire et sans aucun mot-clé ni API tierce.
ADVANCED_KIDS_QUERY = """
query KidsPopular($first: Int!, $after: String) {
  advancedTitleSearch(
    first: $first,
    after: $after,
    sort: {sortBy: POPULARITY, sortOrder: ASC},
    constraints: {genreConstraint: {anyGenreIds: ["Animation", "Family"]}}
  ) {
    pageInfo { endCursor hasNextPage }
    edges {
      node {
        title {
          id
          titleText { text }
          originalTitleText { text }
          titleType { id }
          releaseYear { year }
          runtime { seconds }
          ratingsSummary { aggregateRating voteCount }
          plot { plotText { plainText } }
          genres { genres { text } }
          primaryImage { url width height }
          certificates(first: 250) { edges { node { rating country { id } } } }
        }
      }
    }
  }
}
"""

TITLE_QUERY = """
query Title($id: ID!) {
  title(id: $id) {
    id
    titleText { text }
    originalTitleText { text }
    titleType { id text }
    releaseYear { year endYear }
    releaseDate { day month year }
    runtime { seconds }
    ratingsSummary { aggregateRating voteCount }
    plot { plotText { plainText } }
    genres { genres { text } }
    # 250 et pas 3 : la locale fr ne renvoie que les 3 premiers pays, souvent
    # tous « tout public » (ex. Pride & Prejudice : AR/AU/BE sans GB:PG), et
    # la barrière Enfant passait alors sous 13 ans. Avec 50, max() des âges
    # voyait les certifications strictes (GB:PG, US:TV-PG, ...) MAIS la liste
    # est triée ALPHABÉTIQUEMENT PAR PAYS : à 50 entrées, « US » (fin de
    # l'alphabet) était TRONQUÉ pour les titres très classés — preuve réelle
    # du 2026-12-17 : Death Note s'arrêtait à GB:15 (US:TV-MA absent → le
    # marché primaire FR:12 le laissait passer à 12 ans) et Star Wars à
    # PT:M/12 (US:PG absent → FR:Tous publics → 0). Avec 250, la fiche est
    # complète : Death Note = US:TV-MA → 18, Star Wars = US:PG → 13.
    certificates(first: 250) { edges { node { rating country { id } } } }
    primaryImage { url width height }
    images(first: 12) { edges { node { url width height caption { plainText } } } }
    primaryVideos(first: 1) {
      edges { node { id name { value } playbackURLs { url videoMimeType videoDefinition } } }
    }
    credits(first: 40) {
      edges {
        node {
          name { id nameText { text } primaryImage { url } }
          category { id text }
          ... on Cast { characters { name } }
        }
      }
    }
  }
}
"""

SEASONS_QUERY = """
query Seasons($id: ID!) {
  title(id: $id) {
    episodes { displayableSeasons(first: 60) { edges { node { text } } } }
  }
}
"""

EPISODES_QUERY = """
query Episodes($id: ID!, $season: String!, $first: Int!) {
  title(id: $id) {
    episodes {
      episodes(first: $first, filter: {includeSeasons: [$season]}) {
        edges {
          node {
            id
            titleText { text }
            plot { plotText { plainText } }
            primaryImage { url }
            releaseDate { day month year }
            ratingsSummary { aggregateRating }
            series { displayableEpisodeNumber { episodeNumber { text } seasonNumber { text } } }
          }
        }
      }
    }
  }
}
"""


def _kind_from_type(type_id):
    if not type_id:
        return "movie"
    type_id = str(type_id)
    if type_id in ("tvSeries", "tvMiniSeries", "tvEpisode"):
        return "series"
    return "movie"


def _card_from_chart_node(node, rank=None):
    image = (node.get("primaryImage") or {}).get("url")
    ratings = node.get("ratingsSummary") or {}
    plot = ((node.get("plot") or {}).get("plotText") or {}).get("plainText")
    genres = [g["text"] for g in ((node.get("genres") or {}).get("genres") or [])]
    runtime = (node.get("runtime") or {}).get("seconds")
    return {
        "imdb_id": node.get("id"),
        "kind": _kind_from_type((node.get("titleType") or {}).get("id")),
        "title": (node.get("titleText") or {}).get("text"),
        "original_title": (node.get("originalTitleText") or {}).get("text"),
        "year": (node.get("releaseYear") or {}).get("year"),
        "rank": rank,
        "rating": ratings.get("aggregateRating"),
        "vote_count": ratings.get("voteCount"),
        "synopsis": plot,
        "genres": genres,
        "runtime_minutes": round(runtime / 60) if runtime else None,
        "poster": poster_set(image),
        # CHANTIER TOP ENFANT v3 : classification multi-pays embarquée sur la
        # carte (barrière Enfant immédiate, plus de fetch par carte).
        "certifications": _certs_from_node(node),
    }


def advanced_kids_cards(limit=750, lang="fr", max_pages=3):
    """Pool Enfant : recherche avancée IMDb, tri par popularité (moviemeter).

    Retourne des cartes complètes (genres, certifications, note, affiches) NON
    filtrées : le verdict Enfant (certifications US:G/US:PG + preuve adulte)
    est appliqué par kids_gate.kid_pool_verdict dans imdb_extra/api_v2.

    Pagination 3 x 250 (750 titres) : les séries d'animation conformes sont
    plus rares que les films dans le top popularité — 6 séries sur les 250
    premiers titres mais 42 sur 750 (test réel du 2026-12-13). Au total sur
    750 : ~110 titres conformes, dont Toy Story 5, Monstres & Cie, Zootopie,
    Vaiana, Gravity Falls, Bluey. 0 mot-clé, 0 API tierce.
    """
    per_page = 250
    pages = max(1, min(int(max_pages or 1), 4))
    target = max(1, min(int(limit or 750), 750))
    key = "advkids:{}:{}".format(target, lang)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    out = []
    seen = set()
    after = None
    for _page in range(pages):
        data = _gql(
            ADVANCED_KIDS_QUERY,
            {"first": per_page, "after": after},
            lang=lang,
            timeout=30,
        )
        search = data.get("advancedTitleSearch") or {}
        edges = search.get("edges") or []
        for edge in edges:
            node = ((edge.get("node") or {}).get("title")) or {}
            card = _card_from_chart_node(node, rank=None)
            iid = card.get("imdb_id")
            if iid and iid not in seen:
                seen.add(iid)
                out.append(card)
                if len(out) >= target:
                    break
        info = search.get("pageInfo") or {}
        after = info.get("endCursor")
        if len(out) >= target or not info.get("hasNextPage") or not after:
            break
    _cache_set(key, out, ttl=6 * 3600)
    return out


def trending(kind="movie", limit=24, lang="fr"):
    """Classement « du moment » IMDb (popularité réelle, mise à jour quotidienne).

    Remplace le « top » French-Stream : le classement ne dépend plus d'un site
    scrapé qui change de domaine et impose ses propres choix éditoriaux.
    """
    chart = "MOST_POPULAR_TV_SHOWS" if kind == "series" else "MOST_POPULAR_MOVIES"
    # 100 : le gate Enfant fail-closed retire la moitie du pool, il faut de la
    # marge pour que les rangees renvoient >= 20 titres.
    limit = max(1, min(int(limit or 24), 100))
    key = "chart:{}:{}:{}".format(chart, limit, lang)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = _gql(CHART_QUERY, {"type": chart, "first": limit}, lang=lang)
    edges = ((data.get("chartTitles") or {}).get("edges")) or []
    out = [
        _card_from_chart_node(edge.get("node") or {}, edge.get("currentRank"))
        for edge in edges
    ]
    out = [item for item in out if item.get("imdb_id")]
    _cache_set(key, out, ttl=6 * 3600)
    return out


def search(query, limit=20, kind=None, lang="fr"):
    """Recherche par titre via l'API de suggestion IMDb.

    Choisie plutôt que mainSearch en GraphQL : testée le 2026-12-01, elle classe
    bien mieux les titres populaires. Pour « l'institut », elle renvoie en premier
    la série The Institute (tt10946316), alors que mainSearch remontait des
    courts-métrages de 1908.
    """
    query = (query or "").strip()
    if len(query) < 2:
        return []
    key = "search:{}:{}:{}".format(query.lower(), kind or "all", limit)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    url = SUGGEST_URL.format(q=urllib.parse.quote(query.lower()))
    response = requests.get(url, headers={"User-Agent": UA}, timeout=12)
    response.raise_for_status()
    payload = response.json()

    keep_types = {"movie", "tvSeries", "tvMiniSeries", "tvMovie", "short", "video"}
    results = []
    for entry in payload.get("d") or []:
        imdb_id = entry.get("id") or ""
        if not imdb_id.startswith("tt"):
            continue
        type_id = entry.get("qid") or "movie"
        if type_id not in keep_types:
            continue
        item_kind = _kind_from_type(type_id)
        if kind and item_kind != kind:
            continue
        image = (entry.get("i") or {}).get("imageUrl")
        results.append(
            {
                "imdb_id": imdb_id,
                "kind": item_kind,
                "title": entry.get("l"),
                "year": entry.get("y"),
                "subtitle": entry.get("s"),
                "type_label": entry.get("q"),
                "popularity_rank": entry.get("rank"),
                "poster": poster_set(image),
            }
        )

    # rank IMDb : plus il est petit, plus le titre est populaire.
    results.sort(key=lambda item: item.get("popularity_rank") or 10**9)
    results = results[: max(1, min(int(limit or 20), 100))]
    _cache_set(key, results, ttl=3600)
    return results


def title(imdb_id, lang="fr"):
    """Fiche canonique complète : synopsis, casting, images HD, bande-annonce."""
    imdb_id = (imdb_id or "").strip()
    if not imdb_id.startswith("tt"):
        raise ValueError("identifiant IMDb invalide")
    key = "title:{}:{}".format(imdb_id, lang)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = _gql(TITLE_QUERY, {"id": imdb_id}, lang=lang)
    raw = data.get("title")
    if not raw:
        return None

    ratings = raw.get("ratingsSummary") or {}
    runtime = (raw.get("runtime") or {}).get("seconds")
    release = raw.get("releaseDate") or {}
    release_date = None
    if release.get("year"):
        release_date = "{:04d}-{:02d}-{:02d}".format(
            release.get("year"), release.get("month") or 1, release.get("day") or 1
        )

    cast, crew = [], []
    for edge in ((raw.get("credits") or {}).get("edges")) or []:
        node = edge.get("node") or {}
        person = node.get("name") or {}
        characters = node.get("characters") or []
        entry = {
            "id": person.get("id"),
            "name": (person.get("nameText") or {}).get("text"),
            "photo": _img((person.get("primaryImage") or {}).get("url"), 300),
            "category": (node.get("category") or {}).get("text"),
            "role": characters[0].get("name") if characters else None,
        }
        (cast if entry["role"] else crew).append(entry)

    backdrops = []
    for edge in ((raw.get("images") or {}).get("edges")) or []:
        node = edge.get("node") or {}
        width = node.get("width") or 0
        height = node.get("height") or 1
        if width >= 1000 and width / height > 1.3:
            backdrops.append(_img(node.get("url"), 1920))

    trailer = None
    for edge in ((raw.get("primaryVideos") or {}).get("edges")) or []:
        node = edge.get("node") or {}
        streams = node.get("playbackURLs") or []
        hls = next((s for s in streams if s.get("videoMimeType") == "M3U8"), None)
        mp4 = next(
            (s for s in streams if s.get("videoDefinition") == "DEF_1080p"),
            next((s for s in streams if s.get("videoMimeType") == "MP4"), None),
        )
        trailer = {
            "name": (node.get("name") or {}).get("value"),
            "hls": (hls or {}).get("url"),
            "mp4": (mp4 or {}).get("url"),
        }
        break

    certificates = _certs_from_node(raw)

    out = {
        "imdb_id": raw.get("id"),
        "kind": _kind_from_type((raw.get("titleType") or {}).get("id")),
        "type_label": (raw.get("titleType") or {}).get("text"),
        "title": (raw.get("titleText") or {}).get("text"),
        "original_title": (raw.get("originalTitleText") or {}).get("text"),
        "year": (raw.get("releaseYear") or {}).get("year"),
        "end_year": (raw.get("releaseYear") or {}).get("endYear"),
        "release_date": release_date,
        "runtime_minutes": round(runtime / 60) if runtime else None,
        "rating": ratings.get("aggregateRating"),
        "vote_count": ratings.get("voteCount"),
        "synopsis": ((raw.get("plot") or {}).get("plotText") or {}).get("plainText"),
        "genres": [g["text"] for g in ((raw.get("genres") or {}).get("genres") or [])],
        "certifications": certificates,
        "poster": poster_set((raw.get("primaryImage") or {}).get("url")),
        "backdrops": backdrops[:6],
        "trailer": trailer,
        "cast": cast[:20],
        "crew": crew[:10],
    }
    _cache_set(key, out, ttl=24 * 3600)
    return out


def seasons(imdb_id, lang="fr"):
    """Numéros de saisons d'une série, tels que publiés par IMDb."""
    key = "seasons:{}".format(imdb_id)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = _gql(SEASONS_QUERY, {"id": imdb_id}, lang=lang)
    episodes = ((data.get("title") or {}).get("episodes")) or {}
    edges = ((episodes.get("displayableSeasons") or {}).get("edges")) or []
    out = []
    for edge in edges:
        text = ((edge.get("node") or {}).get("text") or "").strip()
        if text.isdigit():
            out.append(int(text))
    out = sorted(set(out))
    _cache_set(key, out, ttl=24 * 3600)
    return out


def episodes(imdb_id, season, limit=60, lang="fr"):
    """Épisodes d'une saison, avec titre FR, synopsis FR et image."""
    season = str(season)
    key = "eps:{}:{}:{}".format(imdb_id, season, lang)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = _gql(
        EPISODES_QUERY,
        {"id": imdb_id, "season": season, "first": max(1, min(int(limit or 60), 100))},
        lang=lang,
    )
    container = ((data.get("title") or {}).get("episodes")) or {}
    edges = ((container.get("episodes") or {}).get("edges")) or []

    out = []
    for index, edge in enumerate(edges, start=1):
        node = edge.get("node") or {}
        numbers = ((node.get("series") or {}).get("displayableEpisodeNumber")) or {}
        number_text = ((numbers.get("episodeNumber") or {}).get("text")) or ""
        release = node.get("releaseDate") or {}
        air_date = None
        if release.get("year"):
            air_date = "{:04d}-{:02d}-{:02d}".format(
                release.get("year"), release.get("month") or 1, release.get("day") or 1
            )
        out.append(
            {
                "imdb_id": node.get("id"),
                "episode": int(number_text) if number_text.isdigit() else index,
                "season": int(season) if season.isdigit() else season,
                "title": (node.get("titleText") or {}).get("text"),
                "synopsis": (
                    (node.get("plot") or {}).get("plotText") or {}
                ).get("plainText"),
                "still": _img((node.get("primaryImage") or {}).get("url"), 780),
                "air_date": air_date,
                "rating": (node.get("ratingsSummary") or {}).get("aggregateRating"),
            }
        )

    out.sort(key=lambda item: item["episode"])
    _cache_set(key, out, ttl=12 * 3600)
    return out
