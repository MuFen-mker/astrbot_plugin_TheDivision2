import asyncio
import unittest
from datetime import datetime

from tests.helpers import (
    FakeEvent,
    FakeResp,
    FakeSession,
    cache_dir,
    make_global_feed,
    make_plugin,
    make_rotation_feed,
    mod,
    reset_cache,
    run_cmd,
)

GLOBAL_URL = 'https://prototrack.gg/target-loot/global-target-loot-current.txt'
ESC_URL = 'https://prototrack.gg/target-loot/target-loot-current.txt'


class DailyLootTests(unittest.TestCase):
    def setUp(self):
        reset_cache()
        self.plugin = make_plugin()
        self.today = self.plugin._beijing_now().strftime('%Y-%m-%d')
        self.img_url = self.plugin.render_url

    def test_alias_filter_and_separate_cache(self):
        plugin = self.plugin
        cf_full, df_full = plugin._get_daily_cache_paths('global_target_loot')
        cf_full.write_bytes(b'FULLCACHE')
        df_full.write_text(self.today, encoding='utf-8')
        cf_full.with_suffix('.ver').write_text('1', encoding='utf-8')
        plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮'))))
        self.assertEqual(out, [('image', str(cf_full))])
        self.assertEqual(plugin.session.calls, [])

        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=make_global_feed(date_str=self.today)),
            self.img_url: lambda: FakeResp(200, data=b'WAIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 华盛顿'))))
        cf_wa, df_wa = plugin._get_daily_cache_paths('global_target_loot_washington_dc')
        self.assertEqual(out, [('image', str(cf_wa))])
        self.assertEqual(cf_wa.read_bytes(), b'WAIMG')
        self.assertEqual(df_wa.read_text(encoding='utf-8'), self.today)
        self.assertEqual(cf_wa.with_suffix('.ver').read_text(encoding='utf-8'), '1')
        self.assertEqual(cf_full.read_bytes(), b'FULLCACHE')
        self.assertEqual(len(plugin.session.calls), 2)
        html = plugin.rendered_html[-1]['html']
        self.assertEqual(html.count('class="section-title"'), 1)
        self.assertIn('WASHINGTON_LOC', html)
        self.assertNotIn('NEWYORK_LOC', html)
        self.assertNotIn('BROOKLYN_LOC', html)
        self.assertNotIn('CENTRALPARK_LOC', html)

        plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 华盛顿'))))
        self.assertEqual(out, [('image', str(cf_wa))])
        self.assertEqual(plugin.session.calls, [])

    def test_region_aliases_share_cache(self):
        plugin = self.plugin
        cf_wa, df_wa = plugin._get_daily_cache_paths('global_target_loot_washington_dc')
        cf_wa.write_bytes(b'SHARED')
        df_wa.write_text(self.today, encoding='utf-8')
        cf_wa.with_suffix('.ver').write_text('1', encoding='utf-8')
        plugin.session = FakeSession({})
        for msg in ('/地皮 华盛顿', '/每日掉落 华盛顿特区', '/地皮 washington, d.c.'):
            out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent(msg))))
            self.assertEqual(out, [('image', str(cf_wa))], msg)
        self.assertEqual(plugin.session.calls, [])

    def test_filter_unknown_and_missing_region(self):
        plugin = self.plugin
        plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 东京'))))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 'plain')
        msg = out[0][1]
        self.assertIn('未找到区域「东京」', msg)
        self.assertIn('示例：/地皮 华盛顿', msg)
        self.assertEqual(plugin.session.calls, [])
        self.assertEqual(plugin.rendered_html, [])

        feed = make_global_feed(regions=['Washington, D.C.', 'New York', 'Central Park'], date_str=self.today)
        plugin.session = FakeSession({GLOBAL_URL: lambda: FakeResp(200, text=feed)})
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 布鲁克林'))))
        self.assertEqual(out[0][0], 'plain')
        self.assertIn('当前数据源未找到区域「布鲁克林」', out[0][1])
        self.assertEqual(plugin.rendered_html, [])
        cf_br, df_br = plugin._get_daily_cache_paths('global_target_loot_brooklyn')
        self.assertFalse(cf_br.exists())
        self.assertFalse(df_br.exists())

    def test_beijing_cache_boundary(self):
        plugin = self.plugin
        real_now = plugin._beijing_now
        try:
            def make_now(hour):
                return datetime.strptime(f'{self.today} {hour:02d}:00', '%Y-%m-%d %H:%M').replace(tzinfo=mod.BEIJING_TZ)

            cf, df = plugin._get_daily_cache_paths('global_target_loot')
            self.assertEqual(plugin._check_daily_cache(cf, df), (False, self.today))
            cf.write_bytes(b'x')
            df.write_text(self.today, encoding='utf-8')
            plugin._beijing_now = lambda: make_now(10)
            self.assertEqual(plugin._check_daily_cache(cf, df), (True, self.today))
            plugin._beijing_now = lambda: make_now(17)
            self.assertEqual(plugin._check_daily_cache(cf, df), (True, self.today))
            df.write_text('2000-01-01', encoding='utf-8')
            plugin._beijing_now = lambda: make_now(10)
            self.assertEqual(plugin._check_daily_cache(cf, df), (True, self.today))
            plugin._beijing_now = lambda: make_now(17)
            self.assertEqual(plugin._check_daily_cache(cf, df), (False, self.today))
        finally:
            plugin._beijing_now = real_now

    def test_cache_version_invalidation(self):
        plugin = self.plugin
        cf, df = plugin._get_daily_cache_paths('global_target_loot')
        cf.write_bytes(b'STALE')
        df.write_text(self.today, encoding='utf-8')
        cf.with_suffix('.ver').write_text('0', encoding='utf-8')
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=make_global_feed(date_str=self.today)),
            self.img_url: lambda: FakeResp(200, data=b'REBUILT'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/每日掉落'))))
        self.assertEqual(out, [('image', str(cf))])
        self.assertEqual(cf.read_bytes(), b'REBUILT')
        self.assertEqual(cf.with_suffix('.ver').read_text(encoding='utf-8'), '1')
        plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/每日掉落'))))
        self.assertEqual(out, [('image', str(cf))])
        self.assertEqual(plugin.session.calls, [])

    def test_daily_rotation_regression(self):
        plugin = self.plugin
        plugin.session = FakeSession({
            ESC_URL: lambda: FakeResp(200, text=make_rotation_feed(date_str=self.today)),
            self.img_url: lambda: FakeResp(200, data=b'ESCIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_rotation(FakeEvent('/恶化'))))
        cf, df = plugin._get_daily_cache_paths('daily_rotation')
        self.assertEqual(out, [('image', str(cf))])
        self.assertEqual(cf.read_bytes(), b'ESCIMG')
        self.assertEqual(cf.with_suffix('.ver').read_text(encoding='utf-8'), '2')
        html = plugin.rendered_html[-1]['html']
        self.assertIn('TEST_MISSION', html)
        self.assertIn('TEST_LOOT', html)
        self.assertEqual(plugin.rendered_html[-1]['options'], {
            'type': 'png', 'full_page': True, 'scale': 'css', 'omit_background': True,
        })
        plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(plugin.daily_rotation(FakeEvent('/恶化'))))
        self.assertEqual(out, [('image', str(cf))])
        self.assertEqual(plugin.session.calls, [])

    def test_global_loot_plural_database_brand_translation(self):
        plugin = self.plugin
        feed = '\n'.join([
            f'Date: {self.today}',
            'Revision: test',
            'Maps: test',
            'Last updated: 2026-12-30 08:00 UTC',
            'Source: ProtoTrack.gg',
            '',
            '=== Washington, D.C. ===',
            'Dark Zones:',
            '- Dark Zone West: Alps Summit Armament',
        ])
        plugin.equipment_group_cache = {'Alps Summit Armaments': '阿尔卑斯山峰军事'}
        plugin.weapon_name_cache = {}
        plugin.translations_cache = {}
        plugin.activity_cache = {'Dark Zone West': '西暗区'}
        ctx = plugin.parse_global_target_loot(feed)
        items = [
            item
            for region in ctx['regions']
            for section in region['sections']
            for item in section['items']
            if item['loot_en'] == 'Alps Summit Armament'
        ]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['loot'], '阿尔卑斯山峰军事')
        self.assertEqual(items[0]['icon'], '阿尔卑斯山峰军事')
        self.assertEqual(items[0]['location'], '西暗区')
        self.assertEqual(items[0]['location_en'], 'Dark Zone West')

        # 仅存在 translations 兜底翻译时也能正确命中
        plugin.equipment_group_cache = {}
        plugin.translations_cache = {'Alps Summit Armament': '阿尔卑斯山峰军事'}
        ctx_fallback = plugin.parse_global_target_loot(feed)
        fallback_items = [
            item
            for region in ctx_fallback['regions']
            for section in region['sections']
            for item in section['items']
            if item['loot_en'] == 'Alps Summit Armament'
        ]
        self.assertEqual(fallback_items[0]['loot'], '阿尔卑斯山峰军事')


if __name__ == '__main__':
    unittest.main()
