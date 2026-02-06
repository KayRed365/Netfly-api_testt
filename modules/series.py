"""
Module Séries - Extraction et recherche de séries (CORRIGÉ)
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
    """Recherche rapide de séries - CORRIGÉ pour filtrer par nom exact"""
    try:
        url = f"{BASE_URL}/engine/ajax/search.php"
        headers = {**HEADERS, "X-Requested-With": "XMLHttpRequest"}
        
        resp = requests.post(url, headers=headers, data={'query': query, 'page': '1'}, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        results = []
        query_lower = query.lower().strip()
        
        for item in soup.select("div.search-item"):
            title = item.select_one("div.search-title")
            onclick = item.get('onclick', '')
            
            # Garder seulement les séries
            if not title or 'saison' not in title.get_text().lower():
                continue
            
            title_text = title.get_text(strip=True)
            
            # FILTRE : Vérifier que le nom de la série correspond exactement
            # Extraire le nom de la série (tout avant "- Saison")
            series_name_match = re.match(r'^(.+?)\s*-\s*[Ss]aison', title_text)
            if series_name_match:
                series_name = series_name_match.group(1).strip().lower()
                # Ne garder que si le nom correspond à la recherche
                if query_lower not in series_name:
                    continue
            else:
                # Si pas de format "- Saison", vérifier quand même
                if query_lower not in title_text.lower():
                    continue
            
            match = re.search(r"location\.href\s*=\s*['\"]([^'\"]+)['\"]", onclick)
            if match:
                link = match.group(1)
                if link.startswith('/'):
                    link = BASE_URL + link
                
                season_match = re.search(r'saison\s+(\d+)', title_text, re.I)
                season_num = int(season_match.group(1)) if season_match else None
                
                img_tag = item.select_one("img")
                results.append({
                    "title": title_text,
                    "season_number": season_num,
                    "url": link,
                    "image": img_tag.get('src') if img_tag else None
                })
        
        # Trier par numéro de saison
        results.sort(key=lambda x: x['season_number'] if x['season_number'] else 999)
        return results[:limit]
    except Exception as e:
        return {"error": str(e)}

def extract_top_series(page_num=1):
    """Extrait les top séries du moment - CORRIGÉ"""
    url = SERIES_URL if page_num == 1 else f"{SERIES_URL}page/{page_num}/"
    
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        series_list = []
        
        for short_div in soup.select("div.short"):
            serie = {}
            
            # ===== ID SÉRIE =====
            info_btn = short_div.select_one("span.info-button")
            if info_btn:
                onclick = info_btn.get('onclick', '')
                match = re.search(r"openModal\('(\d+)'\)", onclick)
                if match:
                    serie_id = match.group(1)
                    serie['id'] = serie_id
                    
                    # ===== TRAILER =====
                    trailer_span = soup.find('span', id=f'trailer-{serie_id}')
                    if trailer_span:
                        trailer_id = trailer_span.get_text(strip=True)
                        if trailer_id:
                            serie['trailer'] = f"https://www.youtube.com/watch?v={trailer_id}"
                    
                    # ===== DESCRIPTION =====
                    desc_span = soup.find('span', id=f'desc-{serie_id}')
                    if desc_span:
                        serie['description'] = desc_span.get_text(strip=True)
            
            # ===== URL et ALT =====
            link_tag = short_div.select_one("a.short-poster")
            if link_tag:
                href = link_tag.get('href', '')
                serie['url'] = BASE_URL + href if href.startswith('/') else href
                serie['alt'] = link_tag.get('alt', '')
            
            # ===== COVER =====
            img_tag = short_div.select_one("img")
            if img_tag:
                serie['cover'] = img_tag.get('src', '')
            
            # ===== VERSION =====
            version_span = short_div.select_one("span.film-version a")
            if version_span:
                serie['version'] = version_span.get_text(strip=True)
            
            # ===== ÉPISODES =====
            eps_span = short_div.select_one("span.mli-eps")
            if eps_span:
                eps_text = eps_span.get_text(strip=True)
                match = re.search(r'Ep\s+(\d+)\s+sur\s+(\d+)', eps_text)
                if match:
                    serie['episodes'] = {
                        'current': int(match.group(1)),
                        'total': int(match.group(2))
                    }
            
            # ===== TITRE =====
            title_div = short_div.select_one("div.short-title")
            if title_div:
                serie['title'] = title_div.get_text(strip=True)
            
            # ===== NOTE ET VOTES =====
            vote_num_span = short_div.select_one(f"span[id='vote-num-id-{serie.get('id')}']")
            if vote_num_span:
                vote_text = vote_num_span.get_text(strip=True)
                if vote_text.isdigit():
                    serie['vote_count'] = int(vote_text)
            
            rating_span = short_div.select_one(f"span[id='ratig-layer-{serie.get('id')}']")
            if rating_span:
                like_span = rating_span.select_one("span.ratingplus")
                if like_span:
                    like_text = like_span.get_text(strip=True)
                    match = re.search(r'\+(\d+)', like_text)
                    if match and serie.get('vote_count'):
                        likes = int(match.group(1))
                        total_votes = serie['vote_count']
                        if total_votes > 0:
                            rating = (likes / total_votes) * 10
                            serie['rating'] = round(rating, 1)
                            serie['likes'] = likes
            
            # ===== SCORE AFFICHÉ =====
            vote_circle = short_div.select_one("div.vote-circle span.vote-score")
            if vote_circle:
                serie['displayed_score'] = vote_circle.get_text(strip=True)
            
            if serie.get('title'):
                series_list.append(serie)
        
        return series_list
        
    except Exception as e:
        return {"error": str(e)}

def extract_season_complete(season_url):
    """
    Extraction COMPLÈTE d'une saison - CORRIGÉ 
    ✅ Utilise l'API AJAX pour récupérer les liens de streaming et recommandations
    """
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
            "rating": None,
            "vote_count": None,
            "likes": None,
            "details": {},
            "cast": [],
            "episodes": [],
            "recommendations": []  # ✅ AJOUTÉ
        }
        
        # ===== TITRE =====
        title_tag = soup.select_one("h1#s-title, h1")
        season_info["title"] = title_tag.get_text(strip=True) if title_tag else "Inconnu"
        
        season_match = re.search(r'saison\s+(\d+)', season_info["title"], re.I)
        if season_match:
            season_info["season_number"] = int(season_match.group(1))
        
        # ===== SERIE DATA =====
        serie_data = soup.select_one("#serie-data") or soup.select_one("#film-data")
        
        if not serie_data:
            return {"error": "Données de la série introuvables"}
        
        # Extraire l'ID de la série depuis l'URL ou les données
        serie_id_match = re.search(r'/(\d+)-', season_url)
        serie_id = serie_id_match.group(1) if serie_id_match else None
        
        # ===== COVER =====
        season_info["cover"] = serie_data.get('data-affiche')
        if not season_info["cover"]:
            og_img = soup.select_one("meta[property='og:image']")
            season_info["cover"] = og_img.get('content') if og_img else None
        
        # ===== TRAILER =====
        if serie_data.get('data-trailer'):
            season_info["trailer"] = f"https://www.youtube.com/watch?v={serie_data.get('data-trailer')}"
        
        # ===== ANNÉE =====
        year_tag = soup.select_one("span.release_date, span.release")
        if year_tag:
            year_match = re.search(r'(\d{4})', year_tag.get_text())
            season_info["year"] = year_match.group(1) if year_match else None
        
        # ===== DESCRIPTION =====
        desc_div = soup.select_one("div.fdesc, div#s-desc")
        season_info["description"] = desc_div.get_text(separator=' ', strip=True) if desc_div else None
        
        # ===== NOTES =====
        votes_div = soup.select_one(".fr-votes")
        if votes_div:
            vote_text = votes_div.get_text(strip=True)
            numbers = re.findall(r'\d+', vote_text)
            if numbers:
                season_info["vote_count"] = int(numbers[0])
                if len(numbers) > 1:
                    likes = int(numbers[1])
                    total = int(numbers[0])
                    if total > 0:
                        rating = (likes / total) * 10
                        season_info["rating"] = round(rating, 1)
                        season_info["likes"] = likes
        
        # ===== GENRES =====
        genres = [g.get_text(strip=True) for g in soup.select("span.genres a")]
        if genres:
            season_info["details"]["genres"] = list(set(genres))
        
        # Autres détails
        for selector, key in [
            ("span.runtime", "duration"),
            ("#film_quality", "quality"),
            ("#film_lang", "language"),
            ("span.certification", "certification")
        ]:
            elem = soup.select_one(selector)
            if elem:
                season_info["details"][key] = elem.get_text(strip=True)
        
        # ===== CASTING (AVEC IMAGES) =====
        cast_list = []
        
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
                                
                                if '(' in name_role and ')' in name_role:
                                    name = name_role.split('(')[0].strip()
                                    role = name_role.split('(')[1].split(')')[0].strip()
                                else:
                                    name = name_role.strip()
                                    role = None
                                
                                if name:
                                    actor = {"name": name, "image": image}
                                    if role:
                                        actor["character"] = role
                                    cast_list.append(actor)
                    except:
                        pass
        
        season_info["cast"] = cast_list
        
        # ✅ ÉPISODES - UTILISATION DE L'API AJAX
        if serie_id:
            ajax_headers = {
                **HEADERS,
                'Accept': 'application/json, text/javascript, */*; q=0.01',
                'X-Requested-With': 'XMLHttpRequest'
            }
            
            ajax_url = f"{BASE_URL}/engine/ajax/episodes_api.php?id={serie_id}"
            
            try:
                ajax_resp = requests.get(ajax_url, headers=ajax_headers, timeout=15)
                if ajax_resp.status_code == 200:
                    episodes_data = ajax_resp.json()
                    
                    # Récupérer les infos des épisodes depuis le HTML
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
                    
                    # Construire les épisodes depuis les données AJAX
                    episode_numbers = set()
                    
                    # Parcourir toutes les versions (vf, vostfr, vo, etc.)
                    for version_key in ['vf', 'vostfr', 'vo']:
                        if version_key in episodes_data:
                            for ep_num_str in episodes_data[version_key].keys():
                                if ep_num_str != 'info' and ep_num_str.isdigit():
                                    episode_numbers.add(int(ep_num_str))
                    
                    # Pour chaque épisode, extraire tous les liens
                    for ep_num in sorted(episode_numbers):
                        episode = {
                            "episode_number": ep_num,
                            "title": episodes_info.get(ep_num, {}).get("title", f"Épisode {ep_num}"),
                            "synopsis": episodes_info.get(ep_num, {}).get("synopsis"),
                            "poster": episodes_info.get(ep_num, {}).get("poster"),
                            "streaming_vf": [],
                            "streaming_vostfr": [],
                            "streaming_vo": [],
                            "downloads": []
                        }
                        
                        # Streaming VF
                        if 'vf' in episodes_data and str(ep_num) in episodes_data['vf']:
                            players = episodes_data['vf'][str(ep_num)]
                            for player_name, player_url in players.items():
                                if player_url:
                                    episode["streaming_vf"].append({
                                        "url": player_url,
                                        "player": player_name.upper()
                                    })
                        
                        # Streaming VOSTFR
                        if 'vostfr' in episodes_data and str(ep_num) in episodes_data['vostfr']:
                            players = episodes_data['vostfr'][str(ep_num)]
                            for player_name, player_url in players.items():
                                if player_url:
                                    episode["streaming_vostfr"].append({
                                        "url": player_url,
                                        "player": player_name.upper()
                                    })
                        
                        # Streaming VO
                        if 'vo' in episodes_data and str(ep_num) in episodes_data['vo']:
                            players = episodes_data['vo'][str(ep_num)]
                            for player_name, player_url in players.items():
                                if player_url:
                                    episode["streaming_vo"].append({
                                        "url": player_url,
                                        "player": player_name.upper()
                                    })
                        
                        # Téléchargements (conversion VIDZY si disponible)
                        for version_key, quality in [('vf', 'VF'), ('vostfr', 'VOSTFR')]:
                            if version_key in episodes_data and str(ep_num) in episodes_data[version_key]:
                                vidzy_url = episodes_data[version_key][str(ep_num)].get('vidzy')
                                if vidzy_url and '/embed-' in vidzy_url:
                                    dl_url = vidzy_url.replace('/embed-', '/d/').replace('.html', '_n.html')
                                    episode["downloads"].append({
                                        "url": dl_url,
                                        "quality": quality,
                                        "type": "direct"
                                    })
                        
                        # N'ajouter l'épisode que s'il a au moins un lien
                        if episode["streaming_vf"] or episode["streaming_vostfr"] or episode["streaming_vo"]:
                            season_info["episodes"].append(episode)
                    
                    # Récupérer les infos additionnelles depuis l'API
                    if 'info' in episodes_data:
                        info_data = episodes_data['info']
                        for ep_num_str, ep_info in info_data.items():
                            if ep_num_str.isdigit():
                                ep_num = int(ep_num_str)
                                # Mettre à jour les infos si l'épisode existe déjà
                                for episode in season_info["episodes"]:
                                    if episode["episode_number"] == ep_num:
                                        if not episode["title"] or episode["title"] == f"Épisode {ep_num}":
                                            episode["title"] = ep_info.get('title', episode["title"])
                                        if not episode["synopsis"]:
                                            episode["synopsis"] = ep_info.get('synopsis')
                                        if not episode["poster"]:
                                            episode["poster"] = ep_info.get('poster')
                                        break
            
            except Exception as e:
                print(f"Erreur AJAX pour les épisodes: {e}")
                # Fallback sur l'ancienne méthode si l'AJAX échoue
                pass
        
        season_info["episode_count"] = len(season_info["episodes"])
        
        # ✅ RECOMMANDATIONS
        for item in soup.select("div.film-poster, div.short"):
            link_tag = item.select_one("a")
            img_tag = item.select_one("img")
            title_tag = item.select_one("div.short-title, div.film-title")
            
            if link_tag and title_tag:
                rec_url = link_tag.get('href')
                if rec_url:
                    if rec_url.startswith('/'):
                        rec_url = BASE_URL + rec_url
                    if rec_url != season_url:  # Éviter la saison actuelle
                        recommendation = {
                            "title": title_tag.get_text(strip=True),
                            "url": rec_url,
                            "cover": img_tag.get('data-src') or img_tag.get('src') if img_tag else None
                        }
                        season_info["recommendations"].append(recommendation)
        
        return season_info
        
    except Exception as e:
        return {"error": str(e)}

def extract_series_complete(query, max_seasons=5):
    """Extraction de toutes les saisons d'une série - CORRIGÉ pour filtrer correctement"""
    try:
        # Recherche avec filtre strict
        seasons = quick_search_series(query, 20)
        
        if isinstance(seasons, dict) and "error" in seasons:
            return seasons
        
        if not seasons:
            return {"error": "Aucune série trouvée"}
        
        # FILTRE SUPPLÉMENTAIRE : Ne garder que les saisons qui correspondent exactement
        query_lower = query.lower().strip()
        filtered_seasons = []
        
        for season in seasons:
            title = season['title'].lower()
            # Extraire le nom de la série
            series_name_match = re.match(r'^(.+?)\s*-\s*[Ss]aison', title)
            if series_name_match:
                series_name = series_name_match.group(1).strip()
                # Vérifier correspondance exacte ou très proche
                if query_lower in series_name or series_name in query_lower:
                    filtered_seasons.append(season)
        
        # Si aucun résultat après filtrage, prendre les résultats originaux (fallback)
        if not filtered_seasons:
            filtered_seasons = seasons
        
        # Extraire chaque saison (limité)
        all_seasons_data = []
        
        for season in filtered_seasons[:max_seasons]:
            season_details = extract_season_complete(season['url'])
            if season_details and not (isinstance(season_details, dict) and "error" in season_details):
                all_seasons_data.append(season_details)
        
        # Stats réels
        total_episodes = sum(s.get('episode_count', 0) for s in all_seasons_data)
        
        return {
            "series_name": query,
            "seasons_count": len(all_seasons_data),
            "total_episodes": total_episodes,
            "seasons": all_seasons_data
        }
    except Exception as e:
        return {"error": str(e)}
