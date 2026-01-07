# 🎬 French-Stream API v2.0 - Architecture Modulaire

API REST complète pour films, séries et TV en direct depuis French-Stream.

## 🚀 Nouveautés v2.0

✨ **Architecture modulaire** - Code organisé par fonctionnalité  
✨ **Support séries** - Extraction complète de toutes les saisons  
✨ **Live TV** - Accès aux chaînes TV en direct  
✨ **Top contenus** - Endpoints pour les films/séries du moment  
✨ **Meilleure performance** - Code optimisé et structuré  

---

## 📂 Structure du Projet

```
french-stream-api/
├── app.py              # API principale Flask
├── modules/
│   ├── movies.py       # Gestion films
│   ├── series.py       # Gestion séries
│   └── live_tv.py      # Gestion live TV
├── requirements.txt
├── render.yaml
└── README.md
```

---

## 🔐 Authentification

Toutes les requêtes nécessitent la clé API :

```bash
X-API-Key: netfly$404#581919
```

**Exemple :**
```bash
curl -H "X-API-Key: netfly$404#581919" "https://your-app.onrender.com/movies/top"
```

---

## 📡 Endpoints

### 🎬 Films

#### `GET /search/movies`
Recherche de films par titre.

**Paramètres :**
- `q` (requis) : Titre du film
- `limit` (optionnel) : Nombre de résultats (max: 20, défaut: 10)

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/search/movies?q=Dune&limit=5"
```

**Réponse :**
```json
{
  "query": "Dune",
  "count": 5,
  "results": [
    {
      "title": "Dune : Deuxième partie (2024)",
      "url": "https://french-stream.one/...",
      "image": "https://..."
    }
  ]
}
```

#### `GET /movies/top`
Top films du moment.

**Paramètres :**
- `page` (optionnel) : Numéro de page (défaut: 1)

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/movies/top?page=1"
```

#### `GET /movies/details`
Détails complets d'un film.

**Paramètres :**
- `url` (requis) : URL complète du film

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/movies/details?url=https://french-stream.one/..."
```

**Réponse complète :**
```json
{
  "title": "Zootopie 2",
  "year": "2025",
  "description": "...",
  "cover": "https://...",
  "trailer": "https://youtube.com/...",
  "details": {
    "genres": ["Animation", "Comédie"],
    "duration": "1h48",
    "quality": "HDSCR"
  },
  "cast": [
    {
      "name": "Ginnifer Goodwin",
      "character": "Judy Hopps",
      "image": "https://..."
    }
  ],
  "streaming": [
    {
      "url": "https://...",
      "player": "PREMIUM",
      "version": "VF"
    }
  ],
  "downloads": [
    {
      "url": "https://...",
      "quality": "moyenne"
    }
  ],
  "comments": ["..."]
}
```

---

### 📺 Séries

#### `GET /search/series`
Recherche de séries.

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/search/series?q=Game%20of%20Thrones"
```

**Réponse :**
```json
{
  "query": "Game of Thrones",
  "count": 8,
  "results": [
    {
      "title": "Game of Thrones - Saison 1",
      "season_number": 1,
      "url": "https://...",
      "image": "https://..."
    }
  ]
}
```

#### `GET /series/top`
Top séries du moment.

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/series/top?page=1"
```

#### `GET /series/details`
Extraction complète de toutes les saisons.

**Paramètres :**
- `q` (requis) : Nom de la série
- `max_seasons` (optionnel) : Nombre max de saisons (défaut: 5)

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/series/details?q=Breaking%20Bad&max_seasons=3"
```

**Réponse :**
```json
{
  "series_name": "Breaking Bad",
  "seasons_count": 3,
  "total_episodes": 36,
  "seasons": [
    {
      "title": "Breaking Bad - Saison 1",
      "season_number": 1,
      "episode_count": 7,
      "episodes": [
        {
          "episode_number": 1,
          "title": "Chats perchés",
          "synopsis": "...",
          "poster": "https://...",
          "streaming_vf": [
            {
              "url": "https://...",
              "player": "PREMIUM"
            }
          ],
          "streaming_vostfr": [...],
          "downloads": [...]
        }
      ],
      "cast": [...],
      "details": {...}
    }
  ]
}
```

#### `GET /series/season`
Détails d'une saison spécifique.

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/series/season?url=https://..."
```

---

### 📡 Live TV

#### `GET /live/channels`
Liste toutes les chaînes TV disponibles.

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/live/channels"
```

**Réponse :**
```json
{
  "total": 150,
  "categories": {
    "Sport": [
      {
        "name": "RMC Sport 1",
        "url": "https://fstv.fun/...",
        "newsid": "12345",
        "logo": "https://...",
        "category": "Sport",
        "player_url": "https://fstv.fun/player/fsplayer.php?id=12345"
      }
    ],
    "Généraliste": [...]
  },
  "all_channels": [...]
}
```

#### `GET /live/channel`
Player d'une chaîne spécifique.

**Paramètres :**
- `url` (requis) : URL de la chaîne

```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/live/channel?url=https://fstv.fun/..."
```

**Réponse :**
```json
{
  "url": "https://fstv.fun/...",
  "player_url": "https://fstv.fun/player/fsplayer.php?id=12345",
  "stream_id": "12345"
}
```

---

## 📊 Limites de Taux

- **Recherche** : 30 requêtes/minute
- **Top contenus** : 20 requêtes/minute
- **Détails** : 20 requêtes/minute
- **Séries complètes** : 15 requêtes/minute
- **Live TV liste** : 10 requêtes/minute
- **Live TV player** : 30 requêtes/minute
- **Global** : 100 requêtes/heure

---

## 💻 Exemples de Code

### Python

```python
import requests

API_KEY = "netfly$404#581919"
BASE_URL = "https://your-app.onrender.com"
HEADERS = {"X-API-Key": API_KEY}

# Rechercher une série
response = requests.get(
    f"{BASE_URL}/search/series",
    headers=HEADERS,
    params={"q": "Breaking Bad", "limit": 5}
)
series = response.json()["results"]

# Extraire toutes les saisons
response = requests.get(
    f"{BASE_URL}/series/details",
    headers=HEADERS,
    params={"q": "Breaking Bad", "max_seasons": 3}
)
full_series = response.json()

print(f"Série: {full_series['series_name']}")
print(f"Saisons: {full_series['seasons_count']}")
print(f"Épisodes: {full_series['total_episodes']}")

# Lister chaînes TV
response = requests.get(
    f"{BASE_URL}/live/channels",
    headers=HEADERS
)
channels = response.json()

print(f"Chaînes disponibles: {channels['total']}")
for category, chans in channels['categories'].items():
    print(f"{category}: {len(chans)} chaînes")
```

### JavaScript (Fetch)

```javascript
const API_KEY = 'netfly$404#581919';
const BASE_URL = 'https://your-app.onrender.com';

// Rechercher un film
async function searchMovie(query) {
  const response = await fetch(
    `${BASE_URL}/search/movies?q=${encodeURIComponent(query)}`,
    {
      headers: { 'X-API-Key': API_KEY }
    }
  );
  return await response.json();
}

// Top séries
async function getTopSeries() {
  const response = await fetch(
    `${BASE_URL}/series/top?page=1`,
    {
      headers: { 'X-API-Key': API_KEY }
    }
  );
  return await response.json();
}

// Chaînes TV
async function getTVChannels() {
  const response = await fetch(
    `${BASE_URL}/live/channels`,
    {
      headers: { 'X-API-Key': API_KEY }
    }
  );
  return await response.json();
}

// Usage
searchMovie('Avatar').then(data => {
  console.log(`Trouvé ${data.count} films`);
});
```

---

## 🔧 Installation Locale

```bash
# Cloner
git clone https://github.com/VOTRE_USERNAME/french-stream-api.git
cd french-stream-api

# Créer la structure
mkdir modules
touch modules/__init__.py

# Installer
pip install -r requirements.txt

# Lancer
python app.py
```

L'API sera sur `http://localhost:5000`

---

## 🚀 Déploiement Render

1. Push sur GitHub
2. Connecter à Render
3. Render détecte `render.yaml`
4. Déploiement automatique !

---

## 📝 Notes

- **Données en temps réel** : Tout est extrait à la volée
- **Plan gratuit Render** : Mise en veille après 15 min d'inactivité
- **Timeout** : Requêtes complexes jusqu'à 30 secondes
- **Séries** : `max_seasons` recommandé ≤ 5 pour éviter les timeouts

---

## 🛡️ Gestion des Erreurs

### 401 - Non autorisé
```json
{
  "error": "API key manquante"
}
```

### 429 - Rate limit
```json
{
  "error": "Rate limit dépassé"
}
```

### 404 - Non trouvé
```json
{
  "error": "Aucun résultat trouvé"
}
```

---

## 📄 Licence

À but éducatif uniquement. Utilisez de manière responsable.
