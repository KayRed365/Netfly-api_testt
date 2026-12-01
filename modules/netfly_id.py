"""
Identifiants opaques Netfly.

Règle produit : aucune URL de source et aucun identifiant IMDb ne doit apparaître
dans les liens exposés au navigateur. Le front ne manipule que des jetons du type
"nf_Q2xhc3NpZmllZA", que seuls l'API et le front savent utiliser.

Conception (sans état, compatible plusieurs workers et plusieurs répliques) :
  - la référence interne (ex. "t|tt0944947|series") est chiffrée par un flux XOR
    dérivé de HMAC-SHA256 avec un secret de service ;
  - une étiquette HMAC de 8 octets authentifie le jeton : un jeton modifié ou
    forgé est rejeté ;
  - le jeton est déterministe, donc un même film a toujours le même lien, ce
    qui permet favoris, partage et cache navigateur.

Le navigateur ne peut ni lire la référence, ni fabriquer un jeton valide.
Le secret vient de NETFLY_ID_SECRET, à défaut d'API_KEY.
"""

import base64
import hashlib
import hmac
import os

_PREFIX = "nf_"
_TAG_LEN = 8


def _secret():
    value = os.environ.get("NETFLY_ID_SECRET") or os.environ.get("API_KEY") or ""
    if not value:
        raise RuntimeError("NETFLY_ID_SECRET ou API_KEY requis pour les identifiants")
    return value.encode("utf-8")


def _keystream(secret, length):
    out = b""
    counter = 0
    while len(out) < length:
        out += hmac.new(
            secret, b"netfly-ks:" + counter.to_bytes(4, "big"), hashlib.sha256
        ).digest()
        counter += 1
    return out[:length]


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text):
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def encode(reference):
    """Référence interne -> jeton public."""
    secret = _secret()
    plain = str(reference).encode("utf-8")
    cipher = bytes(a ^ b for a, b in zip(plain, _keystream(secret, len(plain))))
    tag = hmac.new(secret, b"netfly-tag:" + cipher, hashlib.sha256).digest()[:_TAG_LEN]
    return _PREFIX + _b64e(tag + cipher)


def decode(token):
    """Jeton public -> référence interne, ou None si le jeton est invalide."""
    token = str(token or "")
    if not token.startswith(_PREFIX) or len(token) > 2048:
        return None
    try:
        raw = _b64d(token[len(_PREFIX):])
    except (ValueError, TypeError):
        return None
    if len(raw) <= _TAG_LEN:
        return None
    tag, cipher = raw[:_TAG_LEN], raw[_TAG_LEN:]
    secret = _secret()
    expected = hmac.new(secret, b"netfly-tag:" + cipher, hashlib.sha256).digest()[:_TAG_LEN]
    if not hmac.compare_digest(tag, expected):
        return None
    plain = bytes(a ^ b for a, b in zip(cipher, _keystream(secret, len(cipher))))
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError:
        return None
