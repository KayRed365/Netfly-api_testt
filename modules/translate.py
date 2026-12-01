"""
Traduction automatique des textes du catalogue (titres et resumes d'episodes,
synopsis restes en anglais).

Moteur : point d'acces public de Google Traduction (client "gtx"), gratuit et
sans cle. Teste depuis Railway le 2026-12-01 : 200, traduction de bonne qualite
qui garde le contexte de la phrase entiere.
Repli : MyMemory (gratuit, ~5000 mots/jour sans cle).

Regles :
  - on ne traduit que ce qui est detecte en anglais (jamais du francais) ;
  - on traduit des phrases completes, jamais mot a mot, pour garder le sens ;
  - tout est mis en cache 30 jours : un meme episode n'est traduit qu'une fois ;
  - en cas d'echec, on renvoie le texte d'origine (jamais un champ vide).
"""

import logging
import re
from concurrent.futures import ThreadPoolExecutor

import requests

from . import imdb_core

log = logging.getLogger("netfly.translate")

GTX = "https://translate.googleapis.com/translate_a/single"
MYMEMORY = "https://api.mymemory.translated.net/get"
TTL = 30 * 24 * 3600
_POOL = ThreadPoolExecutor(max_workers=6)

# Indices tres simples : suffisent pour distinguer anglais / francais sur des
# resumes de quelques phrases, sans dependance supplementaire.
_EN = re.compile(
    r"\b(the|and|with|his|her|their|when|after|while|who|is|are|was|to|of|in|on|must|tries|finds)\b",
    re.I,
)
_FR = re.compile(
    r"\b(le|la|les|et|avec|son|sa|ses|leur|quand|apres|pendant|qui|est|sont|une|des|du|dans)\b",
    re.I,
)


def looks_english(text):
    if not text or len(text) < 3:
        return False
    en = len(_EN.findall(text))
    fr = len(_FR.findall(text))
    if en == 0 and fr == 0:
        # Titre court sans mot outil ("Pilot", "Red Tide") : on le traduit
        # seulement s'il est en ASCII pur, sans accent francais.
        return bool(re.fullmatch(r"[A-Za-z0-9 ,.'!?:&-]+", text)) and len(text) < 60
    return en > fr


def _gtx(text, target):
    response = requests.get(
        GTX,
        params={"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": text},
        headers={"User-Agent": imdb_core.UA},
        timeout=8,
    )
    response.raise_for_status()
    data = response.json()
    return "".join(part[0] for part in (data[0] or []) if part and part[0]).strip()


def _mymemory(text, target):
    response = requests.get(
        MYMEMORY,
        params={"q": text[:480], "langpair": "en|{}".format(target)},
        timeout=8,
    )
    response.raise_for_status()
    return ((response.json() or {}).get("responseData") or {}).get("translatedText") or ""


def translate(text, target="fr"):
    if not text or target == "en" or not looks_english(text):
        return text
    key = "tr:{}:{}".format(target, hash(text))
    cached = imdb_core._cache_get(key)
    if cached is not None:
        return cached
    out = None
    for engine in (_gtx, _mymemory):
        try:
            out = engine(text, target)
            if out:
                break
        except Exception:
            log.warning("traduction %s en echec", engine.__name__)
    out = out or text
    imdb_core._cache_set(key, out, ttl=TTL)
    return out


def translate_fields(items, fields, target="fr"):
    """Traduit en parallele les champs donnes d'une liste de dicts, sur place."""
    jobs = []
    for item in items or []:
        for field in fields:
            value = item.get(field)
            if value and looks_english(value):
                jobs.append((item, field, _POOL.submit(translate, value, target)))
    for item, field, future in jobs:
        try:
            translated = future.result(timeout=12)
            if translated and translated != item.get(field):
                item[field + "_original"] = item.get(field)
                item[field] = translated
        except Exception:
            pass
    return items
