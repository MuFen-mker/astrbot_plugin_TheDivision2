import asyncio
import re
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
        self.assertIn('传奇', msg)
        self.assertIn('/地皮 传奇', msg)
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

    def test_legendary_filter_merge_render_and_cache(self):
        plugin = self.plugin
        feed = make_global_feed(date_str=self.today, legendary=True)
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=feed),
            self.img_url: lambda: FakeResp(200, data=b'LEGENDARYIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 传奇'))))
        cf, df = plugin._get_daily_cache_paths('global_target_loot_legendary')
        self.assertEqual(cf.name, 'global_target_loot_legendary.jpg')
        self.assertEqual(out, [('image', str(cf))])
        self.assertEqual(cf.read_bytes(), b'LEGENDARYIMG')
        self.assertEqual(df.read_text(encoding='utf-8'), self.today)
        self.assertEqual(cf.with_suffix('.ver').read_text(encoding='utf-8'), '1')
        self.assertEqual(len(plugin.session.calls), 2)
        self.assertEqual(plugin.rendered_html[-1]['options'], {
            'type': 'png', 'full_page': True, 'scale': 'css', 'omit_background': True,
        })

        html = plugin.rendered_html[-1]['html']
        self.assertEqual(html.count('class="section-title"'), 1)
        self.assertEqual(html.count('class="group-row"'), 2)
        self.assertEqual(html.count('class="loot-grid"'), 2)
        self.assertEqual(html.count('class="loot-item'), 16)
        self.assertEqual(html.count('class="loot-item recommended"'), 5)
        recommended_cells = re.findall(
            r'<div class="loot-item recommended">.*?<div class="loot-cell">(.*?)</div>\s*</div>',
            html,
            re.S,
        )
        self.assertEqual(len(recommended_cells), 5)
        for cell in recommended_cells:
            self.assertLess(cell.index('class="loot-icon"'), cell.index('class="loot-name"'))
            self.assertLess(cell.index('class="loot-name"'), cell.index('class="recommend-badge"'))
        self.assertNotIn('<table', html)
        self.assertNotIn('target-table', html)
        self.assertNotIn('地点 Location', html)
        self.assertNotIn('目标掉落 Target Loot', html)
        self.assertIn('传奇', html)
        self.assertIn('Legendaries &amp; CPs', html)
        self.assertIn('传奇任务', html)
        self.assertIn('Legendary Missions', html)
        self.assertIn('白牙区域', html)
        self.assertIn('White Tusk Districts', html)
        self.assertNotIn('Legendary Strongholds', html)
        self.assertNotIn('Legendary Main Missions', html)
        self.assertNotIn('White Tusk control points', html)

        # Strongholds 合并进传奇任务，顺序在 Main Missions 之前
        self.assertLess(html.index('国会大厦'), html.index('航空航天博物馆'))
        self.assertLess(html.index('航空航天博物馆'), html.index('雾谷（3个控制点）'))
        for text in (
            '国会大厦', '区域联盟体育馆', '曼宁国家动物园', '罗斯福岛', '潮汐之潭',
            '航空航天博物馆', '华盛顿大酒店', '航天局总部', '观点博物馆',
            '雾谷（3个控制点）', '西波托马克公园（3个控制点）', '东区广场（2个控制点）',
            '东下城区（1个控制点）', '联邦三角（1个控制点）', '司法广场（1个控制点）',
            '西南区（1个控制点）',
            '先锋部队', '中国光能工业公司', '哈布斯堡禁卫', '射手步枪',
            '道格拉斯与哈定企业', '先驱工业', '芳心终结者', '沃克与哈里斯企业',
            '捷克出产自律组织', '贝尔斯通军火', '轻机枪', '闪亮猴子装备',
            '破碎点', '步枪', '侦察兵 Sp. z o.o.', '枪套',
        ):
            self.assertIn(text, html)

        # 缓存命中不再请求；英文别名同样命中
        plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/每日掉落 legendary'))))
        self.assertEqual(out, [('image', str(cf))])
        self.assertEqual(plugin.session.calls, [])
        self.assertEqual(len(plugin.rendered_html), 1)

    def test_legendary_cache_isolated_and_default_scope_unchanged(self):
        plugin = self.plugin
        cf_full, df_full = plugin._get_daily_cache_paths('global_target_loot')
        cf_full.write_bytes(b'FULLCACHE')
        df_full.write_text(self.today, encoding='utf-8')
        cf_full.with_suffix('.ver').write_text('1', encoding='utf-8')
        cf_wa, df_wa = plugin._get_daily_cache_paths('global_target_loot_washington_dc')
        cf_wa.write_bytes(b'WACACHE')
        df_wa.write_text(self.today, encoding='utf-8')
        cf_wa.with_suffix('.ver').write_text('1', encoding='utf-8')

        feed = make_global_feed(date_str=self.today, legendary=True)
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=feed),
            self.img_url: lambda: FakeResp(200, data=b'LEGENDARYIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 传奇'))))
        cf_leg, _ = plugin._get_daily_cache_paths('global_target_loot_legendary')
        self.assertEqual(out, [('image', str(cf_leg))])
        self.assertEqual(cf_full.read_bytes(), b'FULLCACHE')
        self.assertEqual(cf_wa.read_bytes(), b'WACACHE')
        self.assertEqual(cf_leg.read_bytes(), b'LEGENDARYIMG')

        plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/每日掉落'))))
        self.assertEqual(out, [('image', str(cf_full))])
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 华盛顿'))))
        self.assertEqual(out, [('image', str(cf_wa))])
        self.assertEqual(plugin.session.calls, [])

        # 默认全量在数据源包含传奇块时，把传奇区域追加到最底部，且不生成独立传奇缓存
        reset_cache()
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=feed),
            self.img_url: lambda: FakeResp(200, data=b'FULLIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/每日掉落'))))
        self.assertEqual(out, [('image', str(cf_full))])
        html = plugin.rendered_html[-1]['html']
        self.assertEqual(html.count('class="section-title"'), 5)
        self.assertIn('传奇任务', html)
        self.assertIn('白牙区域', html)
        self.assertLess(html.index('中央公园'), html.index('Legendaries &amp; CPs'))
        self.assertFalse(cf_leg.exists())

    def test_default_full_appends_legendary_and_region_filter_unchanged(self):
        plugin = self.plugin
        feed = make_global_feed(date_str=self.today, legendary=True)
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=feed),
            self.img_url: lambda: FakeResp(200, data=b'FULLLEGENDARYIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/每日掉落'))))
        cf_full, df_full = plugin._get_daily_cache_paths('global_target_loot')
        self.assertEqual(out, [('image', str(cf_full))])
        self.assertEqual(df_full.read_text(encoding='utf-8'), self.today)
        html = plugin.rendered_html[-1]['html']
        self.assertEqual(html.count('class="section-title"'), 5)
        self.assertEqual(html.count('class="loot-grid"'), 6)
        self.assertEqual(html.count('class="loot-item'), 20)
        self.assertEqual(html.count('class="loot-item recommended"'), 5)
        self.assertEqual(html.count('class="recommend-badge"'), 5)
        self.assertLess(html.index('中央公园'), html.index('Legendaries &amp; CPs'))
        self.assertIn('传奇任务', html)
        self.assertIn('白牙区域', html)
        cf_leg, _ = plugin._get_daily_cache_paths('global_target_loot_legendary')
        self.assertFalse(cf_leg.exists())

        # 单区域筛选仍只显示该区域，不追加传奇
        reset_cache()
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=feed),
            self.img_url: lambda: FakeResp(200, data=b'WAIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 华盛顿'))))
        self.assertEqual(out[0][0], 'image')
        html = plugin.rendered_html[-1]['html']
        self.assertEqual(html.count('class="section-title"'), 1)
        self.assertNotIn('传奇任务', html)
        self.assertNotIn('白牙区域', html)
        self.assertNotIn('Legendaries &amp; CPs', html)

        # 数据源没有传奇块时，默认全量仍正常显示四个区域
        reset_cache()
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=make_global_feed(date_str=self.today)),
            self.img_url: lambda: FakeResp(200, data=b'FULLIMG'),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/每日掉落'))))
        self.assertEqual(out[0][0], 'image')
        html = plugin.rendered_html[-1]['html']
        self.assertEqual(html.count('class="section-title"'), 4)
        self.assertNotIn('传奇任务', html)
        self.assertNotIn('白牙区域', html)

    def test_legendary_missing_block_error(self):
        plugin = self.plugin
        plugin.session = FakeSession({
            GLOBAL_URL: lambda: FakeResp(200, text=make_global_feed(date_str=self.today)),
        })
        out = asyncio.run(run_cmd(plugin.daily_global_loot(FakeEvent('/地皮 传奇'))))
        self.assertEqual(out, [('plain', '当前数据源未找到「传奇」分组数据，请稍后重试')])
        self.assertEqual(plugin.rendered_html, [])
        self.assertEqual(len(plugin.session.calls), 1)
        cf_leg, df_leg = plugin._get_daily_cache_paths('global_target_loot_legendary')
        self.assertFalse(cf_leg.exists())
        self.assertFalse(df_leg.exists())


if __name__ == '__main__':
    unittest.main()
