"""
Table de correspondance entre jetons Netfly et références internes.

Rôle : permettre au front de n'utiliser que des jetons opaques, tout en laissant
le serveur retrouver l'identifiant IMDb d'une fiche et les liens de source
rattachés à cette fiche.

Implémentation volontairement simple pour cette étape : stockage mémoire par
worker, avec recalcul à la demande. Comme le jeton est déterministe (voir
netfly_id.make), un worker qui ne connaît pas encore un jeton peut le
reconstruire dès qu'il rencontre la référence correspondante. Le passage à Redis
est prévu au Sprint 1 ; le contrat de ce module ne changera pas.
"""

import threading

from . import netfly_id

_LOCK = threading.Lock()
_TITLES = {}   # jeton -> {"imdb_id", "kind"}
_SOURCES = {}  # jeton -> {"url", "provider", "kind"}
_MAX = 5000


def _store(table, token, value):
    with _LOCK:
        if len(table) >= _MAX:
            table.pop(next(iter(table)), None)
        table[token] = value
    return token


def title_token(imdb_id, kind):
    """Jeton public d'une fiche. Le front n'en voit jamais l'ID IMDb."""
    token = netfly_id.make("title", imdb_id, kind)
    return _store(_TITLES, token, {"imdb_id": imdb_id, "kind": kind})


def resolve_title(token):
    with _LOCK:
        return _TITLES.get(str(token or ""))


def source_token(url, provider, kind="movie"):
    """Jeton public d'un lien de source. L'URL du site scrapé reste côté serveur."""
    token = netfly_id.make("source", url)
    return _store(_SOURCES, token, {"url": url, "provider": provider, "kind": kind})


def resolve_source(token):
    with _LOCK:
        return _SOURCES.get(str(token or ""))


def remember_titles(cards):
    """Ajoute un jeton à chaque carte et retire l'identifiant IMDb de la réponse."""
    out = []
    for card in cards or []:
        imdb_id = card.get("imdb_id")
        if not imdb_id:
            continue
        copy = dict(card)
        copy["id"] = title_token(imdb_id, copy.get("kind") or "movie")
        copy.pop("imdb_id", None)
        out.append(copy)
    return out


def strip_title(details):
    """Même traitement pour une fiche complète, casting et épisodes compris."""
    if not details:
        return details
    copy = dict(details)
    imdb_id = copy.pop("imdb_id", None)
    if imdb_id:
        copy["id"] = title_token(imdb_id, copy.get("kind") or "movie")
    for person in copy.get("cast", []) + copy.get("crew", []):
        person.pop("id", None)
    return copy


def strip_episodes(episodes):
    out = []
    for episode in episodes or []:
        copy = dict(episode)
        copy.pop("imdb_id", None)
        out.append(copy)
    return out


def clear():
    with _LOCK:
        _TITLES.clear()
        _SOURCES.clear()
