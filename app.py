"""
API French-Stream - Version Complète avec Cache Serveur
Les endpoints métier restent IDENTIQUES (contrat inchangé pour la PWA).

Sprint 0 (sécurité) :
- plus aucune clé en dur : API_KEY est obligatoire, le serveur refuse de démarrer sans elle ;
- la page d'accueil ne divulgue plus la clé ;
- comparaison des clés en temps constant ;
- /cache/clear et /cache/stats exigent ADMIN_API_KEY (désactivés si absente) ;
- /health (processus vivant) et /ready (modules chargés) pour le healthcheck Railway ;
- logs JSON sur stdout (remplace les print() invisibles sous gunicorn).
"""

import hmac
import json
import logging
import os
import sys
import time
from functools import wraps

from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address


# ============== LOGS STRUCTURÉS ==============

class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(JsonFormatter())
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), handlers=[_handler], force=True)
log = logging.getLogger("netfly.api")


# ============== CONFIGURATION (FAIL-CLOSED) ==============

API_KEY = os.environ.get("API_KEY", "")
ADMIN_API_KEY = os.environ.get("ADMIN_API_KEY", "")
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]

if not API_KEY:
    # Jamais de valeur par défaut : sans clé, on refuse de démarrer plutôt que de tourner non protégé.
    log.critical("API_KEY manquante : démarrage refusé")
    raise SystemExit(1)

if ADMIN_API_KEY and hmac.compare_digest(ADMIN_API_KEY, API_KEY):
    log.critical("ADMIN_API_KEY doit être différente de API_KEY : démarrage refusé")
    raise SystemExit(1)

if not ADMIN_API_KEY:
    log.warning("ADMIN_API_KEY absente : /cache/clear et /cache/stats sont désactivés")


# Import des modules (après la config pour que les erreurs de config sortent en premier)
from modules.movies import quick_search_movies, extract_movie_complete, extract_top_movies  # noqa: E402
from modules.series import quick_search_series, extract_series_complete, extract_season_complete, extract_top_series  # noqa: E402
from modules.live_tv import extract_all_channels, extract_channel_player  # noqa: E402

MODULES_LOADED = True
STARTED_AT = time.time()

app = Flask(__name__)

# API v2 canonique IMDb (catalogue, charts, recherche, fiches et lecture).
# Le blueprint et ses contrôles d'accès restent côté serveur ; aucune clé client.
from modules.api_v2 import bp as api_v2_bp
from modules.api_v2_extra import bp as api_v2_extra_bp
app.register_blueprint(api_v2_bp)
app.register_blueprint(api_v2_extra_bp)
# CORS : liste explicite si ALLOWED_ORIGINS est défini, sinon comportement actuel conservé
# (la PWA temporaire doit continuer à fonctionner pendant la transition vers le BFF).
CORS(app, origins=ALLOWED_ORIGINS or "*")

limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=[os.environ.get("RATE_LIMIT", "100 per hour")],
    storage_uri="memory://",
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
    keys_to_delete = [k for k, (_, ts) in cache_store.items() if current_time - ts > 3600]
    for key in keys_to_delete:
        del cache_store[key]


# ============== MIDDLEWARE ==============

def _key_matches(provided, expected):
    return bool(provided) and bool(expected) and hmac.compare_digest(provided.encode(), expected.encode())


def require_api_key(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # ?api_key= reste accepté pour compatibilité, mais l'en-tête est la voie recommandée
        api_key = request.headers.get('X-API-Key') or request.args.get('api_key')

        if not api_key:
            return jsonify({
                "error": "API key manquante",
                "message": "Fournissez votre clé API via l'en-tête 'X-API-Key'"
            }), 401

        if not _key_matches(api_key, API_KEY):
            return jsonify({"error": "API key invalide"}), 403

        return f(*args, **kwargs)
    return decorated_function


def require_admin_key(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not ADMIN_API_KEY:
            return jsonify({"error": "Endpoint d'administration désactivé"}), 503
        # Admin : en-tête uniquement, jamais en query string (fuite dans les logs et l'historique)
        if not _key_matches(request.headers.get('X-Admin-Key', ''), ADMIN_API_KEY):
            return jsonify({"error": "Non autorisé"}), 403
        return f(*args, **kwargs)
    return decorated_function


# ============== ROUTES GÉNÉRALES ==============

@app.route('/', methods=['GET'])
def home():
    """Documentation publique de l'API (aucun secret)"""
    return jsonify({
        "name": "French-Stream API",
        "version": "2.2",
        "authentication": "En-tête X-API-Key requis sur tous les endpoints métier",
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
            "sante": {
                "/health": "Processus vivant",
                "/ready": "Service prêt à recevoir du trafic"
            }
        }
    })


@app.route('/health', methods=['GET'])
@limiter.exempt
def health():
    return jsonify({"status": "ok", "uptime_s": int(time.time() - STARTED_AT)})


@app.route('/ready', methods=['GET'])
@limiter.exempt
def ready():
    checks = {"config": bool(API_KEY), "modules": MODULES_LOADED}
    ok = all(checks.values())
    return jsonify({"status": "ready" if ok else "not_ready", "checks": checks}), (200 if ok else 503)


def _int_arg(name, default, lo=1, hi=1000):
    try:
        return max(lo, min(int(request.args.get(name, default)), hi))
    except (TypeError, ValueError):
        return default


def _fail(data, context):
    """Réponse d'erreur uniforme + trace dans les logs (le détail reste côté serveur)."""
    log.error("%s: %s", context, data.get("error") if isinstance(data, dict) else data)
    return jsonify(data), 500


# ============== ROUTES FILMS ==============

@app.route('/search/movies', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search_movies():
    """Recherche de films"""
    query = request.args.get('q')
    limit = _int_arg('limit', 10, 1, 100)

    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400

    cache_key = f"search_movies_{query}_{limit}"
    cached = get_cached(cache_key, CACHE_TTL['search'])
    if cached:
        return jsonify(cached)

    results = quick_search_movies(query, limit)

    if isinstance(results, dict) and "error" in results:
        return _fail(results, f"search_movies q={query!r}")

    response_data = {"query": query, "count": len(results), "results": results}
    set_cached(cache_key, response_data)
    return jsonify(response_data)


@app.route('/movies/top', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def top_movies():
    """Top films du moment"""
    page = _int_arg('page', 1, 1, 500)

    cache_key = f"movies_top_{page}"
    cached = get_cached(cache_key, CACHE_TTL['movies_top'])
    if cached:
        return jsonify(cached)

    results = extract_top_movies(page)

    if isinstance(results, dict) and "error" in results:
        return _fail(results, f"top_movies page={page}")

    response_data = {"page": page, "count": len(results), "movies": results}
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
        return _fail(info, f"movie_details url={url!r}")

    set_cached(cache_key, info)
    return jsonify(info)


# ============== ROUTES SÉRIES ==============

@app.route('/search/series', methods=['GET'])
@require_api_key
@limiter.limit("30 per minute")
def search_series():
    """Recherche de séries"""
    query = request.args.get('q')
    limit = _int_arg('limit', 10, 1, 100)

    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400

    cache_key = f"search_series_{query}_{limit}"
    cached = get_cached(cache_key, CACHE_TTL['search'])
    if cached:
        return jsonify(cached)

    results = quick_search_series(query, limit)

    if isinstance(results, dict) and "error" in results:
        return _fail(results, f"search_series q={query!r}")

    response_data = {"query": query, "count": len(results), "results": results}
    set_cached(cache_key, response_data)
    return jsonify(response_data)


@app.route('/series/top', methods=['GET'])
@require_api_key
@limiter.limit("20 per minute")
def top_series():
    """Top séries du moment"""
    page = _int_arg('page', 1, 1, 500)

    cache_key = f"series_top_{page}"
    cached = get_cached(cache_key, CACHE_TTL['series_top'])
    if cached:
        return jsonify(cached)

    results = extract_top_series(page)

    if isinstance(results, dict) and "error" in results:
        return _fail(results, f"top_series page={page}")

    response_data = {"page": page, "count": len(results), "series": results}
    set_cached(cache_key, response_data)
    return jsonify(response_data)


@app.route('/series/details', methods=['GET'])
@require_api_key
@limiter.limit("15 per minute")
def series_details():
    """Toutes les saisons d'une série"""
    query = request.args.get('q')
    max_seasons = _int_arg('max_seasons', 5, 1, 100)

    if not query:
        return jsonify({"error": "Paramètre 'q' requis"}), 400

    cache_key = f"series_details_{query}_{max_seasons}"
    cached = get_cached(cache_key, CACHE_TTL['details'])
    if cached:
        return jsonify(cached)

    info = extract_series_complete(query, max_seasons)

    if isinstance(info, dict) and "error" in info:
        # "Aucune série trouvée" n'est pas une panne serveur : 404 au lieu de 500
        if info.get("error") == "Aucune série trouvée":
            return jsonify(info), 404
        return _fail(info, f"series_details q={query!r}")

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
        return _fail(info, f"season_details url={url!r}")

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
        return _fail(data, "live_channels")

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


# ============== ROUTES ADMIN (CACHE) ==============

@app.route('/cache/clear', methods=['POST'])
@require_admin_key
def clear_cache():
    """Vider le cache serveur (admin, X-Admin-Key requis)"""
    global cache_store
    cache_count = len(cache_store)
    cache_store = {}
    log.info("cache vidé: %d entrées", cache_count)
    return jsonify({
        "success": True,
        "message": f"Cache vidé: {cache_count} entrées supprimées",
        "note": "Le cache client (localStorage) doit être vidé séparément"
    })


@app.route('/cache/stats', methods=['GET'])
@require_admin_key
def cache_stats():
    """Statistiques du cache (admin, X-Admin-Key requis)"""
    clean_old_cache()
    current_time = time.time()
    entries = []
    for key, (_, timestamp) in cache_store.items():
        age_seconds = int(current_time - timestamp)
        entries.append({
            "key": key[:50] + "..." if len(key) > 50 else key,
            "age_seconds": age_seconds,
            "age_minutes": round(age_seconds / 60, 1)
        })
    return jsonify({"total_entries": len(cache_store), "entries": entries})


# ============== GESTION DES ERREURS ==============

@app.errorhandler(429)
def ratelimit_handler(e):
    return jsonify({"error": "Rate limit dépassé"}), 429


@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "Endpoint introuvable"}), 404


@app.errorhandler(500)
def internal_error(e):
    log.exception("erreur 500 non gérée sur %s", request.path)
    return jsonify({"error": "Erreur interne du serveur"}), 500


@app.errorhandler(Exception)
def unhandled_exception(e):
    # Capture les exceptions qui sortent des routes (ce que les print() ne voyaient jamais)
    if hasattr(e, "code") and isinstance(getattr(e, "code"), int) and e.code < 500:
        return jsonify({"error": str(e)}), e.code
    log.exception("exception non gérée sur %s?%s", request.path, request.query_string.decode(errors="replace"))
    return jsonify({"error": "Erreur interne du serveur"}), 500


# ============== NETTOYAGE PÉRIODIQUE ==============

@app.before_request
def before_request():
    """Nettoyer le cache périodiquement"""
    if not hasattr(app, 'request_count'):
        app.request_count = 0
    app.request_count += 1
    if app.request_count % 100 == 0:
        clean_old_cache()


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 5000)), debug=False)
