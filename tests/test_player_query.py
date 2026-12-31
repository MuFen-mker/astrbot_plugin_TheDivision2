import asyncio
import unittest
from datetime import timedelta
from pathlib import Path

from jinja2 import Template

from tests.helpers import (
    FakeEvent,
    FakeResp,
    FakeSession,
    PROJECT,
    cache_dir,
    load_fixture,
    make_plugin,
    mod,
    reset_cache,
    run_cmd,
)


class PlayerQueryTests(unittest.TestCase):
    def setUp(self):
        reset_cache()
        self.plugin = make_plugin()
        self.stats = load_fixture('player_stats_sample.json')
        self.profile_payload = {
            'data': {
                'ProfileId': 'uid-test',
                'IdOnPlatform': 'id-test',
                'NameOnPlatform': '<script>alert(1)</script>',
                'UserId': 'user-test',
            }
        }
        self.stats_payload = {'success': True, 'data': [{'stats': self.stats}]}
        self.profile_url = 'http://test/api/profile'
        self.stats_url = 'http://test/api/stats'
        self.img_url = self.plugin.render_url

    def session(self):
        return FakeSession({
            self.profile_url: lambda: FakeResp(200, payload=self.profile_payload),
            self.stats_url: lambda: FakeResp(200, payload=self.stats_payload),
        })

    def test_weapon_family_kill_helper(self):
        plugin = self.plugin
        self.assertEqual(plugin._get_weapon_family_kills({}, 'MountedWeapon'), 0)
        self.assertEqual(plugin._get_weapon_family_kills(
            {'weaponFamilyKills.weaponFamily.MountedWeapon': {'value': '91'}}, 'MountedWeapon'), 91)
        self.assertEqual(plugin._get_weapon_family_kills({
            'weaponFactionKills.weaponFamily.SubMachinegun.npcFaction.A': {'value': '10'},
            'weaponFactionKills.weaponFamily.SubMachinegun.npcFaction.B': {'value': '20'},
        }, 'SubMachinegun'), 30)
        self.assertEqual(plugin._get_weapon_family_kills({
            'weaponFamilyKills.weaponFamily.MountedWeapon': {'value': '91'},
            'weaponFactionKills.weaponFamily.MountedWeapon.npcFaction.A': {'value': '999'},
        }, 'MountedWeapon'), 91, 'direct value should win over faction breakdown')

    def test_on_query_params_stats_and_escaping(self):
        self.plugin.session = self.session()
        out = asyncio.run(run_cmd(self.plugin.on_query(
            FakeEvent(), username='玩家 & name', platform_arg='psn')))
        self.assertEqual(out, [('plain', 'UID:\nuid-test'), ('image', self.img_url)])
        calls = self.plugin.session.calls
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]['url'], self.profile_url)
        self.assertEqual(calls[0]['params'], {'username': '玩家 & name', 'platform': 'psn'})
        self.assertEqual(calls[1]['url'], self.stats_url)
        self.assertEqual(calls[1]['params'], {
            'gameId': '8aecdffb-6372-48b6-a684-8085a288069f',
            'platform': 'psn',
            'uids': 'uid-test',
        })
        self.assertEqual(len(self.plugin.rendered_html), 1)
        html = self.plugin.rendered_html[0]['html']
        self.assertIn('<span class="stat-label">架设武器击杀</span><span class="stat-value">91</span>', html)
        self.assertNotIn('步枪击杀', html)
        self.assertIn('<span class="stat-label">冲锋枪击杀</span><span class="stat-value">21785</span>', html)
        self.assertIn('<span class="stat-label">霰弹枪击杀</span><span class="stat-value">72429</span>', html)
        self.assertIn('<span class="stat-label">手枪击杀</span><span class="stat-value">20933</span>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertEqual(self.plugin.rendered_html[0]['options'], {
            'type': 'png', 'full_page': True, 'scale': 'css', 'omit_background': True,
        })

    def test_on_query_uid_fallback_params(self):
        profile_calls = {'n': 0}

        def handler():
            profile_calls['n'] += 1
            if profile_calls['n'] == 1:
                return FakeResp(404, payload={})
            return FakeResp(200, payload=self.profile_payload)

        self.plugin.session = FakeSession({
            self.profile_url: handler,
            self.stats_url: lambda: FakeResp(200, payload=self.stats_payload),
        })
        out = asyncio.run(run_cmd(self.plugin.on_query(
            FakeEvent(), username='玩家 & name', platform_arg='uplay')))
        self.assertEqual(out[0], ('plain', 'UID:\nuid-test'))
        calls = self.plugin.session.calls
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0]['params'], {'username': '玩家 & name', 'platform': 'uplay'})
        self.assertEqual(calls[1]['params'], {'uid': '玩家 & name', 'platform': 'uplay'})
        self.assertEqual(calls[2]['params']['uids'], 'uid-test')

    def test_on_query_render_failure(self):
        self.plugin.session = self.session()
        self.plugin._fail_render = True
        out = asyncio.run(run_cmd(self.plugin.on_query(
            FakeEvent(), username='abc', platform_arg='uplay')))
        self.plugin._fail_render = False
        self.assertEqual(out, [('plain', '生成图片失败，请稍后重试')])

        saved = self.plugin.templates['player_info']

        class BadTemplate:
            def render(self, *args, **kwargs):
                raise RuntimeError('tpl boom')

        self.plugin.templates['player_info'] = BadTemplate()
        try:
            self.plugin.session = self.session()
            out = asyncio.run(run_cmd(self.plugin.on_query(
                FakeEvent(), username='abc', platform_arg='uplay')))
        finally:
            self.plugin.templates['player_info'] = saved
        self.assertEqual(out, [('plain', '生成图片失败，请稍后重试')])

    def test_talent_render_failure_and_missing_template(self):
        async def fake_talent(name):
            return {'name': name, 'eng_name': 'Test', 'icon_url': '', 'type': '', 'description': ''}

        self.plugin.get_talent_data = fake_talent
        self.plugin._fail_render = True
        out = asyncio.run(run_cmd(self.plugin.talent_query(FakeEvent(), '反复')))
        self.plugin._fail_render = False
        self.assertEqual(out, [('plain', '生成图片失败，请稍后重试')])
        saved = self.plugin.templates.pop('talent_card')
        try:
            out = asyncio.run(run_cmd(self.plugin.talent_query(FakeEvent(), '反复')))
        finally:
            self.plugin.templates['talent_card'] = saved
        self.assertEqual(out, [('plain', '天赋卡片模板未加载')])

    def test_beijing_time_and_image_cache_timeout(self):
        self.assertEqual(self.plugin._beijing_now().utcoffset(), timedelta(hours=8))

        async def download():
            self.plugin.session = FakeSession({
                self.img_url: lambda: FakeResp(200, data=b'IMG'),
            })
            cf, df = self.plugin._get_daily_cache_paths('timeout_test')
            ok = await self.plugin._save_image_cache(
                self.img_url, cf, df, '2026-12-30', '测试图片')
            self.assertTrue(ok)
            self.assertEqual(cf.read_bytes(), b'IMG')
            self.assertEqual(df.read_text(encoding='utf-8'), '2026-12-30')
            self.assertEqual(self.plugin.session.timeouts, [15])
            self.assertEqual(list(cache_dir().glob('.*.tmp')), [])

        asyncio.run(download())

    def test_equipment_filter_keyword_escaping(self):
        template = Template((PROJECT / 'templates' / 'equipment_filter_card.html').read_text(encoding='utf-8'))
        html = template.render(keyword='<b>x</b>', matched=[], items=[], total=0, truncated=False)
        self.assertIn('&lt;b&gt;x&lt;/b&gt;', html)
        self.assertNotIn('<b>x</b>', html)

    def test_template_autoescape_and_trusted_html(self):
        filter_tpl = Template(
            (PROJECT / 'templates' / 'equipment_filter_card.html').read_text(encoding='utf-8'),
            autoescape=True,
        )
        html = filter_tpl.render(
            keyword='<b>x</b>', matched=[], total=1, truncated=False,
            items=[{
                'type': '品牌', 'name_zh': '<i>名</i>', 'start_num': 1,
                'effect_lines': ['<span class="td2-val">+10%</span> 伤害'],
            }],
        )
        self.assertIn('&lt;b&gt;x&lt;/b&gt;', html)
        self.assertIn('&lt;i&gt;名&lt;/i&gt;', html)
        self.assertIn('<span class="td2-val">+10%</span> 伤害', html)

        talent_tpl = Template(
            (PROJECT / 'templates' / 'talent_card.html').read_text(encoding='utf-8'),
            autoescape=True,
        )
        html = talent_tpl.render(talent={
            'name': '<b>名</b>', 'eng_name': '<i>en</i>', 'icon_url': '', 'type': '全武器',
            'description': '<span class="td2-val">15%</span> 伤害',
        })
        self.assertIn('&lt;b&gt;名&lt;/b&gt;', html)
        self.assertIn('&lt;i&gt;en&lt;/i&gt;', html)
        self.assertIn('<span class="td2-val">15%</span> 伤害', html)


if __name__ == '__main__':
    unittest.main()
