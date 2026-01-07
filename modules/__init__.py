"""
Modules de l'API French-Stream
"""

from .movies import quick_search_movies, extract_movie_complete, extract_top_movies
from .series import quick_search_series, extract_series_complete, extract_season_complete, extract_top_series
from .live_tv import extract_all_channels, extract_channel_player

__all__ = [
    'quick_search_movies',
    'extract_movie_complete',
    'extract_top_movies',
    'quick_search_series',
    'extract_series_complete',
    'extract_season_complete',
    'extract_top_series',
    'extract_all_channels',
    'extract_channel_player'
]
