"""
Module Séries - Extraction et recherche de séries
"""

import requests
from bs4 import BeautifulSoup
import re
import json

BASE_URL = "https://french-stream.one"
SERIES_URL = f"{BASE_URL}/s-tv/sries-du-moment/"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": BASE_URL
}

def quick_search_series(query, limit=10):
    """Recherche rapide de séries"""
    try:
        url = f"{BASE_URL}/engine/ajax/search.php"
        headers = {**HEADERS, "X-Requested-With": "XMLHttpRequest"}
        
        resp = requests.post(url, headers=headers, data={'query': query, 'page': '1'}, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        results = []
        for item in soup.select("div.search-item"):
            title = item.select_one("div.search-title")
            onclick = item.get('onclick', '')
            
            # Garder seulement les séries
            if not title or 'saison' not in title.get_text().lower():
                continue
            
            match = re.search(r"location\.href\s*=\s*['\"]([^'\"]+)['\"]", onclick)
            if match:
                link = match.group(1)
                if link.startswith('/'):
                    link = BASE_URL + link
                
                title_text = title.get_text(strip=True)
                season_match = re.search(r'saison\s+(\d+)', title_text, re.I)
                season_num = int(season_match.group(1)) if season_match else None
                
                img_tag = item.select_one("img")
                results.append({
                    "title": title_text,
                    "season_number": season_num,
                    "url": link,
                    "image": img_tag.get('src') if img_tag else None
                })
        
        results.sort(key=lambda x: x['season_number'] if x['season_number'] else 999)
        return results[:limit]
    except Exception as e:
        return {"error": str(e)}

def extract_top_series(page_num=1):
    """Extrait les top séries du moment"""
    url = SERIES_URL if page_num == 1 else f"{SERIES_URL}page/{page_num}/"
    
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        series_list = []
        
        for short_div in soup.select("div.short"):
            serie = {}
            
            # ID
            info_btn = short_div.select_one("span.info-button")
            if info_btn:
                onclick = info_btn.get('onclick', '')
                match = re.search(r"openModal\('(\d+)'\)", onclick)
                if match:
                    serie['id'] = match.group(1)
            
            # URL et titre
            link_tag = short_div.select_one("a.short-poster")
            if link_tag:
                href = link_tag.get('href', '')
                serie['url'] = BASE_URL + href if href.startswith('/') else href
            
            # Cover
            img_tag = short_div.select_one("img")
            if img_tag:
                serie['cover'] = img_tag.get('src', '')
            
            # Version
            version_span = short_div.select_one("span.film-version a")
            if version_span:
                serie['version'] = version_span.get_text(strip=True)
            
            # Épisodes
            eps_span = short_div.select_one("span.mli-eps")
            if eps_span:
                eps_text = eps_span.get_text(strip=True)
                match = re.search(r'Ep\s+(\d+)\s+sur\s+(\d+)', eps_text)
                if match:
                    serie['episodes'] = {
                        'current': int(match.group(1)),
                        'total': int(match.group(2))
                    }
            
            # Titre
            title_div = short_div.select_one("div.short-title")
            if title_div:
                serie['title'] = title_div.get_text(strip=True)
            
            if serie.get('title'):
                series_list.append(serie)
        
        return series_list
    except Exception as e:
        return {"error": str(e)}

def extract_season_complete(season_url):
    """Extraction COMPLÈTE d'une saison"""
    try:
        resp = requests.get(season_url, headers=HEADERS, timeout=20)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        season_info = {
            "url": season_url,
            "title": None,
            "season_number": None,
            "year": None,
            "description": None,
            "cover": None,
            "trailer": None,
            "details": {},
            "cast": [],
            "episodes": []
        }
        
        # Titre
        title_tag = soup.select_one("h1#s-title, h1")
        season_info["title"] = title_tag.get_text(strip=True) if title_tag else "Inconnu"
        
        season_match = re.search(r'saison\s+(\d+)', season_info["title"], re.I)
        if season_match:
            season_info["season_number"] = int(season_match.group(1))
        
        # Serie data
        serie_data = soup.select_one("#serie-data") or soup.select_one("#film-data")
        
        if not serie_data:
            return {"error": "Données de la série introuvables"}
        
        # Cover & trailer
        season_info["cover"] = serie_data.get('data-affiche')
        if serie_data.get('data-trailer'):
            season_info["trailer"] = f"https://www.youtube.com/watch?v={serie_data.get('data-trailer')}"
        
        # Description
        desc_div = soup.select_one("div.fdesc, div#s-desc")
        season_info["description"] = desc_div.get_text(separator=' ', strip=True) if desc_div else None
        
        # Genres
        genres = [g.get_text(strip=True) for g in soup.select("span.genres a")]
        if genres:
            season_info["details"]["genres"] = list(set(genres))
        
        # Casting
        for script in soup.find_all("script", string=True):
            if 'window.actorData' in script.string:
                match = re.search(r'window\.actorData\s*=\s*\[(.*?)\];', script.string, re.DOTALL)
                if match:
                    try:
                        entries = re.findall(r'["\']([^"\']+(?:\\.[^"\']*)*)["\']', match.group(1))
                        for entry in entries:
                            if ' - ' in entry:
                                parts = entry.split(' - ')
                                name_role = parts[0]
                                image = parts[1] if len(parts) > 1 else None
                                
                                if '(' in name_role:
                                    name = name_role.split('(')[0].strip()
                                    role = name_role.split('(')[1].split(')')[0].strip()
                                else:
                                    name = name_role.strip()
                                    role = None
                                
                                if name:
                                    actor = {"name": name}
                                    if role:
                                        actor["character"] = role
                                    if image:
                                        actor["image"] = image
                                    season_info["cast"].append(actor)
                    except:
                        pass
        
        # ÉPISODES
        episodes_vf_div = soup.select_one("#episodes-vf-data")
        episodes_vostfr_div = soup.select_one("#episodes-vostfr-data")
        episodes_info_div = soup.select_one("#episodes-info-data")
        
        episodes_info = {}
        if episodes_info_div:
            for ep_div in episodes_info_div.select("div[data-ep]"):
                ep_num = int(ep_div.get('data-ep'))
                episodes_info[ep_num] = {
                    "title": ep_div.get('data-title'),
                    "synopsis": ep_div.get('data-synopsis'),
                    "poster": ep_div.get('data-poster')
                }
        
        episode_numbers = set()
        if episodes_vf_div:
            for ep_div in episodes_vf_div.select("div[data-ep]"):
                ep_num = int(ep_div.get('data-ep'))
                if ep_num > 0:
                    episode_numbers.add(ep_num)
        
        if episodes_vostfr_div:
            for ep_div in episodes_vostfr_div.select("div[data-ep]"):
                ep_num = int(ep_div.get('data-ep'))
                if ep_num > 0:
                    episode_numbers.add(ep_num)
        
        episode_numbers = sorted(episode_numbers)
        
        for ep_num in episode_numbers:
            episode = {
                "episode_number": ep_num,
                "title": episodes_info.get(ep_num, {}).get("title", f"Épisode {ep_num}"),
                "synopsis": episodes_info.get(ep_num, {}).get("synopsis"),
                "poster": episodes_info.get(ep_num, {}).get("poster"),
                "streaming_vf": [],
                "streaming_vostfr": [],
                "downloads": []
            }
            
            # Streaming VF
            if episodes_vf_div:
                ep_vf = episodes_vf_div.select_one(f"div[data-ep='{ep_num}']")
                if ep_vf:
                    for player in ['vidzy', 'uqload', 'netu', 'voe', 'dood', 'premium', 'filmoon']:
                        link = ep_vf.get(f'data-{player}')
                        if link and link.strip():
                            episode["streaming_vf"].append({
                                "url": link,
                                "player": player.upper()
                            })
            
            # Streaming VOSTFR
            if episodes_vostfr_div:
                ep_vostfr = episodes_vostfr_div.select_one(f"div[data-ep='{ep_num}']")
                if ep_vostfr:
                    for player in ['vidzy', 'uqload', 'netu', 'voe', 'dood', 'premium', 'filmoon']:
                        link = ep_vostfr.get(f'data-{player}')
                        if link and link.strip():
                            episode["streaming_vostfr"].append({
                                "url": link,
                                "player": player.upper()
                            })
            
            season_info["episodes"].append(episode)
        
        season_info["episode_count"] = len(season_info["episodes"])
        
        return season_info
    except Exception as e:
        return {"error": str(e)}

def extract_series_complete(query, max_seasons=5):
    """Extraction de toutes les saisons d'une série"""
    try:
        # Recherche
        seasons = quick_search_series(query, 20)
        
        if isinstance(seasons, dict) and "error" in seasons:
            return seasons
        
        if not seasons:
            return {"error": "Aucune série trouvée"}
        
        # Extraire chaque saison
        all_seasons_data = []
        
        for season in seasons[:max_seasons]:
            season_details = extract_season_complete(season['url'])
            if season_details and not (isinstance(season_details, dict) and "error" in season_details):
                all_seasons_data.append(season_details)
        
        # Stats
        total_episodes = sum(s.get('episode_count', 0) for s in all_seasons_data)
        
        return {
            "series_name": query,
            "seasons_count": len(all_seasons_data),
            "total_episodes": total_episodes,
            "seasons": all_seasons_data
        }
    except Exception as e:
        return {"error": str(e)}
