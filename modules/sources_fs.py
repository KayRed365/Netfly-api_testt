"""
French-Stream réduit à son vrai rôle : un fournisseur de liens parmi d'autres.

Il ne choisit plus ce qui est « du moment », il ne fournit plus les images ni les
synopsis. On lui demande seulement : « pour cette fiche IMDb, as-tu des liens ? »

Correctif important : le domaine est devenu configurable. french-stream.one
répond 301 vers french-stream.net, et une redirection transforme un POST en GET,
ce qui vidait la recherche et provoquait « Série non trouvée » sur toutes les
fiches. Vérifié le 2026-12-01 : en .net, la recherche POST renvoie bien les
résultats attendus.

Homonymes (Cowboy Bebop) : l'anime de 1998 et la série live-action Netflix de
2021 portent exactement le même titre. Quand le site n'affiche pas d'année,
l'ancien filtre laissait passer les deux, et l'épisode 1 de la version Netflix
(~50 min) apparaissait comme source de l'épisode 1 de l'anime. Désormais :
  - si au moins un candidat au titre exact a une année compatible, tous les
    candidats au même titre sans année ou à l'année incompatible sont écartés ;
  - si plusieurs candidats au même titre n'ont aucune année, aucun n'est
    retenu : mieux vaut aucune source qu'un mauvais épisode.
"""

import html
import json
import logging
import os
import re
import unicodedata

import requests

log = logging.getLogger("netfly.sources.fs")

BASE_URL = os.environ.get("FS_BASE_URL", "https://french-stream.net").rstrip("/")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
    "Referer": BASE_URL + "/",
}

_NOISE = re.compile(
    r"\b(vf|vostfr|vfq|vff|multi|french|truefrench|hd|4k|uhd|streaming|complet)\b"
)


def normalize(text):
    """Normalisation de titre pour le rapprochement entre IMDb et un site scrapé."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.lower()
    text = re.sub(r"^(le|la|les|l'|un|une|des|the|a|an)\s+", "", text)
    text = re.sub(r"[\u2018\u2019'`]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = _NOISE.sub(" ", text)
    return " ".join(text.split())


def _search_raw(query, timeout=12):
    response = requests.post(
        BASE_URL + "/engine/ajax/search.php",
        data={"query": query, "page": 1},
        headers={
            **HEADERS,
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        timeout=timeout,
        # Pas de redirection : un 301 convertirait le POST en GET et viderait la
        # recherche. Si le domaine change encore, on préfère une erreur visible.
        allow_redirects=False,
    )
    if response.status_code in (301, 302, 307, 308):
        raise RuntimeError(
            "French-Stream redirige vers {} : mettre à jour FS_BASE_URL".format(
                response.headers.get("location")
            )
        )
    response.raise_for_status()
    return response.text


_ITEM_RE = re.compile(r"<div class='search-item([^']*)'(.*?)</div>\s*</div>", re.S)
_LINK_RE = re.compile(r"location\.href='([^']+)'")
_TITLE_RE = re.compile(r"<div class='search-title'>(.*?)</div>", re.S)
_SEASONS_RE = re.compile(r"data-seasons='([^']+)'")
_YEAR_RE = re.compile(r"\((\d{4})\)\s*$")


def search(query, limit=12):
    """Résultats bruts du site, sans aucune prétention de fiche."""
    try:
        markup = _search_raw(query)
    except Exception as error:  # noqa: BLE001 - une source morte ne casse pas la fiche
        log.warning("recherche French-Stream en échec : %s", error)
        return []

    results = []
    for classes, body in _ITEM_RE.findall(markup):
        title_match = _TITLE_RE.search(body)
        if not title_match:
            continue
        raw_title = html.unescape(re.sub(r"<[^>]+>", "", title_match.group(1))).strip()
        year_match = _YEAR_RE.search(raw_title)
        year = int(year_match.group(1)) if year_match else None
        clean_title = _YEAR_RE.sub("", raw_title).strip()

        is_series = "search-series" in classes
        seasons = []
        if is_series:
            seasons_match = _SEASONS_RE.search(body)
            if seasons_match:
                try:
                    seasons = json.loads(html.unescape(seasons_match.group(1)))
                except ValueError:
                    seasons = []

        link_match = _LINK_RE.search(body)
        path = link_match.group(1) if link_match else (
            seasons[0]["l"] if seasons else None
        )
        if not path:
            continue

        results.append(
            {
                "provider": "french-stream",
                "kind": "series" if is_series else "movie",
                "title": clean_title,
                "title_norm": normalize(clean_title),
                "year": year,
                "url": BASE_URL + path if path.startswith("/") else path,
                "seasons": [
                    {
                        "season": season.get("n"),
                        "url": BASE_URL + season.get("l", ""),
                    }
                    for season in seasons
                ],
            }
        )
        if len(results) >= limit:
            break
    return results


def _year_gap_ok(wanted_kind, wanted_year, item_year, exact_title):
    """Refuse les homonymes distants : Cowboy Bebop 1998 ≠ Cowboy Bebop 2021.

    Tolérance : séries 4 ans si titre exact (année de fin affichée par certains
    sites), 1 an sinon ; films 1 an si titre exact, 0 sinon.
    """
    if not wanted_year or not item_year:
        return True
    gap = abs(int(item_year) - int(wanted_year))
    if wanted_kind == "series":
        return gap <= (4 if exact_title else 1)
    return gap <= (1 if exact_title else 0)


def _drop_ambiguous_homonyms(matched, wanted_year):
    """Écarte les homonymes dont l'année ne prouve rien.

    Pour chaque titre normalisé :
      - un candidat daté et compatible existe -> on garde seulement les datés ;
      - plusieurs candidats sans année -> ambiguïté, on ne garde rien ;
      - un seul candidat sans année -> on le garde (aucun homonyme connu).
    """
    by_title = {}
    for item in matched:
        by_title.setdefault(item["title_norm"], []).append(item)

    kept = []
    for title_norm, group in by_title.items():
        dated = [i for i in group if i.get("year")]
        undated = [i for i in group if not i.get("year")]
        if dated and wanted_year:
            kept.extend(dated)
            if undated:
                log.info("homonymes sans année écartés pour %r : %d", title_norm, len(undated))
            continue
        if len(group) > 1 and not dated:
            log.info("homonymes indiscernables pour %r : aucun retenu", title_norm)
            continue
        kept.extend(group)
    return kept


def match(imdb_card, limit=12):
    """Rattache les résultats du site à une fiche IMDb, avec un score de confiance.

    En dessous de 0.60 le résultat est écarté : mieux vaut aucune source qu'une
    source qui mène au mauvais film.
    """
    candidates = []
    titles = [imdb_card.get("title"), imdb_card.get("original_title")]
    seen_urls = set()
    for query in [t for t in titles if t]:
        for item in search(query, limit=limit):
            if item["url"] in seen_urls:
                continue
            seen_urls.add(item["url"])
            candidates.append(item)

    wanted_kind = imdb_card.get("kind") or "movie"
    wanted_year = imdb_card.get("year")
    wanted_norms = {normalize(t) for t in titles if t}

    matched = []
    for item in candidates:
        if item["kind"] != wanted_kind:
            continue
        confidence = 0.0
        exact_title = item["title_norm"] in wanted_norms
        if exact_title:
            confidence = 0.90
        elif any(
            item["title_norm"].startswith(norm) or norm.startswith(item["title_norm"])
            for norm in wanted_norms
        ):
            confidence = 0.70
        else:
            continue

        if not _year_gap_ok(wanted_kind, wanted_year, item.get("year"), exact_title):
            continue

        if wanted_year and item.get("year"):
            if abs(int(item["year"]) - int(wanted_year)) <= 1:
                confidence += 0.08
            else:
                confidence -= 0.25

        if confidence >= 0.60:
            item = dict(item)
            item["confidence"] = round(min(confidence, 1.0), 2)
            item["match_method"] = "title_year"
            matched.append(item)

    matched = _drop_ambiguous_homonyms(matched, wanted_year)
    matched.sort(key=lambda item: item["confidence"], reverse=True)
    return matched


_NEWSID_RE = re.compile(r"data-newsid=\"(\d+)\"")
_SERIE_ID_RE = re.compile(r"/(\d+)-")


def players(page_url, timeout=15):
    """Lecteurs disponibles pour une page film du site.

    /engine/ajax/film_api.php?id=<newsid> renvoie un JSON groupé par hébergeur
    puis par version (default, vostfr, vff…).
    """
    page = requests.get(page_url, headers=HEADERS, timeout=timeout)
    page.raise_for_status()
    found = _NEWSID_RE.search(page.text)
    if not found:
        return []

    api = requests.get(
        BASE_URL + "/engine/ajax/film_api.php",
        params={"id": found.group(1)},
        headers={**HEADERS, "X-Requested-With": "XMLHttpRequest"},
        timeout=timeout,
    )
    api.raise_for_status()
    payload = api.json()

    out = []
    for hoster, versions in (payload.get("players") or {}).items():
        if not isinstance(versions, dict):
            continue
        for version, url in versions.items():
            if not url:
                continue
            out.append(
                {
                    "provider": "french-stream",
                    "hoster": hoster,
                    "lang": "VF" if version == "default" else version.upper(),
                    "url": url,
                }
            )
    return out


def _serie_id(season_url, page_text=None):
    """Identifiant interne du site pour une page saison."""
    found = _SERIE_ID_RE.search(season_url)
    if found:
        return found.group(1)
    if page_text:
        found = _NEWSID_RE.search(page_text)
        if found:
            return found.group(1)
    return None


def episode_players(season_url, timeout=15):
    """Lecteurs épisode par épisode pour une page saison."""
    identifier = _serie_id(season_url)
    if not identifier:
        try:
            page = requests.get(season_url, headers=HEADERS, timeout=timeout)
            page.raise_for_status()
            identifier = _serie_id(season_url, page.text)
        except Exception:
            log.exception("page saison illisible : %s", season_url)
            return []
    if not identifier:
        return []

    try:
        api = requests.get(
            BASE_URL + "/engine/ajax/episodes_api.php",
            params={"id": identifier},
            headers={
                **HEADERS,
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=timeout,
        )
        api.raise_for_status()
        payload = api.json()
    except Exception:
        log.exception("episodes_api en échec pour %s", season_url)
        return []

    labels = {"vf": "VF", "vostfr": "VOSTFR", "vo": "VO", "vff": "VFF", "vfq": "VFQ"}
    out = []
    for version, episodes in (payload or {}).items():
        if version == "info" or not isinstance(episodes, dict):
            continue
        lang = labels.get(str(version).lower(), str(version).upper())
        for number, hosters in episodes.items():
            if not str(number).isdigit() or not isinstance(hosters, dict):
                continue
            for hoster, url in hosters.items():
                if not url or not isinstance(url, str):
                    continue
                out.append(
                    {
                        "provider": "french-stream",
                        "episode": int(number),
                        "lang": lang,
                        "hoster": str(hoster).capitalize(),
                        "url": url,
                    }
                )

    out.sort(key=lambda item: (item["episode"], item["lang"], item["hoster"]))
    return out
