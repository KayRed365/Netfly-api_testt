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

Rangees Enfant (CHANTIER TOP ENFANT v3, 2026-12-13)
---------------------------------------------------
Les rangees Enfant ne sont PLUS des recherches par mots-cles : l'ancienne
approche (kids_pixar = "pixar", "toy story", "spongebob"... via l'API de
suggestion) ramenait des films de 1993, des parodies et des courts obscurs dans
le profil Enfant, avec un tri incohérent.

Nouvelle base, uniquement notre systeme de requetes IMDb existant :
  - imdb_core.advanced_kids_cards() : recherche avancee IMDb (advancedTitle-
    Search) triee par POPULARITE ASC — le « moviemeter » du site — filtree sur
    les genres Animation (16) + Family (10751) ;
  - certifications US:G / US:PG (+ equivalents TV-Y/TV-G/TV-Y7/TV-Y7-FV/TV-PG)
    appliquees par kids_gate.kid_pool_verdict : fail-closed, aucune API tierce,
    aucun mot-cle. Toy Story, Monstres & Cie, Zootopie... remontent par leur
    popularite reelle ; South Park, L'Attaque des Titans et les animes TV-MA
    sont rejetes par leur classification.

Repartition des rangees (labels inchanges cote PWA) :
  kids_animation : films + series (pool complet)
  kids_pixar     : films d'animation populaires
  kids_cartoons  : series d'animation populaires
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

# Rangees Enfant : pool par recherche avancee IMDb (popularite + Animation/
# Family + certifications US:G/US:PG via kids_gate.kid_pool_verdict).
# La valeur filtre le pool par type : "all" (films + series), "movie", "series".
KIDS_CHARTS = {
    "kids_animation": "all",
    "kids_pixar": "movie",
    "kids_cartoons": "series",
    "kids_disney": "all",
}

# Profondeur du pool brut : 3 x 250 titres de la recherche avancee -> ~110
# titres conformes apres le verdict certifications (test reel du 2026-12-13 :
# ~90 films + 42 series), soit de tres loin les >= 20 titres exiges pour
# chaque rangee. Les series conformes ne deviennent assez nombreuses qu'a
# partir de la 2e page — d'ou la pagination.
_KIDS_POOL_SIZE = 750

# Catalogue complet (pour le message d'erreur).
ALL_CHARTS = set(CHARTS) | set(KIDS_CHARTS)


def _kids_popular_pool(limit=40, lang="fr", kind_filter="all", max_age=None):
    """Pool Enfant : recherche avancee IMDb triee par popularite (moviemeter),
    filtree genres Animation/Family + certifications US:G/US:PG (via
    kids_gate.kid_pool_verdict, fail-closed sur la classification US).

    Aucune recherche par mots-cles, aucune API tierce, aucune fiche complete a
    re-telecharger : les cartes portent deja genres + certifications + affiches.
    """
    cards = imdb_core.advanced_kids_cards(limit=_KIDS_POOL_SIZE, lang=lang)
    out = []
    seen = set()
    target = 2 * max(1, int(limit or 40))
    for card in cards:
        iid = card.get("imdb_id")
        if not iid or iid in seen:
            continue
        if kind_filter in ("movie", "series") and card.get("kind") != kind_filter:
            continue
        # Verdict certifications : US:G/US:PG (+ TV) requis, preuve adulte et
        # codes US au-dessus du plafond rejects, fail-closed sans classification.
        if not kids_gate.kid_pool_verdict(card, max_age):
            continue
        if not (card.get("poster") or {}).get("card"):
            continue
        # Garde-fou genre : la requete garantit deja Animation/Family, on
        # re-verifie par securite (defense en profondeur).
        if not kids_gate.card_is_kid_genre(card):
            continue
        seen.add(iid)
        out.append(card)
        if len(out) >= target:
            break
    return out


def chart(name, limit=40, lang="fr", max_age=None):
    """Classement IMDb nomme. Leve ValueError si le nom est inconnu.

    Les rangees Enfant (kids_*) servent le pool popularite/certifications ;
    max_age n'influence que la borne 7 ans (G obligatoire en dessous).
    """
    # Rangees Enfant.
    if name in KIDS_CHARTS:
        kind_filter = KIDS_CHARTS[name]
        cache_key = "kids_chart:{}:{}:{}:{}".format(name, limit, lang, max_age)
        cached = imdb_core._cache_get(cache_key)
        if cached is not None:
            return cached
        out = _kids_popular_pool(limit=limit, lang=lang, kind_filter=kind_filter, max_age=max_age)
        imdb_core._cache_set(cache_key, out, ttl=2 * 3600)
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
