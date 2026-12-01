"""
Parite film / serie pour les details enrichis.

Ajoute a la reponse de imdb_details.fetch :

  glance   : (film) sorties France/monde, duree, classification FR, franchise
             (film precedent / suivant), rentabilite recettes / budget.
  success  : (serie) votes, rang de popularite IMDb, distinctions, renouvellement.
             (film)  votes et rang de popularite aussi.
  critics  : notes critiques Wikidata (Metacritic, Rotten Tomatoes),
             par saison pour une serie, plus la moyenne.
  quotes / trivia : pour une serie, completes par les episodes les mieux notes
             quand la fiche serie en a moins de 3. Chaque element venu d'un
             episode porte son origine ("S1 E4").
  box_office : tente aussi pour une serie (mini-series, sorties cinema) ;
             affiche seulement si IMDb le renvoie.

Chaque bloc est une requete separee : un champ refuse par IMDb ne fait
disparaitre que sa section. Jamais d'exception vers l'appelant.
"""

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from . import imdb_details

log = logging.getLogger("netfly.imdb.parity")

WIKIDATA = "https://query.wikidata.org/sparql"
UA = "NetflyCatalog/1.0 (contact: netfly)"

TTL = 7 * 24 * 3600
_CACHE = {}
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=8)

_Q = {
    "votes": "ratingsSummary { aggregateRating voteCount }",
    "meter": "meterRanking { currentRank rankChange { changeDirection difference } }",
    "release": """
      releaseDate { day month year country { id text } }
      releaseDates(first: 40) { edges { node { day month year country { id } } } }
      runtime { seconds }
    """,
    "certs": "certificates(first: 40) { edges { node { rating country { id } } } }",
    "money": """
      productionBudget { budget { amount currency } }
      lifetimeGross(boxOfficeArea: WORLDWIDE) { total { amount currency } }
      openingWeekendGross(boxOfficeArea: DOMESTIC) { gross { total { amount currency } } }
    """,
    "connections": """
      connections(first: 30) {
        edges { node { category { id text } associatedTitle { id titleText { text } releaseYear { year } } } }
      }
    """,
    "episodes": """
      episodes {
        episodes(first: 250) {
          edges { node {
            id
            series { displayableEpisodeNumber { displayableSeason { text } episodeNumber { text } } }
            ratingsSummary { aggregateRating voteCount }
          } }
        }
      }
    """,
    "ep_text": """
      quotes(first: 3, filter: {spoilers: EXCLUDE_SPOILERS}) {
        edges { node { lines { characters { character } text } } }
      }
      trivia(first: 3, filter: {spoilers: EXCLUDE_SPOILERS}) {
        edges { node { text { plainText } } }
      }
    """,
}


def _q(imdb_id, name, lang):
    return imdb_details._post(imdb_id, _Q[name], lang)


def _edges(node, key):
    return imdb_details._edges(node, key)


# ---------------------------------------------------------------- commun

def _votes_and_meter(imdb_id, lang):
    out = {}
    node = _q(imdb_id, "votes", lang) or {}
    rs = node.get("ratingsSummary") or {}
    if rs.get("voteCount"):
        out["votes"] = rs["voteCount"]
    if rs.get("aggregateRating"):
        out["rating"] = rs["aggregateRating"]
    meter = (_q(imdb_id, "meter", lang) or {}).get("meterRanking") or {}
    if meter.get("currentRank"):
        out["popularity_rank"] = meter["currentRank"]
        change = meter.get("rankChange") or {}
        if change.get("difference"):
            out["popularity_trend"] = {
                "direction": (change.get("changeDirection") or "").lower() or None,
                "difference": change["difference"],
            }
    return out


def _cert_fr(imdb_id, lang):
    rows = []
    for item in _edges(_q(imdb_id, "certs", lang) or {}, "certificates"):
        country = ((item.get("country") or {}).get("id") or "").upper()
        if item.get("rating") and country:
            rows.append({"country": country, "rating": item["rating"]})
    rows.sort(key=lambda r: (r["country"] != "FR", r["country"] != "US", r["country"]))
    seen, out = set(), []
    for r in rows:
        if r["country"] in seen:
            continue
        seen.add(r["country"])
        out.append(r)
    return out[:6]


# ---------------------------------------------------------------- film

def _date(d):
    if not d or not d.get("year"):
        return None
    return "{:04d}-{:02d}-{:02d}".format(d["year"], d.get("month") or 1, d.get("day") or 1)


def _movie_glance(imdb_id, lang):
    out = {}
    rel = _q(imdb_id, "release", lang) or {}
    world = _date(rel.get("releaseDate"))
    if world:
        out["release_world"] = world
    for item in _edges(rel, "releaseDates"):
        if ((item.get("country") or {}).get("id") or "").upper() == "FR":
            out["release_fr"] = _date(item)
            break
    seconds = (rel.get("runtime") or {}).get("seconds")
    if seconds:
        out["runtime"] = int(seconds // 60)

    money = _q(imdb_id, "money", lang) or {}
    budget = ((money.get("productionBudget") or {}).get("budget")) or {}
    gross = ((money.get("lifetimeGross") or {}).get("total")) or {}
    if budget.get("amount") and gross.get("amount") and budget.get("currency") == gross.get("currency"):
        out["profit_ratio"] = round(gross["amount"] / float(budget["amount"]), 1)

    follows, followed = None, None
    for item in _edges(_q(imdb_id, "connections", lang) or {}, "connections"):
        cat = ((item.get("category") or {}).get("id") or "").lower()
        title = item.get("associatedTitle") or {}
        card = {
            "imdb_id": title.get("id"),
            "title": (title.get("titleText") or {}).get("text"),
            "year": (title.get("releaseYear") or {}).get("year"),
            "kind": "movie",
        }
        if not card["imdb_id"] or not card["title"]:
            continue
        if cat == "follows" and not follows:
            follows = card
        elif cat in ("followed_by", "followedby") and not followed:
            followed = card
    if follows or followed:
        out["franchise"] = {"previous": follows, "next": followed}
    return out


# ---------------------------------------------------------------- critiques

_RT = "Q105584"
_MC = "Q150248"


def _sparql(query):
    try:
        r = requests.get(
            WIKIDATA,
            params={"query": query, "format": "json"},
            headers={"User-Agent": UA, "Accept": "application/sparql-results+json"},
            timeout=12,
        )
        if r.status_code != 200:
            return []
        return r.json().get("results", {}).get("bindings", [])
    except Exception as error:
        log.info("Wikidata indisponible : %s", error)
        return []


def _score_value(raw):
    m = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*(%|/\s*100)?", raw or "")
    if not m:
        return None
    value = float(m.group(1).replace(",", "."))
    return int(round(value)) if value <= 100 else None


def _critics(imdb_id, kind):
    title_rows = _sparql(
        """SELECT ?score ?src WHERE { ?t wdt:P345 "%s" . ?t p:P444 ?s . ?s ps:P444 ?score .
           OPTIONAL { ?s pq:P447 ?src . } } LIMIT 40""" % imdb_id
    )
    out = {}
    for b in title_rows:
        src = (b.get("src") or {}).get("value", "").rsplit("/", 1)[-1]
        value = _score_value((b.get("score") or {}).get("value"))
        if value is None:
            continue
        if src == _MC and "metascore" not in out:
            out["metascore"] = value
        elif src == _RT and "tomatometer" not in out:
            out["tomatometer"] = value

    if kind != "movie":
        rows = _sparql(
            """SELECT ?num ?score ?src WHERE { ?show wdt:P345 "%s" . ?season wdt:P179 ?show .
               ?season p:P179 ?ps . OPTIONAL { ?ps pq:P1545 ?num . }
               ?season p:P444 ?s . ?s ps:P444 ?score . OPTIONAL { ?s pq:P447 ?src . } } LIMIT 120""" % imdb_id
        )
        seasons = {}
        for b in rows:
            try:
                num = int((b.get("num") or {}).get("value"))
            except (TypeError, ValueError):
                continue
            src = (b.get("src") or {}).get("value", "").rsplit("/", 1)[-1]
            value = _score_value((b.get("score") or {}).get("value"))
            if value is None or src not in (_MC, _RT):
                continue
            key = "metascore" if src == _MC else "tomatometer"
            seasons.setdefault(num, {"season": num}).setdefault(key, value)
        if seasons:
            ordered = [seasons[k] for k in sorted(seasons)]
            out["seasons"] = ordered
            for key in ("metascore", "tomatometer"):
                vals = [s[key] for s in ordered if key in s]
                if vals and key not in out:
                    out[key] = int(round(sum(vals) / len(vals)))
                    out[key + "_is_average"] = True
    return out


# ---------------------------------------------------------------- series

def _num(text):
    try:
        return int(re.sub(r"\D", "", text or ""))
    except ValueError:
        return None


def _best_episodes(imdb_id, lang, limit=5):
    node = _q(imdb_id, "episodes", lang) or {}
    block = ((node.get("episodes") or {}).get("episodes") or {})
    eps = []
    for edge in block.get("edges") or []:
        ep = edge.get("node") or {}
        number = ((ep.get("series") or {}).get("displayableEpisodeNumber") or {})
        season = _num(((number.get("displayableSeason") or {}).get("text")))
        episode = _num(((number.get("episodeNumber") or {}).get("text")))
        rs = ep.get("ratingsSummary") or {}
        if ep.get("id") and rs.get("aggregateRating") and season and episode:
            eps.append((rs["aggregateRating"], rs.get("voteCount") or 0, ep["id"], season, episode))
    eps.sort(reverse=True)
    return eps[:limit]


def _episode_texts(imdb_id, lang):
    """Repliques et anecdotes des episodes les mieux notes."""
    best = _best_episodes(imdb_id, lang)
    if not best:
        return [], []

    def one(entry):
        _, _, ep_id, season, episode = entry
        node = imdb_details._post(ep_id, _Q["ep_text"], lang) or {}
        label = "S{} \u00b7 \u00c9{}".format(season, episode)
        quotes, trivia = [], []
        for item in _edges(node, "quotes"):
            lines = item.get("lines") or []
            if not lines:
                continue
            first = lines[0] or {}
            chars = first.get("characters") or []
            text = (first.get("text") or "").strip()
            if 20 < len(text) < 320:
                quotes.append({
                    "character": (chars[0] or {}).get("character") if chars else None,
                    "text": text,
                    "episode": label,
                })
        for item in _edges(node, "trivia"):
            text = ((item.get("text") or {}).get("plainText") or "").strip()
            if 30 < len(text) < 600:
                trivia.append({"text": text, "episode": label})
        return quotes, trivia

    quotes, trivia = [], []
    for q, t in _POOL.map(one, best):
        quotes.extend(q[:1])
        trivia.extend(t[:1])
    return quotes, trivia


# ---------------------------------------------------------------- point d'entree

def augment(base, imdb_id, lang="fr", kind=None):
    """Complete la reponse de imdb_details.fetch. Ne leve jamais."""
    base = dict(base or {})
    key = "{}|{}|{}".format(imdb_id, lang, kind or "")
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and hit[0] > now:
        extra = hit[1]
    else:
        extra = {}
        try:
            jobs = {
                "vm": _POOL.submit(_votes_and_meter, imdb_id, lang),
                "certs": _POOL.submit(_cert_fr, imdb_id, lang),
                "critics": _POOL.submit(_critics, imdb_id, kind),
            }
            if kind == "movie":
                jobs["glance"] = _POOL.submit(_movie_glance, imdb_id, lang)
            else:
                need = len(base.get("quotes") or []) < 3 or len(base.get("trivia") or []) < 3
                if need:
                    jobs["ep"] = _POOL.submit(_episode_texts, imdb_id, lang)

            vm = jobs["vm"].result() or {}
            certs = jobs["certs"].result() or []
            critics = jobs["critics"].result() or {}
            if certs:
                extra["certificates"] = certs
            if critics:
                extra["critics"] = critics

            success = dict(vm)
            if base.get("awards"):
                success["awards"] = base["awards"]
            if kind != "movie":
                series = base.get("series") or {}
                if series.get("running") and series.get("next_episode"):
                    success["renewal"] = "Nouveaux \u00e9pisodes en cours de diffusion"
            if success:
                extra["success"] = success

            if "glance" in jobs:
                glance = jobs["glance"].result() or {}
                if glance:
                    extra["glance"] = glance

            if "ep" in jobs:
                ep_quotes, ep_trivia = jobs["ep"].result() or ([], [])
                if lang != "en":
                    if ep_quotes:
                        texts = imdb_details._translate([q["text"] for q in ep_quotes], lang)
                        for q, t in zip(ep_quotes, texts):
                            q["text"] = t
                    if ep_trivia:
                        texts = imdb_details._translate([t["text"] for t in ep_trivia], lang)
                        for item, t in zip(ep_trivia, texts):
                            item["text"] = t
                extra["episode_quotes"] = ep_quotes
                extra["episode_trivia"] = ep_trivia
        except Exception as error:
            log.info("parite indisponible (%s) : %s", imdb_id, error)
        with _LOCK:
            _CACHE[key] = (now + (TTL if extra else 600), extra)

    out = dict(base)
    for k in ("certificates", "critics", "success", "glance"):
        if extra.get(k):
            out[k] = extra[k]

    # Metascore : celui d'IMDb d'abord, sinon Wikidata (moyenne des saisons pour une serie).
    critics = extra.get("critics") or {}
    if not isinstance(out.get("metascore"), int) and critics.get("metascore"):
        out["metascore"] = critics["metascore"]
        out["metascore_is_average"] = bool(critics.get("metascore_is_average"))

    # Repliques et anecdotes : la fiche d'abord, puis les episodes.
    quotes = list(out.get("quotes") or [])
    for q in extra.get("episode_quotes") or []:
        if len(quotes) >= 5:
            break
        quotes.append(q)
    if quotes:
        out["quotes"] = quotes

    trivia = list(out.get("trivia") or [])
    for t in extra.get("episode_trivia") or []:
        if len(trivia) >= 7:
            break
        trivia.append("{} \u2014 {}".format(t["episode"], t["text"]))
    if trivia:
        out["trivia"] = trivia

    return out
