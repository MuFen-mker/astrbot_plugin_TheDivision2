"""每日图片缓存路径/版本与失效逻辑（Phase 2 抽取）。"""
from pathlib import Path

if __package__:
    from .td2_config import DAILY_CACHE_DEFAULT_VERSION, DAILY_CACHE_VERSIONS
else:
    from td2_config import DAILY_CACHE_DEFAULT_VERSION, DAILY_CACHE_VERSIONS


def daily_cache_paths(data_root, plugin_dir_name, cache_name):
    cache_dir = Path(data_root) / "plugin_data" / plugin_dir_name / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{cache_name}.jpg", cache_dir / f"{cache_name}.date"


def daily_cache_version(cache_name):
    return DAILY_CACHE_VERSIONS.get(cache_name, DAILY_CACHE_DEFAULT_VERSION)


def invalidate_stale_daily_cache(cache_file, cache_date_file, cache_version, logger=None):
    """缓存版本不匹配时清理旧图/日期，返回版本文件路径。"""
    cache_ver_file = cache_file.with_suffix(".ver")
    if cache_file.exists():
        cached_version = cache_ver_file.read_text(encoding="utf-8").strip() if cache_ver_file.exists() else ""
        if cached_version != cache_version:
            try:
                cache_file.unlink()
                if cache_date_file.exists():
                    cache_date_file.unlink()
                if cache_ver_file.exists():
                    cache_ver_file.unlink()
            except OSError as e:
                if logger is not None:
                    logger.warning(f"清理旧版每日缓存失败: {e}")
    return cache_ver_file
