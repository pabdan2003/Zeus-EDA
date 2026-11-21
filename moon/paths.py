"""Paths shared by the app and its local libraries."""
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / 'assets'
USER_DIR_NAME = '.moon'
LEGACY_USER_DIR_NAME = '.kirho'
