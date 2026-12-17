"""
Parite film / serie pour les details enrichis.

Verifie par la sonde GitHub Actions (branche probe/imdb-series, 8 titres) :
  - Les series ont bien repliques, anecdotes, accroches, faux raccords, bande
    originale, guide parental, rang de popularite et distinctions sur IMDb.
  - Metascore IMDb : null pour toutes les series testees. Wikidata a des notes
    Metacritic par saison pour certaines (Breaking Bad S1-S5) ou au niveau
    serie (Game of Thrones 80/100, Rotten Tomatoes 89 %).
  - Box-office : null pour les series (Outlander renvoie 3 313 $, bruit ignore).

Ajoute a la reponse de imdb_details.fetch :
  glance    : (film) sorties, duree, franchise, rentabilite.
  success   : (film et serie) votes, rang de popularite et tendance, distinctions.
  critics   : Metacritic / Rotten Tomatoes via Wikidata (par saison pour une serie).
  certificates, goofs, soundtrack, parents_guide, audience_review.
  quotes / trivia : completes par les episodes les mieux notes si < 3.

Un bloc par requete : un champ refuse ne fait disparaitre que sa section.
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
UA = "NetflyCatalog/1.0 (https://github.com/KayRed365)"

TTL = 7 * 24 * 3600
_CACHE = {}
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=10)

_Q = {
    "votes": "ratingsSummary { aggregateRating voteCount }",
    "meter": "meterRanking { currentRank rankChange { changeDirection difference } }",
    "release": """
      releaseDate { day month year country { id text } }
      releaseDates(first: 40) { edges { node { day month year country { id } } } }
      runtime { seconds }
    """,
    "certs": "certificates(first: 250) { edges { node { rating country { id } } } }",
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
    "goofs": "goofs(first: 4, filter: {spoilers: EXCLUDE_SPOILERS}) { total edges { node { text { plainText } } } }",
    "soundtrack": "soundtrack(first: 6) { edges { node { text } } }",
    "parents": "parentsGuide { categories { category { text } severity { text } } }",
    "review": "reviews(first: 6) { total edges { node { summary { originalText } authorRating helpfulness { upVotes } } } }",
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
    rs = (_q(imdb_id, "votes", lang) or {}).get("ratingsSummary") or {}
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


def _goofs(imdb_id, lang):
    out = []
    for item in _edges(_q(imdb_id, "goofs", lang) or {}, "goofs"):
        text = ((item.get("text") or {}).get("plainText") or "").strip()
        if 30 < len(text) < 420:
            out.append(text)
    return out[:3]


def _soundtrack(imdb_id, lang):
    return [i.get("text") for i in _edges(_q(imdb_id, "soundtrack", lang) or {}, "soundtrack") if i.get("text")][:6]


_SEVERITY = {"Aucun": 0, "None": 0, "Faible": 1, "Mild": 1, "Modéré": 2, "Moderate": 2, "Élevé": 3, "Severe": 3}


def _parents(imdb_id, lang):
    out = []
    for cat in ((_q(imdb_id, "parents", lang) or {}).get("parentsGuide") or {}).get("categories") or []:
        label = (cat.get("category") or {}).get("text")
        sev = (cat.get("severity") or {}).get("text")
        if label and sev in _SEVERITY:
            out.append({"label": label, "severity": sev, "level": _SEVERITY[sev]})
    return out


def _review(imdb_id, lang):
    block = (_q(imdb_id, "review", lang) or {}).get("reviews") or {}
    best = None
    for edge in block.get("edges") or []:
        node = edge.get("node") or {}
        text = (((node.get("summary") or {}).get("originalText")) or "").strip()
        if not (8 < len(text) < 140):
            continue
        ups = ((node.get("helpfulness") or {}).get("upVotes")) or 0
        if best is None or ups > best["ups"]:
            best = {"text": text, "rating": node.get("authorRating"), "ups": ups}
    if not best:
        return {}
    best.pop("ups", None)
    best["total"] = block.get("total")
    return best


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


# ---------------------------------------------------------------- critiques (Wikidata)

_RT = "Q105584"
_MC = "Q150248"


def _sparql(query):
    try:
        r = requests.get(
            WIKIDATA,
            params={"query": query, "format": "json"},
            headers={"User-Agent": UA, "Accept": "application/sparql-results+json"},
            timeout=20,
        )
        if r.status_code != 200:
            return []
        return r.json().get("results", {}).get("bindings", [])
    except Exception as error:
        log.info("Wikidata indisponible : %s", error)
        return []


def _score_value(raw):
    raw = raw or ""
    m = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*(%|/\s*100|/\s*10)?", raw)
    if not m:
        return None
    value = float(m.group(1).replace(",", "."))
    if m.group(2) and m.group(2).replace(" ", "") == "/10":
        return None  # note moyenne sur 10 (Rotten Tomatoes), pas le Tomatometer
    return int(round(value)) if value <= 100 else None


def _critics(imdb_id, kind):
    out = {}
    for b in _sparql(
        """SELECT ?score ?src WHERE { ?t wdt:P345 "%s" . ?t p:P444 ?s . ?s ps:P444 ?score .
           OPTIONAL { ?s pq:P447 ?src . } } LIMIT 40""" % imdb_id
    ):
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


# ---------------------------------------------------------------- series : episodes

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

def _build(base, imdb_id, lang, kind):
    extra = {}
    jobs = {
        "vm": _POOL.submit(_votes_and_meter, imdb_id, lang),
        "certs": _POOL.submit(_cert_fr, imdb_id, lang),
        "critics": _POOL.submit(_critics, imdb_id, kind),
        "goofs": _POOL.submit(_goofs, imdb_id, lang),
        "soundtrack": _POOL.submit(_soundtrack, imdb_id, lang),
        "parents": _POOL.submit(_parents, imdb_id, lang),
        "review": _POOL.submit(_review, imdb_id, lang),
    }
    if kind == "movie":
        jobs["glance"] = _POOL.submit(_movie_glance, imdb_id, lang)
    elif len(base.get("quotes") or []) < 3 or len(base.get("trivia") or []) < 3:
        jobs["ep"] = _POOL.submit(_episode_texts, imdb_id, lang)

    def get(name, default):
        try:
            return jobs[name].result() or default
        except Exception as error:
            log.info("bloc %s indisponible (%s) : %s", name, imdb_id, error)
            return default

    vm = get("vm", {})
    for name, key in (("certs", "certificates"), ("critics", "critics"), ("soundtrack", "soundtrack"),
                      ("parents", "parents_guide"), ("review", "audience_review")):
        value = get(name, None)
        if value:
            extra[key] = value

    goofs = get("goofs", [])
    if goofs:
        extra["goofs"] = imdb_details._translate(goofs, lang) if lang != "en" else goofs
    review = extra.get("audience_review")
    if review and lang != "en":
        review["text"] = imdb_details._translate([review["text"]], lang)[0]

    success = dict(vm)
    if base.get("awards"):
        success["awards"] = base["awards"]
    if base.get("ranking"):
        success["top250"] = base["ranking"].get("rank")
    if kind != "movie":
        series = base.get("series") or {}
        if series.get("running") and series.get("next_episode"):
            success["renewal"] = "Nouveaux \u00e9pisodes en cours de diffusion"
        if series.get("episodes_total"):
            success["episodes_total"] = series["episodes_total"]
    if review and review.get("total"):
        success["reviews"] = review["total"]
    if success:
        extra["success"] = success

    if "glance" in jobs:
        glance = get("glance", {})
        if glance:
            extra["glance"] = glance

    if "ep" in jobs:
        ep_quotes, ep_trivia = get("ep", ([], []))
        if lang != "en":
            if ep_quotes:
                for q, t in zip(ep_quotes, imdb_details._translate([q["text"] for q in ep_quotes], lang)):
                    q["text"] = t
            if ep_trivia:
                for item, t in zip(ep_trivia, imdb_details._translate([t["text"] for t in ep_trivia], lang)):
                    item["text"] = t
        extra["episode_quotes"] = ep_quotes
        extra["episode_trivia"] = ep_trivia
    return extra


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
        try:
            extra = _build(base, imdb_id, lang, kind)
        except Exception as error:
            log.info("parite indisponible (%s) : %s", imdb_id, error)
            extra = {}
        with _LOCK:
            _CACHE[key] = (now + (TTL if extra else 600), extra)

    out = dict(base)
    for k in ("certificates", "critics", "success", "glance", "goofs", "soundtrack",
              "parents_guide", "audience_review"):
        if extra.get(k):
            out[k] = extra[k]

    # Box-office d'une serie : seulement s'il est significatif (bruit IMDb sinon).
    if kind != "movie" and out.get("box_office"):
        out.pop("box_office", None)

    critics = extra.get("critics") or {}
    if not isinstance(out.get("metascore"), int) and critics.get("metascore"):
        out["metascore"] = critics["metascore"]
        out["metascore_is_average"] = bool(critics.get("metascore_is_average"))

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
