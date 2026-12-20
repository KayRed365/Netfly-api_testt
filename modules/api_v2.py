"""
API v2 de Netfly : le catalogue part d'IMDb, les sites scrapes ne sont plus que
des fournisseurs de liens.

Tous les endpoints exigent X-API-Key (comme la v1). Aucune reponse ne contient
d'ID IMDb ni d'URL de site source : uniquement des jetons Netfly (nf_...).

  GET /v2/trending?kind=movie|series&limit=24
  GET /v2/charts?name=popular_movies|popular_series|top_movies|top_series
                       |kids_animation|kids_pixar|kids_cartoons|kids_disney
  GET /v2/search?q=...&kind=movie|series
  GET /v2/suggestions                (mots-cles chauds, avec niveau ultra/hot)
  GET /v2/title/<id>
  GET /v2/title/<id>/seasons
  GET /v2/title/<id>/season/<n>
  GET /v2/title/<id>/season/<n>/sources   (lecteurs par episode)
  GET /v2/title/<id>/sources
  GET /v2/play/<jeton>

Profil Enfant (trending, charts, search) : parametres kids=1 et max_age=N.
Le filtre est applique COTE SERVEUR : un titre au-dessus de l'age ne quitte
jamais l'API, son affiche ne descend donc pas au navigateur. Voir kids_gate.py.

CHANTIER TOP ENFANT v3 (2026-12-13) : les rangees kids_* sont construites par
la recherche avancee IMDb (tri popularite « moviemeter », genres Animation (16)
+ Family (10751)) avec le filtre de certification « certificates=US:G,US:PG »
(+ equivalents TV) — plus aucune recherche par mots-cles (les films de 1993 et
les parodies ne peuvent plus passer) et aucune API tierce. Les cartes portent
leurs certifications : le verdict est immediat, sans requete par carte.
La barriere stricte (PG -> 13, CHANTIER 5) reste appliquee aux rangees
generales (trending/search) ; uniquement les rangees kids_* acceptent PG/TV-PG
jusqu'a 12 ans, conformement a la directive certificats.

Sources : Onyx (flux extraits Uqload, Vidzy... en HLS/MP4 directs, comme le
Netfly Player autonome) en premier, French-Stream en complement.

Parametre commun optionnel : lang=fr|en|es|de|it (defaut fr).
"""

import datetime
import hmac
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, jsonify, request

from . import csm, imdb_core, imdb_extra, kids_gate, source_link, sources_fs, sources_onyx, translate, tvmaze

log = logging.getLogger("netfly.v2")
bp = Blueprint("v2", __name__, url_prefix="/v2")
_POOL = ThreadPoolExecutor(max_workers=6)
# Pool dedie au controle de classification Enfant : evite de saturer _POOL,
# deja utilise par les sources.
_KIDS_POOL = ThreadPoolExecutor(max_workers=8)

_JUNK_TYPES = {"short", "video", "videoGame", "musicVideo", "tvSpecial"}
_LANGS = {"fr", "en", "es", "de", "it"}

# Fournisseur « paresseux » : l'extraction Onyx d'un episode n'est faite qu'au
# moment du clic (une extraction par episode de toute une saison serait trop lente).
_LAZY = "onyx-lazy"


@bp.before_request
def _auth():
    if request.method == "OPTIONS":
        return None
    expected = os.environ.get("API_KEY", "")
    given = request.headers.get("X-API-Key") or request.args.get("key") or ""
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        return jsonify({"error": "unauthorized"}), 401
    return None


def _lang():
    lang = (request.args.get("lang") or "fr").lower()[:2]
    return lang if lang in _LANGS else "fr"


def _kind_arg():
    kind = (request.args.get("kind") or "").lower()
    return kind if kind in ("movie", "series") else None


def _cached(response, seconds):
    response.headers["Cache-Control"] = "public, max-age={}".format(seconds)
    return response


def _private(response):
    """Reponse filtree par profil : jamais en cache partage."""
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "*"
    return response


def _title_or_404(token):
    ref = source_link.resolve_title(token)
    if not ref:
        return None, (jsonify({"error": "titre introuvable"}), 404)
    return ref, None


def _limit(default):
    try:
        return int(request.args.get("limit", default))
    except ValueError:
        return default


def _kids_filter(cards, max_age, kid_pool=False):
    """Applique la barriere Enfant a une liste de cartes brutes (avec imdb_id).

    1. Garde-fou par genre (immediat).
    2. Classification :
       - CHANTIER TOP ENFANT v3 : les cartes portent desormais leurs
         certifications (chartTitles et advancedTitleSearch les renvoient) —
         verdict immediat, SANS requete par carte. Sur les rangees kids_*,
         `kid_pool_verdict` applique le filtre « certificates=US:G,US:PG »
         (+ equivalents TV) avec fail-closed ; sur les rangees generales
         (trending/search), `title_allowed` garde la barriere stricte
         (PG -> 13, CHANTIER 5).
       - Carte sans certification : fiche complete lue en parallele (cache
         24 h cote imdb_core). Fail-ouverts TOLERANTS inchanges (CHANTIER 7),
         limites aux cartes de genre enfant.

    `kid_pool=True` est reserve aux rangees kids_*.
    """
    if max_age is None:
        return cards
    cards = kids_gate.filter_cards_by_genre(cards, max_age)

    def allowed(card):
        imdb_id = card.get("imdb_id")
        if not imdb_id:
            return False
        kid_genre = kids_gate.card_is_kid_genre(card)
        # Fast path : la carte porte deja ses certifications.
        if card.get("certifications"):
            if kid_pool:
                return kids_gate.kid_pool_verdict(card, max_age)
            return kids_gate.title_allowed(card, max_age)
        try:
            details = imdb_core.title(imdb_id)
        except Exception:
            details = None
        if not details:
            # CHANTIER 3 (recadrage 17/12) : le fail-open tolerant est RESERVE
            # aux pools Enfant curates (kid_pool=True : rangees kids_*, pools
            # trending/search deja tries Animation/Family). Sur les rangees
            # GENERALES (top_movies, top_series, popular_*), il est FAIL-CLOSED :
            # la preuve du 17/12 — /v2/charts?name=top_series&kids=1&max_age=12
            # renvoyait « Death Note » (genre Animation) parce que la lecture de
            # sa fiche avait echoue et que ce fail-open l'admettait.
            return bool(kid_pool and kid_genre)
        if not (details.get("certifications") or []) and kid_pool and kid_genre:
            return True
        return kids_gate.title_allowed(details, max_age)

    verdicts = list(_KIDS_POOL.map(allowed, cards))
    kept = [c for c, ok in zip(cards, verdicts) if ok]
    # CHANTIER 2 — source indépendante Common Sense Media, le plus strict
    # gagne : une carte dont l'âge CSM dépasse le profil est retirée même si
    # la classification IMDb la laissait passer (fiche partielle, marché
    # exotique...). Budget borné (csm_ages_for) : au plus 12 fiches CSM par
    # construction de rangee, resultats caches 7 j / 2 j.
    if kept:
        csm.csm_ages_for(kept, max_titles=6)
        kept = [c for c in kept if not kids_gate.csm_verdict(c, max_age)]
    return kept


def _respond_list(payload_key, value, cards, ttl, max_age):
    items = source_link.remember_titles(cards)
    body = {payload_key: value, "count": len(items), "items": items}
    if max_age is not None:
        body["kids"] = True
        body["max_age"] = max_age
        return _private(jsonify(body))
    return _cached(jsonify(body), ttl)


def _onyx_link(source):
    """Source Onyx extraite -> entree publique (jeton, sans URL)."""
    return {
        "id": source_link.source_token(source["url"], "onyx:" + source.get("type", "embed")),
        "provider": source.get("provider") or "onyx",
        "hoster": source.get("hoster"),
        "lang": source.get("lang"),
        "quality": source.get("quality"),
        "type": source.get("type"),
        "direct": source.get("type") in ("hls", "mp4"),
    }


@bp.get("/trending")
def trending():
    kind = _kind_arg() or "movie"
    max_age = kids_gate.wants_kids_gate()
    try:
        # En mode Enfant on demande encore plus large : le filtre certifié
        # fail-closed en retire beaucoup (sans ça le catalogue Enfant est vide,
        # 1 film / 4 séries — ticket test Android #7).
        cards = imdb_core.trending(kind, limit=100 if max_age is not None else _limit(50))
    except Exception:
        log.exception("trending IMDb en echec")
        return jsonify({"error": "classement indisponible"}), 502
    if max_age is not None:
        # Profil Enfant : ne garder que les genres Animation/Family AVANT le
        # gate — le « most popular » est majoritairement PG-13/TV-14.
        cards = [c for c in cards if kids_gate.card_is_kid_genre(c)]
        # CHANTIER 7 : 6-7 titres Animation/Family sur 100 au « most popular »
        # ne rempliront jamais une rangee >= 20 apres le gate. On complete le
        # pool par les rangees Enfant (recherche avancee IMDb : popularite +
        # certifications US:G/US:PG), deja construites et cachees cote imdb_extra.
        if len(cards) < 60:
            seen = {c.get("imdb_id") for c in cards if c.get("imdb_id")}
            for row in imdb_extra.KIDS_CHARTS:
                try:
                    extra = imdb_extra.chart(row, limit=100)
                except Exception:
                    log.exception("pool Enfant %r indisponible pour trending", row)
                    continue
                for c in extra:
                    iid = c.get("imdb_id")
                    if iid and iid not in seen:
                        seen.add(iid)
                        cards.append(c)
    cards = _kids_filter(cards, max_age)[: _limit(100)]
    translate.translate_fields(cards, ["synopsis"], _lang())
    return _respond_list("kind", kind, cards, 1800, max_age)


@bp.get("/charts")
def charts():
    name = (request.args.get("name") or "popular_movies").lower()
    max_age = kids_gate.wants_kids_gate()
    is_kids_row = name in imdb_extra.KIDS_CHARTS
    # Les rangees Enfant sont toujours servies filtrees, meme sans kids=1.
    if is_kids_row and max_age is None:
        max_age = 12
    try:
        if is_kids_row:
            # CHANTIER TOP ENFANT v3 : pool par recherche avancee IMDb
            # (popularite « moviemeter » + genres Animation/Family sur 3 x 250
            # titres), filtre certifications US:G/US:PG. La profondeur brute
            # est fixe (750) : le paramètre limit du client ne doit pas pouvoir
            # rapetisser le pool, sinon les rangees kids repassent sous
            # 20 titres. Chaque rangee renvoie au plus 60 cartes (2 x limit).
            cards = imdb_extra.chart(name, limit=30, max_age=max_age)
        elif max_age is not None and name in ("trending_movies", "trending_series"):
            # P1-10 + 2.3 (mission 20/12) : « Films du moment » / « Séries
            # du moment » d'un profil Enfant. La rangée vient du classement
            # most-popular IMDb (kind pur), puis — si le filtre Enfant la
            # vide (PG -> 13, preuve adulte) — est remise au niveau depuis
            # les pools Enfant curés, avec filtre kind STRICT et
            # dédoublonnage id + titre (fin des doublons « Le Grinch » et
            # des courts-métrages/« Cartoon Network City » en Films).
            cards = imdb_extra.chart(name, limit=_limit(40))
        elif max_age is not None and max_age <= 12 and name in ("top_movies", "top_series"):
            # CHANTIER 2 (QA 2026-12-17) : « Les mieux notés » d'un profil
            # restreint n'est PAS le classement TOP_RATED general — preuve
            # réelle : Death Note (US:TV-MA), Star Wars (US:PG) et les
            # documentaires Planet Earth y figuraient devant un profil de
            # 12 ans. La rangee vient du pool Enfant certifié trié par NOTE
            # IMDb décroissante (kid_top_chart) — réservé aux profils <= 12 :
            # à 13-16 ans, le classement GÉNÉRAL reste servi (mission QA : un
            # profil de 16 ans doit retrouver Star Wars, PG = 13 <= 16, dans
            # « Les mieux notés », tandis que Death Note, US:TV-MA -> 17, y
            # reste bloqué).
            cards = imdb_extra.kid_top_chart(
                "movie" if name == "top_movies" else "series",
                limit=_limit(40), lang=_lang(), max_age=max_age,
            )
        else:
            cards = imdb_extra.chart(name, limit=_limit(40))
    except ValueError:
        return jsonify({"error": "classement inconnu", "available": sorted(imdb_extra.ALL_CHARTS)}), 400
    except Exception:
        log.exception("chart IMDb en echec")
        return jsonify({"error": "classement indisponible"}), 502
    cards = _kids_filter(cards, max_age, kid_pool=is_kids_row)
    # P1-10 + 2.3 : rangées « du moment » Enfant garanties >= 10 titres,
    # PURS (film OU série — jamais court-métrage, clip, vidéo, featurette)
    # et sans doublon (id IMDb OU titre normalisé — deux « Le Grinch »
    # adjacents = un seul film affiché).
    if max_age is not None and name in ("trending_movies", "trending_series"):
        want_kind = "movie" if name == "trending_movies" else "series"

        def _tkey(card):
            t = (card.get("title") or card.get("original_title") or "")
            t = t.lower().replace(" ", "")
            return "".join(ch for ch in t if ch.isalnum())

        seen_ids = {c.get("imdb_id") for c in cards}
        seen_titles = set()
        pure = []
        for c in cards:
            if (c.get("kind") or "") != want_kind:
                continue
            tk = _tkey(c)
            if tk in seen_titles:
                continue
            seen_titles.add(tk)
            pure.append(c)
        cards = pure
        if len(cards) < 10:
            for pool_name in ("kids_pixar", "kids_disney", "kids_animation", "kids_cartoons"):
                try:
                    extra = imdb_extra.chart(pool_name, limit=30, lang=_lang(), max_age=max_age)
                except Exception:
                    continue
                for c in extra:
                    if len(cards) >= 12:
                        break
                    if (c.get("kind") or "") != want_kind:
                        continue
                    if c.get("imdb_id") in seen_ids:
                        continue
                    tk = _tkey(c)
                    if tk in seen_titles:
                        continue
                    seen_ids.add(c.get("imdb_id"))
                    seen_titles.add(tk)
                    cards.append(c)
                if len(cards) >= 10:
                    break
    translate.translate_fields(cards[:24], ["synopsis"], _lang())
    return _respond_list("name", name, cards, 3600, max_age)


@bp.get("/suggestions")
def suggestions():
    """Mots-cles chauds pour la page Recherche (3 premiers « ultra », suite « hot »).

    BUG 4 (QA 2026-12) : en profil Enfant, les trending GENERAUX ne portent pas
    de certifications — la barriere stricte rejetait TOUTES les cartes et la
    section « Les plus chauds » restait vide (preuve reelle :
    /v2/suggestions?kids=1&max_age=12 -> []). Les mots-cles Enfant viennent
    desormais du pool Enfant certifie (charts kids_*, verdict US:G/US:PG),
    le meme mecanisme que les rangees Enfant de l'accueil.
    """
    max_age = kids_gate.wants_kids_gate()
    try:
        if max_age is not None:
            movies = imdb_extra.chart("kids_pixar", limit=12, max_age=max_age)
            series = imdb_extra.chart("kids_cartoons", limit=12, max_age=max_age)
            if len(movies) < 8:
                movies += [c for c in imdb_extra.chart("kids_disney", limit=24, max_age=max_age) if c.get("kind") == "movie"]
            if len(series) < 8:
                series += [c for c in imdb_extra.chart("kids_animation", limit=24, max_age=max_age) if c.get("kind") == "series"]
        else:
            movies = imdb_core.trending("movie", limit=12)
            series = imdb_core.trending("series", limit=12)
    except Exception:
        log.exception("suggestions en echec")
        return jsonify({"items": [], "keywords": []})
    if max_age is not None:
        # Les cartes du pool Enfant portent deja leurs certifications :
        # reaffirmation avec le verdict pool, comme les rangees kids_*.
        movies = _kids_filter(movies, max_age, kid_pool=True)
        series = _kids_filter(series, max_age, kid_pool=True)

    ranked = []
    for index, pair in enumerate(zip(movies, series)):
        for card in pair:
            ranked.append((index, card))

    keywords = []
    seen = set()
    for index, card in ranked:
        label = (card.get("title") or "").split(":")[0].strip()
        if not label or len(label) > 28 or label.lower() in seen:
            continue
        seen.add(label.lower())
        keywords.append({"label": label, "heat": "ultra" if index < 3 else "hot"})
        if len(keywords) >= 14:
            break

    body = jsonify({"items": [k["label"] for k in keywords], "keywords": keywords})
    return _private(body) if max_age is not None else _cached(body, 3600)


@bp.get("/search")
def search():
    query = (request.args.get("q") or "").strip()
    if len(query) < 2:
        return jsonify({"error": "q requis (2 caracteres minimum)"}), 400
    max_age = kids_gate.wants_kids_gate()
    try:
        cards = imdb_core.search(query, kind=_kind_arg(), limit=60)
    except Exception:
        log.exception("recherche IMDb en echec")
        return jsonify({"error": "recherche indisponible"}), 502

    cards = [c for c in cards if (c.get("type_label") or "").lower() not in _JUNK_TYPES]
    cards = [c for c in cards if (c.get("poster") or {}).get("card")]
    try:
        cards = imdb_extra.enrich_cards(cards[:50])
    except Exception:
        log.exception("enrichissement de la recherche en echec")
    cards = _kids_filter(cards, max_age)
    translate.translate_fields(cards, ["synopsis"], _lang())
    return _respond_list("query", query, cards, 600, max_age)


@bp.get("/title/<token>")
def title(token):
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        details = imdb_core.title(ref["imdb_id"])
    except Exception:
        log.exception("fiche IMDb en echec")
        return jsonify({"error": "fiche indisponible"}), 502
    if not details:
        return jsonify({"error": "titre introuvable"}), 404
    max_age = kids_gate.wants_kids_gate()
    if max_age is not None:
        # Mission P1 (regle a) : l'age CSM est consulte sur la fiche (1 seul
        # appel, cache 7 j) et porte dans la reponse : le client l'utilise
        # pour la meme decision (parite garde client / barriere serveur).
        # Fiche CSM absente ou amont indisponible -> csm_age reste absent et
        # la classification IMDb decide seule (ne bloque JAMAIS).
        try:
            age = csm.csm_age(details.get("title"), details.get("kind"), details.get("year"))
        except Exception:
            log.exception("csm fiche en echec")
            age = None
        if age is not None:
            details["csm_age"] = age
    if max_age is not None and not kids_gate.title_allowed(details, max_age):
        # Fiche interdite pour ce profil : on ne renvoie ni affiche ni synopsis.
        return _private(jsonify({"error": "contenu non adapte", "kids_blocked": True})), 403
    payload = source_link.strip_title(details)
    translate.translate_fields([payload], ["synopsis"], _lang())
    if details.get("kind") == "series":
        try:
            payload["seasons"] = imdb_core.seasons(ref["imdb_id"])
        except Exception:
            log.exception("saisons IMDb en echec")
            payload["seasons"] = []
        try:
            maze = sorted(tvmaze.episodes_by_season(ref["imdb_id"]).keys())
            payload["seasons"] = sorted(set(payload["seasons"]) | set(maze))
        except Exception:
            log.exception("saisons TVmaze en echec")
    if max_age is not None:
        return _private(jsonify(payload))
    return _cached(jsonify(payload), 3600)


@bp.get("/title/<token>/external")
def title_external(token):
    """Feature C (mission Phase 2) : identifiant IMDb d'un jeton nf_.

    Les addons Stremio (Torrentio/MediaFusion/Comet) indexent par IMDb —
    le BFF a besoin du tt… correspondant au jeton affiché. strip_title ne
    sort AUCUN identifiant externe ; cet endpoint ne renvoie QUE imdb_id +
    kind, jamais d'URL d'hébergeur.
    """
    ref, error = _title_or_404(token)
    if error:
        return error
    return _cached(jsonify({"imdb_id": ref["imdb_id"], "kind": ref.get("kind") or "movie"}), 600)


@bp.get("/title/<token>/seasons")
def seasons(token):
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        numbers = imdb_core.seasons(ref["imdb_id"])
    except Exception:
        log.exception("saisons IMDb en echec")
        return jsonify({"error": "saisons indisponibles"}), 502
    return _cached(jsonify({"seasons": numbers}), 3600)


def _mark_status(episodes):
    """Ajoute status = aired | upcoming | announced a chaque episode."""
    today = datetime.date.today().isoformat()
    for ep in episodes:
        date = ep.get("air_date")
        if not date:
            ep["status"] = "announced"
        elif date > today:
            ep["status"] = "upcoming"
        else:
            ep["status"] = "aired"
    return episodes


def _season_episodes(imdb_id, number):
    try:
        episodes = imdb_core.episodes(imdb_id, number)
    except Exception:
        log.exception("episodes IMDb en echec")
        episodes = []
    try:
        episodes = tvmaze.fill_episodes(imdb_id, number, episodes)
    except Exception:
        log.exception("repli TVmaze en echec")
    return episodes


@bp.get("/title/<token>/season/<int:number>")
def season(token, number):
    ref, error = _title_or_404(token)
    if error:
        return error
    episodes = _season_episodes(ref["imdb_id"], number)

    if not episodes:
        return _cached(
            jsonify({"season": number, "count": 0, "episodes": [], "announced": True}),
            1800,
        )

    _mark_status(episodes)
    translate.translate_fields(episodes, ["title", "synopsis"], _lang())

    return _cached(
        jsonify(
            {
                "season": number,
                "count": len(episodes),
                "episodes": source_link.strip_episodes(episodes),
            }
        ),
        3600,
    )


def _fs_episode_players(card, number):
    matches = sources_fs.match(card)
    season_url = None
    for item in matches:
        for entry in item.get("seasons") or []:
            try:
                if int(entry.get("season") or 0) == int(number):
                    season_url = entry.get("url")
                    break
            except (TypeError, ValueError):
                continue
        if season_url:
            break
    if not season_url:
        return []
    return sources_fs.episode_players(season_url)


@bp.get("/title/<token>/season/<int:number>/sources")
def season_sources(token, number):
    """Lecteurs disponibles pour chaque episode d'une saison.

    Reponse : {season, episodes: {"1": [{id, hoster, lang}], ...}, status}.
    Onyx : une entree « Netfly » par episode diffuse, extraite au clic
    (/v2/play/<jeton>). French-Stream : les lecteurs de la page saison.
    """
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        card = imdb_core.title(ref["imdb_id"])
    except Exception:
        log.exception("fiche IMDb en echec")
        return jsonify({"error": "fiche indisponible"}), 502
    if not card or card.get("kind") != "series":
        return jsonify({"season": number, "episodes": {}, "status": "not_series"})

    onyx_future = _POOL.submit(sources_onyx.find_refs, card)
    fs_future = _POOL.submit(_fs_episode_players, card, number)

    by_episode = {}
    status = {}

    try:
        refs = onyx_future.result(timeout=25)
    except Exception:
        log.exception("refs Onyx en echec")
        refs = []
    if refs:
        today = datetime.date.today().isoformat()
        for ep in _season_episodes(ref["imdb_id"], number):
            date = ep.get("air_date")
            if date and date > today:
                continue
            try:
                ep_number = int(ep.get("episode"))
            except (TypeError, ValueError):
                continue
            lazy = json.dumps({"refs": refs, "s": int(number), "e": ep_number})
            by_episode.setdefault(str(ep_number), []).append(
                {
                    "id": source_link.source_token(lazy, _LAZY),
                    "provider": "netfly",
                    "hoster": "Netfly",
                    "lang": "VF",
                    "auto": True,
                }
            )
        status["onyx"] = "matched"
    else:
        status["onyx"] = "no_match" if sources_onyx.enabled() else "disabled"

    try:
        fs_players = fs_future.result(timeout=25)
    except Exception:
        log.exception("lecteurs French-Stream en echec")
        fs_players = []
    for player in fs_players:
        by_episode.setdefault(str(player["episode"]), []).append(
            {
                "id": source_link.source_token(player["url"], player["provider"]),
                "provider": player["provider"],
                "hoster": player["hoster"],
                "lang": player["lang"],
            }
        )
    status["french-stream"] = "matched" if fs_players else "no_match"

    overall = "matched" if by_episode else "empty"
    return _cached(
        jsonify({"season": number, "episodes": by_episode, "status": overall, "providers": status}),
        600,
    )


def _fs_movie_links(card):
    matches = sources_fs.match(card)
    if not matches:
        return [], "no_match"
    best = matches[0]
    links = []
    for player in sources_fs.players(best["url"]):
        links.append(
            {
                "id": source_link.source_token(player["url"], player["provider"]),
                "provider": player["provider"],
                "hoster": player["hoster"],
                "lang": player["lang"],
                "confidence": best["confidence"],
                "type": "embed",
                "direct": False,
            }
        )
    return links, "matched"


@bp.get("/title/<token>/sources")
def sources(token):
    ref, error = _title_or_404(token)
    if error:
        return error
    try:
        card = imdb_core.title(ref["imdb_id"])
    except Exception:
        log.exception("fiche IMDb en echec")
        return jsonify({"error": "fiche indisponible"}), 502
    if not card:
        return jsonify({"error": "titre introuvable"}), 404

    status = {}
    links = []

    if card.get("kind") == "movie":
        def onyx_movie():
            refs = sources_onyx.find_refs(card)
            return refs, sources_onyx.extract(refs) if refs else []

        onyx_future = _POOL.submit(onyx_movie)
        fs_future = _POOL.submit(_fs_movie_links, card)

        try:
            refs, extracted = onyx_future.result(timeout=30)
        except Exception:
            log.exception("sources Onyx en echec")
            refs, extracted = [], []
        links.extend(_onyx_link(s) for s in extracted)
        status["onyx"] = "matched" if extracted else ("no_stream" if refs else "no_match")

        try:
            fs_links, fs_status = fs_future.result(timeout=25)
        except Exception:
            log.exception("lecteurs French-Stream en echec")
            fs_links, fs_status = [], "error"
        # Les flux Onyx couvrent deja les lecteurs French-Stream extraits : on
        # n'ajoute que les hebergeurs French-Stream absents.
        have = {(l.get("hoster") or "").lower() + "|" + (l.get("lang") or "").lower() for l in links}
        for link in fs_links:
            key = (link.get("hoster") or "").lower() + "|" + (link.get("lang") or "").lower()
            if key not in have:
                links.append(link)
        status["french-stream"] = fs_status
    else:
        try:
            matches = sources_fs.match(card)
        except Exception:
            matches = []
        status["french-stream"] = "matched_seasons" if matches else "no_match"
        status["onyx"] = "matched" if sources_onyx.find_refs(card) else "no_match"
        if matches:
            links = [
                {"season": s["season"], "provider": "french-stream"}
                for s in matches[0].get("seasons", [])
                if s.get("season")
            ]

    response = jsonify({"count": len(links), "sources": links, "status": status})
    return _cached(response, 300)


@bp.get("/play/<token>")
def play(token):
    source = source_link.resolve_source(token)
    if not source:
        return jsonify({"error": "source introuvable"}), 404

    provider = source["provider"]
    url = source["url"]
    kind = "embed"

    if provider == _LAZY:
        try:
            spec = json.loads(url)
            best = sources_onyx.best_direct(spec["refs"], spec.get("s", 1), spec.get("e", 1))
        except Exception:
            log.exception("extraction episode Onyx en echec")
            best = None
        if not best:
            return jsonify({"error": "aucun flux pour cet episode"}), 404
        url, provider, kind = best["url"], "onyx", best.get("type", "embed")
    elif provider.startswith("onyx:"):
        kind = provider.split(":", 1)[1]
        provider = "onyx"

    response = jsonify({"url": url, "provider": provider, "type": kind})
    response.headers["Cache-Control"] = "no-store"
    return response
