"""
Module Films - Extraction et recherche de films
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
    """Extrait les top films du moment"""
    url = FILMS_URL if page_num == 1 else f"{FILMS_URL}page/{page_num}/"
    
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        films_list = []
        
        for short_div in soup.select("div.short"):
            film = {}
            
            # ID film
            info_btn = short_div.select_one("span.info-button")
            if info_btn:
                onclick = info_btn.get('onclick', '')
                match = re.search(r"openModal\('(\d+)'\)", onclick)
                if match:
                    film['id'] = match.group(1)
            
            # URL et titre
            link_tag = short_div.select_one("a.short-poster")
            if link_tag:
                href = link_tag.get('href', '')
                film['url'] = BASE_URL + href if href.startswith('/') else href
            
            # Cover
            img_tag = short_div.select_one("img")
            if img_tag:
                film['cover'] = img_tag.get('src', '')
            
            # Qualité et version
            quality_span = short_div.select_one("span.film-quality a")
            if quality_span:
                film['quality'] = quality_span.get_text(strip=True)
            
            version_span = short_div.select_one("span.film-version a")
            if version_span:
                film['version'] = version_span.get_text(strip=True)
            
            # Titre
            title_div = short_div.select_one("div.short-title")
            if title_div:
                film['title'] = title_div.get_text(strip=True)
            
            # Note
            vote_num_span = short_div.select_one(f"span[id='vote-num-id-{film.get('id')}']")
            if vote_num_span:
                vote_text = vote_num_span.get_text(strip=True)
                if vote_text.isdigit():
                    film['vote_count'] = int(vote_text)
            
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
            
            if film.get('title'):
                films_list.append(film)
        
        return films_list
    except Exception as e:
        return {"error": str(e)}

def extract_movie_complete(movie_url):
    """Extraction COMPLÈTE d'un film"""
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
            "details": {},
            "cast": [],
            "streaming": [],
            "downloads": [],
            "comments": []
        }
        
        # Titre
        title_tag = soup.select_one("h1#s-title, h1")
        movie_info["title"] = title_tag.get_text(strip=True) if title_tag else "Inconnu"
        
        film_data = soup.select_one("#film-data")
        
        if not film_data:
            return {"error": "Données du film introuvables"}
        
        # Cover
        movie_info["cover"] = film_data.get('data-affiche')
        
        # Trailer
        if film_data.get('data-trailer'):
            movie_info["trailer"] = f"https://www.youtube.com/watch?v={film_data.get('data-trailer')}"
        
        # Année
        year_tag = soup.select_one("span.release_date, span.release")
        if year_tag:
            year_match = re.search(r'(\d{4})', year_tag.get_text())
            movie_info["year"] = year_match.group(1) if year_match else None
        
        # Description
        desc_div = soup.select_one("div.fdesc, div#s-desc")
        movie_info["description"] = desc_div.get_text(separator=' ', strip=True) if desc_div else None
        
        # Genres
        genres = [g.get_text(strip=True) for g in soup.select("span.genres a")]
        if genres:
            movie_info["details"]["genres"] = list(set(genres))
        
        # Streaming
        players = ['premium', 'vidzy', 'uqload', 'dood', 'voe', 'filmoon', 'netu']
        versions = [('', 'VF'), ('vostfr', 'VOSTFR'), ('vff', 'VFF'), ('vfq', 'VFQ')]
        
        for player in players:
            for version_suffix, version_name in versions:
                attr = f"data-{player}{version_suffix}"
                link = film_data.get(attr)
                if link and link.strip():
                    movie_info["streaming"].append({
                        "url": link,
                        "player": player.upper(),
                        "version": version_name
                    })
        
        # Downloads
        for quality, attr in [('moyenne', 'data-vidzy'), ('basse', 'data-vidzyvostfr')]:
            vidzy_url = film_data.get(attr)
            if vidzy_url and '/embed-' in vidzy_url:
                dl_url = vidzy_url.replace('/embed-', '/d/').replace('.html', '_n.html')
                movie_info["downloads"].append({
                    "url": dl_url,
                    "quality": quality
                })
        
        # Casting
        if film_data.get('data-actors'):
            actors_data = film_data.get('data-actors', '')
            for entry in actors_data.split('", "'):
                entry = entry.strip('"')
                if entry and ' - ' in entry:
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
                        movie_info["cast"].append(actor)
        
        # Commentaires
        for comment_div in soup.select("div.comm-item"):
            text_div = comment_div.select_one(".comm-two")
            author_tag = comment_div.select_one(".comm-author, a[href*='/user/']")
            
            if text_div:
                text = text_div.get_text(strip=True)
                if len(text) > 10:
                    movie_info["comments"].append({
                        "text": text,
                        "author": author_tag.get_text(strip=True) if author_tag else "Anonyme"
                    })
        
        return movie_info
    except Exception as e:
        return {"error": str(e)}
