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

from . import imdb_core, kids_gate, kids_sources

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
    # P1-10 (mission Phase 2.1, 20/12) : les rangées « Films du moment » /
    # « Séries du moment » de la PWA demandent trending_movies /
    # trending_series — absents de cette table, l'API répondait
    # « classement inconnu » (400) et les rangées tombaient à 0 (mesuré
    # réel). Probe 19/12 : les types MOVIEMETER_* sont rejetés par
    # caching.graphql.imdb.com (400) — « du moment » = most popular IMDb.
    "trending_movies": "MOST_POPULAR_MOVIES",
    "trending_series": "MOST_POPULAR_TV_SHOWS",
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
    # CHANTIER 2 : sections thematiques par filmographie officielle verifiee.
    if name in kids_sources.SECTIONS:
        cache_key = "kids_official:{}:{}:{}:{}".format(name, limit, lang, max_age)
        cached = imdb_core._cache_get(cache_key)
        if cached is not None:
            return cached
        out = _kids_official_cards(name, lang=lang, max_age=max_age)[: 2 * max(1, int(limit or 40))]
        imdb_core._cache_set(cache_key, out, ttl=2 * 3600)
        return out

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

# ---------------------------------------------------------------------------
# CHANTIER 2 (QA 2026-12-17) — sections thematiques OFFICIELLES et
# « Les mieux notes » Enfant.
#
# 1. kids_sources.SECTIONS (Pixar / Disney / Cartoons) : filmographies
#    canoniques dont CHAQUE identifiant IMDb a ete resolu puis confirme par
#    tools/build_kids_lists.py. Au rendu, un identifiant qui ne correspond
#    plus au fragment attendu (fiche deplacee, fusion IMDb) est AUTO-REJETE :
#    jamais un faux titre a l'ecran.
#
# 2. kid_top_chart(kind, ...) : « Les mieux notes » d'un profil Enfant. Le
#    classement TOP_RATED_* general n'est PAS un contenu Enfant (preuve du
#    2026-12-17 : Death Note, Star Wars, documentaires Planet Earth dedans).
#    La rangee vient du pool Enfant certifie (Animation/Family +
#    certifications + CSM), trie par NOTE IMDb decroissante, avec le verdict
#    strict title_allowed en plus de kid_pool_verdict (le plus strict des
#    deux gagne). Pour les 12 ans et moins, les documentaires en sont
#    exclus : la rangee « Les mieux notes » d'un jeune enfant est du
#    CONTENU ENFANT, pas du tout-public.
# ---------------------------------------------------------------------------

_OFFICIAL_FIELDS = """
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
  certificates(first: 250) { edges { node { rating country { id } } } }
"""


def _kids_official_cards(name, lang="fr", max_age=None):
    """Cartes d'une section officielle (kids_sources), verdict Enfant complet."""
    from . import csm

    entries = kids_sources.SECTIONS.get(name) or []
    out = []
    for i in range(0, len(entries), 20):
        chunk = entries[i:i + 20]
        parts = [
            't{index}: title(id: "{imdb_id}") {{{fields}}}'.format(
                index=index, imdb_id=iid, fields=_OFFICIAL_FIELDS
            )
            for index, (iid, _frag) in enumerate(chunk)
        ]
        q = "query Batch {\n" + "\n".join(parts) + "\n}"
        try:
            data = imdb_core._gql(q, {}, lang=lang, timeout=20)
        except Exception:
            log.exception("section officielle %s : GraphQL en echec", name)
            continue
        for index, (iid, frag) in enumerate(chunk):
            raw = data.get("t{}".format(index)) or {}
            card = _official_card(raw, frag)
            if card is None:
                continue
            # Un seul re-essai : IMDb repond parfois avec des certifications
            # tronquees (cache GraphQL partiel) — un verdict rejete alors qu'il
            # n'y a AUCUNE certification US est suspect, on re-demande la fiche.
            if not _official_verdict(card, max_age) and not kids_gate.us_certifications(card):
                try:
                    retry = imdb_core._gql(
                        'query R {{ title(id: "{iid}") {{{fields}}} }}'.format(
                            iid=iid, fields=_OFFICIAL_FIELDS
                        ),
                        {},
                        lang=lang,
                        timeout=20,
                    ).get("title") or {}
                    card = _official_card(retry, frag)
                    if card is None:
                        continue
                except Exception:
                    pass
            if not _official_verdict(card, max_age):
                continue
            out.append(card)
    csm.csm_ages_for(out, max_titles=12)
    out = [c for c in out if not kids_gate.csm_verdict(c, max_age)]
    out.sort(key=lambda c: (c.get("rating") or 0), reverse=True)
    log.info("[kids-official] %s : %d titres retenus (max_age=%s)", name, len(out), max_age)
    return out


def _official_card(raw, frag):
    """Carte d'une fiche officielle, AUTO-REJETEE si le titre ne recoupe pas."""
    if not raw or not raw.get("id"):
        return None
    title = ((raw.get("titleText") or {}).get("text") or "")
    original = ((raw.get("originalTitleText") or {}).get("text") or "")
    if frag not in title.lower() and frag not in original.lower():
        log.info("[kids-official] identifiant deplace : %s -> %r", raw.get("id"), title)
        return None
    card = imdb_core._card_from_chart_node(raw, rank=None)
    if not card.get("poster") or not (card.get("poster") or {}).get("card"):
        return None
    type_id = (raw.get("titleType") or {}).get("id") or ""
    card["kind"] = imdb_core._kind_from_type(type_id)
    return card


def _official_verdict(card, max_age):
    """Verdict Enfant d'une carte officielle (section franchise).

    Les sections Pixar/Disney/Cartoons sont des FILMOGRAPHIES CURATÉES : la
    liste elle-même est la barrière primaire (chaque identifiant a été
    résolu et confirmé par tools/build_kids_lists.py). Le verdict applique
    la directive du pool (« certificates=US:G,US:PG » + équivalents TV,
    PG-13/TV-14/R rejetés) + le genre enfant + Common Sense Media (le plus
    strict gagne). PAS de title_allowed strict : les PG (13) sont le coeur
    de ces franchises (Cars, Ratatouille, Coco...) et la mission exige
    >= 15 titres par section sur un profil de 12 ans.
    """
    if not card.get("imdb_id"):
        return False
    if not kids_gate.card_is_kid_genre(card):
        return False
    if not kids_gate.kid_pool_verdict(card, max_age):
        return False
    return True


def kid_top_chart(kind, limit=40, lang="fr", max_age=12):
    """« Les mieux notes » d'un profil Enfant : pool Enfant certifie trie par
    note IMDb decroissante, verdict strict, documentaires exclus pour <= 12 ans.

    kind : 'movie' ou 'series'.
    """
    from . import csm

    kind_filter = "movie" if kind == "movie" else "series"
    cache_key = "kids_top:{}:{}:{}:{}".format(kind_filter, limit, lang, max_age)
    cached = imdb_core._cache_get(cache_key)
    if cached is not None:
        return cached

    # Le verdict strict title_allowed retire les PG (13) d'un profil 12 ans :
    # il faut donc scanner le pool EN PROFONDEUR pour retrouver assez de
    # titres tout public (G/TV-Y/TV-G/TV-Y7) — le pool demande 3x plus de
    # cartes que la rangee finale.
    cards = _kids_popular_pool(limit=max(60, 3 * int(limit or 40)), lang=lang,
                               kind_filter=kind_filter, max_age=max_age)
    out = []
    for card in cards:
        if not kids_gate.title_allowed(card, max_age):
            continue
        if max_age is not None and max_age <= 12:
            genres = {str(g).strip().lower() for g in card.get("genres") or []}
            if "documentaire" in genres or "documentary" in genres:
                continue
        out.append(card)
    csm.csm_ages_for(out, max_titles=12)
    out = [c for c in out if not kids_gate.csm_verdict(c, max_age)]
    out.sort(key=lambda c: (c.get("rating") or 0), reverse=True)
    out = out[: 2 * max(1, int(limit or 40))]
    imdb_core._cache_set(cache_key, out, ttl=2 * 3600)
    log.info("[kids-top] %s max_age=%s : %d titres", kind_filter, max_age, len(out))
    return out
