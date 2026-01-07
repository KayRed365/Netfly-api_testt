# 📁 Structure du Projet API Restructurée

```
french-stream-api/
│
├── app.py                      # API principale (Flask)
├── requirements.txt            # Dépendances Python
├── render.yaml                # Configuration Render
├── .env.example               # Template variables
├── .gitignore                 # Fichiers à ignorer
├── README.md                  # Documentation
├── STRUCTURE.md              # Ce fichier
│
├── modules/                   # Modules fonctionnels
│   ├── __init__.py
│   ├── movies.py             # Gestion des films
│   ├── series.py             # Gestion des séries
│   └── live_tv.py            # Gestion du live TV
│
└── tests/                     # Tests (optionnel)
    ├── __init__.py
    ├── test_movies.py
    ├── test_series.py
    └── test_live_tv.py
```

## 📦 Modules

### `modules/movies.py`
- `quick_search_movies()` - Recherche rapide de films
- `extract_top_movies()` - Top films du moment
- `extract_movie_complete()` - Extraction complète d'un film

### `modules/series.py`
- `quick_search_series()` - Recherche de séries
- `extract_top_series()` - Top séries du moment
- `extract_season_complete()` - Extraction d'une saison
- `extract_series_complete()` - Extraction de toutes les saisons

### `modules/live_tv.py`
- `extract_all_channels()` - Liste toutes les chaînes TV
- `extract_channel_player()` - Player d'une chaîne spécifique
- `extract_player_with_redirect()` - Gestion des redirections

## 🚀 Endpoints API

### Films
- `GET /search/movies?q=titre&limit=10` - Recherche
- `GET /movies/top?page=1` - Top films
- `GET /movies/details?url=URL` - Détails complets

### Séries
- `GET /search/series?q=titre&limit=10` - Recherche
- `GET /series/top?page=1` - Top séries
- `GET /series/details?q=titre&max_seasons=5` - Toutes les saisons
- `GET /series/season?url=URL` - Une saison spécifique

### Live TV
- `GET /live/channels` - Toutes les chaînes
- `GET /live/channel?url=URL` - Player d'une chaîne

## 🔧 Installation

```bash
# Cloner le projet
git clone https://github.com/VOTRE_USERNAME/french-stream-api.git
cd french-stream-api

# Créer les dossiers
mkdir modules tests

# Créer __init__.py
touch modules/__init__.py
touch tests/__init__.py

# Installer les dépendances
pip install -r requirements.txt

# Lancer l'API
python app.py
```

## 📝 Créer les fichiers dans l'ordre

1. **Créer la structure de dossiers**
2. **Copier `requirements.txt`** (inchangé)
3. **Copier `render.yaml`** (inchangé)
4. **Créer `modules/__init__.py`** (vide)
5. **Créer `modules/movies.py`** (voir artifact)
6. **Créer `modules/series.py`** (voir artifact)
7. **Créer `modules/live_tv.py`** (voir artifact)
8. **Créer `app.py`** (voir artifact)
9. **Mettre à jour `README.md`** (voir artifact)

## 🧪 Tests (optionnel)

```python
# tests/test_movies.py
from modules.movies import quick_search_movies

def test_search():
    results = quick_search_movies("Dune", 5)
    assert len(results) > 0
    assert results[0]['title']
```

## 🚀 Déploiement Render

Render détectera automatiquement `render.yaml` et déploiera l'API avec tous les modules.

## 🔐 Sécurité

- ✅ Clé API obligatoire
- ✅ Rate limiting par endpoint
- ✅ Headers anti-scraping
- ✅ Gestion des erreurs complète
