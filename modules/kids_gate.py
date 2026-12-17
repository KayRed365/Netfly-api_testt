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
   on lit ses certifications multi-pays. CHANTIER 7 (rangees Enfant vides) :
   l'age de reference est celui du MARCHE PRIMAIRE (US puis FR puis GB/CA/AU/BR/DE,
   le plus eleve parmi ces pays). Avant, on prenait le max sur les ~50 pays de la
   fiche : un code exotique ambigu (l'« ID:R » indonesien lu « R » americain -> 17,
   MV:PG, PH:PG-13...) bloquait des titres G mondiaux (Inside Out, Mickey Mouse) et
   les rangees Enfant tombaient a 3-10 titres. La preuve adulte reste globale :
   une classification clairement adulte (>= 16, TV-MA, NC-17, MA15+...) d'importe
   quel pays ecarte le titre. Pride and Prejudice reste bloque pour un profil de
   12 ans (US:TV-PG -> 13). Un titre sans aucune classification reste 18+ (le
   gate des listes decide ensuite du fail-open tolerant pour les pools Enfant).

   PHASE 3.2 (QA 2026-12 — « Gravity Falls n'est pas disponible pour les
   12 ans et moins ») : le max PARMI les marches primaires etait encore trop
   dur. Gravity Falls porte US:TV-Y7 (7) MAIS AUSSI CA:PG (13) : max(7,13)=13
   > 12 -> bloquee a tort. Desormais le marche primaire est choisi PAR ORDRE :
   US d'abord ; si les US ne classent pas le titre, FR, puis GB/CA/AU/BR/DE.
   Un seul pays de reference decide de l'age de base ; la preuve adulte
   globale (>= 16, codes adultes univoques) releve toujours l'age. C'est la
   meme regle que le client (netfly-pwa src/lib/age-rating.ts).

2. Genres et type (rapide, sans requete supplementaire) : les cartes de classement et
   de recherche n'ont pas de certification. On ecarte alors tout titre dont un genre
   est clairement adulte (Horreur, Thriller, Guerre, erotique...). C'est un garde-fou
   grossier mais immediat, complete par la classification des que la fiche est chargee.

En cas de doute, on cache.

CHANTIER TOP ENFANT v3 (2026-12-13) : le pool des rangees Enfant (kids_*) est
desormais construit par la recherche avancee IMDb — tri popularite (moviemeter),
genres Animation (16) + Family (10751). Chaque carte porte SES certifications ;
`kid_pool_verdict` applique le filtre « certificates=US:G,US:PG » du site (+ les
equivalents TV-Y/TV-G/TV-Y7/TV-PG sans lesquels aucune serie n'existerait), avec
fail-closed : un titre sans classification US claire ne peut plus etre un film de
1993 ou une parodie qui s'invite dans le Top Enfant. Les cartes des CLASSEMENTS
generaux (trending/search) gardent la barriere stricte `title_allowed` (PG -> 13)
pour ne pas regresser le CHANTIER 5.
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
    # Royaume-Uni (BBFC) : « U » (non prefixe) = tous publics.
    "UC": 0, "U": 0, "PG-UK": 13, "12A": 12, "15": 15, "R18": 18,
    # Australie (_classification courante sur les fiches multi-pays)
    "MA15+": 18,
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

# PHASE 3.2 : marche primaire PAR ORDRE (plus « le max parmi »). US d'abord :
# c'est le marche de production dominant sur IMDb et le plus finement classe
# (TV-Y7 pour Gravity Falls). FR en deuxieme ; les autres grands marches en
# repli. Un seul pays de reference decide de l'age de base.
_PRIMARY_ORDER = ("US", "FR", "GB", "CA", "AU", "BR", "DE")

# Seuil de preuve adulte : a partir de 16 ans, n'importe quel pays (US, FR,
# AR:16, KR:18, ID:17+...) suffit a ecarter un titre d'un profil Enfant.
_ADULT_FLOOR = 16

# Classifications unambiguement adultes. Un « R » isole hors US/GB n'est PAS une
# preuve adulte : plusieurs pays ont des systemes sans rapport (l'Indonesie
# n'utilise pas « R », IMDb liste parfois des codes orphelins).
#
# CHANTIER 2 (QA 2026-12-17) : « 18+ » SORT du set. C'est un SUFFIXE GENERIQUE
# que plusieurs pays accolent a leur code local (RU:18+, TR:18+, ID:18+...) et
# IMDb agregge parfois DEUX classifications du meme pays contradictoires —
# preuve reelle : My Little Pony porte « RU:0+ » ET « RU:18+ » sur la meme
# fiche ; Lightyear porte TR:18+ alors que l'US:PG. Avec 250 certifications
# par fiche (le relevé complet), ces codes exotiques surgissent partout et
# niquaient des titres G mondiaux — exactement la classe de bug corrige par
# le CHANTIER 7 (ID:R indonésien) et le BUG 3 (MY:18PL sur le Grinch).
# Le chiffre d'un code exotique continue de decider du MARCHE PRIMAIRE quand
# son pays est le premier classé (ID:16+ seul sur la fiche -> 16) et reste lu
# par l'extraction numérique ; il ne releve plus un titre G mondial.
_ADULT_ONLY_RATINGS = {"TV-MA", "NC-17", "X", "AO", "R18", "MA15+"}

# ---------------------------------------------------------------------------
# CHANTIER TOP ENFANT v3 : pool des rangees Enfant (kids_*).
#
# Directive : le Top Enfant est construit par la recherche avancee IMDb triee
# par popularite (moviemeter) sur les genres Animation (16) + Family (10751),
# avec le filtre de certification « certificates=US:G,US:PG ». Les codes TV
# (TV-Y, TV-G, TV-Y7, TV-Y7-FV, TV-PG) sont les equivalents series de G/PG :
# sans eux, aucune serie n'existerait dans le pool.
# ---------------------------------------------------------------------------

# Codes US qui donnent entree au pool (G et PG du site + equivalents TV).
_KID_US_CERTS = {"G", "TV-Y", "TV-G", "TV-Y7", "TV-Y7-FV", "PG", "TV-PG"}

# Codes US strictement au-dessus du plafond du pool : presence = rejet, meme si
# un autre code US « kid » coexiste (ex. Black Clover : TV-14 + TV-PG).
_US_TOO_OLD = {"PG-13", "TV-14", "R", "NC-17", "X", "AO", "TV-MA", "MA15+", "18+"}

# Pour un profil de moins de 7 ans : uniquement les codes « tout public » US.
_US_ALL_AGES = {"G", "TV-Y", "TV-G"}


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


def _rating_to_age(cert):
    """(age, preuve_adulte) pour une certification « PAYS:code », ou (None, False)."""
    if not cert:
        return None, False
    country, _, rating = str(cert).partition(":")
    country = country.strip().upper()
    rating = rating.strip().upper()
    if not rating:
        return None, False
    # « R » sans pays americain/britannique : systeme etranger ou code orphelin
    # (l'Indonesie n'utilise pas « R ») — on ne retient que des chiffres.
    if rating == "R" and country not in ("US", "GB"):
        m = re.search(r"(\d{1,2})", rating)
        return (int(m.group(1)) if m else None), False
    if rating in _RATING_AGE:
        age = _RATING_AGE[rating]
    else:
        m = re.search(r"(\d{1,2})", rating)
        if not m:
            return None, False
        age = int(m.group(1))
    # CHANTIER 2 : la preuve adulte est reservee aux codes UNIVOQUES
    # (_ADULT_ONLY_RATINGS). Un chiffre etranger >= 16 ne releve PLUS un
    # titre G mondial (parite avec le client age-rating.ts, BUG 3) : le pays
    # du code decide du marche primaire quand c'est LUI le premier classé.
    adult = rating in _ADULT_ONLY_RATINGS
    return age, adult


def us_certifications(card):
    """Ensemble des codes US portes par une carte (ex. {"PG", "TV-PG"})."""
    out = set()
    for cert in card.get("certifications") or []:
        country, _, rating = str(cert).partition(":")
        rating = rating.strip().upper()
        if country.strip().upper() == "US" and rating:
            out.add(rating)
    return out


def kid_pool_verdict(card, max_age=None):
    """Verdict Enfant pour les cartes du POOL (rangees kids_*), carte porteuse
    de ses certifications (recherche avancee IMDb). Jamais d'exception.

    Regles (directive « certificates=US:G,US:PG ») :
      1. preuve adulte UNAMBIGUE toutes pays — uniquement les codes reserves
         aux adultes (_ADULT_ONLY_RATINGS : TV-MA, NC-17, X, AO, R18, MA15+,
         18+). Les codes numeriques exotiques (RU:16+, SG:NC16) ne comptent
         PAS : ils refletaient deja la conservatism local et rejetaient des
         titres G mondiaux (Mr. Bean portait un RU:16+) — c'est exactement le
         piege corrige par le CHANTIER 7 pour le marche primaire ;
      2. classification US : au moins un code dans G/TV-Y/TV-G/TV-Y7/TV-Y7-FV/
         PG/TV-PG, et AUCUN code strictement au-dessus (PG-13, TV-14, R...)
         ni age numerique US >= 14 ;
      3. profil < 7 ans : G/TV-Y/TV-G uniquement.
    Un titre sans classification US exploitable est rejete (fail-closed) :
    c'est ce qui expulse definitivement parodies, courts obscurs et vieux
    films sans classification du Top Enfant.
    """
    try:
        certs = card.get("certifications") or []
        for cert in certs:
            rating = str(cert).partition(":")[2].strip().upper()
            if rating in _ADULT_ONLY_RATINGS:
                return False
        us = us_certifications(card)
        if not us:
            return False
        if not (us & _KID_US_CERTS):
            return False
        if us & _US_TOO_OLD:
            return False
        for rating in us:
            age, adult = _rating_to_age("US:{}".format(rating))
            if adult or (age is not None and age >= 14):
                return False
        if max_age is not None and max_age < 7:
            return bool(us & _US_ALL_AGES)
        return True
    except Exception:
        return False


def age_from_certifications(certs):
    """Age requis pour la barriere Enfant (marche primaire + preuve adulte).

    certs : liste de chaines comme ["US:TV-MA", "FR:-12"]. Vide ou None -> 18.

    1. Marche primaire PAR ORDRE (PHASE 3.2) : US decide ; si les US ne
       classent pas le titre, FR, puis GB/CA/AU/BR/DE. L'age de base est le
       plus eleve parmi les classifications DU SEUL pays de reference — plus
       jamais le max multi-pays qui hissait Gravity Falls (US:TV-Y7 + CA:PG)
       a 13 ans et la bloquait pour un profil de 12 ans.
    2. Preuve adulte : toute classification clairement adulte (>= 16) d'un
       autre pays releve l'age (max strict). Les codes ambigus d'un pays
       exotique ne bloquent plus un titre G mondial.
    """
    if not certs:
        return 18
    by_country = {}
    adult_proof = 0
    loose_max = 0
    for cert in certs:
        age, adult = _rating_to_age(cert)
        if age is None:
            continue
        loose_max = max(loose_max, age)
        if adult:
            adult_proof = max(adult_proof, age)
        country = str(cert).partition(":")[0].strip().upper()
        known = by_country.get(country)
        if known is None or age > known:
            by_country[country] = age
    for country in _PRIMARY_ORDER:
        if country in by_country:
            return max(by_country[country], adult_proof)
    return loose_max if loose_max else 18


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


# ---------------------------------------------------------------------------
# CHANTIER 2 — source INDEPENDANTE : Common Sense Media (age recommande).
#
# La classification IMDb (MPAA US, CNC FR, BBFC GB, FSK DE...) reste le marche
# primaire, mais la mission QA demande une source INDEPENDANTE, orientee
# « adaptation reelle d'un enfant » : Death Note porte US:TV-14 (14 ans) mais
# CSM recommande 16+ ; un documentaire TV-G passe la classification mais
# n'est pas un contenu « Enfant ». Regle retenue, le PLUS STRICT GAGNE :
#   - CSM connu ET > max_age -> titre bloque (Death Note 16 > 12) ;
#   - CSM inconnu (fiche absente, amont indisponible) -> la classification
#     IMDb decide seule (l'absence d'une fiche CSM ne bloque JAMAIS).
# Les ages sont caches 7 jours (fiche trouvee) / 2 jours (fiche absente) et
# le budget de consultation est borne (csm_ages_for) : chaque construction
# de rangee consulte au plus N fiches CSM.
# ---------------------------------------------------------------------------


def csm_verdict(card, max_age):
    """True si la carte est BLOQUEE par Common Sense Media (le plus strict).

    card doit porter csm_age (entier) ou rien. max_age None -> jamais bloque.
    """
    if max_age is None:
        return False
    age = card.get("csm_age")
    return isinstance(age, int) and age > max_age
