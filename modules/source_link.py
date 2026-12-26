"""
Traduction entre références internes et jetons publics Netfly.

Format des références (jamais visibles côté navigateur) :
  t|<imdb_id>|<kind>        une fiche (film ou série)
  s|<provider>|<url>        un lien de lecture sur un hébergeur

Sans état : tout jeton est décodable par n'importe quel worker (voir netfly_id).
"""

import re

from . import netfly_id

_IMDB_RE = re.compile(r"^tt\d{5,12}$")
_KINDS = {"movie", "series"}


def title_token(imdb_id, kind):
    kind = kind if kind in _KINDS else "movie"
    return netfly_id.encode("t|{}|{}".format(imdb_id, kind))


def resolve_title(token):
    reference = netfly_id.decode(token)
    if not reference or not reference.startswith("t|"):
        # Phase 5.4 (P0-2) — recherche par ID IMDb : un ID brut « tt0123456 »
        # collé dans la barre de recherche est accepté directement. C'est une
        # ENTREE (jamais une sortie) : aucune fuite — les réponses passent
        # toujours par strip_title / remember_titles qui ré-encodent les ids.
        raw = str(token or "").strip().lower()
        if _IMDB_RE.match(raw):
            return {"imdb_id": raw, "kind": "movie"}
        return None
    parts = reference.split("|")
    if len(parts) != 3 or not _IMDB_RE.match(parts[1]) or parts[2] not in _KINDS:
        return None
    return {"imdb_id": parts[1], "kind": parts[2]}


def source_token(url, provider):
    return netfly_id.encode("s|{}|{}".format(provider, url))


def resolve_source(token):
    reference = netfly_id.decode(token)
    if not reference or not reference.startswith("s|"):
        return None
    _, provider, url = reference.split("|", 2)
    return {"provider": provider, "url": url}


def remember_titles(cards):
    """Remplace l'ID IMDb de chaque carte par un jeton Netfly."""
    out = []
    for card in cards or []:
        imdb_id = card.get("imdb_id")
        if not imdb_id:
            continue
        copy = dict(card)
        copy["id"] = title_token(imdb_id, copy.get("kind") or "movie")
        copy.pop("imdb_id", None)
        copy.pop("popularity_rank", None)
        out.append(copy)
    return out


def strip_title(details):
    """Même traitement pour une fiche complète : aucun identifiant externe ne sort."""
    if not details:
        return details
    copy = dict(details)
    imdb_id = copy.pop("imdb_id", None)
    if imdb_id:
        copy["id"] = title_token(imdb_id, copy.get("kind") or "movie")
    copy["cast"] = [{k: v for k, v in p.items() if k != "id"} for p in copy.get("cast", [])]
    copy["crew"] = [{k: v for k, v in p.items() if k != "id"} for p in copy.get("crew", [])]
    return copy


def strip_episodes(episodes):
    return [{k: v for k, v in e.items() if k != "imdb_id"} for e in episodes or []]
