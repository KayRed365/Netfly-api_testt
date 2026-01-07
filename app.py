"""
French-Stream API - Version Complète Restructurée
Architecture modulaire avec endpoints films, séries et live TV

Endpoints:
  GET  /                           - Documentation
  GET  /search/movies              - Recherche films
  GET  /search/series              - Recherche séries
  GET  /movies/top                 - Top films du moment
  GET  /movies/details             - Détails complet d'un film
  GET  /series/top                 - Top séries du moment
  GET  /series/details             - Détails complet d'une série
  GET  /series/season              - Détails d'une saison
  GET  /live/channels              - Liste toutes les chaînes TV
  GET  /live/channel               - Détails d'une chaîne
"""

from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import os
from functools import wraps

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
        "version": "2.0",
        "authentication": "X-API-Key: netfly$404#581919",
        "endpoints": {
            "films": {
                "/search/movies?q=titre&limit=10": "Recherche de films",
                "/movies/top?page=1": "Top films du moment",
                "/movies/details?url=URL": "Détails complet d'un film"
            },
            "series": {
                "/search/series?q=titre&limit=10": "Recherche de séries",
                "/series/top?page=1": "Top séries du moment",
                "/series/details?q=titre": "Toutes les saisons d'une série",
                "/series/season?url=URL": "Détails d'une saison spécifique"
            },
            "live_tv": {
                "/live/channels": "Liste toutes les chaînes TV",
                "/live/channel?url=URL": "Détails et player d'une chaîne"
            }
        },
        "examples": {
            "film": "curl -H 'X-API-Key: netfly$404#581919' 'http://localhost:5000/movies/details?url=...'",
            "serie": "curl -H 'X-API-Key: netfly$404#581919' 'http://localhost:5000/series/details?q=Game%20of%20Thrones'",
            "live": "curl -H 'X-API-Key: netfly$404#581919' 'http://localhost:5000/live/channels'"
        }
    })

# ============== ROUTES FILMS ==============

@app.route('/search/movies', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search_movies():
    """Recherche de films"""
    query = request.args.get('q')
    limit = min(int(request.args.get('limit', 10)), 20)
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    results = quick_search_movies(query, limit)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    return jsonify({
        "query": query,
        "count": len(results),
        "results": results
    })

@app.route('/movies/top', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def top_movies():
    """Top films du moment"""
    page = int(request.args.get('page', 1))
    
    results = extract_top_movies(page)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    return jsonify({
        "page": page,
        "count": len(results),
        "movies": results
    })

@app.route('/movies/details', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def movie_details():
    """Détails complets d'un film"""
    url = request.args.get('url')
    
    if not url:
        return jsonify({"error": "Paramètre 'url' requis"}), 400
    
    info = extract_movie_complete(url)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    return jsonify(info)

# ============== ROUTES SÉRIES ==============

@app.route('/search/series', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search_series():
    """Recherche de séries"""
    query = request.args.get('q')
    limit = min(int(request.args.get('limit', 10)), 20)
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    results = quick_search_series(query, limit)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    return jsonify({
        "query": query,
        "count": len(results),
        "results": results
    })

@app.route('/series/top', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def top_series():
    """Top séries du moment"""
    page = int(request.args.get('page', 1))
    
    results = extract_top_series(page)
    
    if isinstance(results, dict) and "error" in results:
        return jsonify(results), 500
    
    return jsonify({
        "page": page,
        "count": len(results),
        "series": results
    })

@app.route('/series/details', methods=['GET'])
@require_api_key
@limiter.limit("15 per minute")
def series_details():
    """Toutes les saisons d'une série"""
    query = request.args.get('q')
    max_seasons = int(request.args.get('max_seasons', 5))
    
    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400
    
    info = extract_series_complete(query, max_seasons)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    return jsonify(info)

@app.route('/series/season', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def season_details():
    """Détails d'une saison spécifique"""
    url = request.args.get('url')
    
    if not url:
        return jsonify({"error": "Paramètre 'url' requis"}), 400
    
    info = extract_season_complete(url)
    
    if isinstance(info, dict) and "error" in info:
        return jsonify(info), 500
    
    return jsonify(info)

# ============== ROUTES LIVE TV ==============

@app.route('/live/channels', methods=['GET'])
@require_api_key
@limiter.limit("10 per minute")
def live_channels():
    """Liste toutes les chaînes TV disponibles"""
    data = extract_all_channels()
    
    if isinstance(data, dict) and "error" in data:
        return jsonify(data), 500
    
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

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
