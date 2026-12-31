"""时间、原子写入与周商过期计算（Phase 2 抽取，行为保持与 main.py 原逻辑一致）。"""
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BEIJING_TZ = timezone(timedelta(hours=8))


def beijing_now():
    """固定东八区当前时间，避免日缓存边界依赖服务器本地时区。"""
    return datetime.now(BEIJING_TZ)


def atomic_write_bytes(path, data):
    """同目录临时文件 + os.replace，避免缓存文件出现半写状态。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path, text, encoding="utf-8"):
    atomic_write_bytes(path, str(text).encode(encoding))


def weekly_expiry_timestamp(data):
    """Return the UTC epoch expiry timestamp for a weekly vendor payload."""
    meta = data.get("meta") if isinstance(data, dict) else None
    if not isinstance(meta, dict):
        meta = {}
    try:
        value = meta.get("week_end_ts")
        if value is not None:
            return float(value)
    except (TypeError, ValueError):
        pass
    week = str(meta.get("week") or "").strip()
    try:
        start = datetime.strptime(week, "%Y-%m-%d").replace(tzinfo=timezone.utc).replace(
            hour=8, minute=0, second=0, microsecond=0
        )
        return (start + timedelta(days=7)).timestamp()
    except (TypeError, ValueError):
        return __import__("time").time() + 3600


def to_utc8(raw, source_tz, fmt="%Y-%m-%d %H:%M"):
    """把数据源时间（指定时区）转换为东八区显示，失败时保留原文。"""
    try:
        value = str(raw).strip()
        parse_fmt = fmt
        if parse_fmt.endswith(" UTC"):
            parse_fmt = parse_fmt[:-4]
            if value.upper().endswith(" UTC"):
                value = value[:-4].strip()
        dt = datetime.strptime(value, parse_fmt)
        utc8 = BEIJING_TZ
        if source_tz.upper() == "UTC":
            tz = timezone.utc
        elif source_tz in ("Asia/Shanghai", "UTC+8"):
            tz = utc8
        else:
            try:
                from zoneinfo import ZoneInfo
                tz = ZoneInfo(source_tz)
            except Exception:
                if source_tz != "Europe/Paris":
                    raise

                def _last_sunday(year, month):
                    last_day = datetime(year, month, 31)
                    return last_day.replace(day=31 - (last_day.weekday() + 1) % 7)

                dst_start = _last_sunday(dt.year, 3).replace(hour=2)
                dst_end = _last_sunday(dt.year, 10).replace(hour=3)
                tz = timezone(timedelta(hours=2 if dst_start <= dt < dst_end else 1))
        return dt.replace(tzinfo=tz).astimezone(utc8).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return raw
