"""
Complements du noyau IMDb : enrichissement en lot et classements.

Pourquoi ce module existe
-------------------------
L'API de suggestion IMDb (utilisee par imdb_core.search) est excellente pour le
classement par pertinence, mais elle ne renvoie que titre, annee, affiche et
type. Resultat visible dans l'application : les cartes de recherche n'avaient ni
note IMDb, ni genres, ni synopsis, alors que les cartes de l'accueil (issues des
classements GraphQL) les avaient. La face arriere de la carte retournable etait
donc presque vide.

On complete donc chaque resultat de recherche par une seule requete GraphQL a
alias (t0, t1, t2...), ce qui evite N appels reseau.

Teste le 2026-12-01 : l'endpoint caching.graphql.imdb.com accepte les requetes a
alias multiples sans entitlement particulier.

Rangees Enfant
--------------
Trois rangees supplementaires, basees sur la recherche IMDb et filtrrees
automatiquement par la barriere Enfant de api_v2.py :

  kids_animation  : films et series animes (tous ages, hors adultes)
  kids_pixar      : univers Pixar / Disney Animation (IMDb keyword search)
  kids_cartoons   : cartoons classiques et recents

Ces rangees appellent chart() avec un nom special -> _kids_chart() qui utilise
imdb_core.search() sur des mots-cles selectionnes.
"""

import logging

from . import imdb_core, kids_gate

log = logging.getLogger("netfly.imdb.extra")

# Champs ramenes pour chaque titre enrichi. Volontairement court : on ne veut
# que ce qui manque a une carte, pas la fiche complete.
_CARD_FIELDS = """
  id
  titleText { text }
  originalTitleText { text }
  titleType { id }
  releaseYear { year }
  runtime { seconds }
  ratingsSummary { aggregateRating voteCount }
  plot { plotText { plainText } }
  genres { genres { text } }
  primaryImage { url }
"""

_MAX_BATCH = 20


def _build_batch_query(imdb_ids):
    parts = []
    for index, imdb_id in enumerate(imdb_ids):
        parts.append(
            't{index}: title(id: "{imdb_id}") {{{fields}}}'.format(
                index=index, imdb_id=imdb_id, fields=_CARD_FIELDS
            )
        )
    return "query Batch {\n" + "\n".join(parts) + "\n}"


def enrich_cards(cards, lang="fr"):
    """Complete une liste de cartes avec note, genres, synopsis et duree.

    Les cartes sont modifiees en place et renvoyees. En cas d'echec reseau, les
    cartes d'origine sont renvoyees telles quelles : une recherche sans note
    reste preferable a une recherche en erreur.
    """
    cards = [card for card in cards or [] if card.get("imdb_id")]
    if not cards:
        return cards

    todo = [card for card in cards[:_MAX_BATCH] if card.get("rating") is None]
    if not todo:
        return cards

    ids = [card["imdb_id"] for card in todo]
    cache_key = "enrich:{}:{}".format(lang, ",".join(ids))
    cached = imdb_core._cache_get(cache_key)

    if cached is None:
        try:
            cached = imdb_core._gql(_build_batch_query(ids), {}, lang=lang, timeout=18)
            imdb_core._cache_set(cache_key, cached, ttl=6 * 3600)
        except Exception:
            log.exception("enrichissement IMDb en echec")
            return cards

    by_id = {}
    for value in (cached or {}).values():
        if isinstance(value, dict) and value.get("id"):
            by_id[value["id"]] = value

    for card in todo:
        raw = by_id.get(card["imdb_id"])
        if not raw:
            continue
        ratings = raw.get("ratingsSummary") or {}
        runtime = (raw.get("runtime") or {}).get("seconds")
        genres = [g["text"] for g in ((raw.get("genres") or {}).get("genres") or [])]
        plot = ((raw.get("plot") or {}).get("plotText") or {}).get("plainText")

        if ratings.get("aggregateRating") is not None:
            card["rating"] = ratings.get("aggregateRating")
            card["vote_count"] = ratings.get("voteCount")
        if genres:
            card["genres"] = genres
        if plot:
            card["synopsis"] = plot
        if runtime:
            card["runtime_minutes"] = round(runtime / 60)
        if not card.get("year"):
            card["year"] = (raw.get("releaseYear") or {}).get("year")
        if not card.get("original_title"):
            card["original_title"] = (raw.get("originalTitleText") or {}).get("text")

        # L'affiche de la suggestion est parfois absente ou minuscule :
        # celle de GraphQL est la version officielle pleine resolution.
        image = (raw.get("primaryImage") or {}).get("url")
        if image and not (card.get("poster") or {}).get("card"):
            card["poster"] = imdb_core.poster_set(image)

        type_id = (raw.get("titleType") or {}).get("id")
        if type_id:
            card["kind"] = imdb_core._kind_from_type(type_id)

    return cards


# ---------------------------------------------------------------------------
# Classements : la page Explorateur ne doit plus dependre d'un site scrape.
# ---------------------------------------------------------------------------

# Classements IMDb natifs (chartTitles GraphQL).
CHARTS = {
    "popular_movies": "MOST_POPULAR_MOVIES",
    "popular_series": "MOST_POPULAR_TV_SHOWS",
    "top_movies": "TOP_RATED_MOVIES",
    "top_series": "TOP_RATED_TV_SHOWS",
}

# Rangees Enfant : basees sur des recherches IMDb ciblees, pas sur un chartType.
# Toujours filtrees par la barriere Enfant dans api_v2._kids_filter.
KIDS_CHARTS = {
    # L'API suggestion IMDb renvoie ~7 titres exploitables PAR mot-clé :
    # il faut 8-10 mots-clés par rangée pour tenir >= 20 titres après la
    # barrière Enfant fail-closed (ticket test Android #5/#7).
    "kids_animation": [
        "cartoon", "animation kids", "animated movie", "cartoon network",
        "animated series children", "anime family", "kids cartoon movie",
        "animated comedy family", "classic cartoon", "animation adventure",
    ],
    "kids_pixar": [
        "pixar", "disney animated", "dreamworks animated", "pixar movie",
        "disney pixar", "dreamworks movie", "animated disney film",
        "illumination movie", "despicable me", "kung fu panda",
        # CHANTIER 7 : pool a 51 titres, gate Enfant -> 12 titres seulement.
        # Les classiques Pixar/animation studio, ~7 titres par mot-cle.
        "toy story", "finding nemo", "the incredibles", "wall-e",
        "monsters inc", "cars disney pixar",
    ],
    "kids_cartoons": [
        "cartoon series kids", "animated series children", "kids tv animation",
        "saturday morning cartoon", "cartoon for children", "animated kids show",
        "preschool series", "spongebob", "gumball", "nickelodeon cartoon",
        # CHANTIER 7 : pool a 67 titres, gate Enfant -> 17 titres seulement.
        "looney tunes", "tom and jerry", "peppa pig", "paw patrol",
        "teen titans go", "flintstones",
    ],
    # CHANTIER 5 : rangee Disney dedicate, demandee pour que l'accueil d'un
    # profil Enfant ne soit jamais vide. Mots-cles classiques Disney
    # (classiques + Renaissance + modernes) ; filtre Enfant applique par
    # api_v2.py comme pour les autres rangees kids_*.
    "kids_disney": [
        "walt disney classic", "disney renaissance", "disney animation movie",
        "disney movie", "disney princess", "mickey mouse", "donald duck",
        "disney channel movie", "disney animated classic", "frozen disney",
    ],
}

# Catalogue complet (pour le message d'erreur).
ALL_CHARTS = set(CHARTS) | set(KIDS_CHARTS)


def _kids_chart(queries, limit=40, lang="fr"):
    """Recherche IMDb multi-mots-cles, completee par les titres
    Animation/Family des classements populaires, dedupliquee et triee par
    popularite. La barriere Enfant (certifications + fail-closed) est
    appliquee ensuite par api_v2._kids_filter."""
    seen = set()
    out = []

    def push(cards):
        for card in cards:
            iid = card.get("imdb_id")
            if not iid or iid in seen:
                continue
            seen.add(iid)
            out.append(card)

    for q in queries:
        try:
            # ~7 titres exploitables par mot-cle (plafond de l'API suggestion
            # IMDb) : d'ou les listes longues de KIDS_CHARTS.
            cards = imdb_core.search(q, limit=max(limit, 60), lang=lang)
        except Exception:
            log.exception("kids chart search echec pour %r", q)
            continue
        push(enrich_cards(cards, lang=lang))
        if len(out) >= 2 * limit:
            break

    # Complement volume : les titres Animation/Family du « most popular ».
    # Les cartes portent deja leurs genres — aucun appel supplementaire.
    if len(out) < 2 * limit:
        for kind in ("movie", "series"):
            try:
                cards = imdb_core.trending(kind, limit=100, lang=lang)
            except Exception:
                continue
            push([c for c in cards if kids_gate.card_is_kid_genre(c)])
            if len(out) >= 2 * limit:
                break

    out.sort(key=lambda c: -(c.get("rating") or 0))
    return out[:limit]


def chart(name, limit=40, lang="fr"):
    """Classement IMDb nomme. Leve ValueError si le nom est inconnu."""
    # Rangees Enfant.
    if name in KIDS_CHARTS:
        cache_key = "kids_chart:{}:{}:{}".format(name, limit, lang)
        cached = imdb_core._cache_get(cache_key)
        if cached is not None:
            return cached
        out = _kids_chart(KIDS_CHARTS[name], limit=limit, lang=lang)
        imdb_core._cache_set(cache_key, out, ttl=6 * 3600)
        return out

    # Classements IMDb natifs.
    chart_type = CHARTS.get(name)
    if not chart_type:
        raise ValueError("classement inconnu")

    limit = max(1, min(int(limit or 40), 100))
    cache_key = "chartx:{}:{}:{}".format(chart_type, limit, lang)
    cached = imdb_core._cache_get(cache_key)
    if cached is not None:
        return cached

    data = imdb_core._gql(
        imdb_core.CHART_QUERY, {"type": chart_type, "first": limit}, lang=lang
    )
    edges = ((data.get("chartTitles") or {}).get("edges")) or []
    out = [
        imdb_core._card_from_chart_node(edge.get("node") or {}, edge.get("currentRank"))
        for edge in edges
    ]
    out = [item for item in out if item.get("imdb_id")]
    imdb_core._cache_set(cache_key, out, ttl=6 * 3600)
    return out
