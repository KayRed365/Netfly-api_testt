"""
Module Live TV - Chaînes en direct (playlists ParaTV / Samsung TV Plus)

Port Python du module Node.js "Onyx TV" (modules/live.js) : Ming avait colle
le fichier JS d'origine tel quel dans ce repo Python, ce qui faisait planter
le process au boot ("SyntaxError: invalid character" sur les commentaires
`//`, puis `module.exports`/`express` introuvables). Ce fichier reprend la
meme taxonomie (genres, pays, qualite) et le meme parseur M3U, traduits en
Python, et expose les deux fonctions attendues par modules/__init__.py :
`extract_all_channels()` et `extract_channel_player(url)`.

Simplifications volontaires par rapport a la version Node (non bloquantes
pour l'affichage des chaines, a reprendre plus tard si besoin) :
- pas de proxy video cote serveur (manifest HLS rewriting / FR_PROXY) : le
  lecteur tape directement les flux, ce qui evite de consommer la bande
  passante/calcul du backend gratuit (deja un sujet traite ailleurs) ;
- pas de verification "isAlive" en tache de fond (ping des flux) ;
- resolution/qualite = uniquement ce que la playlist annonce dans le nom
  (ex. "[1080p]"), pas de lecture du manifeste HLS.
"""

import re
import unicodedata
import requests

PLAYLISTS = {
    "paratv": "https://raw.githubusercontent.com/Paradise-91/ParaTV/main/playlists/paratv/main/paratv.m3u",
    "samsung_fr": "https://raw.githubusercontent.com/Paradise-91/ParaTV/main/playlists/samsungtvplus/main/samsungtvplus.m3u",
}

FETCH_TIMEOUT = 20
PLAYLIST_REFRESH_INTERVAL = 60 * 60  # secondes

# ───────────────────── Taxonomie : genres & qualité ─────────────────────

CAT_LABELS = {
    "general": "Généraliste", "news": "Actualités", "sport": "Sport", "kids": "Enfants",
    "anime": "Anime", "movies": "Films", "series": "Séries", "music": "Musique",
    "radio": "Radio", "docs": "Docs & enquêtes", "life": "Cuisine & auto", "fun": "Divertissement",
    "ambient": "Ambiance", "adult": "Adulte (+18)", "other": "Autres",
}

CAT_RULES = [
    ("adult", r"\b(adult|adulte|xxx|porn|porno|playboy|hustler|brazzers|erotic|erotica|erotique|erotik|sexy|sex|naughty|penthouse|dorcel|redlight)\b|18\+|\+18"),
    ("general", r"^(tf1|france [2-5]|m6|arte|w9|tmc|tfx|6ter|nrj ?12|c8|cstar|t18|novo ?19|cherie 25|rmc story|rmc decouverte|france o|tf1 plus)$"),
    ("anime", r"\b(anime|animes|manga|naruto|aniverse|one piece|dragon ball|crunchyroll|beyblade|yu-?gi-?oh|inazuma|pokemon|bleach|toku|sailor moon|hunter x hunter|jojo)\b"),
    ("kids", r"\b(kids?|kidz|enfants?|jeunesse|junior|cartoons?|toons?|disney|nick|nickelodeon|gulli|tiji|boomerang|baby|bebe|pocoyo|peppa|maya l.?abeille|rabbids|barney|blippi|moonbug|bob l.?eponge|spongebob|paw patrol|pat.?patrouille|tortues ninja|masha|teletubbies|caillou|pingu|lapins cretins|mr\.? bean|charlotte aux fraises|h2o|monstres et creatures|supertoons|wasabi|totally spies|icarly|cocomelon)\b"),
    ("news", r"\b(news|info|infos|actualites?|journal|bfm|cnews|c news|lci|euronews|france 24|bloomberg|reuters|al jazeera|cnn|cnbc|sky news|i24|public senat|lcp|weather|meteo|newsmax|newsy|business|economie|bourse|parlementaire)\b"),
    ("sport", r"\b(sports?|foot|football|soccer|tennis|golf|rugby|basket|nba|nfl|nhl|mlb|ufc|mma|boxing|boxe|wwe|racing|moto|motor|f1|formula|cyclisme|velo|equidia|equitation|cheval|trot|galop|bein|eurosport|dazn|fifa|olympi\w*|l.?equipe|barca|psg|fight|surf|ski|billard|region \d+|racing \d+)\b"),
    ("fun", r"\b(catfish|les anges|reality|realite|hot ones|dhar mann|mrbeast|smosh|try guys)\b"),
    ("radio", r"\b(radio|france inter|sud radio|fun radio|skyrock)\b"),
    ("music", r"\b(music|musique|vevo|mtv|hits?|pop|rock|hip-?hop|rap|r&b|jazz|metal|k-?pop|kpop|clubbing|dance|nrj|karaoke|concerts?|rolling stones|stones)\b"),
    ("ambient", r"\b(vibes|fireplace|cozy|relax\w*|lofi|ambient|ambiance|chill)\b"),
    ("series", r"\b(series?|serien|novelas?|telenovelas?|sitcoms?|soap|k.?drama|plus belle la vie|un si grand soleil|un village francais|alerte a malibu|alerte cobra|rookie blue|degrassi|les filles d a cote|les riches pleurent|jodha|passion novelas|sci-?fi|zee one|zee tv)\b"),
    ("movies", r"\b(films?|filme|kino|cinema|cine|movies?|western|thriller|horror|horreur|polar|box office|action|comedies?|comedy|drames?|drama|romance|romantiques?|rakuten|trailers?|allocine|fantastique|classics?|moviesphere|brefcinema|nanar|bollywood)\b"),
    ("docs", r"\b(docs?|documentaires?|documentary|nature|animaux|discovery|natgeo|national geographic|bbc earth|history|histoire|science|space|cosmos|crime|crimes|enquetes?|faits divers|mayday|investigation|mystere|voyages?|travel|echappees|invitation au voyage|cap terre|destination|secrets|reportages?|accuse|homicide|intocrime|incroyables fortunes|alerte secours|au coeur du danger|epicurieux|jamy|dormir chez vous|ushuaia|ice pilots|wicked tuna)\b"),
    ("life", r"\b(cuisine|cook|cooking|chefs?|recettes?|gourmet|food|750g|saveurs|maison|deco|jardin|mecanic|auto|drive|top gear|bons plans)\b"),
    ("fun", r"\b(jeux|games?|quiz|millions|motus|z.?amours|reality|realite|les anges|catfish|arthur|juste pour rire|humour|variete|show|familles en scene|y.?a que la verite|dhar mann|brut|house of creators|comedians?)\b"),
]
CAT_RULES_COMPILED = [(cid, re.compile(pat)) for cid, pat in CAT_RULES]
ADULT_RE = CAT_RULES_COMPILED[0][1]

TAG_RULES = [
    ("anime", r"anime|manga"),
    ("kids", r"\b(kids?|kinder|enfants?|jeunesse|junior|ninos|bambini|criancas)\b"),
    ("news", r"news|nachrichten|actualit|informations?|noticias|notizie|\binfo\b"),
    ("sport", r"sport|fussball|fußball|football|soccer|futbol|calcio|motor|outdoors"),
    ("movies", r"\b(films?|filme|movies?|cine\w*|kino|sci-?fi|horror|western)\b"),
    ("series", r"\b(series?|serien|novelas?|telenovelas?|drama)\b"),
    ("docs", r"doku|\bdocs?\b|documentar|nature|history|science|wissen|crime|krimi|histoire|decouverte|wissenschaft"),
    ("music", r"music|musik|musique|musica|concert|karaoke"),
    ("ambient", r"ambient|ambiance|relax|chill"),
    ("life", r"food|cuisine|cook|home|garden|lifestyle|travel|voyage|auto\b|wohnen|reise"),
    ("fun", r"entertainment|comedy|reality|game ?shows?|divertissement|unterhaltung|pop culture|humor|\bshows?\b"),
    ("radio", r"radio"),
]
TAG_RULES_COMPILED = [(tid, re.compile(pat)) for tid, pat in TAG_RULES]
AMBIENT_OVERRIDE_RE = re.compile(r"vibes|fireplace|cozy|relax|lofi|ambient|storm|rain|ocean|island|fall|winter")

QUALITY_RANK = {"unknown": 0, "ld": 1, "sd": 2, "hd": 3, "fhd": 4, "4k": 5}


def norm_text(s):
    s = s or ""
    nfd = unicodedata.normalize("NFD", s)
    stripped = "".join(c for c in nfd if not unicodedata.combining(c))
    return stripped.lower()


def category_from_tag(tag, name):
    t = norm_text(tag)
    if not t:
        return None
    for cid, rx in TAG_RULES_COMPILED:
        if not rx.search(t):
            continue
        if cid == "music" and AMBIENT_OVERRIDE_RE.search(norm_text(name)):
            return "ambient"
        return cid
    return None


def categorize(name, group, genre_tag):
    g = (group or "").lower()
    n = re.sub(r"^\d+\.\s*", "", norm_text(name))
    if ADULT_RE.search(n):
        return "adult"
    from_tag = category_from_tag(genre_tag, name)
    if from_tag:
        return from_tag
    if g == "radio":
        return "radio"
    if g in ("equidia", "lequipe.fr"):
        return "sport"
    for cid, rx in CAT_RULES_COMPILED:
        if rx.search(n):
            return cid
    return "other"


def quality_of(height):
    if not height:
        return "unknown"
    if height >= 2000:
        return "4k"
    if height >= 1000:
        return "fhd"
    if height >= 700:
        return "hd"
    if height >= 460:
        return "sd"
    return "ld"


def height_from_tag(tag):
    if not tag:
        return None
    m = re.search(r"(\d{3,4})\s*[pi]\b", tag, re.IGNORECASE)
    if m:
        return int(m.group(1))
    if re.search(r"\b(4k|uhd)\b", tag, re.IGNORECASE):
        return 2160
    if re.search(r"\bfhd\b", tag, re.IGNORECASE):
        return 1080
    if re.search(r"\bhd\b", tag, re.IGNORECASE):
        return 720
    if re.search(r"\bsd\b", tag, re.IGNORECASE):
        return 480
    return None


# ───────────────────── Pays ─────────────────────
# Pas d'Intl.DisplayNames en Python : table statique (couvre les groupes/
# pays les plus frequents dans les playlists ParaTV/Samsung TV Plus).
COUNTRY_NAME_FR = {
    "FR": "France", "US": "États-Unis", "GB": "Royaume-Uni", "DE": "Allemagne", "ES": "Espagne",
    "IT": "Italie", "PT": "Portugal", "NL": "Pays-Bas", "BE": "Belgique", "CH": "Suisse",
    "AT": "Autriche", "CA": "Canada", "TR": "Turquie", "PL": "Pologne", "RU": "Russie",
    "RO": "Roumanie", "GR": "Grèce", "SE": "Suède", "NO": "Norvège", "DK": "Danemark",
    "FI": "Finlande", "IE": "Irlande", "MA": "Maroc", "DZ": "Algérie", "TN": "Tunisie",
    "SA": "Arabie saoudite", "AE": "Émirats arabes unis", "EG": "Égypte", "IN": "Inde",
    "BR": "Brésil", "MX": "Mexique", "AR": "Argentine", "JP": "Japon", "KR": "Corée du Sud",
    "CN": "Chine", "CZ": "République tchèque", "HU": "Hongrie", "UA": "Ukraine",
    "AL": "Albanie", "RS": "Serbie", "BG": "Bulgarie", "HR": "Croatie", "ZA": "Afrique du Sud",
}
COUNTRY_BY_NAME = {norm_text(v): k for k, v in COUNTRY_NAME_FR.items()}
COUNTRY_BY_NAME.update({
    "usa": "US", "united states": "US", "united states of america": "US", "uk": "GB",
    "great britain": "GB", "england": "GB", "czech republic": "CZ", "turkiye": "TR",
    "south korea": "KR", "uae": "AE", "germany": "DE", "spain": "ES", "italy": "IT",
    "netherlands": "NL", "belgium": "BE", "switzerland": "CH", "austria": "AT",
    "poland": "PL", "russia": "RU", "romania": "RO", "greece": "GR", "sweden": "SE",
    "norway": "NO", "denmark": "DK", "finland": "FI", "ireland": "IE", "morocco": "MA",
    "algeria": "DZ", "tunisia": "TN", "saudi arabia": "SA", "egypt": "EG", "india": "IN",
    "brazil": "BR", "mexico": "MX", "argentina": "AR", "japan": "JP", "china": "CN",
    "hungary": "HU", "ukraine": "UA", "albania": "AL", "serbia": "RS", "bulgaria": "BG",
    "croatia": "HR", "south africa": "ZA",
})


def country_name(code):
    if not code:
        return None
    return COUNTRY_NAME_FR.get(code, code)


def resolve_country(attrs, source):
    raw = (attrs.get("tvg-country") or "").strip()
    if raw:
        first = re.split(r"[;,|/\s]+", raw)[0]
        if re.match(r"^[A-Za-z]{2}$", first):
            c = first.upper()
            return ("GB" if c == "UK" else c), "playlist"
        by_name = COUNTRY_BY_NAME.get(norm_text(raw))
        if by_name:
            return by_name, "playlist"
    g = COUNTRY_BY_NAME.get(norm_text(attrs.get("group-title") or ""))
    if g:
        return g, "group"
    if source == "paratv":
        return "FR", "assumed"
    return None, None


# ───────────────────── Parseur M3U ─────────────────────

EXTINF_ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
EXTINF_ATTR_STRIP_RE = re.compile(r'[\w-]+="[^"]*"')
TAG_BRACKET_RE = re.compile(r"\[([^\]]*)\]")
EXTVLCOPT_RE = re.compile(r"^#EXTVLCOPT:([^=]+)=(.*)$", re.IGNORECASE)


def parse_m3u(content, source_name):
    channels = []
    used_ids = set()
    pending = None

    for raw in re.split(r"\r?\n", content):
        line = raw.strip()
        if not line:
            continue

        if line.startswith("#EXTVLCOPT:"):
            # Options VLC (en-têtes custom) : ignorées ici (pas de proxy video cote serveur)
            continue

        if line.startswith("#EXTINF"):
            attrs = dict(EXTINF_ATTR_RE.findall(line))
            rest = EXTINF_ATTR_STRIP_RE.sub("", line)
            comma = rest.find(",")
            raw_name = rest[comma + 1:] if comma != -1 else rest
            tags = TAG_BRACKET_RE.findall(raw_name)
            qual_tag = next((t for t in tags if height_from_tag(t)), "")
            genre_tag = next((t for t in tags if not height_from_tag(t)), "")
            name = TAG_BRACKET_RE.sub("", raw_name).strip()
            pending = {"attrs": attrs, "name": name, "qualTag": qual_tag, "genreTag": genre_tag}
            continue

        if line.startswith("#"):
            continue

        if re.match(r"^https?://", line, re.IGNORECASE) and pending and pending.get("name"):
            attrs = pending["attrs"]
            name = pending["name"]
            chno = attrs.get("tvg-chno") or ""
            base_id = re.sub(r"[^a-zA-Z0-9_]", "_", f"{chno}_{name}").lower()
            cid = base_id
            i = 2
            while cid in used_ids:
                cid = f"{base_id}_{i}"
                i += 1
            used_ids.add(cid)

            country_code, country_src = resolve_country(attrs, source_name)
            channels.append({
                "id": cid,
                "name": name,
                "group": attrs.get("group-title") or "Other",
                "logo": attrs.get("tvg-logo") or None,
                "chno": attrs.get("tvg-chno") or None,
                "url": line,
                "source": source_name,
                "tvgId": attrs.get("tvg-id") or None,
                "tvgName": attrs.get("tvg-name") or None,
                "language": attrs.get("tvg-language") or None,
                "genreTag": pending.get("genreTag") or None,
                "countryCode": country_code,
                "countrySource": country_src,
                "category": categorize(name, attrs.get("group-title"), pending.get("genreTag")),
                "height": height_from_tag(pending.get("qualTag")),
            })
            pending = None
            continue

    return channels


# ───────────────────── Chargement des playlists (cache process) ─────────────────────
_ALL_CHANNELS = []
_LAST_REFRESH = 0


def _load_playlists(force=False):
    import time
    global _ALL_CHANNELS, _LAST_REFRESH

    now = time.time()
    if not force and _ALL_CHANNELS and (now - _LAST_REFRESH) < PLAYLIST_REFRESH_INTERVAL:
        return _ALL_CHANNELS

    all_channels = []
    for name, url in PLAYLISTS.items():
        try:
            r = requests.get(url, timeout=FETCH_TIMEOUT)
            if not r.ok:
                print(f"[Live] {name} HTTP {r.status_code}")
                continue
            r.encoding = r.encoding or "utf-8"
            all_channels.extend(parse_m3u(r.text, name))
        except Exception as err:
            print(f"[Live] {name} erreur: {err}")

    if not all_channels:
        print("[Live] Aucune chaîne chargée, on garde la liste précédente.")
        return _ALL_CHANNELS

    _ALL_CHANNELS = all_channels
    _LAST_REFRESH = now
    print(f"[Live] Total : {len(_ALL_CHANNELS)} chaînes chargées.")
    return _ALL_CHANNELS


def _public_channel(c):
    """Forme envoyée au front (compatible avec l'interface `Channel` de la PWA,
    avec quelques champs additionnels pour les drapeaux/catégories)."""
    quality = quality_of(c.get("height"))
    return {
        "name": c["name"],
        "url": c["url"],
        "newsid": c["id"],
        "logo": c.get("logo") or "",
        "category": CAT_LABELS.get(c["category"], CAT_LABELS["other"]),
        "category_id": c["category"],
        "player_url": c["url"],
        "country": country_name(c.get("countryCode")),
        "country_code": c.get("countryCode"),
        "quality": quality,
        "live": True,
    }


def extract_all_channels():
    """Retourne {total, categories: {label: [Channel]}, all_channels: [Channel]}."""
    try:
        channels = _load_playlists()
        if not channels:
            return {"error": "Aucune chaîne live disponible (playlists injoignables)"}

        public = [_public_channel(c) for c in channels if c["category"] != "adult"]

        categories = {}
        for ch in public:
            categories.setdefault(ch["category"], []).append(ch)

        return {
            "total": len(public),
            "categories": categories,
            "all_channels": public,
        }
    except Exception as err:
        return {"error": f"Erreur extraction live TV: {err}"}


def extract_channel_player(channel_url):
    """Compat pour la route /live/channel?url=... (non utilisée par la PWA
    actuellement, qui consomme directement player_url depuis /live/channels)."""
    try:
        channels = _load_playlists()
        for c in channels:
            if c["url"] == channel_url:
                return _public_channel(c)
        return None
    except Exception:
        return None
