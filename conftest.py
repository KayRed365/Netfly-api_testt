"""Rend le paquet `modules` importable depuis tests/ sans configuration externe."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
