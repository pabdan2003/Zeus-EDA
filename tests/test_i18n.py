from moon.theme_manager import BUILTIN_THEMES, ThemeManager


def test_language_preference_is_saved_and_loaded(tmp_path):
    manager = ThemeManager()
    manager.user_dir = str(tmp_path)
    manager.config_path = str(tmp_path / manager.CONFIG_FILENAME)

    assert manager.load_language() == 'en'
    assert manager.save_language('es')
    assert manager.load_language() == 'es'
    assert not manager.save_language('fr')


def test_dark_theme_is_the_default_for_a_new_configuration(tmp_path):
    manager = ThemeManager()
    manager.user_dir = str(tmp_path)
    manager.config_path = str(tmp_path / manager.CONFIG_FILENAME)

    assert manager.load_selection() == 'dark'
    assert manager.load_theme('dark')['wire'] == '#bdbdbd'


def test_builtin_theme_names_and_dark_selection_color_are_english_and_readable():
    assert BUILTIN_THEMES['dark']['name'] == 'Dark (Default)'
    assert BUILTIN_THEMES['light']['name'] == 'Light'
    assert BUILTIN_THEMES['dark']['colors']['comp_sel'] == '#1976D2'


def test_moon_theme_is_complete_and_available():
    theme = BUILTIN_THEMES['moon']
    assert theme['name'] == 'Moon'
    assert not set(BUILTIN_THEMES['dark']['colors']) - set(theme['colors'])
    assert theme['colors']['component'] == '#d9cbff'


def test_user_themes_folder_includes_a_guide_and_template(tmp_path):
    manager = ThemeManager()
    manager.user_dir = str(tmp_path)
    manager.config_path = str(tmp_path / manager.CONFIG_FILENAME)

    path = tmp_path / 'themes'
    assert manager.ensure_user_themes_dir() == str(path)
    assert (path / 'README.md').is_file()
    assert (path / 'theme-template.json.example').is_file()


def test_legacy_preferences_and_themes_are_discovered(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from moon.subcircuit_manager import SubcircuitManager

    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    legacy = tmp_path / '.kirho'
    (legacy / 'themes').mkdir(parents=True)
    (legacy / 'subcircuits').mkdir()
    (legacy / 'config.json').write_text('{"theme": "kirho", "language": "es"}')
    (legacy / 'themes' / 'custom.json').write_text(json.dumps({
        'name': 'Custom theme', 'colors': BUILTIN_THEMES['dark']['colors'],
    }))
    (legacy / 'subcircuits' / 'old.sub.json').write_text('{"name": "Old"}')

    manager = ThemeManager()
    manager.refresh()
    assert manager.load_selection() == 'forest'
    assert manager.load_language() == 'es'
    assert manager.get_theme_meta('custom')['name'] == 'Custom theme'
    assert manager.save_selection('moon')
    assert json.loads((tmp_path / '.moon' / 'config.json').read_text()) == {
        'theme': 'moon', 'language': 'es',
    }
    assert json.loads((legacy / 'config.json').read_text())['theme'] == 'kirho'

    subcircuits = SubcircuitManager()
    subcircuits.refresh()
    assert subcircuits.get('Old') is not None
