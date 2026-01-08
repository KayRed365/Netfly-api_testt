"""
API French-Stream - Version Complète avec Cache Serveur
Les endpoints restent IDENTIQUES, seul le code interne est amélioré
"""

from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import os
from functools import wraps
import time

# Import des modules
from modules.movies import quick_search_movies, extract_movie_complete, extract_top_movies
from modules.series import quick_search_series, extract_series_complete, extract_season_complete, extract_top_series
from modules.live_tv import extract_all_channels, extract_channel_player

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

# ============== CACHE SERVEUR ==============
cache_store = {}
CACHE_TTL = {
    'movies_top': 300,      # 5 minutes
    'series_top': 300,      # 5 minutes
    'live_channels': 1800,  # 30 minutes
    'search': 120,          # 2 minutes
    'details': 600          # 10 minutes
}

def get_cached(key, ttl):
    """Récupérer du cache si valide"""
    if key in cache_store:
        data, timestamp = cache_store[key]
        if time.time() - timestamp < ttl:
            return data
    return None

def set_cached(key, data):
    """Mettre en cache"""
    cache_store[key] = (data, time.time())

def clean_old_cache():
    """Nettoyer les entrées expirées (appelé périodiquement)"""
    current_time = time.time()
    keys_to_delete = []
    for key, (data, timestamp) in cache_store.items():
        if current_time - timestamp > 3600:  # 1 heure
            keys_to_delete.append(key)
    for key in keys_to_delete:
        del cache_store[key]

# ============== MIDDLEWARE ==============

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
            return jsonify({"error": "API key invalide"}), 403
        
        return f(*args, **kwargs)
    return decorated_function

# ============== ROUTES GÉNÉRALES ==============

@app.route('/', methods=['GET'])
def home():
    """Documentation complète de l'API"""
    return jsonify({
        "name": "French-Stream API",
        "version": "2.1",
        "authentication": "X-API-Key: netfly$404#581919",
        "cache": "Cache serveur activé (5-30 min selon endpoint)",
        "endpoints": {
            "films": {
                "/search/movies?q=titre&limit=10": "Recherche de films",
                "/movies/top?page=1": "Top films du moment",
                "/movies/details?url=URL": "Détails complet d'un film"
            },
            "series": {
                "/search/series?q=titre&limit=10": "Recherche de séries",
                "/series/top?page=1": "Top séries du moment",
                "/series/details?q=titre&max_seasons=5": "Toutes les saisons d'une série",
                "/series/season?url=URL": "Détails d'une saison spécifique"
            },
            "live_tv": {
                "/live/channels": "Liste toutes les chaînes TV",
                "/live/channel?url=URL": "Détails et player d'une chaîne"
            },
            "cache": {
                "/cache/clear": "POST - Vider le cache serveur (admin)"
            }
        }
    })

# ============== ROUTES FILMS ==============

@app.route('/search/movies', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search_movies():
    """Recherche de films"""
    query = request.args.get('q')
    limit = min(int(request.args.get('limit', 10)), 100)
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    # Cache key unique
    cache_key = f"search_movies_{query}_{limit}"
    cached = get_cached(cache_key, CACHE_TTL['search'])
    if cached:
        return jsonify(cached)
    
    results = quick_search_movies(query, limit)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    response_data = {
        "query": query,
        "count": len(results),
        "results": results
    }
    
    set_cached(cache_key, response_data)
    return jsonify(response_data)

@app.route('/movies/top', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def top_movies():
    """Top films du moment"""
    page = int(request.args.get('page', 1))
    
    cache_key = f"movies_top_{page}"
    cached = get_cached(cache_key, CACHE_TTL['movies_top'])
    if cached:
        return jsonify(cached)
    
    results = extract_top_movies(page)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    response_data = {
        "page": page,
        "count": len(results),
        "movies": results
    }
    
    set_cached(cache_key, response_data)
    return jsonify(response_data)

@app.route('/movies/details', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def movie_details():
    """Détails complets d'un film"""
    url = request.args.get('url')
    
    if not url:
        return jsonify({"error": "Paramètre 'url' requis"}), 400
    
    cache_key = f"movie_details_{url}"
    cached = get_cached(cache_key, CACHE_TTL['details'])
    if cached:
        return jsonify(cached)
    
    info = extract_movie_complete(url)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    set_cached(cache_key, info)
    return jsonify(info)

# ============== ROUTES SÉRIES ==============

@app.route('/search/series', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search_series():
    """Recherche de séries"""
    query = request.args.get('q')
    limit = min(int(request.args.get('limit', 10)), 100)
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    cache_key = f"search_series_{query}_{limit}"
    cached = get_cached(cache_key, CACHE_TTL['search'])
    if cached:
        return jsonify(cached)
    
    results = quick_search_series(query, limit)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    response_data = {
        "query": query,
        "count": len(results),
        "results": results
    }
    
    set_cached(cache_key, response_data)
    return jsonify(response_data)

@app.route('/series/top', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def top_series():
    """Top séries du moment"""
    page = int(request.args.get('page', 1))
    
    cache_key = f"series_top_{page}"
    cached = get_cached(cache_key, CACHE_TTL['series_top'])
    if cached:
        return jsonify(cached)
    
    results = extract_top_series(page)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    response_data = {
        "page": page,
        "count": len(results),
        "series": results
    }
    
    set_cached(cache_key, response_data)
    return jsonify(response_data)

@app.route('/series/details', methods=['GET'])
@require_api_key
@limiter.limit("15 per minute")
def series_details():
    """Toutes les saisons d'une série"""
    query = request.args.get('q')
    max_seasons = int(request.args.get('max_seasons', 5))
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    cache_key = f"series_details_{query}_{max_seasons}"
    cached = get_cached(cache_key, CACHE_TTL['details'])
    if cached:
        return jsonify(cached)
    
    info = extract_series_complete(query, max_seasons)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    set_cached(cache_key, info)
    return jsonify(info)

@app.route('/series/season', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def season_details():
    """Détails d'une saison spécifique"""
    url = request.args.get('url')
    
    if not url:
        return jsonify({"error": "Paramètre 'url' requis"}), 400
    
    cache_key = f"season_details_{url}"
    cached = get_cached(cache_key, CACHE_TTL['details'])
    if cached:
        return jsonify(cached)
    
    info = extract_season_complete(url)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    set_cached(cache_key, info)
    return jsonify(info)

# ============== ROUTES LIVE TV ==============

@app.route('/live/channels', methods=['GET'])
@require_api_key
@limiter.limit("10 per minute")
def live_channels():
    """Liste toutes les chaînes TV disponibles"""
    cache_key = "live_channels_all"
    cached = get_cached(cache_key, CACHE_TTL['live_channels'])
    if cached:
        return jsonify(cached)
    
    data = extract_all_channels()
    
    if isinstance(data, dict) and "error" in data:
        return jsonify(data), 500
    
    set_cached(cache_key, data)
    return jsonify(data)

@app.route('/live/channel', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def live_channel():
    """Détails et player d'une chaîne spécifique"""
    url = request.args.get('url')
    
    if not url:
        return jsonify({"error": "Paramètre 'url' requis"}), 400
    
    player = extract_channel_player(url)
    
    if not player:
        return jsonify({"error": "Player introuvable"}), 404
    
    return jsonify(player)

# ============== ROUTE CACHE ==============

@app.route('/cache/clear', methods=['POST'])
@require_api_key
def clear_cache():
    """Vider le cache serveur (admin)"""
    global cache_store
    cache_count = len(cache_store)
    cache_store = {}
    
    return jsonify({
        "success": True,
        "message": f"Cache vidé: {cache_count} entrées supprimées",
        "note": "Le cache client (localStorage) doit être vidé séparément"
    })

@app.route('/cache/stats', methods=['GET'])
@require_api_key
def cache_stats():
    """Statistiques du cache"""
    clean_old_cache()  # Nettoyer avant de compter
    
    stats = {
        "total_entries": len(cache_store),
        "entries": []
    }
    
    current_time = time.time()
    for key, (data, timestamp) in cache_store.items():
        age_seconds = int(current_time - timestamp)
        stats["entries"].append({
            "key": key[:50] + "..." if len(key) > 50 else key,
            "age_seconds": age_seconds,
            "age_minutes": round(age_seconds / 60, 1)
        })
    
    return jsonify(stats)

# ============== GESTION DES ERREURS ==============

@app.errorhandler(429)
def ratelimit_handler(e):
    return jsonify({"error": "Rate limit dépassé"}), 429

@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "Endpoint introuvable"}), 404

@app.errorhandler(500)
def internal_error(e):
    return jsonify({"error": "Erreur interne du serveur"}), 500

# ============== NETTOYAGE PÉRIODIQUE ==============

@app.before_request
def before_request():
    """Nettoyer le cache périodiquement"""
    # Nettoyer toutes les 100 requêtes environ
    if not hasattr(app, 'request_count'):
        app.request_count = 0
    
    app.request_count += 1
    if app.request_count % 100 == 0:
        clean_old_cache()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
