"""Sonde : ce qu'IMDb et Wikidata renvoient vraiment pour des films et des series.
Executee par GitHub Actions uniquement. Ecrit probe/results.json et probe/results.md.
"""
import json, time, requests

GQL = "https://caching.graphql.imdb.com/"
H = {
    "Content-Type": "application/json",
    "Origin": "https://www.imdb.com",
    "Referer": "https://www.imdb.com/",
    "x-imdb-client-name": "imdb-web-next-localized",
    "x-imdb-user-language": "fr-FR",
    "x-imdb-user-country": "FR",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131 Safari/537.36",
}

TITLES = {
    "Interstellar (film)": "tt0816692",
    "Like Mike (film)": "tt0308506",
    "Breaking Bad": "tt0903747",
    "Game of Thrones": "tt0944947",
    "Stranger Things": "tt4574334",
    "Outlander": "tt3006802",
    "The Institute": "tt10946316",
    "The Office US": "tt0386676",
}

BLOCKS = {
    "metascore": "metacritic { metascore { score reviewCount } }",
    "awards": "prestigiousAwardSummary { wins nominations award { text } }",
    "top_rank": "ratingsSummary { topRanking { rank } voteCount aggregateRating }",
    "quotes_filtered": "quotes(first: 10, filter: {spoilers: EXCLUDE_SPOILERS}) { total edges { node { lines { characters { character } text } } } }",
    "quotes_all": "quotes(first: 10) { total edges { node { lines { characters { character } text } } } }",
    "trivia_filtered": "trivia(first: 10, filter: {spoilers: EXCLUDE_SPOILERS}) { total edges { node { text { plainText } } } }",
    "trivia_all": "trivia(first: 10) { total edges { node { text { plainText } } } }",
    "taglines": "taglines(first: 3) { total edges { node { text } } }",
    "goofs": "goofs(first: 5) { total edges { node { text { plainText } } } }",
    "budget": "productionBudget { budget { amount currency } }",
    "gross_world": "lifetimeGross(boxOfficeArea: WORLDWIDE) { total { amount currency } }",
    "gross_dom": "lifetimeGross(boxOfficeArea: DOMESTIC) { total { amount currency } }",
    "opening": "openingWeekendGross(boxOfficeArea: DOMESTIC) { gross { total { amount currency } } }",
    "soundtrack": "soundtrack(first: 5) { edges { node { text } } }",
    "connections": "connections(first: 10) { edges { node { category { text } associatedTitle { id titleText { text } } } } }",
    "certificate": "certificate { rating } certificates(first: 10) { edges { node { rating country { id } } } }",
    "parents": "parentsGuide { categories { category { text } severity { text } } }",
    "popularity": "meterRanking { currentRank rankChange { changeDirection difference } }",
    "user_reviews": "reviews(first: 2) { total edges { node { summary { originalText } authorRating } } }",
    "critic_reviews": "metacriticReviews: criticReviewsTotal { total }",
    "episodes_top": "episodes { episodes(first: 250) { total edges { node { id titleText { text } series { displayableEpisodeNumber { displayableSeason { text } episodeNumber { text } } } ratingsSummary { aggregateRating voteCount } } } } }",
}


def q(imdb_id, body):
    payload = {"query": "query P($id: ID!) { title(id: $id) { %s } }" % body, "variables": {"id": imdb_id}}
    try:
        r = requests.post(GQL, json=payload, headers=H, timeout=20)
        d = r.json()
        err = (d.get("errors") or [{}])[0].get("message") if d.get("errors") else None
        return (d.get("data") or {}).get("title"), err, r.status_code
    except Exception as e:
        return None, str(e), 0


def summarize(name, node):
    if not node:
        return "vide"
    s = json.dumps(node, ensure_ascii=False)
    return s[:260]


def count_hint(name, node):
    if not node:
        return 0
    for v in node.values():
        if isinstance(v, dict):
            if "total" in v:
                return v["total"]
            if "edges" in v:
                return len(v["edges"])
            if "episodes" in v and isinstance(v["episodes"], dict):
                return v["episodes"].get("total")
    return 1 if any(node.values()) else 0


def wikidata(imdb_id):
    sparql = """
    SELECT ?item ?scoreLabel ?srcLabel ?score ?seasonLabel WHERE {
      ?item wdt:P345 "%s" .
      OPTIONAL { ?item p:P444 ?st . ?st ps:P444 ?score . OPTIONAL { ?st pq:P447 ?src . } }
      SERVICE wikibase:label { bd:serviceParam wikibase:language "fr,en". }
    } LIMIT 40""" % imdb_id
    try:
        r = requests.get("https://query.wikidata.org/sparql", params={"query": sparql, "format": "json"},
                         headers={"User-Agent": "NetflyProbe/1.0 (github actions)"}, timeout=30)
        rows = r.json()["results"]["bindings"]
        out = []
        for b in rows:
            if "score" in b:
                out.append("%s=%s" % (b.get("srcLabel", {}).get("value", "?"), b["score"]["value"]))
        return out
    except Exception as e:
        return ["erreur: %s" % e]


def wikidata_seasons(imdb_id):
    sparql = """
    SELECT ?season ?seasonLabel ?score ?srcLabel WHERE {
      ?show wdt:P345 "%s" .
      ?season wdt:P179 ?show ; wdt:P31 wd:Q3464665 .
      ?season p:P444 ?st . ?st ps:P444 ?score . OPTIONAL { ?st pq:P447 ?src . }
      SERVICE wikibase:label { bd:serviceParam wikibase:language "fr,en". }
    } LIMIT 60""" % imdb_id
    try:
        r = requests.get("https://query.wikidata.org/sparql", params={"query": sparql, "format": "json"},
                         headers={"User-Agent": "NetflyProbe/1.0 (github actions)"}, timeout=30)
        rows = r.json()["results"]["bindings"]
        return ["%s: %s=%s" % (b["seasonLabel"]["value"], b.get("srcLabel", {}).get("value", "?"), b["score"]["value"]) for b in rows]
    except Exception as e:
        return ["erreur: %s" % e]


def best_episodes_quotes(imdb_id):
    node, err, _ = q(imdb_id, BLOCKS["episodes_top"])
    if not node:
        return {"erreur": err}
    eps = [e["node"] for e in (((node.get("episodes") or {}).get("episodes") or {}).get("edges") or [])]
    eps = [e for e in eps if (e.get("ratingsSummary") or {}).get("aggregateRating")]
    eps.sort(key=lambda e: e["ratingsSummary"]["aggregateRating"], reverse=True)
    out = []
    for e in eps[:5]:
        qn, qerr, _ = q(e["id"], BLOCKS["quotes_filtered"] + " " + BLOCKS["trivia_filtered"])
        qt = ((qn or {}).get("quotes") or {}).get("total")
        tt = ((qn or {}).get("trivia") or {}).get("total")
        out.append({"episode": e["id"], "titre": (e.get("titleText") or {}).get("text"),
                    "note": e["ratingsSummary"]["aggregateRating"], "quotes": qt, "trivia": tt, "err": qerr})
        time.sleep(0.3)
    return {"episodes_listes": len(eps), "top5": out}


results = {}
md = ["# Sonde IMDb / Wikidata", ""]
for label, tid in TITLES.items():
    row = {}
    md.append("## %s (%s)" % (label, tid))
    md.append("| bloc | nb | erreur | extrait |")
    md.append("|---|---|---|---|")
    for name, body in BLOCKS.items():
        if name == "episodes_top":
            continue
        node, err, code = q(tid, body)
        n = count_hint(name, node)
        row[name] = {"count": n, "error": err, "http": code, "sample": summarize(name, node)}
        md.append("| %s | %s | %s | %s |" % (name, n, (err or "")[:90].replace("|", "/"), summarize(name, node)[:140].replace("|", "/")))
        time.sleep(0.25)
    row["wikidata"] = wikidata(tid)
    md.append("")
    md.append("Wikidata notes : %s" % (", ".join(row["wikidata"]) or "aucune"))
    if "film" not in label:
        row["wikidata_saisons"] = wikidata_seasons(tid)
        md.append("Wikidata saisons : %s" % (", ".join(row["wikidata_saisons"][:12]) or "aucune"))
        row["episodes"] = best_episodes_quotes(tid)
        md.append("Episodes : %s" % json.dumps(row["episodes"], ensure_ascii=False)[:900])
    md.append("")
    results[label] = row

with open("probe/results.json", "w") as f:
    json.dump(results, f, ensure_ascii=False, indent=1)
with open("probe/results.md", "w") as f:
    f.write("\n".join(md))
print("\n".join(md))
