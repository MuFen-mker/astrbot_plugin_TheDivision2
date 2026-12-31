import asyncio
import importlib.util
import json
import shutil
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

from jinja2 import Template

PROJECT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
DATA_ROOT = Path(tempfile.mkdtemp(prefix='td2_repo_tests_'))
sys.dont_write_bytecode = True

astrbot = types.ModuleType('astrbot')
api = types.ModuleType('astrbot.api')


class _Logger:
    def __init__(self):
        self.lines = []

    def info(self, msg, *a, **k):
        self.lines.append(('info', str(msg)))

    def debug(self, msg, *a, **k):
        pass

    def warning(self, msg, *a, **k):
        self.lines.append(('warning', str(msg)))

    def error(self, msg, *a, **k):
        self.lines.append(('error', str(msg)))


logger = _Logger()
api.logger = logger


class AstrBotConfig(dict):
    pass


api.AstrBotConfig = AstrBotConfig
event_mod = types.ModuleType('astrbot.api.event')
registrations = {}


class _Filter:
    def command(self, *args, **kwargs):
        def deco(fn):
            registrations[fn.__name__] = (args, kwargs)
            return fn
        return deco


event_mod.filter = _Filter()
event_mod.AstrMessageEvent = object
star_mod = types.ModuleType('astrbot.api.star')


class Context:
    pass


class Star:
    def __init__(self, context=None):
        pass


star_mod.Context = Context
star_mod.Star = Star
star_mod.register = lambda *a, **k: (lambda cls: cls)
core = types.ModuleType('astrbot.core')
utils = types.ModuleType('astrbot.core.utils')
path_mod = types.ModuleType('astrbot.core.utils.astrbot_path')
path_mod.get_astrbot_data_path = lambda: str(DATA_ROOT)
for _name, _mod in {
    'astrbot': astrbot,
    'astrbot.api': api,
    'astrbot.api.event': event_mod,
    'astrbot.api.star': star_mod,
    'astrbot.core': core,
    'astrbot.core.utils': utils,
    'astrbot.core.utils.astrbot_path': path_mod,
}.items():
    sys.modules[_name] = _mod
for _name in ('aiohttp', 'aiosqlite'):
    sys.modules[_name] = types.ModuleType(_name)


class _AsyncCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    async def fetchone(self):
        return self._cursor.fetchone()

    async def fetchall(self):
        return self._cursor.fetchall()


class _AsyncConnection:
    def __init__(self, path):
        self._conn = sqlite3.connect(path)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self._conn.close()
        return False

    async def execute(self, sql, params=()):
        return _AsyncCursor(self._conn.execute(sql, params))

    @property
    def row_factory(self):
        return self._conn.row_factory

    @row_factory.setter
    def row_factory(self, value):
        self._conn.row_factory = value


_aiosqlite = sys.modules['aiosqlite']
_aiosqlite.Row = sqlite3.Row
_aiosqlite.connect = lambda path: _AsyncConnection(path)

spec = importlib.util.spec_from_file_location('td2_main', str(PROJECT / 'main.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeResp:
    def __init__(self, status=200, text='', data=b'', payload=None):
        self.status = status
        self._text = text
        self._data = data
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self):
        return self._text

    async def read(self):
        return self._data

    async def json(self, content_type=None):
        return self._payload


class FakeSession:
    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []
        self.timeouts = []

    def get(self, url, timeout=None, params=None, **kwargs):
        self.calls.append({'url': url, 'params': params, 'timeout': timeout, 'kwargs': kwargs})
        self.timeouts.append(timeout)
        handler = self.routes.get(url)
        if handler is None:
            raise RuntimeError(f'unexpected url: {url}')
        res = handler() if callable(handler) else handler
        if isinstance(res, Exception):
            raise res
        return res


class FakeEvent:
    def __init__(self, message_str=''):
        self.message_str = message_str
        self.results = []

    def plain_result(self, text):
        self.results.append(('plain', text))
        return ('plain', text)

    def image_result(self, url):
        self.results.append(('image', url))
        return ('image', url)


async def run_cmd(coro):
    return [item async for item in coro]


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


def _load_db_caches(plugin):
    conn = sqlite3.connect(PROJECT / 'data' / 'data.db')
    cur = conn.cursor()
    for table, attr in [
        ('activity', 'activity_cache'),
        ('translations', 'translations_cache'),
        ('equipment_group', 'equipment_group_cache'),
        ('weapon', 'weapon_name_cache'),
    ]:
        cur.execute(f'SELECT name_en, name_zh FROM {table}')
        setattr(plugin, attr, {r[0]: r[1] for r in cur.fetchall() if r[0] and r[1]})
    cur.execute('SELECT key, type, entry_name_zh, max_value, named FROM weapon_attributes')
    weapon_attr = {}
    for key, typ, name_zh, max_value, named in cur.fetchall():
        weapon_attr.setdefault(key, {})[typ] = {
            'entry_name_zh': name_zh,
            'max_value': max_value,
            'named': named == 'TRUE' if named is not None else False,
        }
    plugin.weapon_attributes_map = weapon_attr
    name_cache = {'talent': [], 'weapon': [], 'gear': [], 'equipment_group': []}
    for table, key in [('talent', 'talent'), ('weapon', 'weapon'), ('gear', 'gear'), ('equipment_group', 'equipment_group')]:
        cur.execute(f'SELECT name_zh FROM {table}')
        name_cache[key] = [r[0] for r in cur.fetchall() if r[0]]
    plugin.name_cache = name_cache
    conn.close()
    plugin.attribute_aliases = plugin._load_attribute_aliases_sync()
    plugin.equipment_effect_index = plugin._load_equipment_effect_index_sync()


def make_plugin(api_base_url='http://test/api'):
    plugin = mod.TheDivision2Plugin.__new__(mod.TheDivision2Plugin)
    plugin.plugin_dir_name = 'astrbot_plugin_TheDivision2'
    plugin.api_base_url = api_base_url
    plugin.default_platform = 'uplay'
    template_files = {
        'player_info': 'templates/player_info.html',
        'talent_card': 'templates/talent_card.html',
        'weapon_card': 'templates/weapon_card.html',
        'equipment_card': 'templates/equipment_card.html',
        'gear_card': 'templates/gear_card.html',
        'weekly_report': 'templates/weekly_report.html',
        'daily_rotation': 'templates/daily_rotation.html',
        'equipment_filter_card': 'templates/equipment_filter_card.html',
        'global_target_loot': 'templates/global_target_loot.html',
    }
    plugin.templates = {
        name: Template((PROJECT / path).read_text(encoding='utf-8'), autoescape=True)
        for name, path in template_files.items()
    }
    _load_db_caches(plugin)
    plugin.render_service = mod.RenderService(plugin)
    plugin.rendered_html = []
    plugin.render_url = 'http://fake/render.png'
    plugin._fail_render = False

    async def fake_html_render(html, _data=None, options=None):
        plugin.rendered_html.append({'html': html, 'options': options})
        if plugin._fail_render:
            raise RuntimeError('render boom')
        return plugin.render_url

    plugin.html_render = fake_html_render
    return plugin


def cache_dir():
    return DATA_ROOT / 'plugin_data' / 'astrbot_plugin_TheDivision2' / 'cache'


def reset_cache():
    shutil.rmtree(cache_dir(), ignore_errors=True)


def make_global_feed(regions=None, date_str='2026-12-30', legendary=False):
    markers = {
        'Washington, D.C.': 'WASHINGTON',
        'New York': 'NEWYORK',
        'Brooklyn': 'BROOKLYN',
        'Central Park': 'CENTRALPARK',
    }
    regions = regions or list(markers)
    lines = [
        f'Date: {date_str}',
        'Revision: test',
        'Maps: test',
        'Last updated: 2026-12-30 08:00 UTC',
        'Source: ProtoTrack.gg',
    ]
    if legendary:
        lines += [
            '', '=== Legendaries & CPs ===',
            'Legendary Strongholds:',
            '- Capitol Building: Tip of the Spear',
            '- District Union Arena: China Light Industries Corporation',
            '- Manning National Zoo: Habsburg Guard',
            '- Roosevelt Island: Marksman Rifles',
            '- Tidal Basin: Douglas & Harding',
            'Legendary Main Missions:',
            '- Air & Space Museum: Uzina Getica',
            '- Grand Washington Hotel: Heartbreaker ⭐',
            '- Space Administration HQ: Walker, Harris & Co. ⭐',
            '- ViewPoint Museum: Česká Výroba s.r.o. ⭐',
            'White Tusk control points (Legendary Open World):',
            '- Foggy Bottom (3 CPs): Belstone Armory',
            '- West Potomac Park (3 CPs): Light Machine Guns ⭐',
            '- East Mall (2 CPs): Shiny Monkey Gear',
            '- Downtown East (1 CP): Breaking Point',
            '- Federal Triangle (1 CP): Rifles ⭐',
            '- Judiciary Square (1 CP): Zwiadowka Sp. z o.o.',
            '- Southwest (1 CP): Holsters',
        ]
    for region in regions:
        marker = markers[region]
        lines += ['', f'=== {region} ===', 'Missions:', f'- {marker}_LOC: {marker}_LOOT']
    return '\n'.join(lines)


def make_rotation_feed(date_str='2026-12-30'):
    return '\n'.join([
        f'Date: {date_str}',
        'Last updated: 2026-12-30 08:00 UTC',
        'Source: ProtoTrack.gg',
        'Missions:',
        '- TEST_MISSION: TEST_LOOT',
        'Vendor Caches:',
        '- Weapons: TEST_WEAPON',
        '- Gear: TEST_GEAR',
        'Talent Schematics:',
        '- TEST_TALENT_SCHEMATIC',
        'Attribute Schematics:',
        '- TEST_ATTR_SCHEMATIC',
    ])
