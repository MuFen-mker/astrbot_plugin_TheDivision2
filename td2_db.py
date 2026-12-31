"""数据库路径与只读辅助（Phase 2 抽取）。"""
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent
DB_PATH = PLUGIN_ROOT / "data" / "data.db"
