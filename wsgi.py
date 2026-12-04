"""
Point d'entrée gunicorn : `gunicorn wsgi:app`.

1. Charge l'application historique (app.py) sans la modifier.
2. Corrige le domaine French-Stream des anciens modules. french-stream.one
   redirige en 301 vers french-stream.net ; la recherche étant un POST, la
   redirection la transformait en GET vide et toutes les fiches série
   répondaient « Série non trouvée ». Le domaine se règle maintenant avec
   FS_BASE_URL, sans toucher au code au prochain changement.
3. Enregistre l'API v2 (noyau IMDb), la lecture par épisode, les détails
   enrichis des fiches et les segments Skip Intro / Outro.
"""

import logging
import os

from app import app  # noqa: E402  (l'application historique, inchangée)

import modules.movies as _movies
import modules.series as _series
from modules.api_v2 import bp as _v2
from modules.api_v2_episodes import bp as _v2_episodes
from modules.api_v2_extra import bp as _v2_extra
from modules.api_v2_skip import bp as _v2_skip

log = logging.getLogger("netfly.wsgi")

FS_BASE_URL = os.environ.get("FS_BASE_URL", "https://french-stream.net").rstrip("/")


def _patch_domain(module, extra_paths):
    old = getattr(module, "BASE_URL", "")
    module.BASE_URL = FS_BASE_URL
    for name, path in extra_paths.items():
        setattr(module, name, FS_BASE_URL + path)
    headers = getattr(module, "HEADERS", None)
    if isinstance(headers, dict):
        headers["Referer"] = FS_BASE_URL
    log.info("domaine French-Stream %s : %s -> %s", module.__name__, old, FS_BASE_URL)


_patch_domain(_movies, {"FILMS_URL": "/films/top-film/"})
_patch_domain(_series, {"SERIES_URL": "/s-tv/sries-du-moment/"})

for blueprint in (_v2, _v2_episodes, _v2_extra, _v2_skip):
    if blueprint.name not in app.blueprints:
        app.register_blueprint(blueprint)
