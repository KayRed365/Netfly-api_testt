"""
Common Sense Media — source de classification par age (CHANTIER 2, QA 2026-12-17).

Pourquoi
--------
Les certifications multi-pays d'IMDb (MPAA US, CNC FR, BBFC GB, FSK DE, ACB AU)
decident deja du gate Enfant. Le chantier QA demande une source INDEPENDANTE,
orientee « adaptation reelle » : Common Sense Media publie pour chaque film ou
serie un âge recommande (data-age="16" pour Death Note, data-age="4" pour
Bluey). Accessibilite verifiee le 2026-12-17 : les pages /movie-reviews/<slug>
et /tv-reviews/<slug> repondent HTTP 200 sans protection bot (curl UA
navigateur), le champ data-age est present dans le HTML.

Regles d'integration
--------------------
- Le plus strict gagne : si le CSM est plus age que la certification IMDb, le
  titre est bloque. C'est la demande « enrichir avec la classification la plus
  stricte de ces sources ».
- Recherche par slug de titre sur les deux familles d'URL (movie-reviews,
  tv-reviews) avec variantes (sous-titre coupe, anne). Un 404 est NEGATIF
  (cache plus court) : absence de fiche CSM ne bloque JAMAIS un titre.
- Budget de temps : chaque appel a un timeout court, et le pool ne consulte
  CSM que pour N titres par construction de rangee (les resultats sont caches
  7 jours, les echecs 2 jours).
"""

import logging
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

_CSM_POOL = ThreadPoolExecutor(max_workers=6)

log = logging.getLogger("netfly.csm")

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_AGE_RE = re.compile(r'data-age="(\d{1,2})"')
_TITLE_RE = re.compile(r'data-title="([^"]{1,120})"')
_TIMEOUT_S = 4.0

# Cache processus (celui d'imdb_core) : slug -> valeur. Les 404 sont negatif
# (None). La memoire de secours n'assure que les tests unitaires sans reseau.
try:
    from . import imdb_core

    def _cache_get(key):
        return imdb_core._cache_get("csm:" + key)

    def _cache_set(key, value, ttl):
        imdb_core._cache_set("csm:" + key, value, ttl)

except Exception:  # pragma: no cover - fallback memoire pour les tests unitaires
    _MEM = {}

    def _cache_get(key):
        item = _MEM.get(key)
        if not item:
            return None
        value, ts, ttl = item
        if time.time() - ts > ttl:
            return None
        return value if value is not None else "miss"

    def _cache_set(key, value, ttl):
        _MEM[key] = (value, time.time(), ttl)


def slugify(title):
    """Slug CSM : minuscules, alphanumeriques et tirets (comme leurs URLs)."""
    s = str(title or "").lower()
    s = s.replace("&", "and")
    s = re.sub(r"[’'\".,!?()_:]", " ", s)
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s


def slug_variants(title):
    """Variantes de slug a tenter, dans l'ordre."""
    base = slugify(title)
    variants = []
    if base:
        variants.append(base)
    # Sous-titre coupe (« Star Wars: Episode IV - A New Hope » -> star-wars)
    head = base.split("-")[0] if "-" in base else base
    # Coupe au deux-points AVANT slugify : titre principal sans le sous-titre.
    main = slugify(str(title or "").split(":")[0])
    if main and main not in variants:
        variants.append(main)
    if head and head not in variants and len(head) > 2:
        variants.append(head)
    return variants[:4]


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def _fetch_age(path):
    """(age, csm_title) depuis une page de review CSM, ou (None, None)."""
    url = "https://www.commonsensemedia.org/" + path
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as r:
            html = r.read(600_000).decode("utf-8", errors="ignore")
    except Exception as e:
        log.warning("[csm] %s indisponible : %s", path, e.__class__.__name__)
        return None, None
    m = _AGE_RE.search(html)
    if not m:
        return None, None
    t = _TITLE_RE.search(html)
    return int(m.group(1)), (t.group(1) if t else None)


def csm_age(title, kind=None, year=None):
    """Âge CSM pour un titre, ou None (fiche absente / amont indisponible).

    `kind` ('movie'/'series') oriente l'ordre des familles d'URL ; les deux
    sont tentees quelle que soit la valeur (CSM range parfois les animes TV
    sous movie-reviews, et inversement).
    """
    variants = slug_variants(title)
    if not variants:
        return None
    families = ["movie-reviews", "tv-reviews"]
    if kind == "movie":
        families = families  # les deux familles dans tous les cas
    cache_key = "age:{}:{}".format(_norm(title), int(year or 0))
    cached = _cache_get(cache_key)
    if cached is not None:
        return None if cached == "miss" else cached
    target = _norm(title)
    for variant in variants:
        for family in families:
            path = f"{family}/{variant}"
            age, csm_title = _fetch_age(path)
            if age is None:
                continue
            # Verification lache : la fiche CSM doit ressembler au titre
            # demande (sinon le slug est tombe sur un autre film homonyme).
            if csm_title and target and _norm(csm_title)[:14] != target[:14]:
                continue
            _cache_set(cache_key, age, 7 * 24 * 3600)
            return age
    # Negatif cache plus court : une fiche peut etre ajoutee plus tard.
    _cache_set(cache_key, "miss", 2 * 24 * 3600)
    return None


def csm_ages_for(cards, max_titles=25):
    """Enrichit les cartes (en place) avec card['csm_age'] — budget borne.

    Ne consulte CSM que pour les `max_titles` premieres cartes sans âge connu ;
    les resultats (y compris les echecs) sont caches, donc les appels suivants
    de la meme rangee ne re-demandent rien.
    """
    todo = []
    for card in cards or []:
        if len(todo) >= max_titles:
            break
        if "csm_age" not in card:
            todo.append(card)
    if not todo:
        return cards

    def enrich(card):
        card["csm_age"] = csm_age(card.get("title"), card.get("kind"), card.get("year"))

    # CHANTIER 2 (charge CI) : consultations PARALLELES (6 fils) — une rangee
    # froide ne bloque plus un worker gunicorn pendant N x timeout.
    list(_CSM_POOL.map(enrich, todo))
    return cards
