"""Runtime support for compiled Qt translation catalogs."""
from pathlib import Path

from PyQt6.QtCore import QLibraryInfo, QTranslator


def load_translator(app, language: str) -> QTranslator | None:
    """Load a non-default catalog, returning a retained translator."""
    if language == "en":
        return None
    qt = QTranslator(app)
    if qt.load(f"qtbase_{language}", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(qt)
    translator = QTranslator(app)
    catalog = Path(__file__).parent / "translations" / f"nodalab_{language}.qm"
    if translator.load(str(catalog)):
        app.installTranslator(translator)
        return translator
    return None
