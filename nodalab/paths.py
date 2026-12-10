"""Paths shared by the app and its local libraries."""
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / 'assets'


def user_directory() -> Path:
    return Path.home() / '.nodalab'
