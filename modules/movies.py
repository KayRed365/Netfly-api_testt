"""
Module Films - Extraction et recherche de films (CORRIGÉ)
✅ Utilise l'API AJAX pour récupérer les liens de streaming et recommandations
"""

import requests
from bs4 import BeautifulSoup
import re
import json

BASE_URL = "https://french-stream.one"
FILMS_URL = f"{BASE_URL}/films/top-film/"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": BASE_URL
}

def quick_search_movies(query, limit=10):
    """Recherche rapide de films"""
    try:
        url = f"{BASE_URL}/engine/ajax/search.php"
        headers = {**HEADERS, "X-Requested-With": "XMLHttpRequest"}
        
        resp = requests.post(url, headers=headers, data={'query': query, 'page': '1'}, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        results = []
        for item in soup.select("div.search-item")[:limit]:
            title = item.select_one("div.search-title")
            onclick = item.get('onclick', '')
            
            # Filtrer les séries
            if title and 'saison' in title.get_text().lower():
                continue
            
            match = re.search(r"location\.href\s*=\s*['\"]([^'\"]+)['\"]", onclick)
            if match and title:
                link = match.group(1)
                if link.startswith('/'):
                    link = BASE_URL + link
                
                img_tag = item.select_one("img")
                results.append({
                    "title": title.get_text(strip=True),
                    "url": link,
                    "image": img_tag.get('src') if img_tag else None
                })
        
        return results
    except Exception as e:
        return {"error": str(e)}

def extract_top_movies(page_num=1):
    """Extrait les top films du moment - EXACTEMENT comme le script"""
    url = FILMS_URL if page_num == 1 else f"{FILMS_URL}page/{page_num}/"
    
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        films_list = []
        
        for short_div in soup.select("div.short"):
            film = {}
            
            # ===== ID FILM =====
            info_btn = short_div.select_one("span.info-button")
            if info_btn:
                onclick = info_btn.get('onclick', '')
                match = re.search(r"openModal\('(\d+)'\)", onclick)
                if match:
                    film_id = match.group(1)
                    film['id'] = film_id
                    
                    # ===== TRAILER =====
                    trailer_span = soup.find('span', id=f'trailer-{film_id}')
                    if trailer_span:
                        trailer_id = trailer_span.get_text(strip=True)
                        if trailer_id:
                            film['trailer'] = f"https://www.youtube.com/watch?v={trailer_id}"
                    
                    # ===== DESCRIPTION =====
                    desc_span = soup.find('span', id=f'desc-{film_id}')
                    if desc_span:
                        film['description'] = desc_span.get_text(strip=True)
            
            # ===== URL et ALT =====
            link_tag = short_div.select_one("a.short-poster")
            if link_tag:
                href = link_tag.get('href', '')
                film['url'] = BASE_URL + href if href.startswith('/') else href
                film['alt'] = link_tag.get('alt', '')
            
            # ===== COVER =====
            img_tag = short_div.select_one("img")
            if img_tag:
                film['cover'] = img_tag.get('src', '')
            
            # ===== QUALITÉ =====
            quality_span = short_div.select_one("span.film-quality a")
            if quality_span:
                film['quality'] = quality_span.get_text(strip=True)
            
            # ===== VERSION =====
            version_span = short_div.select_one("span.film-version a")
            if version_span:
                film['version'] = version_span.get_text(strip=True)
            
            # ===== TITRE =====
            title_div = short_div.select_one("div.short-title")
            if title_div:
                film['title'] = title_div.get_text(strip=True)
            
            # ===== NOTE ET VOTES (EXACTEMENT COMME LE SCRIPT) =====
            
            # Chercher le vote-num-id caché
            vote_num_span = short_div.select_one(f"span[id='vote-num-id-{film.get('id')}']")
            if vote_num_span:
                vote_text = vote_num_span.get_text(strip=True)
                if vote_text.isdigit():
                    film['vote_count'] = int(vote_text)
            
            # Chercher le rating dans ratig-layer (likes)
            rating_span = short_div.select_one(f"span[id='ratig-layer-{film.get('id')}']")
            if rating_span:
                like_span = rating_span.select_one("span.ratingplus")
                if like_span:
                    like_text = like_span.get_text(strip=True)
                    match = re.search(r'\+(\d+)', like_text)
                    if match and film.get('vote_count'):
                        likes = int(match.group(1))
                        total_votes = film['vote_count']
                        if total_votes > 0:
                            rating = (likes / total_votes) * 10
                            film['rating'] = round(rating, 1)
                            film['likes'] = likes
            
            # ===== SCORE AFFICHÉ =====
            vote_circle = short_div.select_one("div.vote-circle span.vote-score")
            if vote_circle:
                film['displayed_score'] = vote_circle.get_text(strip=True)
            
            if film.get('title'):
                films_list.append(film)
        
        return films_list
        
    except Exception as e:
        return {"error": str(e)}

def extract_movie_complete(movie_url):
    """
    Extraction COMPLÈTE d'un film - CORRIGÉ
    ✅ Utilise l'API AJAX pour récupérer les liens de streaming et recommandations
    """
    try:
        resp = requests.get(movie_url, headers=HEADERS, timeout=20)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        movie_info = {
            "url": movie_url,
            "title": None,
            "year": None,
            "description": None,
            "cover": None,
            "trailer": None,
            "rating": None,
            "vote_count": None,
            "likes": None,
            "details": {},
            "cast": [],
            "streaming": [],  # ✅ SERA REMPLI VIA AJAX
            "downloads": [],
            "comments": [],
            "recommendations": []  # ✅ AJOUTÉ
        }
        
        # ===== TITRE =====
        title_tag = soup.select_one("h1#s-title, h1")
        movie_info["title"] = title_tag.get_text(strip=True) if title_tag else "Inconnu"
        
        # ===== FILM DATA =====
        film_data = soup.select_one("#film-data")
        
        if not film_data:
            return {"error": "Données du film introuvables"}
        
        # Extraire l'ID du film depuis l'URL
        film_id_match = re.search(r'/(\d+)-', movie_url)
        film_id = film_id_match.group(1) if film_id_match else None
        
        # ===== COVER =====
        movie_info["cover"] = film_data.get('data-affiche')
        if not movie_info["cover"]:
            og_img = soup.select_one("meta[property='og:image']")
            movie_info["cover"] = og_img.get('content') if og_img else None
        
        # ===== TRAILER =====
        if film_data.get('data-trailer'):
            movie_info["trailer"] = f"https://www.youtube.com/watch?v={film_data.get('data-trailer')}"
        
        # ===== ANNÉE =====
        year_tag = soup.select_one("span.release_date, span.release")
        if year_tag:
            year_match = re.search(r'(\d{4})', year_tag.get_text())
            movie_info["year"] = year_match.group(1) if year_match else None
        
        # ===== DESCRIPTION =====
        desc_div = soup.select_one("div.fdesc, div#s-desc")
        movie_info["description"] = desc_div.get_text(separator=' ', strip=True) if desc_div else None
        
        # ===== NOTES / RATING (EXACTEMENT COMME LE SCRIPT) =====
        votes_div = soup.select_one(".fr-votes")
        if votes_div:
            vote_text = votes_div.get_text(strip=True)
            numbers = re.findall(r'\d+', vote_text)
            if numbers:
                movie_info["vote_count"] = int(numbers[0])
                if len(numbers) > 1:
                    likes = int(numbers[1])
                    total = int(numbers[0])
                    if total > 0:
                        rating = (likes / total) * 10
                        movie_info["rating"] = round(rating, 1)
                        movie_info["likes"] = likes
        
        # ===== DÉTAILS =====
        
        # Genres
        genres = [g.get_text(strip=True) for g in soup.select("span.genres a")]
        if genres:
            movie_info["details"]["genres"] = list(set(genres))
        
        # Autres détails
        for selector, key in [
            ("span.runtime", "duration"),
            ("#film_quality", "quality"),
            ("#film_lang", "language"),
            ("span.certification", "certification")
        ]:
            elem = soup.select_one(selector)
            if elem:
                movie_info["details"][key] = elem.get_text(strip=True)
        
        # Réalisateur, budget, etc.
        for li in soup.select(".flist-col li"):
            text = li.get_text()
            for label, key in [
                ("Réalisateur:", "director"),
                ("Date de sortie:", "release_date"),
                ("Budget", "budget"),
                ("Langue d'origine:", "original_language")
            ]:
                if label in text:
                    movie_info["details"][key] = text.split(label)[1].strip()
        
        # ===== CASTING (AVEC IMAGES) =====
        cast_list = []
        
        # Méthode 1: data-actors
        if film_data.get('data-actors'):
            actors_data = film_data.get('data-actors', '')
            for entry in actors_data.split('", "'):
                entry = entry.strip('"')
                if entry and ' - ' in entry:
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
        
        # Méthode 2: window.actorData (fallback)
        if not cast_list:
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
        
        movie_info["cast"] = cast_list
        
        # ✅ STREAMING - NOUVELLE MÉTHODE AJAX (comme dans votre exemple)
        if film_id:
            ajax_headers = {
                **HEADERS,
                'Accept': 'application/json, text/javascript, */*; q=0.01',
                'X-Requested-With': 'XMLHttpRequest'
            }
            
            ajax_url = f"{BASE_URL}/engine/ajax/film_api.php?id={film_id}"
            
            try:
                ajax_resp = requests.get(ajax_url, headers=ajax_headers, timeout=15)
                if ajax_resp.status_code == 200:
                    streaming_data = ajax_resp.json()
                    
                    # Parcourir les players
                    if 'players' in streaming_data:
                        players_data = streaming_data['players']
                        
                        for player_name, versions in players_data.items():
                            if isinstance(versions, dict):
                                for version_key, player_url in versions.items():
                                    if player_url:
                                        # Mapper les clés de version
                                        version_map = {
                                            'default': 'VF',
                                            'vostfr': 'VOSTFR',
                                            'vff': 'VFF',
                                            'vfq': 'VFQ',
                                            'vo': 'VO'
                                        }
                                        version_name = version_map.get(version_key, version_key.upper())
                                        
                                        movie_info["streaming"].append({
                                            "url": player_url,
                                            "player": player_name.upper(),
                                            "version": version_name
                                        })
                    
                    # Récupérer les métadonnées additionnelles si disponibles
                    if 'meta' in streaming_data:
                        meta = streaming_data['meta']
                        
                        # Mettre à jour la cover si meilleure qualité
                        if meta.get('affiche') and not movie_info["cover"]:
                            movie_info["cover"] = meta['affiche']
                        
                        # Ajouter affiche2 si disponible
                        if meta.get('affiche2'):
                            movie_info["backdrop"] = meta['affiche2']
                        
                        # Mettre à jour le trailer si non présent
                        if meta.get('trailer') and not movie_info["trailer"]:
                            movie_info["trailer"] = f"https://www.youtube.com/watch?v={meta['trailer']}"
                        
                        # Parsing du casting depuis 'bkp' si cast vide
                        if not movie_info["cast"] and meta.get('bkp'):
                            bkp_data = meta['bkp'].replace('\\"', '"')
                            cast_entries = re.findall(r'"([^"]+)\s+\(([^)]+)\)\s+-\s+([^"]+)"', bkp_data)
                            for name, role, image in cast_entries:
                                movie_info["cast"].append({
                                    "name": name.strip(),
                                    "character": role.strip(),
                                    "image": image.strip()
                                })
            
            except Exception as e:
                print(f"Erreur AJAX pour le streaming: {e}")
                # Fallback sur l'ancienne méthode si l'AJAX échoue
                pass
        
        # ===== TÉLÉCHARGEMENTS =====
        
        # Méthode 1: Conversion VIDZY
        for quality, attr in [('moyenne', 'data-vidzy'), ('basse', 'data-vidzyvostfr')]:
            vidzy_url = film_data.get(attr)
            if vidzy_url and '/embed-' in vidzy_url:
                dl_url = vidzy_url.replace('/embed-', '/d/').replace('.html', '_n.html')
                movie_info["downloads"].append({
                    "url": dl_url,
                    "quality": quality,
                    "type": "direct"
                })
        
        # Méthode 2: Options de téléchargement
        for option in soup.select("#downloadOptions .option"):
            text = option.get_text(strip=True)
            onclick = option.get('onclick', '')
            
            version = "FRENCH" if "FRENCH" in text or "VF" in text else "VOSTFR" if "VOSTFR" in text else "UNKNOWN"
            
            match = re.search(r"downloadFile\(['\"]([^'\"]+)['\"]\)", onclick)
            if match:
                movie_info["downloads"].append({
                    "version": version,
                    "quality": match.group(1),
                    "text": text,
                    "type": "option"
                })
        
        # ===== COMMENTAIRES =====
        for comment_div in soup.select("div.comm-item"):
            text_div = comment_div.select_one(".comm-two")
            author_tag = comment_div.select_one(".comm-author, a[href*='/user/']")
            
            if text_div:
                text = text_div.get_text(strip=True)
                # Nettoyer le texte
                inner_div = text_div.select_one("div[id^='comm-id-']")
                if inner_div:
                    text = inner_div.get_text(strip=True)
                
                if len(text) > 10:
                    movie_info["comments"].append({
                        "text": text,
                        "author": author_tag.get_text(strip=True) if author_tag else "Anonyme"
                    })
        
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
                    if rec_url != movie_url:  # Éviter le film actuel
                        recommendation = {
                            "title": title_tag.get_text(strip=True),
                            "url": rec_url,
                            "cover": img_tag.get('data-src') or img_tag.get('src') if img_tag else None
                        }
                        movie_info["recommendations"].append(recommendation)
        
        return movie_info
        
    except Exception as e:
        return {"error": str(e)}
