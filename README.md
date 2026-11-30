# French-Stream API (Netfly catalogue)

API REST Flask pour films, séries et TV en direct, consommée par la PWA Netfly.

## Authentification

Tous les endpoints métier exigent l'en-tête `X-API-Key`. La valeur est définie par la variable
d'environnement `API_KEY` de l'hébergeur. **Aucune clé n'est stockée dans ce dépôt.**

```bash
export NETFLY_API_KEY="<votre clé>"
curl -H "X-API-Key: $NETFLY_API_KEY" "$BASE_URL/movies/top"
```

Les endpoints d'administration (`/cache/clear`, `/cache/stats`) exigent l'en-tête `X-Admin-Key`
(variable `ADMIN_API_KEY`, différente de `API_KEY`). Sans `ADMIN_API_KEY`, ils sont désactivés.

## Variables d'environnement

| Variable | Obligatoire | Rôle |
|---|---|---|
| `API_KEY` | oui | Clé des endpoints métier. Sans elle, le serveur refuse de démarrer. |
| `ADMIN_API_KEY` | non | Active les endpoints d'administration. |
| `ALLOWED_ORIGINS` | non | Origines CORS autorisées, séparées par des virgules. Vide = toutes. |
| `RATE_LIMIT` | non | Limite globale par IP, défaut `100 per hour`. |
| `LOG_LEVEL` | non | Niveau de log, défaut `INFO`. Logs JSON sur stdout. |

Générer une clé : `python -c "import secrets; print(secrets.token_urlsafe(32))"`

## Endpoints

### Santé (sans clé)
- `GET /health` : processus vivant
- `GET /ready` : prêt à recevoir du trafic (healthcheck de déploiement)

### Films
- `GET /search/movies?q=titre&limit=10`
- `GET /movies/top?page=1`
- `GET /movies/details?url=URL`

### Séries
- `GET /search/series?q=titre&limit=10`
- `GET /series/top?page=1`
- `GET /series/details?q=titre&max_seasons=5` (404 si aucune série trouvée)
- `GET /series/season?url=URL`

### Live TV
- `GET /live/channels`
- `GET /live/channel?url=URL`

### Administration (X-Admin-Key)
- `POST /cache/clear`
- `GET /cache/stats`

## Limites de taux

Recherche 30/min, top 20/min, détails 20/min, séries complètes 15/min, liste live 10/min,
player live 30/min, global 100/heure par IP.

## Installation locale

```bash
pip install -r requirements.txt
cp .env.example .env   # puis renseigner API_KEY
export $(grep -v '^#' .env | xargs)
python app.py          # http://localhost:5000
```

## Déploiement

Railway (actuel) ou Render (`render.yaml`). Dans les deux cas, définir `API_KEY` dans les variables
de l'hébergeur et configurer le healthcheck sur `/ready`.
