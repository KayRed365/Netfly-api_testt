# Structure du projet

```
.
├── app.py            # API Flask : routes, auth, cache, santé, logs JSON
├── modules/
│   ├── movies.py     # films
│   ├── series.py     # séries
│   └── live_tv.py    # TV en direct
├── requirements.txt
├── render.yaml       # config Render (secrets saisis dans le tableau de bord)
├── .env.example      # modèle de variables, sans valeur réelle
└── README.md
```

Sécurité : clé API obligatoire au démarrage (fail-closed), clé admin séparée, rate limiting par
endpoint, aucune valeur secrète dans le dépôt.
