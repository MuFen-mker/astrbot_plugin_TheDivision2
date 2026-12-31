import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path

from tests.helpers import PROJECT


PKG = 'data.plugins.astrbot_plugin_thedivision2'
PACKAGE_MODULES = [
    'td2_cache',
    'td2_config',
    'td2_db',
    'td2_loot',
    'td2_render',
    'td2_stats',
    'td2_utils',
]


class PackageImportTests(unittest.TestCase):
    def test_package_import_ignores_stale_top_level_cache_and_can_reload(self):
        original_td2_config = sys.modules.get('td2_config')
        stale = types.ModuleType('td2_config')
        stale.__file__ = str(PROJECT / 'td2_config.py')
        sys.modules['td2_config'] = stale
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        pkgdir = root / 'data' / 'plugins' / 'astrbot_plugin_thedivision2'
        pkgdir.parent.mkdir(parents=True)
        pkgdir.symlink_to(PROJECT, target_is_directory=True)
        sys.path.insert(0, str(root))
        try:
            main = importlib.import_module(PKG + '.main')
            self.assertEqual(main.__package__, PKG)
            pkg_cfg = sys.modules.get(PKG + '.td2_config')
            self.assertIsNotNone(pkg_cfg)
            self.assertIsNot(pkg_cfg, stale)
            self.assertIs(sys.modules['td2_config'], stale)
            self.assertEqual(
                pkg_cfg.GLOBAL_LOOT_LEGENDARY_CACHE_NAME,
                'global_target_loot_legendary',
            )
            for name in PACKAGE_MODULES:
                self.assertIn(PKG + '.' + name, sys.modules)
            self.assertEqual(main.WEEKLY_VENDORS_URL, pkg_cfg.WEEKLY_VENDORS_URL)

            # 模拟 AstrBot 热更新时按 data.plugins.<目录>.* 清理模块
            for name in list(sys.modules):
                if name == PKG or name.startswith(PKG + '.'):
                    del sys.modules[name]
            main2 = importlib.import_module(PKG + '.main')
            self.assertIsNot(main2, main)
            cfg2 = sys.modules[PKG + '.td2_config']
            self.assertIsNot(cfg2, pkg_cfg)
            self.assertEqual(cfg2.GLOBAL_LOOT_LEGENDARY_CACHE_NAME, 'global_target_loot_legendary')
            # 旧顶层模块仍未被使用
            self.assertIs(sys.modules['td2_config'], stale)
        finally:
            if str(root) in sys.path:
                sys.path.remove(str(root))
            for name in list(sys.modules):
                if name in (PKG, 'data', 'data.plugins') or name.startswith(PKG + '.'):
                    sys.modules.pop(name, None)
            if original_td2_config is not None:
                sys.modules['td2_config'] = original_td2_config
            else:
                sys.modules.pop('td2_config', None)
            tmp.cleanup()


if __name__ == '__main__':
    unittest.main()
