"""
Sistema de temas.

Cada tema es un diccionario con las mismas claves que el COLORS
original de main.py.  Hay dos tipos de temas:

  • Built-in        — definidos en BUILTIN_THEMES (este archivo).
  • Externos        — archivos *.json en alguna de las carpetas
                      de búsqueda (ver `theme_search_paths`).

Para crear un tema instalable por separado basta con:

  1. Copiar uno de los temas built-in a un archivo JSON, por ejemplo
     `mi_tema.json`, y modificar los colores que quieras.
  2. Colocarlo en una de las carpetas de búsqueda:
       - `<directorio_del_programa>/themes/`
       - `~/.moon/themes/`
  3. Reiniciar la app — el tema aparecerá en el selector "Tema".

Uso desde código:

    from moon.theme_manager import ThemeManager
    tm = ThemeManager()
    tm.refresh()                        # descubre temas externos
    tm.list_themes()                    # [{'id', 'name', 'source'}, …]
    colors = tm.load_theme('light')
    tm.save_selection('dark')           # persistencia en config.json
    sel = tm.load_selection()           # 'dark' por defecto
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional

from moon.paths import LEGACY_USER_DIR_NAME, USER_DIR_NAME


# ──────────────────────────────────────────────────────────────────────────────
# Claves de color que cada tema DEBE proveer
# ──────────────────────────────────────────────────────────────────────────────
REQUIRED_KEYS = (
    'bg', 'grid', 'grid_line',
    'component', 'comp_body', 'comp_sel',
    'wire', 'wire_sel', 'node_dot',
    'text', 'text_dim', 'pin', 'gnd',
    'toolbar', 'panel', 'panel_brd',
    'voltage', 'current',
)

USER_THEMES_README = """# Moon themes

Place one `*.json` theme file in this folder, then return to Moon and choose
**Reload themes** in Settings.

To create one, copy `theme-template.json.example` to a name ending in `.json`,
then edit its colors. You can also download community themes and place their
JSON files here. This folder is preserved when Moon is updated.
"""


# ──────────────────────────────────────────────────────────────────────────────
# Temas integrados
# ──────────────────────────────────────────────────────────────────────────────

#: Tema oscuro oficial — carbón neutro y alto contraste.
THEME_DARK: Dict[str, str] = {
    'bg':         '#101010',
    'grid':       '#181818',
    'grid_line':  '#292929',
    'component':  '#d6d6d6',
    'comp_body':  '#222222',
    'comp_sel':   '#1976D2',
    'wire':       '#bdbdbd',
    'wire_sel':   '#f0f0f0',
    'node_dot':   '#d6d6d6',
    'text':       '#f5f5f5',
    'text_dim':   '#a0a0a0',
    'pin':        '#d6d6d6',
    'gnd':        '#e0e0e0',
    'toolbar':    '#161616',
    'panel':      '#1d1d1d',
    'panel_brd':  '#353535',
    'voltage':    '#d6d6d6',
    'current':    '#bdbdbd',
}

#: Tema Python  — azul y amarillo característicos del logo de Python.
THEME_PYTHON: Dict[str, str] = {
    'bg':         '#1e2a3a',   # azul medianoche Python
    'grid':       '#26344a',
    'grid_line':  '#306998',   # azul Python oscuro
    'component':  '#ffd43b',   # amarillo Python
    'comp_body':  '#26344a',
    'comp_sel':   '#ffe873',   # amarillo claro para selección
    'wire':       '#4b8bbe',   # azul Python claro
    'wire_sel':   '#ffd43b',
    'node_dot':   '#4b8bbe',
    'text':       '#e8eef5',
    'text_dim':   '#7a8aa0',
    'pin':        '#ffd43b',
    'gnd':        '#4b8bbe',
    'toolbar':    '#306998',   # azul Python
    'panel':      '#26344a',
    'panel_brd':  '#306998',
    'voltage':    '#ffd43b',
    'current':    '#4b8bbe',
}

#: Tema claro  — fondo blanco, líneas oscuras.
THEME_LIGHT: Dict[str, str] = {
    'bg':         '#ffffff',   # papel blanco
    'grid':       '#fafafa',
    'grid_line':  '#d0d0d0',   # cuadrícula gris suave
    'component':  '#1a4f8a',   # cuerpo de componente azul
    'comp_body':  '#ffffff',
    'comp_sel':   '#e67e22',   # naranja para selección
    'wire':       '#0a4d2e',   # cables verde oscuro
    'wire_sel':   '#e67e22',
    'node_dot':   '#0a4d2e',
    'text':       '#202020',
    'text_dim':   '#707070',
    'pin':        '#1a4f8a',
    'gnd':        '#404040',
    'toolbar':    '#ececec',
    'panel':      '#f5f5f5',
    'panel_brd':  '#b0b0b0',
    'voltage':    '#c0392b',
    'current':    '#1a4f8a',
}

#: Paleta verde bosque y crema.
THEME_FOREST: Dict[str, str] = {
    'bg':         '#173823',
    'grid':       '#0C1710',
    'grid_line':  '#66735C',
    'component':  '#E6E2B5',
    'comp_body':  '#0C1710',
    'comp_sel':   '#E6E2B5',
    'wire':       '#E6E2B5',
    'wire_sel':   '#E6E2B5',
    'node_dot':   '#E6E2B5',
    'text':       '#E6E2B5',
    'text_dim':   '#E6E2B5',
    'pin':        '#E6E2B5',
    'gnd':        '#E6E2B5',
    'toolbar':    '#0C1710',
    'panel':      '#173823',
    'panel_brd':  '#66735C',
    'voltage':    '#E6E2B5',
    'current':    '#E6E2B5',
}


BUILTIN_THEMES: Dict[str, Dict] = {
    'moon': {
        'name':        'Moon',
        'description': 'Lavender highlights on a deep indigo canvas.',
        'colors': {
            'bg': '#211c38', 'grid': '#18152a', 'grid_line': '#443b66',
            'component': '#d9cbff', 'comp_body': '#231e39', 'comp_sel': '#a18cf2',
            'wire': '#b1a0ed', 'wire_sel': '#c5aaff', 'node_dot': '#e6d9ff',
            'text': '#f1eaff', 'text_dim': '#bcaedb', 'pin': '#d7c6ff',
            'gnd': '#b1a0ed', 'toolbar': '#19162b', 'panel': '#251f3c',
            'panel_brd': '#5f527f', 'voltage': '#e5bcff', 'current': '#b4ceff',
        },
    },
    'forest': {
        'name':        'Forest',
        'description': 'Forest green and warm cream.',
        'colors':      THEME_FOREST,
    },
    'python': {
        'name':        'Python',
        'description': 'Python’s signature blue and yellow.',
        'colors':      THEME_PYTHON,
    },
    'dark': {
        'name':        'Dark (Default)',
        'description': 'Official charcoal palette with high contrast.',
        'colors':      THEME_DARK,
    },
    'light': {
        'name':        'Light',
        'description': 'White background with dark lines.',
        'colors':      THEME_LIGHT,
    },
}

#: Id del tema que se usa cuando no hay configuración previa.
DEFAULT_THEME_ID = 'dark'


# ──────────────────────────────────────────────────────────────────────────────
# Utilidades de validación
# ──────────────────────────────────────────────────────────────────────────────

def _validate_colors(colors: Dict[str, str]) -> List[str]:
    """Devuelve la lista de claves faltantes; lista vacía si está bien."""
    return [k for k in REQUIRED_KEYS if k not in colors]


def _coerce_theme_dict(d: Dict, source: str) -> Optional[Dict]:
    """
    Convierte un dict cargado de JSON en una entrada compatible con BUILTIN_THEMES.

    Acepta dos formatos:
      Formato A (recomendado):
        { "name": "...", "description": "...", "colors": { ... } }
      Formato B (compacto):
        { "key1": "#aabbcc", "key2": "#...", ... }
        — se asume que TODO el dict es el mapa de colores y se infiere el nombre.
    """
    if not isinstance(d, dict):
        return None

    if 'colors' in d and isinstance(d['colors'], dict):
        colors      = {k: str(v) for k, v in d['colors'].items()}
        name        = str(d.get('name', '<unnamed>'))
        description = str(d.get('description', ''))
    else:
        colors      = {k: str(v) for k, v in d.items() if isinstance(v, str)}
        name        = '<unnamed>'
        description = ''

    if _validate_colors(colors):
        # Faltan claves obligatorias — descartamos el tema.
        return None

    return {
        'name':        name,
        'description': description,
        'colors':      colors,
        'source':      source,
    }


# ──────────────────────────────────────────────────────────────────────────────
# Administrador de temas
# ──────────────────────────────────────────────────────────────────────────────

class ThemeManager:
    """
    Localiza, carga y guarda temas de la app.

    Búsqueda de temas externos en (en orden):
        1. <directorio_del_programa>/themes/*.json
        2. ~/.moon/themes/*.json
    Si dos temas externos comparten id (nombre del archivo sin extensión)
    gana el primero encontrado.
    """

    CONFIG_FILENAME = 'config.json'

    def __init__(self, app_dir: Optional[str] = None):
        if app_dir is None:
            # theme_manager.py vive dentro del paquete `moon/`. La carpeta
            # `themes/` está al lado del paquete, en la raíz del proyecto,
            # así que subimos un nivel.
            app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.app_dir = app_dir

        self.user_dir = str(Path.home() / USER_DIR_NAME)
        self._legacy_dir = Path.home() / LEGACY_USER_DIR_NAME
        self.config_path = os.path.join(self.user_dir, self.CONFIG_FILENAME)

        # Caché de temas externos {id: theme_dict}
        self._external: Dict[str, Dict] = {}

    # ── Búsqueda de carpetas ────────────────────────────────────────────────
    def theme_search_paths(self) -> List[str]:
        return [
            os.path.join(self.app_dir,  'themes'),
            os.path.join(self.user_dir, 'themes'),
            str(self._legacy_dir / 'themes'),
        ]

    # ── Descubrimiento ──────────────────────────────────────────────────────
    def refresh(self) -> None:
        """Re-escanea las carpetas de temas externos."""
        self._external.clear()
        for folder in self.theme_search_paths():
            if not os.path.isdir(folder):
                continue
            for fn in sorted(os.listdir(folder)):
                if not fn.lower().endswith('.json'):
                    continue
                tid = os.path.splitext(fn)[0]
                if tid in BUILTIN_THEMES or tid in self._external:
                    # No reemplaza built-in ni el primero ya encontrado
                    continue
                path = os.path.join(folder, fn)
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        raw = json.load(f)
                except (OSError, json.JSONDecodeError):
                    continue
                t = _coerce_theme_dict(raw, source=path)
                if t is not None:
                    self._external[tid] = t

    # ── Listado completo ────────────────────────────────────────────────────
    def list_themes(self) -> List[Dict]:
        """
        Lista combinada de built-in + externos.

        Returns:
            Lista de dicts: {'id', 'name', 'description', 'source'}.
            'source' = 'builtin' o ruta absoluta del archivo JSON.
        """
        result = []
        for tid, t in BUILTIN_THEMES.items():
            result.append({
                'id':          tid,
                'name':        t['name'],
                'description': t.get('description', ''),
                'source':      'builtin',
            })
        for tid, t in self._external.items():
            result.append({
                'id':          tid,
                'name':        t['name'],
                'description': t.get('description', ''),
                'source':      t.get('source', '<externo>'),
            })
        return result

    # ── Carga de un tema concreto ───────────────────────────────────────────
    def load_theme(self, theme_id: str) -> Dict[str, str]:
        """
        Devuelve el dict de colores del tema. Si el id no existe,
        devuelve el tema por defecto.
        """
        if theme_id in BUILTIN_THEMES:
            return dict(BUILTIN_THEMES[theme_id]['colors'])
        if theme_id in self._external:
            return dict(self._external[theme_id]['colors'])
        return dict(BUILTIN_THEMES[DEFAULT_THEME_ID]['colors'])

    def get_theme_meta(self, theme_id: str) -> Optional[Dict]:
        if theme_id in BUILTIN_THEMES:
            t = BUILTIN_THEMES[theme_id]
            return {'id': theme_id, 'name': t['name'],
                    'description': t.get('description', ''),
                    'source': 'builtin'}
        if theme_id in self._external:
            t = self._external[theme_id]
            return {'id': theme_id, 'name': t['name'],
                    'description': t.get('description', ''),
                    'source': t.get('source', '<externo>')}
        return None

    # ── Persistencia ────────────────────────────────────────────────────────
    def _read_config(self) -> dict:
        path = Path(self.config_path)
        legacy_path = self._legacy_dir / self.CONFIG_FILENAME
        if path.parent == self._legacy_dir.with_name(USER_DIR_NAME) and not path.exists():
            path = legacy_path
        try:
            with path.open(encoding='utf-8') as f:
                config = json.load(f)
            return config if isinstance(config, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_config_value(self, key: str, value: str) -> bool:
        config = self._read_config()
        config[key] = value
        if config.get('theme') == 'kirho':
            config['theme'] = 'forest'
        try:
            os.makedirs(self.user_dir, exist_ok=True)
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
            return True
        except OSError:
            return False

    def load_selection(self) -> str:
        theme_id = self._read_config().get('theme', DEFAULT_THEME_ID)
        if theme_id == 'kirho':
            return 'forest'
        return theme_id if isinstance(theme_id, str) else DEFAULT_THEME_ID

    def save_selection(self, theme_id: str) -> bool:
        return self._save_config_value('theme', theme_id)

    def load_language(self) -> str:
        language = self._read_config().get('language', 'en')
        return language if language in ('es', 'en') else 'en'

    def save_language(self, language: str) -> bool:
        return language in ('es', 'en') and self._save_config_value('language', language)

    # ── Helpers para el usuario ─────────────────────────────────────────────
    def ensure_user_themes_dir(self) -> str:
        """Crea la carpeta de temas del usuario con su guía y plantilla."""
        path = os.path.join(self.user_dir, 'themes')
        os.makedirs(path, exist_ok=True)
        readme_path = os.path.join(path, 'README.md')
        template_path = os.path.join(path, 'theme-template.json.example')
        try:
            if not os.path.exists(readme_path):
                with open(readme_path, 'w', encoding='utf-8') as f:
                    f.write(USER_THEMES_README)
            if not os.path.exists(template_path):
                with open(template_path, 'w', encoding='utf-8') as f:
                    json.dump({
                        'name': 'My Theme',
                        'description': 'My custom Moon theme.',
                        'colors': BUILTIN_THEMES[DEFAULT_THEME_ID]['colors'],
                    }, f, indent=2, ensure_ascii=False)
        except OSError:
            pass
        return path

    def export_theme_template(self, theme_id: str, dest_path: str) -> bool:
        """
        Exporta un tema (built-in o externo) a un archivo JSON
        — útil para que el usuario lo use de plantilla.
        """
        meta = self.get_theme_meta(theme_id)
        if meta is None:
            return False
        colors = self.load_theme(theme_id)
        payload = {
            'name':        meta['name'] + ' (copia)',
            'description': meta.get('description', ''),
            'colors':      colors,
        }
        try:
            with open(dest_path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            return True
        except OSError:
            return False
