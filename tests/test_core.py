import tempfile
import unittest
from pathlib import Path

from tests.helpers import mod, PROJECT
import td2_loot
import td2_stats
import td2_utils


class CoreModuleTests(unittest.TestCase):
    def test_to_utc8(self):
        self.assertEqual(td2_utils.to_utc8('2026-01-15 12:00', 'UTC'), '2026-01-15 20:00')
        self.assertEqual(td2_utils.to_utc8('2026-01-15 12:00', 'Europe/Paris'), '2026-01-15 19:00')
        self.assertEqual(td2_utils.to_utc8('2026-07-15 12:00', 'Europe/Paris'), '2026-07-15 18:00')
        self.assertEqual(td2_utils.to_utc8('2026-01-15 12:00 UTC', 'UTC', '%Y-%m-%d %H:%M UTC'), '2026-01-15 20:00')
        self.assertEqual(td2_utils.to_utc8('not a time', 'UTC'), 'not a time')
        self.assertEqual(mod.TheDivision2Plugin._to_utc8('2026-01-15 12:00', 'UTC'), '2026-01-15 20:00')

    def test_weekly_expiry_timestamp(self):
        self.assertEqual(td2_utils.weekly_expiry_timestamp({'meta': {'week_end_ts': 1799136000}}), 1799136000.0)
        self.assertEqual(td2_utils.weekly_expiry_timestamp({'meta': {'week': '2026-12-29'}}), 1799136000.0)
        self.assertEqual(mod._weekly_expiry_timestamp({'meta': {'week': '2026-12-29'}}), 1799136000.0)

    def test_atomic_write_no_temp_leftover(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'sub' / 'file.txt'
            td2_utils.atomic_write_text(target, 'hello')
            self.assertEqual(target.read_text(encoding='utf-8'), 'hello')
            self.assertEqual(list(Path(tmp).rglob('*.tmp')), [])
            td2_utils.atomic_write_bytes(target, b'bin')
            self.assertEqual(target.read_bytes(), b'bin')

    def test_loot_helpers(self):
        self.assertEqual(td2_loot.normalize_target_name('  ‘Test’  Name. '), "'test' name")
        self.assertEqual(td2_loot.target_name_candidates('Foo Pieces'), ['foo pieces', 'foo', 'foo piece'])
        self.assertEqual(td2_loot.resolve_global_loot_region('Washington, D.C.'), ('Washington, D.C.', '华盛顿特区'))
        self.assertEqual(td2_loot.resolve_global_loot_region('华盛顿'), ('Washington, D.C.', '华盛顿特区'))
        self.assertEqual(td2_loot.resolve_global_loot_region('东京'), (None, None))
        self.assertEqual(td2_loot.region_slug('Washington, D.C.'), 'washington_dc')
        self.assertEqual(td2_loot.region_slug('Some Region!'), 'some_region')
        self.assertEqual(td2_loot.available_regions_text(), '华盛顿特区、纽约、布鲁克林、中央公园')

    def test_normalized_name_map_plural_and_pieces(self):
        mapping = td2_loot.normalized_name_map({'Alps Summit Armaments': '阿尔卑斯山峰军事'})
        self.assertEqual(mapping.get('alps summit armaments'), '阿尔卑斯山峰军事')
        self.assertEqual(mapping.get('alps summit armament'), '阿尔卑斯山峰军事')
        self.assertEqual(
            td2_loot.lookup_name_zh('Alps Summit Armament', mapping),
            '阿尔卑斯山峰军事',
        )
        self.assertEqual(
            td2_loot.lookup_name_zh('Alps Summit Armaments', mapping),
            '阿尔卑斯山峰军事',
        )

        pieces_map = td2_loot.normalized_name_map({'Foo Pieces': '福'})
        self.assertEqual(td2_loot.lookup_name_zh('Foo', pieces_map), '福')
        self.assertEqual(td2_loot.lookup_name_zh('Foo Pieces', pieces_map), '福')

        # 候选冲突时保持先出现者优先，避免覆盖已有译名
        conflict = td2_loot.normalized_name_map({'Foo': '甲', 'Foos': '乙'})
        self.assertEqual(conflict['foo'], '甲')
        self.assertEqual(conflict['foos'], '乙')
        self.assertEqual(td2_loot.lookup_name_zh('Foos', conflict), '乙')

    def test_loot_parse_and_split(self):
        item = 'Grand Hyatt (Recommended): Test Loot'
        self.assertEqual(td2_loot.split_global_loot_item('⭐ ' + item, lambda n: None),
                         ('Grand Hyatt', 'Test Loot', True))
        self.assertEqual(td2_loot.split_global_loot_item('Plain: Name: With Colon', lambda n: None),
                         ('Plain', 'Name: With Colon', False))

    def test_stats_helpers(self):
        self.assertEqual(td2_stats.format_duration(0), '0秒')
        self.assertEqual(td2_stats.format_duration(3661), '1小时1分钟1秒')
        self.assertEqual(td2_stats.weapon_family_kills(None, 'Pistol', float), 0)
        self.assertEqual(td2_stats.weapon_family_kills(
            {'weaponFamilyKills.weaponFamily.Pistol': {'value': '12'}}, 'Pistol', float), 12)

    def test_module_reexports_for_external_tests(self):
        self.assertEqual(mod.WEEKLY_VENDORS_URL, 'https://raw.githubusercontent.com/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI/refs/heads/main/weekly_vendors.json')
        self.assertIs(mod.BEIJING_TZ, td2_utils.BEIJING_TZ)
        self.assertIs(mod._atomic_write_text, td2_utils.atomic_write_text)
        self.assertTrue((PROJECT / 'data' / 'data.db').exists())


if __name__ == '__main__':
    unittest.main()
