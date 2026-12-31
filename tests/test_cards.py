import asyncio
import unittest

from tests.helpers import (
    FakeEvent,
    make_plugin,
    registrations,
    reset_cache,
    run_cmd,
)


class CommandRegistrationTests(unittest.TestCase):
    def test_commands_and_aliases(self):
        self.assertEqual(registrations['daily_global_loot'][0], ('每日掉落',))
        self.assertEqual(registrations['daily_global_loot'][1].get('alias'), {'地皮'})
        self.assertEqual(registrations['equipment_filter'][0], ('筛选',))
        self.assertEqual(registrations['equipment_filter'][1].get('alias'), {'筛选套装'})
        for name in ('on_query', 'weekly_vendor', 'talent_query', 'weapon_query',
                     'equipment_query', 'gear_query', 'daily_rotation'):
            self.assertIn(name, registrations)


class CardCommandTests(unittest.TestCase):
    def setUp(self):
        reset_cache()
        self.plugin = make_plugin()

    def test_talent_query(self):
        out = asyncio.run(run_cmd(self.plugin.talent_query(FakeEvent(), '停搏')))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 'image')
        html = self.plugin.rendered_html[-1]['html']
        self.assertIn('停搏', html)
        self.assertEqual(self.plugin.rendered_html[-1]['options'], {
            'type': 'png', 'full_page': True, 'scale': 'css', 'omit_background': True,
        })

    def test_weapon_query(self):
        out = asyncio.run(run_cmd(self.plugin.weapon_query(FakeEvent('/武器 FAMAS 2010'))))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 'image')
        html = self.plugin.rendered_html[-1]['html']
        self.assertIn('FAMAS 2010', html)
        self.assertIn('突击步枪', html)

    def test_equipment_query(self):
        out = asyncio.run(run_cmd(self.plugin.equipment_query(FakeEvent(), '贝哲陶夫')))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 'image')
        html = self.plugin.rendered_html[-1]['html']
        self.assertIn('贝哲陶夫', html)

    def test_equipment_filter(self):
        out = asyncio.run(run_cmd(self.plugin.equipment_filter(FakeEvent('/筛选 危害防护'))))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 'image')
        html = self.plugin.rendered_html[-1]['html']
        self.assertIn('属性反查', html)
        self.assertIn('危害防护', html)
        self.assertIn('class="td2-match"', html)

    def test_gear_query(self):
        out = asyncio.run(run_cmd(self.plugin.gear_query(FakeEvent(), '昏头胀脑')))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 'image')
        html = self.plugin.rendered_html[-1]['html']
        self.assertIn('昏头胀脑', html)
        self.assertIn('面具', html)

    def test_weapon_unknown_suggestion_and_parse_error(self):
        out = asyncio.run(run_cmd(self.plugin.weapon_query(FakeEvent('/武器 不存在的武器xyz'))))
        self.assertEqual(out[0][0], 'plain')
        self.assertIn('未找到', out[0][1])
        out = asyncio.run(run_cmd(self.plugin.weapon_query(FakeEvent('/武器'))))
        self.assertEqual(out, [('plain', '请提供武器名称，例如：/武器 战术 M1911')])


if __name__ == '__main__':
    unittest.main()
