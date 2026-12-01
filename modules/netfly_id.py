"""
Identifiants opaques Netfly.

Règle produit : aucune URL de source et aucun identifiant IMDb ne doit apparaître
dans les liens exposés au navigateur. Le front ne manipule que des jetons du type
"nf_9f2c1ab4d7e0", que seuls l'API et le front savent interpréter.

Le jeton est un HMAC-SHA256 tronqué de la référence interne, dérivé d'un secret
de service. Il n'est donc pas réversible côté client : la traduction jeton ->
référence se fait exclusivement côté serveur, via la table de source_link.

Le secret est stable entre redémarrages : il vient de NETFLY_ID_SECRET si elle
existe, sinon d'API_KEY. Un jeton resté dans un favori continue donc de
fonctionner après un redéploiement.
"""

import hashlib
import hmac
import os

_PREFIX = "nf_"
_LENGTH = 16


def _secret():
    value = os.environ.get("NETFLY_ID_SECRET") or os.environ.get("API_KEY") or ""
    if not value:
        raise RuntimeError("NETFLY_ID_SECRET ou API_KEY requis pour les identifiants")
    return value.encode("utf-8")


def make(*parts):
    """Fabrique un jeton stable à partir d'une référence interne.

    make("tt0944947", "series") renvoie toujours le même jeton pour un secret
    donné, ce qui permet de mettre les fiches en cache côté navigateur.
    """
    message = "\x1f".join(str(part) for part in parts).encode("utf-8")
    digest = hmac.new(_secret(), message, hashlib.sha256).hexdigest()
    return _PREFIX + digest[:_LENGTH]


def looks_valid(token):
    token = str(token or "")
    if not token.startswith(_PREFIX):
        return False
    body = token[len(_PREFIX) :]
    if len(body) != _LENGTH:
        return False
    return all(char in "0123456789abcdef" for char in body)
