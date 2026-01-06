"""
API French-Stream - Version Simple qui Marche
Basée sur le code de scraping validé

Endpoints:
  GET  /                    - Documentation
  GET  /search?q=movie      - Recherche un film
  GET  /movie?url=...       - Info complètes par URL
  GET  /extract?q=movie     - Recherche + extraction complète
"""

from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import requests
from bs4 import BeautifulSoup
import re
import json
import os
from functools import wraps

app = Flask(__name__)
CORS(app)

# Configuration
API_KEY = os.environ.get('API_KEY', 'netfly$404#581919')
limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["100 per hour"],
    storage_uri="memory://"
)

BASE_URL = "https://french-stream.one"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://french-stream.one/"
}

# ============== AUTHENTIFICATION ==============

def require_api_key(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        api_key = request.headers.get('X-API-Key') or request.args.get('api_key')
        
        if not api_key:
            return jsonify({
                "error": "API key manquante",
                "message": "Fournissez votre clé API via 'X-API-Key' header ou '?api_key=' param"
            }), 401
        
        if api_key != API_KEY:
            return jsonify({
                "error": "API key invalide"
            }), 403
        
        return f(*args, **kwargs)
    return decorated_function

# ============== FONCTIONS DE SCRAPING (CODE QUI MARCHE) ==============

def quick_search(query, limit=10):
    """Recherche rapide - CODE VALIDÉ"""
    try:
        url = f"{BASE_URL}/engine/ajax/search.php"
        headers = {**HEADERS, "X-Requested-With": "XMLHttpRequest"}
        
        resp = requests.post(url, headers=headers, data={'query': query, 'page': '1'}, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        results = []
        for item in soup.select("div.search-item")[:limit]:
            title = item.select_one("div.search-title")
            onclick = item.get('onclick', '')
            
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

def quick_extract(url):
    """Extraction rapide - CODE VALIDÉ"""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")
        
        info = {
            "url": url,
            "title": None,
            "year": None,
            "description": None,
            "cover": None,
            "trailer": None,
            "streaming": [],
            "downloads": [],
            "cast": [],
            "details": {}
        }
        
        # Titre
        title_tag = soup.select_one("h1#s-title, h1")
        info["title"] = title_tag.get_text(strip=True) if title_tag else "Inconnu"
        
        # Année
        year_tag = soup.select_one("span.release_date")
        if year_tag:
            year_match = re.search(r'(\d{4})', year_tag.get_text())
            info["year"] = year_match.group(1) if year_match else None
        
        # Description
        desc_div = soup.select_one("div.fdesc, div#s-desc")
        info["description"] = desc_div.get_text(separator=' ', strip=True) if desc_div else None
        
        # Film data
        film_data = soup.select_one("#film-data")
        
        # Cover
        if film_data:
            info["cover"] = film_data.get('data-affiche')
        if not info["cover"]:
            og_img = soup.select_one("meta[property='og:image']")
            info["cover"] = og_img.get('content') if og_img else None
        
        # Trailer
        if film_data and film_data.get('data-trailer'):
            info["trailer"] = f"https://www.youtube.com/watch?v={film_data.get('data-trailer')}"
        
        # Genres et détails
        genres = list(set([g.get_text(strip=True) for g in soup.select("span.genres a")]))
        if genres:
            info["details"]["genres"] = genres
        
        for selector, key in [
            ("span.runtime", "duration"),
            ("#film_quality", "quality"),
            ("#film_lang", "language"),
            ("span.certification", "certification")
        ]:
            elem = soup.select_one(selector)
            if elem:
                info["details"][key] = elem.get_text(strip=True)
        
        # Streaming
        if film_data:
            players = ['premium', 'vidzy', 'uqload', 'dood', 'voe', 'filmoon', 'netu']
            versions = [('', 'VF'), ('vostfr', 'VOSTFR'), ('vff', 'VFF'), ('vfq', 'VFQ')]
            
            for player in players:
                for version_suffix, version_name in versions:
                    attr = f"data-{player}{version_suffix}"
                    link = film_data.get(attr)
                    if link and link.strip():
                        info["streaming"].append({
                            "url": link,
                            "player": player.upper(),
                            "version": version_name
                        })
        
        # Downloads - Conversion VIDZY
        if film_data:
            for quality, attr in [('moyenne', 'data-vidzy'), ('basse', 'data-vidzyvostfr')]:
                vidzy_url = film_data.get(attr)
                if vidzy_url and '/embed-' in vidzy_url:
                    dl_url = vidzy_url.replace('/embed-', '/d/').replace('.html', '_n.html')
                    info["downloads"].append({
                        "url": dl_url,
                        "quality": quality,
                        "type": "direct"
                    })
        
        # CASTING - VERSION CORRIGÉE
        cast_list = []
        
        # Méthode 1: data-actors
        if film_data and film_data.get('data-actors'):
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
                            actor["role"] = role
                        if image:
                            actor["image"] = image
                        cast_list.append(actor)
        
        # Méthode 2: window.actorData (fallback)
        if not cast_list:
            for script in soup.find_all("script", string=True):
                if 'window.actorData' in script.string:
                    match = re.search(r'window\.actorData\s*=\s*(\[.*?\]);', script.string, re.DOTALL)
                    if match:
                        try:
                            actor_data = json.loads(match.group(1))
                            for entry in actor_data:
                                if ' - ' in entry:
                                    parts = entry.split(' - ')
                                    name_role = parts[0]
                                    name = name_role.split('(')[0].strip() if '(' in name_role else name_role.strip()
                                    role = name_role.split('(')[1].split(')')[0].strip() if '(' in name_role else None
                                    
                                    actor = {"name": name}
                                    if role:
                                        actor["role"] = role
                                    cast_list.append(actor)
                        except:
                            pass
        
        info["cast"] = cast_list
        
        return info
        
    except Exception as e:
        return {"error": str(e)}

# ============== ROUTES API ==============

@app.route('/', methods=['GET'])
def home():
    """Documentation"""
    return jsonify({
        "name": "French-Stream API",
        "version": "1.0",
        "authentication": "X-API-Key: netfly$404#581919",
        "endpoints": {
            "/search?q=movie&limit=10": "Recherche de films",
            "/movie?url=FILM_URL": "Infos complètes d'un film",
            "/extract?q=movie&full=true": "Recherche + extraction"
        },
        "examples": {
            "search": "curl -H 'X-API-Key: netfly$404#581919' 'https://netfly-api.onrender.com/search?q=Dune'",
            "extract": "curl -H 'X-API-Key: netfly$404#581919' 'https://netfly-api.onrender.com/extract?q=Avatar&full=true'"
        }
    })

@app.route('/search', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search():
    """Recherche de films"""
    query = request.args.get('q')
    limit = min(int(request.args.get('limit', 10)), 10)
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    results = quick_search(query, limit)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    return jsonify({
        "query": query,
        "count": len(results),
        "results": results
    })

@app.route('/movie', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def movie():
    """Extraction complète par URL"""
    url = request.args.get('url')
    
    if not url:
        return jsonify({"error": "Paramètre 'url' requis"}), 400
    
    if not url.startswith(BASE_URL):
        return jsonify({"error": "URL invalide"}), 400
    
    info = quick_extract(url)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    return jsonify(info)

@app.route('/extract', methods=['GET'])
@require_api_key
@limiter.limit("15 per minute")
def extract():
    """Recherche + extraction en une requête"""
    query = request.args.get('q')
    full = request.args.get('full', 'false').lower() == 'true'
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    # Recherche
    results = quick_search(query, 1)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    if not results:
        return jsonify({"error": "Aucun résultat trouvé"}), 404
    
    movie_data = results[0]
    
    # Extraction complète si demandée
    if full:
        info = quick_extract(movie_data['url'])
        if isinstance(info, dict) and "error" in info:
            return jsonify(info), 500
        return jsonify(info)
    
    return jsonify(movie_data)

@app.errorhandler(429)
def ratelimit_handler(e):
    return jsonify({"error": "Rate limit dépassé"}), 429

@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "Endpoint introuvable"}), 404

@app.errorhandler(500)
def internal_error(e):
    return jsonify({"error": "Erreur interne"}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
