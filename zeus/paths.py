"""Paths shared by the app and its local libraries."""
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / 'assets'


def user_directory() -> Path:
    current = Path.home() / '.zeus'
    legacy = Path.home() / '.moon'
    return legacy if legacy.is_dir() and not current.exists() else current
