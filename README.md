# 🎬 French-Stream API - Version Sécurisée

API REST sécurisée pour rechercher et extraire des informations de films depuis French-Stream.

## 🔐 Fonctionnalités de sécurité

✅ **Authentification par clé API** - Protection contre l'utilisation non autorisée  
✅ **Rate limiting** - Limite le nombre de requêtes par IP  
✅ **User-Agent rotatif** - Évite la détection anti-scraping  
✅ **Headers dynamiques** - Simule un navigateur réel  
✅ **Retry automatique** - Gestion des erreurs réseau  
✅ **Validation des URLs** - Empêche les injections malveillantes  
✅ **CORS configuré** - Contrôle d'accès cross-origin  

---

## 🚀 Déploiement sur Render

### Étape 1: Créer le dépôt GitHub

```bash
# Clonez ou créez un nouveau dépôt
mkdir french-stream-api
cd french-stream-api

# Créez les fichiers (voir structure ci-dessous)
# Puis initialisez git
git init
git add .
git commit -m "Initial commit: API sécurisée"
git branch -M main
git remote add origin https://github.com/VOTRE_USERNAME/french-stream-api.git
git push -u origin main
```

### Étape 2: Déployer sur Render

1. **Créez un compte** sur [render.com](https://render.com)
2. Cliquez sur **"New +"** → **"Web Service"**
3. **Connectez votre dépôt** GitHub
4. Render détectera automatiquement `render.yaml`
5. **IMPORTANT**: Dans les variables d'environnement, Render va générer automatiquement `API_KEY`
6. Cliquez sur **"Create Web Service"**
7. Attendez le déploiement (3-5 minutes)

### Étape 3: Votre clé API

Votre clé API est déjà configurée dans `render.yaml` :

```
API_KEY = netfly$404#581919
```

**Utilisez cette clé pour toutes vos requêtes !**

---

## 📂 Structure des fichiers

```
french-stream-api/
├── app.py              # API Flask avec sécurité
├── requirements.txt    # Dépendances Python
├── render.yaml        # Configuration Render (auto-déploiement)
├── .env.example       # Template variables d'environnement
├── .gitignore         # Fichiers à ignorer
└── README.md          # Cette documentation
```

---

## 📡 Utilisation de l'API

### 🔑 Authentification

Toutes les requêtes nécessitent une clé API. Deux méthodes:

**Méthode 1: Header (recommandé)**
```bash
curl -H "X-API-Key: netfly$404#581919" "https://your-app.onrender.com/search?q=Dune"
```

**Méthode 2: Query parameter**
```bash
curl "https://your-app.onrender.com/search?q=Dune&api_key=netfly$404#581919"
```

### 📊 Limites de taux

- **Recherche** (`/search`): 30 requêtes/minute
- **Film** (`/movie`): 20 requêtes/minute
- **Extraction** (`/extract`): 15 requêtes/minute
- **Global**: 100 requêtes/heure par IP

---

## 🛠️ Endpoints

### 1. Documentation - `GET /`

Affiche la documentation et la configuration de sécurité.

```bash
curl https://your-app.onrender.com/
```

**Réponse:**
```json
{
  "name": "French-Stream API",
  "version": "2.0.0",
  "security": {
    "authentication": "Clé API requise",
    "rate_limit": "100 par heure"
  }
}
```

---

### 2. Recherche - `GET /search`

Recherche des films par titre.

**Paramètres:**
- `q` (requis): Titre du film
- `limit` (optionnel): Nombre de résultats (max: 10, défaut: 10)

**Exemple:**
```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/search?q=Dune&limit=5"
```

**Réponse:**
```json
{
  "query": "Dune",
  "count": 5,
  "results": [
    {
      "title": "Dune : Deuxième partie (2024)",
      "url": "https://french-stream.one/15116633-dune-deuxime-partie.html",
      "image": "https://image.tmdb.org/t/p/w300/..."
    }
  ]
}
```

---

### 3. Film par URL - `GET /movie`

Extrait toutes les informations d'un film.

**Paramètres:**
- `url` (requis): URL complète du film

**Exemple:**
```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/movie?url=https://french-stream.one/15123505-zootopie-2.html"
```

**Réponse complète:**
```json
{
  "url": "https://french-stream.one/15123505-zootopie-2.html",
  "title": "Zootopie 2",
  "year": "2025",
  "description": "Judy Hopps et Nick Wilde...",
  "cover": "https://image.tmdb.org/t/p/w300/...",
  "trailer": "https://www.youtube.com/watch?v=...",
  "details": {
    "genres": ["Animation", "Comédie", "Aventure"],
    "duration": "1h48",
    "quality": "HDSCR",
    "language": "VF+VOSTFR",
    "director": "Jared Bush",
    "budget": "150 millions $"
  },
  "cast": [
    {
      "name": "Ginnifer Goodwin",
      "role": "Judy Hopps",
      "image": "https://..."
    }
  ],
  "streaming": [
    {
      "url": "https://fsvid.lol/embed-...",
      "player": "PREMIUM",
      "version": "VF"
    }
  ],
  "downloads": [
    {
      "url": "https://vidzy.org/d/..._n.html",
      "quality": "moyenne",
      "type": "direct"
    }
  ],
  "comments": [
    "J'attends impatiemment la sortie HD..."
  ]
}
```

---

### 4. Extraction rapide - `GET /extract`

Recherche et extraction en une requête.

**Paramètres:**
- `q` (requis): Titre du film
- `full` (optionnel): `true` pour extraction complète

**Exemple simple:**
```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/extract?q=Avatar"
```

**Exemple complet:**
```bash
curl -H "X-API-Key: netfly$404#581919" \
  "https://your-app.onrender.com/extract?q=Avatar&full=true"
```

---

## 💻 Exemples de code

### Python

```python
import requests

API_KEY = "netfly$404#581919"
BASE_URL = "https://your-app.onrender.com"
HEADERS = {"X-API-Key": API_KEY}

# Recherche
response = requests.get(
    f"{BASE_URL}/search",
    headers=HEADERS,
    params={"q": "Dune", "limit": 5}
)
movies = response.json()["results"]

# Extraction complète
response = requests.get(
    f"{BASE_URL}/extract",
    headers=HEADERS,
    params={"q": "Avatar", "full": "true"}
)
movie = response.json()

print(f"Titre: {movie['title']}")
print(f"Casting: {len(movie['cast'])} acteurs")
print(f"Streaming: {len(movie['streaming'])} liens")
```

### JavaScript (Node.js)

```javascript
const axios = require('axios');

const API_KEY = 'netfly$404#581919';
const BASE_URL = 'https://your-app.onrender.com';

// Recherche
const searchMovie = async (query) => {
  const response = await axios.get(`${BASE_URL}/search`, {
    headers: { 'X-API-Key': API_KEY },
    params: { q: query, limit: 5 }
  });
  return response.data.results;
};

// Extraction complète
const getMovieInfo = async (query) => {
  const response = await axios.get(`${BASE_URL}/extract`, {
    headers: { 'X-API-Key': API_KEY },
    params: { q: query, full: 'true' }
  });
  return response.data;
};

// Usage
(async () => {
  const movies = await searchMovie('Dune');
  console.log(`Trouvé ${movies.length} films`);
  
  const movie = await getMovieInfo('Avatar');
  console.log(`Titre: ${movie.title}`);
  console.log(`Casting: ${movie.cast.length} acteurs`);
})();
```

### JavaScript (Browser/Fetch)

```javascript
const API_KEY = 'netfly$404#581919';
const BASE_URL = 'https://your-app.onrender.com';

// Recherche
async function searchMovie(query) {
  const response = await fetch(
    `${BASE_URL}/search?q=${encodeURIComponent(query)}&limit=5`,
    {
      headers: { 'X-API-Key': API_KEY }
    }
  );
  const data = await response.json();
  return data.results;
}

// Extraction complète
async function getMovieInfo(query) {
  const response = await fetch(
    `${BASE_URL}/extract?q=${encodeURIComponent(query)}&full=true`,
    {
      headers: { 'X-API-Key': API_KEY }
    }
  );
  return await response.json();
}

// Usage
searchMovie('Dune').then(movies => {
  console.log(`Trouvé ${movies.length} films`);
});

getMovieInfo('Avatar').then(movie => {
  console.log(`Titre: ${movie.title}`);
  console.log(`Casting: ${movie.cast.length} acteurs`);
});
```

### cURL avec authentification

```bash
# Définir la clé API
export API_KEY="netfly$404#581919"

# Recherche
curl -H "X-API-Key: $API_KEY" \
  "https://your-app.onrender.com/search?q=Deadpool&limit=3"

# Extraction complète
curl -H "X-API-Key: $API_KEY" \
  "https://your-app.onrender.com/extract?q=Dune%202&full=true"

# Par URL directe
curl -H "X-API-Key: $API_KEY" \
  "https://your-app.onrender.com/movie?url=https://french-stream.one/15123505-zootopie-2.html"
```

---

## 🔧 Configuration locale

### Installation

```bash
# Cloner le dépôt
git clone https://github.com/VOTRE_USERNAME/french-stream-api.git
cd french-stream-api

# Installer les dépendances
pip install -r requirements.txt

# La clé API est déjà configurée dans app.py (netfly$404#581919)
# Pas besoin de fichier .env pour tester localement

# Lancer l'API
python app.py
```

L'API sera disponible sur `http://localhost:5000`

**Test local :**
```bash
curl -H "X-API-Key: netfly$404#581919" "http://localhost:5000/search?q=Dune"
```

---

## 🛡️ Gestion des erreurs

### 401 - Non autorisé
```json
{
  "error": "API key manquante",
  "message": "Fournissez votre clé API via le header 'X-API-Key'"
}
```

### 403 - Interdit
```json
{
  "error": "API key invalide",
  "message": "La clé API fournie est incorrecte"
}
```

### 429 - Trop de requêtes
```json
{
  "error": "Rate limit dépassé",
  "message": "Trop de requêtes. Veuillez réessayer plus tard."
}
```

### 404 - Non trouvé
```json
{
  "error": "Aucun résultat trouvé"
}
```

### 500 - Erreur serveur
```json
{
  "error": "Erreur interne du serveur"
}
```

---

## ⚡ Optimisations et bonnes pratiques

### 1. Caching côté client
```python
import requests
from functools import lru_cache
import hashlib

@lru_cache(maxsize=100)
def get_movie_cached(query):
    response = requests.get(
        f"{BASE_URL}/extract",
        headers={"X-API-Key": API_KEY},
        params={"q": query, "full": "true"}
    )
    return response.json()
```

### 2. Gestion des erreurs
```python
def safe_api_call(endpoint, params):
    try:
        response = requests.get(
            f"{BASE_URL}/{endpoint}",
            headers={"X-API-Key": API_KEY},
            params=params,
            timeout=30
        )
        response.raise_for_status()
        return response.json()
    except requests.exceptions.HTTPError as e:
        if e.response.status_code == 429:
            print("Rate limit atteint, attente...")
            time.sleep(60)
            return safe_api_call(endpoint, params)
        raise
```

### 3. Batch requests
```python
import asyncio
import aiohttp

async def fetch_multiple_movies(queries):
    async with aiohttp.ClientSession() as session:
        tasks = []
        for query in queries:
            task = fetch_movie(session, query)
            tasks.append(task)
        return await asyncio.gather(*tasks)

async def fetch_movie(session, query):
    async with session.get(
        f"{BASE_URL}/extract",
        headers={"X-API-Key": API_KEY},
        params={"q": query, "full": "true"}
    ) as response:
        return await response.json()

# Usage
movies = asyncio.run(fetch_multiple_movies(["Dune", "Avatar", "Deadpool"]))
```

---

## 📊 Monitoring

Pour surveiller votre API sur Render:

1. **Logs en temps réel**: Dashboard Render → Logs
2. **Métriques**: Dashboard Render → Metrics
3. **Alertes**: Configurez des alertes pour les erreurs 5xx

---

## 🔒 Sécurité

### Protéger votre clé API

**❌ Ne JAMAIS:**
- Commiter la clé API dans Git
- Partager votre clé publiquement
- L'utiliser dans du code front-end visible

**✅ TOUJOURS:**
- Utiliser les variables d'environnement
- Régénérer la clé si compromise
- Utiliser HTTPS uniquement
- Stocker la clé de manière sécurisée

### Régénérer une clé compromise

1. Sur Render: Environment → API_KEY → Regenerate
2. Mettez à jour tous vos clients avec la nouvelle clé
3. L'ancienne clé sera immédiatement invalide

---

## 📝 Notes importantes

- **Plan gratuit Render**: L'API s'endort après 15 min d'inactivité (1er appel lent)
- **Rate limiting**: Respectez les limites pour éviter les blocages
- **Timeout**: Les requêtes complexes peuvent prendre jusqu'à 30 secondes
- **Données en temps réel**: Toutes les infos sont extraites à la volée

---

## 🛠️ Technologies

- **Flask 3.0** - Framework web Python
- **Flask-Limiter** - Rate limiting
- **Flask-CORS** - Gestion CORS
- **BeautifulSoup4** - Parsing HTML
- **Requests** - Client HTTP
- **Gunicorn** - Serveur WSGI production
- **Render** - Hébergement cloud

---

## 📄 Licence

Ce projet est à but éducatif uniquement. Utilisez-le de manière responsable et respectez les conditions d'utilisation des sites web scrapés.

---

## 🆘 Support

En cas de problème:

1. Vérifiez que votre clé API est correcte
2. Consultez les logs sur Render
3. Vérifiez que vous ne dépassez pas les limites de taux
4. Assurez-vous que l'URL est valide

---

## 🚀 Mises à jour futures

- [ ] Cache Redis pour améliorer les performances
- [ ] Webhooks pour notifications
- [ ] API key avec différents niveaux d'accès
- [ ] Statistiques d'utilisation
- [ ] Support de séries TV
