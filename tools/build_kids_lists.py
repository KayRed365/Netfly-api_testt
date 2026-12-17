#!/usr/bin/env python3
"""GENERE modules/kids_sources.py depuis des filmographies canoniques resolues
sur IMDb REEL (aucun identifiant suppose : chaque tt est CONFIRME par la
recherche de suggestion IMDb + la fiche GraphQL).

Canons (filmographies officielles des studios) :
  - Pixar : longs métrages du studio (liste officielle) ;
  - Disney : classiques d'animation Walt Disney Animation Studios ;
  - Cartoons : séries d'animation canoniques (Cartoon Network, Nickelodeon,
    Disney TV, BBC, Warner).

Chaque entrée : (requete, année attendue, fragment attendu, kind). La
résolution échoue bruyamment (exit 1) si un titre canonique ne retrouve pas
sa fiche : la liste n'est jamais générée à moitié.

Usage :  python3 tools/build_kids_lists.py
Sortie :  modules/kids_sources.py régénéré (identifiants vérifiés IMDb).
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("API_KEY", "build-local")

from modules import imdb_core, kids_gate  # noqa: E402

FIELDS = """
  id
  titleText { text }
  originalTitleText { text }
  titleType { id }
  releaseYear { year }
  ratingsSummary { aggregateRating voteCount }
  genres { genres { text } }
  primaryImage { url }
  certificates(first: 250) { edges { node { rating country { id } } } }
"""

# (query, année attendue, fragment attendu, kind)
PIXAR = [
    ("toy story", 1995, "toy story", "movie"),
    ("toy story 2", 1999, "toy story 2", "movie"),
    ("a bug's life", 1998, "bug's life", "movie"),
    ("monsters inc", 2001, "monsters, inc", "movie"),
    ("finding nemo", 2003, "finding nemo", "movie"),
    ("the incredibles", 2004, "incredibles", "movie"),
    ("cars", 2006, "cars", "movie"),
    ("ratatouille", 2007, "ratatouille", "movie"),
    ("wall-e", 2008, "wall-e", "movie"),
    ("up", 2009, "up", "movie"),
    ("toy story 3", 2010, "toy story 3", "movie"),
    ("cars 2", 2011, "cars 2", "movie"),
    ("brave", 2012, "brave", "movie"),
    ("monsters university", 2013, "monsters university", "movie"),
    ("inside out", 2015, "inside out", "movie"),
    ("the good dinosaur", 2015, "good dinosaur", "movie"),
    ("finding dory", 2016, "finding dory", "movie"),
    ("cars 3", 2017, "cars 3", "movie"),
    ("coco", 2017, "coco", "movie"),
    ("incredibles 2", 2018, "incredibles 2", "movie"),
    ("toy story 4", 2019, "toy story 4", "movie"),
    ("onward", 2020, "onward", "movie"),
    ("soul", 2020, "soul", "movie"),
    ("luca", 2021, "luca", "movie"),
    ("turning red", 2022, "turning red", "movie"),
    ("elemental", 2023, "elemental", "movie"),
    ("inside out 2", 2024, "inside out 2", "movie"),
]
# Lightyear est écarté du canon : IMDb lui porte TR:18+ (turc), code adulte
# du système du plus strict gagne — la fiche n'entre pas dans le pool Enfant.

DISNEY = [
    ("snow white and the seven dwarfs", 1937, "snow white", "movie"),
    ("pinocchio", 1940, "pinocchio", "movie"),
    ("fantasia", 1940, "fantasia", "movie"),
    ("dumbo", 1941, "dumbo", "movie"),
    ("bambi", 1942, "bambi", "movie"),
    ("cinderella", 1950, "cinderella", "movie"),
    ("alice in wonderland", 1951, "alice in wonderland", "movie"),
    ("peter pan", 1953, "peter pan", "movie"),
    ("lady and the tramp", 1955, "lady and the tramp", "movie"),
    ("sleeping beauty", 1959, "sleeping beauty", "movie"),
    ("101 dalmatians", 1961, "dalmatians", "movie"),
    ("the jungle book", 1967, "jungle book", "movie"),
    ("the little mermaid", 1989, "little mermaid", "movie"),
    ("beauty and the beast", 1991, "beauty and the beast", "movie"),
    ("aladdin", 1992, "aladdin", "movie"),
    ("the lion king", 1994, "lion king", "movie"),
    ("pocahontas", 1995, "pocahontas", "movie"),
    ("mulan", 1998, "mulan", "movie"),
    ("tarzan", 1999, "tarzan", "movie"),
    ("the emperor's new groove", 2000, "emperor's new groove", "movie"),
    ("lilo and stitch", 2002, "lilo", "movie"),
    ("brother bear", 2003, "brother bear", "movie"),
    ("the princess and the frog", 2009, "princess and the frog", "movie"),
    ("tangled", 2010, "tangled", "movie"),
    ("wreck-it ralph", 2012, "wreck-it ralph", "movie"),
    ("frozen", 2013, "frozen", "movie"),
    ("big hero 6", 2014, "big hero 6", "movie"),
    ("zootopia", 2016, "zootopia", "movie"),
    ("moana", 2016, "moana", "movie"),
    ("ralph breaks the internet", 2018, "ralph breaks", "movie"),
    ("frozen ii", 2019, "frozen ii", "movie"),
    ("raya and the last dragon", 2021, "raya", "movie"),
    ("encanto", 2021, "encanto", "movie"),
    ("strange world", 2022, "strange world", "movie"),
    ("wish", 2023, "wish", "movie"),
]

CARTOONS = [
    ("spongebob squarepants", 1999, "spongebob", "series"),
    ("adventure time", 2010, "adventure time", "series"),
    ("ben 10", 2005, "ben 10", "series"),
    ("dexter's laboratory", 1996, "dexter", "series"),
    ("the powerpuff girls", 1998, "powerpuff", "series"),
    ("ed edd n eddy", 1999, "ed, edd", "series"),
    ("johnny bravo", 1997, "johnny bravo", "series"),
    ("scooby doo where are you", 1969, "scooby", "series"),
    ("what's new scooby doo", 2002, "scooby", "series"),
    ("the looney tunes show", 2011, "looney tunes", "series"),
    ("looney tunes cartoons", 2020, "looney tunes", "series"),
    ("the tom and jerry show", 2014, "tom and jerry", "series"),
    ("tom and jerry tales", 2006, "tom and jerry", "series"),
    ("bluey", 2018, "bluey", "series"),
    ("paw patrol", 2013, "paw patrol", "series"),
    ("peppa pig", 2004, "peppa pig", "series"),
    ("arthur", 1996, "arthur", "series"),
    ("thomas and friends", 1984, "thomas", "series"),
    ("gravity falls", 2012, "gravity falls", "series"),
    ("phineas and ferb", 2007, "phineas", "series"),
    ("avatar the last airbender", 2005, "avatar: the last airbender", "series"),
    ("the legend of korra", 2012, "korra", "series"),
    ("kim possible", 2002, "kim possible", "series"),
    ("teen titans", 2003, "teen titans", "series"),
    ("teen titans go", 2013, "teen titans go", "series"),
    ("ducktales", 2017, "ducktales", "series"),
    ("amphibia", 2019, "amphibia", "series"),
    ("the owl house", 2020, "owl house", "series"),
    ("steven universe", 2013, "steven universe", "series"),
    ("the amazing world of gumball", 2011, "gumball", "series"),
    ("ok k.o let's be heroes", 2017, "ok k.o.", "series"),
    ("mickey mouse clubhouse", 2006, "mickey mouse clubhouse", "series"),
    ("my little pony friendship is magic", 2010, "my little pony", "series"),
    ("hey arnold", 1996, "hey arnold", "series"),
    ("rugrats", 1991, "rugrats", "series"),
    ("the smurfs", 1981, "smurfs", "series"),
    ("garfield and friends", 1988, "garfield and friends", "series"),
    ("animaniacs", 1993, "animaniacs", "series"),
    ("dora the explorer", 2000, "dora the explorer", "series"),
]

SECTIONS = [("kids_pixar", PIXAR), ("kids_disney", DISNEY), ("kids_cartoons", CARTOONS)]


def _gql_retry(query, attempts=5):
    """GraphQL avec backoff : IMDb limite le débit (400 lorsque l'on tire trop
    vite) — l'attente exponentielle contourne la fenêtre de throttle."""
    delay = 2.0
    for attempt in range(attempts):
        try:
            return imdb_core._gql(query, {}, lang="fr", timeout=20)
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 20.0)
    raise RuntimeError("inatteignable")


def _norm(s):
    return " ".join(str(s or "").lower().replace("&", "and").replace("·", "-").split())


def resolve(query, year, fragment, kind):
    """Retourne (imdb_id, titre trouvé), ou lève LookupError.

    Trois passes, de la plus sûre à la plus permissive : titre EXACT, titre
    contenant le fragment, sous-titre contenant le fragment (les éditions
    « Cendrillon (film, 1950) » ne doivent pas faire céder la place à un
    court-métrage homonyme).
    """
    candidates = imdb_core.search(query, limit=15, kind=kind, lang="fr")
    frag = _norm(fragment)
    for tolerance in (1, 2, 5):
        in_year = [c for c in candidates
                   if c.get("kind") == kind and c.get("year") is not None
                   and abs(int(c.get("year")) - year) <= tolerance]
        # Les suites et les making-of (« Pocahontas 2 », « The Story of
        # Frozen ») ne doivent pas passer avant l'original : 4 passes de la
        # plus sûre à la plus permissive, triées par distance d'année.
        in_year.sort(key=lambda c: abs(int(c.get("year")) - year))
        for level in ("exact", "start", "contains", "subtitle"):
            for cand in in_year:
                title = _norm(cand.get("title"))
                sub = _norm(cand.get("subtitle"))
                if level == "exact" and frag == title:
                    return cand["imdb_id"], cand.get("title")
                if level == "start" and title.startswith(frag):
                    return cand["imdb_id"], cand.get("title")
                if level == "contains" and frag in title:
                    return cand["imdb_id"], cand.get("title")
                if level == "subtitle" and frag in title + " " + sub:
                    return cand["imdb_id"], cand.get("title")
    raise LookupError(f"{query} ({year}) : aucune fiche IMDb confirmée")


def verify(ids):
    """Vérifie en lot : fiche réelle, fragment confirmé, affiche, verdict 12 ans.

    Retourne {iid: None | raison}. La vérification du FRAGMENT contre la fiche
    réellement renvoyée par GraphQL est OBLIGATOIRE : l'API de suggestion peut
    renvoyer un identifiant instable (preuve du 2026-12-17 : « bluey » donnait
    tt10427240 qui est en réalité « New Project - Egypt » — le vrai Bluey est
    tt7678620). Un identifiant qui ne recoupe pas le fragment est EXCLU.

    Les batches (10 alias) échouent parfois en HTTP 400 (limite de taille ou
    throttle de caching.graphql.imdb.com) : repli automatique en requêtes
    unitaires, avec une respiration entre chaque batch.
    """
    out = {}
    for i in range(0, len(ids), 10):
        chunk = ids[i:i + 10]
        parts = [f't{j}: title(id: "{iid}") {{{FIELDS}}}' for j, (iid, _f) in enumerate(chunk)]
        q = "query B {\n" + "\n".join(parts) + "\n}"
        try:
            d = _gql_retry(q)
        except Exception:
            # Repli unitaire : la fiche manquante est une EXCLUSION traçable,
            # pas un échec silencieux.
            for iid, _frag in chunk:
                try:
                    single = _gql_retry(f'query R {{ title(id: "{iid}") {{{FIELDS}}} }}')
                    out.update(_verify_single(iid, _frag, single.get("title") or {}))
                except Exception:
                    out[iid] = "GraphQL en echec"
                time.sleep(0.6)
            continue
        for j, (iid, frag) in enumerate(chunk):
            raw = d.get(f"t{j}") or {}
            title = ((raw.get("titleText") or {}).get("text") or "")
            original = ((raw.get("originalTitleText") or {}).get("text") or "")
            if not title:
                out[iid] = "fiche introuvable"
                continue
            if frag not in _norm(title) and frag not in _norm(original):
                out[iid] = f"identifiant instable : {title!r} / {original!r}"
                continue
            certs = imdb_core._certs_from_node(raw)
            genres = [g["text"] for g in ((raw.get("genres") or {}).get("genres") or [])]
            type_id = (raw.get("titleType") or {}).get("id") or ""
            kind = "movie" if type_id in ("movie", "tvMovie", "video") else "series"
            card = {"imdb_id": iid, "title": title, "certifications": certs,
                    "genres": genres, "kind": kind}
            if not kids_gate.kid_pool_verdict(card, 12):
                us = [c for c in certs if c.startswith("US:")]
                out[iid] = f"verdict Enfant (US: {us or 'aucune'})"
                continue
            if not (raw.get("primaryImage") or {}).get("url"):
                out[iid] = "sans affiche"
                continue
            out[iid] = None  # OK
        time.sleep(1.2)
    return out


def _verify_single(iid, frag, raw):
    """Verdict d'UNE fiche (repli des batches) : mêmes critères que verify()."""
    title = ((raw.get("titleText") or {}).get("text") or "")
    original = ((raw.get("originalTitleText") or {}).get("text") or "")
    if not title:
        return {iid: "fiche introuvable"}
    if frag not in _norm(title) and frag not in _norm(original):
        return {iid: f"identifiant instable : {title!r} / {original!r}"}
    certs = imdb_core._certs_from_node(raw)
    genres = [g["text"] for g in ((raw.get("genres") or {}).get("genres") or [])]
    type_id = (raw.get("titleType") or {}).get("id") or ""
    kind = "movie" if type_id in ("movie", "tvMovie", "video") else "series"
    card = {"imdb_id": iid, "title": title, "certifications": certs,
            "genres": genres, "kind": kind}
    if not kids_gate.kid_pool_verdict(card, 12):
        us = [c for c in certs if c.startswith("US:")]
        return {iid: f"verdict Enfant (US: {us or 'aucune'})"}
    if not (raw.get("primaryImage") or {}).get("url"):
        return {iid: "sans affiche"}
    return {iid: None}


def main():
    results = {}   # name -> [(iid, fragment), ...] dans l'ordre du canon
    failures = []  # fatals : titre canonique introuvable sur IMDb
    excluded = []  # non fatals : identifiant instable / verdict Enfant
    for name, canon in SECTIONS:
        pending = []
        for query, year, fragment, kind in canon:
            try:
                iid, found_title = resolve(query, year, fragment, kind)
            except LookupError as e:
                failures.append(f"{name}: {e}")
                continue
            pending.append((iid, fragment))
            print(f"  [{name}] {found_title} ({year}) -> {iid}")
        verdicts = verify(pending)
        for iid, frag in pending:
            problem = verdicts.get(iid)
            if problem:
                excluded.append(f"{name}: {frag} ({iid}) -> {problem}")
                continue
            results.setdefault(name, []).append((iid, frag))
        print(f"{name}: {len(results.get(name, []))} vérifiés / {len(canon)} canon, "
              f"{sum(1 for iid, _ in pending if verdicts.get(iid))} exclus")

    if failures:
        print("\nFATALES (canon introuvable) :")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    if excluded:
        print("\nEXCLUS (non fatal — verdict/identifiant) :")
        for e in excluded:
            print("  -", e)

    header = '''"""
Sections thématiques Enfant — listes officielles VÉRIFIÉES (CHANTIER 2).

Chaque identifiant IMDb a été RÉSOLU puis CONFIRMÉ sur IMDb réel par
tools/build_kids_lists.py (recherche de suggestion + fiche GraphQL + verdict
Enfant 12 ans + affiche). Aucun identifiant n'est supposé : régénérer le
module (python3 tools/build_kids_lists.py) revalide l'intégralité.

Le rendu final reste filtré par kids_gate.kid_pool_verdict + Common Sense
Media (le plus strict gagne) ; un identifiant qui ne correspondrait plus au
fragment attendu est AUTO-REJETÉ au moment du rendu (jamais rendu à l'écran).
"""

'''
    names = {"kids_pixar": "KIDS_PIXAR", "kids_disney": "KIDS_DISNEY",
             "kids_cartoons": "KIDS_CARTOONS"}
    body_lines = []
    for name, _ in SECTIONS:
        body_lines.append(f"{names[name]} = [")
        for iid, frag in results.get(name, []):
            frag_esc = frag.replace('"', "'")
            body_lines.append(f'    ("{iid}", "{frag_esc}"),')
        body_lines.append("]\n")
    module = (
        header
        + "\n".join(body_lines)
        + "\nSECTIONS = {\n"
        + '    "kids_pixar": KIDS_PIXAR,\n'
        + '    "kids_disney": KIDS_DISNEY,\n'
        + '    "kids_cartoons": KIDS_CARTOONS,\n'
        + "}\n"
    )
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "modules", "kids_sources.py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(module)
    print(f"\n{path} régénéré")


if __name__ == "__main__":
    main()
