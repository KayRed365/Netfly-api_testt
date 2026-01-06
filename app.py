"""
API French-Stream - Version Sécurisée
Avec authentification par clé API et rate limiting

Installation:
pip install flask flask-cors flask-limiter requests beautifulsoup4 gunicorn

Variables d'environnement requises:
- API_KEY: Votre clé API secrète
- RATE_LIMIT: Limite de requêtes (défaut: 100 par heure)
"""

from flask import Flask, request, jsonify, abort
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import requests
from bs4 import BeautifulSoup
import re
import json
import os
import hashlib
import time
from functools import wraps

app = Flask(__name__)
CORS(app)

# ============== CONFIGURATION SÉCURITÉ ==============

# Clé API (à définir dans les variables d'environnement Render)
API_KEY = os.environ.get('API_KEY', 'netfly$404#581919')

# Rate limiting
limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=[os.environ.get('RATE_LIMIT', '100 per hour')],
    storage_uri="memory://"
)

# User agents rotatifs pour éviter la détection
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15"
]

BASE_URL = "https://french-stream.one"

def get_headers():
    """Génère des headers dynamiques avec rotation de User-Agent"""
    import random
    return {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Referer": BASE_URL + "/"
    }

# ============== MIDDLEWARE D'AUTHENTIFICATION ==============

def require_api_key(f):
    """Décorateur pour vérifier la clé API"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Vérifier la clé API dans les headers ou query params
        api_key = request.headers.get('X-API-Key') or request.args.get('api_key')
        
        if not api_key:
            return jsonify({
                "error": "API key manquante",
                "message": "Fournissez votre clé API via le header 'X-API-Key' ou le paramètre 'api_key'"
            }), 401
        
        if api_key != API_KEY:
            return jsonify({
                "error": "API key invalide",
                "message": "La clé API fournie est incorrecte"
            }), 403
        
        return f(*args, **kwargs)
    return decorated_function

# ============== FONCTIONS DE SCRAPING SÉCURISÉES ==============

def safe_request(url, method='GET', **kwargs):
    """Effectue une requête HTTP sécurisée avec retry et timeout"""
    max_retries = 3
    timeout = 15
    
    for attempt in range(max_retries):
        try:
            headers = get_headers()
            
            if method == 'POST':
                response = requests.post(url, headers=headers, timeout=timeout, **kwargs)
            else:
                response = requests.get(url, headers=headers, timeout=timeout, **kwargs)
            
            response.raise_for_status()
            return response
            
        except requests.exceptions.RequestException as e:
            if attempt == max_retries - 1:
                raise
            time.sleep(1 * (attempt + 1))  # Backoff exponentiel
    
    return None

def search_movie(query, limit=10):
    """Recherche de films avec protection anti-détection"""
    try:
        url = f"{BASE_URL}/engine/ajax/search.php"
        headers = {
            **get_headers(),
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": BASE_URL
        }
        
        response = requests.post(
            url,
            headers=headers,
            data={'query': query, 'page': '1'},
            timeout=15
        )
        
        soup = BeautifulSoup(response.text, "html.parser")
        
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

def extract_complete_info(url):
    """Extraction complète avec gestion d'erreurs robuste"""
    try:
        response = safe_request(url)
        soup = BeautifulSoup(response.text, "html.parser")
        
        info = {
            "url": url,
            "title": None,
            "year": None,
            "description": None,
            "cover": None,
            "trailer": None,
            "details": {},
            "cast": [],
            "streaming": [],
            "downloads": [],
            "comments": []
        }
        
        # ===== INFORMATIONS DE BASE =====
        title_tag = soup.select_one("h1#s-title, h1")
        info["title"] = title_tag.get_text(strip=True) if title_tag else "Inconnu"
        
        year_tag = soup.select_one("span.release_date")
        if year_tag:
            year_match = re.search(r'(\d{4})', year_tag.get_text())
            info["year"] = year_match.group(1) if year_match else None
        
        desc_div = soup.select_one("div.fdesc, div#s-desc")
        info["description"] = desc_div.get_text(separator=' ', strip=True) if desc_div else None
        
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
        
        # ===== DÉTAILS =====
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
        
        for li in soup.select(".flist-col li"):
            text = li.get_text()
            for label, key in [
                ("Réalisateur:", "director"),
                ("Date de sortie:", "release_date"),
                ("Budget", "budget"),
                ("Langue d'origine:", "original_language")
            ]:
                if label in text:
                    info["details"][key] = text.split(label)[1].strip()
        
        # ===== CASTING =====
        cast_list = []
        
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
        
        # Fallback: window.actorData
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
        
        # ===== STREAMING =====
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
        
        # ===== TÉLÉCHARGEMENTS =====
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
        
        # Options de téléchargement supplémentaires
        for option in soup.select("#downloadOptions .option"):
            text = option.get_text(strip=True)
            onclick = option.get('onclick', '')
            
            version = "FRENCH" if "FRENCH" in text or "VF" in text else "VOSTFR" if "VOSTFR" in text else "UNKNOWN"
            
            match = re.search(r"downloadFile\(['\"]([^'\"]+)['\"]\)", onclick)
            if match:
                info["downloads"].append({
                    "version": version,
                    "quality": match.group(1),
                    "text": text,
                    "type": "option"
                })
        
        # ===== COMMENTAIRES =====
        for comment in soup.select("div.comm-item")[:10]:
            text_div = comment.select_one(".comm-two")
            if text_div:
                text = text_div.get_text(strip=True)
                if len(text) > 20:
                    info["comments"].append(text)
        
        return info
        
    except Exception as e:
        return {"error": str(e)}

# ============== ROUTES API ==============

@app.route('/', methods=['GET'])
def home():
    """Documentation de l'API"""
    return jsonify({
        "name": "French-Stream API",
        "version": "2.0.0",
        "security": {
            "authentication": "Clé API requise",
            "rate_limit": os.environ.get('RATE_LIMIT', '100 par heure'),
            "methods": [
                "Header: X-API-Key: your-api-key",
                "Query param: ?api_key=your-api-key"
            ]
        },
        "endpoints": {
            "/search": {
                "method": "GET",
                "auth": "required",
                "params": {
                    "q": "Titre du film (requis)",
                    "limit": "Nombre de résultats (optionnel, max: 10)"
                },
                "example": "curl -H 'X-API-Key: your-key' 'https://your-app.onrender.com/search?q=Dune'"
            },
            "/movie": {
                "method": "GET",
                "auth": "required",
                "params": {
                    "url": "URL complète du film (requis)"
                },
                "example": "curl -H 'X-API-Key: your-key' 'https://your-app.onrender.com/movie?url=URL'"
            },
            "/extract": {
                "method": "GET",
                "auth": "required",
                "params": {
                    "q": "Titre du film (requis)",
                    "full": "true pour extraction complète (optionnel)"
                },
                "example": "curl -H 'X-API-Key: your-key' 'https://your-app.onrender.com/extract?q=Avatar&full=true'"
            }
        }
    })

@app.route('/search', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search():
    """Recherche de films"""
    query = request.args.get('q')
    limit = min(int(request.args.get('limit', 10)), 10)  # Max 10 résultats
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    results = search_movie(query, limit)
    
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
    
    # Validation de l'URL
    if not url.startswith(BASE_URL):
        return jsonify({"error": "URL invalide"}), 400
    
    info = extract_complete_info(url)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    return jsonify(info)

@app.route('/extract', methods=['GET'])
@require_api_key
@limiter.limit("15 per minute")
def extract():
    """Recherche + extraction en une seule requête"""
    query = request.args.get('q')
    full = request.args.get('full', 'false').lower() == 'true'
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    # Recherche
    results = search_movie(query, 1)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    if not results:
        return jsonify({"error": "Aucun résultat trouvé"}), 404
    
    movie_data = results[0]
    
    # Si extraction complète demandée
    if full:
        info = extract_complete_info(movie_data['url'])
        if isinstance(info, dict) and "error" in info:
            return jsonify(info), 500
        return jsonify(info)
    
    return jsonify(movie_data)

@app.errorhandler(429)
def ratelimit_handler(e):
    return jsonify({
        "error": "Rate limit dépassé",
        "message": "Trop de requêtes. Veuillez réessayer plus tard."
    }), 429

@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "Endpoint introuvable"}), 404

@app.errorhandler(500)
def internal_error(e):
    return jsonify({"error": "Erreur interne du serveur"}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
