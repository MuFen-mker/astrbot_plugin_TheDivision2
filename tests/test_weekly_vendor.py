import asyncio
import json
import time
import unittest

from tests.helpers import (
    FakeEvent,
    FakeResp,
    FakeSession,
    cache_dir,
    load_fixture,
    make_plugin,
    mod,
    reset_cache,
    run_cmd,
)


class WeeklyVendorTests(unittest.TestCase):
    def setUp(self):
        reset_cache()
        self.plugin = make_plugin()
        self.weekly = load_fixture('weekly_vendors_sample.json')
        self.json_url = mod.WEEKLY_VENDORS_URL
        self.img_url = self.plugin.render_url
        self.cache_file = cache_dir() / 'weekly_vendor.jpg'
        self.meta_file = cache_dir() / 'weekly_vendor_meta.json'

    def test_cache_render_and_hit(self):
        self.plugin.session = FakeSession({
            self.json_url: lambda: FakeResp(200, payload=self.weekly),
            self.img_url: lambda: FakeResp(200, data=b'WEEKLYJPEG'),
        })
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('image', str(self.cache_file))])
        self.assertEqual(self.cache_file.read_bytes(), b'WEEKLYJPEG')
        self.assertEqual(self.plugin.session.timeouts, [10, 15])
        meta = json.loads(self.meta_file.read_text(encoding='utf-8'))
        self.assertEqual(meta['week'], '2026-12-29')
        self.assertEqual(meta['expires_at'], 1799136000)
        self.assertAlmostEqual(meta['last_attempt'], time.time(), delta=30)
        self.assertEqual(self.plugin.rendered_html[0]['options'], {
            'type': 'jpeg', 'quality': 75, 'device_scale_factor': 1,
        })
        html = self.plugin.rendered_html[0]['html']
        self.assertIn('测试商人', html)
        self.assertIn('测试护胸', html)
        self.assertIn('周次 2026-12-29 16:00 ~ 2027-01-05 16:00（北京时间）', html)
        self.assertIn('更新 2026-12-29 16:54:22（北京时间）', html)
        # cache hit
        self.plugin.session = FakeSession({})
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('image', str(self.cache_file))])
        self.assertEqual(self.plugin.session.calls, [])
        self.assertEqual(len(self.plugin.rendered_html), 1)

    def test_expired_old_week_retry_gate(self):
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self.cache_file.write_bytes(b'OLDIMG')
        old_expiry = time.time() - 60
        self.meta_file.write_text(json.dumps({
            'week': '2026-12-29', 'expires_at': old_expiry, 'last_attempt': time.time() - 1900,
        }), encoding='utf-8')
        old_payload = json.loads(json.dumps(self.weekly))
        old_payload['meta']['week_end_ts'] = int(time.time() - 60)
        self.plugin.session = FakeSession({
            self.json_url: lambda: FakeResp(200, payload=old_payload),
        })
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('image', str(self.cache_file))])
        self.assertEqual(self.cache_file.read_bytes(), b'OLDIMG')
        self.assertEqual(self.plugin.rendered_html, [])
        self.assertEqual(len(self.plugin.session.calls), 1)
        meta = json.loads(self.meta_file.read_text(encoding='utf-8'))
        self.assertAlmostEqual(meta['last_attempt'], time.time(), delta=30)
        self.assertAlmostEqual(meta['expires_at'], old_expiry, delta=1)
        # within 30 minutes: no new request
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('image', str(self.cache_file))])
        self.assertEqual(len(self.plugin.session.calls), 1)
        # after 30 minutes: new week replaces cache
        meta['last_attempt'] = time.time() - 1801
        self.meta_file.write_text(json.dumps(meta), encoding='utf-8')
        self.plugin.session = FakeSession({
            self.json_url: lambda: FakeResp(200, payload=self.weekly),
            self.img_url: lambda: FakeResp(200, data=b'NEWIMG'),
        })
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('image', str(self.cache_file))])
        self.assertEqual(self.cache_file.read_bytes(), b'NEWIMG')
        self.assertEqual(len(self.plugin.rendered_html), 1)
        meta = json.loads(self.meta_file.read_text(encoding='utf-8'))
        self.assertEqual(meta['week'], '2026-12-29')
        self.assertEqual(meta['expires_at'], 1799136000)

    def test_stale_cache_fallback_on_failure(self):
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self.cache_file.write_bytes(b'STALE')
        self.meta_file.write_text(json.dumps({
            'week': '2026-12-29', 'expires_at': time.time() - 60, 'last_attempt': time.time() - 1900,
        }), encoding='utf-8')
        self.plugin.session = FakeSession({self.json_url: lambda: RuntimeError('net down')})
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('image', str(self.cache_file))])
        self.assertEqual(self.cache_file.read_bytes(), b'STALE')
        self.assertEqual(self.plugin.rendered_html, [])
        meta = json.loads(self.meta_file.read_text(encoding='utf-8'))
        self.assertAlmostEqual(meta['last_attempt'], time.time(), delta=30)

    def test_no_cache_errors(self):
        self.plugin.session = FakeSession({self.json_url: lambda: FakeResp(503)})
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('plain', '获取数据失败，状态码：503')])
        reset_cache()
        self.plugin.session = FakeSession({self.json_url: lambda: RuntimeError('net down')})
        out = asyncio.run(run_cmd(self.plugin.weekly_vendor(FakeEvent('/周商'))))
        self.assertEqual(out, [('plain', '网络错误，请稍后重试')])


if __name__ == '__main__':
    unittest.main()
