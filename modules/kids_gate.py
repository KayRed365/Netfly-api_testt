"""
Barriere Enfant cote serveur.

Pourquoi cote serveur
---------------------
Avant, le profil Enfant filtrait les listes dans le navigateur, apres reception.
L'affiche d'un film interdit descendait donc jusqu'au client, puis etait retiree :
l'enfant pouvait l'apercevoir une fraction de seconde, et le filtrage reposait sur
la bonne foi du code client. La barriere doit etre cote serveur : un titre au-dessus
de l'age du profil ne doit jamais quitter l'API.

Deux niveaux de controle, du plus sur au plus rapide :

1. Classification (certifications) : quand on connait la fiche complete d'un titre,
   on lit ses certifications multi-pays et on retient l'age LE PLUS ELEVE (mode strict,
   comme le client age-rating.ts). Un seul pays laxiste ne suffit donc pas a faire
   passer un film violent. Un titre sans aucune classification est traite comme 18+.

2. Genres et type (rapide, sans requete supplementaire) : les cartes de classement et
   de recherche n'ont pas de certification. On ecarte alors tout titre dont un genre
   est clairement adulte (Horreur, Thriller, Guerre, erotique...). C'est un garde-fou
   grossier mais immediat, complete par la classification des que la fiche est chargee.

Les deux gates sont volontairement stricts : en cas de doute, on cache.
"""

import re

# Classifications -> age minimal. Couvre les grands systemes (US, FR, UK, DE, etc.).
# La cle est comparee en MAJUSCULES, sans le prefixe pays ("US:TV-MA" -> "TV-MA").
# CHANTIER 5 : PG / TV-PG / PG-UK passent de 7 a 13, alignes sur le client
# (PWA age-rating.ts). Avant, un profil Enfant de 12 ans recevait des films PG
# (Pride and Prejudice) depuis trending/charts/search : desormais PG est bloque
# jusqu'a 13 ans inclus dans le profil ; a 13 ans il redevient visible.
_RATING_AGE = {
    # Etats-Unis (MPAA / TV)
    "G": 0, "TV-Y": 0, "TV-G": 0, "TV-Y7": 7, "TV-Y7-FV": 7,
    "PG": 13, "TV-PG": 13, "PG-13": 13, "TV-14": 14,
    "R": 17, "NC-17": 18, "TV-MA": 17, "NR": 18, "UNRATED": 18,
    # France (CNC)
    "TOUS PUBLICS": 0, "TOUT PUBLIC": 0, "U": 0,
    "-10": 10, "-12": 12, "-16": 16, "-18": 18,
    "10": 10, "12": 12, "16": 16, "18": 18,
    # Royaume-Uni (BBFC)
    "UC": 0, "PG-UK": 13, "12A": 12, "15": 15, "R18": 18,
    # Allemagne (FSK)
    "FSK 0": 0, "FSK 6": 6, "FSK 12": 12, "FSK 16": 16, "FSK 18": 18,
    "0": 0, "6": 6,
}

# Genres clairement adultes : un seul suffit a ecarter une carte quand on n'a pas
# la classification. Volontairement large.
_ADULT_GENRES = {
    "horror", "horreur", "thriller", "war", "guerre", "crime",
    "film-noir", "adult", "erotique", "erotic",
}

# Garde-fou : un enfant est un profil dont max_age <= cette borne.
_KID_CEILING = 17


def wants_kids_gate():
    """Lit kids/max_age de la requete Flask. Retourne max_age (int) ou None."""
    from flask import request

    kids = (request.args.get("kids") or "").strip().lower()
    if kids not in ("1", "true", "yes", "on"):
        return None
    try:
        max_age = int(request.args.get("max_age", 12))
    except (TypeError, ValueError):
        max_age = 12
    # On borne : un "profil enfant" a max_age >= 18 reviendrait a tout montrer.
    return max(0, min(max_age, _KID_CEILING))


def _rating_to_age(rating):
    if not rating:
        return None
    key = str(rating).split(":")[-1].strip().upper()
    if key in _RATING_AGE:
        return _RATING_AGE[key]
    m = re.search(r"(\d{1,2})", key)
    return int(m.group(1)) if m else None


def age_from_certifications(certs):
    """Age requis le plus ELEVE parmi les classifications (mode strict).

    certs : liste de chaines comme ["US:TV-MA", "FR:-12"]. Vide ou None -> 18.
    """
    if not certs:
        return 18
    ages = [a for a in (_rating_to_age(c) for c in certs) if a is not None]
    return max(ages) if ages else 18


def card_is_adult_by_genre(card):
    """Garde-fou rapide : True si un genre de la carte est clairement adulte."""
    for g in card.get("genres") or []:
        if str(g).strip().lower() in _ADULT_GENRES:
            return True
    return False


# Genres « enfants » pour composer les pools Enfant : l'Intersection avec les
# genres de la carte suffit (les cartes GraphQL portent deja leurs genres).
_KID_POOL_GENRES = {"animation", "family"}


def card_is_kid_genre(card):
    """True si la carte porte un genre enfant (animation/family)."""
    for g in card.get("genres") or []:
        if str(g).strip().lower() in _KID_POOL_GENRES:
            return True
    return False


def filter_cards_by_genre(cards, max_age):
    """Retire les cartes au genre adulte quand le profil est un enfant jeune.

    Ne touche a rien si max_age est None. Au-dessus de 15, on laisse passer :
    le garde-fou par genre vise les jeunes profils, la classification fait le reste.
    """
    if max_age is None:
        return cards
    if max_age >= 15:
        return cards
    return [c for c in cards if not card_is_adult_by_genre(c)]


def title_allowed(details, max_age):
    """True si la fiche complete est autorisee pour l'age donne (classification stricte)."""
    if max_age is None:
        return True
    return age_from_certifications(details.get("certifications")) <= max_age
