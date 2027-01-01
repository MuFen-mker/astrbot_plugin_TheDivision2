from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star
from astrbot.api import logger, AstrBotConfig 
from jinja2 import Template
from astrbot.core.utils.astrbot_path import get_astrbot_data_path
from pathlib import Path
import re
import time
import json
import aiohttp
import asyncio
import os
import aiosqlite
import difflib
import sys
from urllib.parse import quote

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if __package__:
    # AstrBot 以 data.plugins.<目录>.main 加载插件：使用包内相对导入，
    # 让 AstrBot 热更新时能按 data.plugins.<目录>.* 一并清理 td2_* 模块缓存。
    from .td2_cache import daily_cache_paths, daily_cache_version, invalidate_stale_daily_cache
    from .td2_config import (
        API_TIMEOUT,
        FEED_TIMEOUT,
        GLOBAL_LOOT_LEGENDARY_CACHE_NAME,
        GLOBAL_LOOT_LEGENDARY_GROUP_ZH,
        GLOBAL_LOOT_NOTE_ZH,
        GLOBAL_LOOT_REGION_FILTER_ALIASES,
        GLOBAL_LOOT_REGION_SLUGS,
        GLOBAL_LOOT_REGION_ZH,
        GLOBAL_LOOT_SECTION_GROUP,
        GLOBAL_LOOT_SECTION_ZH,
        IMAGE_DOWNLOAD_TIMEOUT,
        PLATFORM_ALIASES,
        PLATFORM_GAME_IDS,
        PNG_RENDER_OPTIONS,
        PROTOTRACK_GLOBAL_LOOT_URL,
        PROTOTRACK_ROTATION_URL,
        TEMPLATE_FILES,
        WEEKLY_CACHE_META_FILENAME,
        WEEKLY_CACHE_RETRY_SECONDS,
        WEEKLY_JSON_TIMEOUT,
        WEEKLY_RENDER_OPTIONS,
        WEEKLY_VENDORS_URL,
    )
    from .td2_db import DB_PATH, PLUGIN_ROOT
    from .td2_loot import (
        available_regions_text,
        extract_global_loot_filter_keyword,
        is_legendary_loot_filter,
        lookup_name_zh,
        normalize_region_keyword,
        normalize_target_name,
        normalized_name_map,
        parse_daily_rotation,
        parse_global_target_loot as parse_global_target_loot_text,
        region_slug,
        resolve_global_loot_region,
        split_global_loot_item,
        target_name_candidates,
        translate_global_loot,
        translate_global_mission,
    )
    from .td2_render import RenderService
    from .td2_stats import build_player_info_data, weapon_family_kills
    from .td2_utils import (
        BEIJING_TZ,
        atomic_write_bytes,
        atomic_write_text,
        beijing_now,
        to_utc8,
        weekly_expiry_timestamp,
    )
else:
    # 独立脚本/测试直接加载 main.py 时保持顶层模块导入
    if PLUGIN_DIR not in sys.path:
        sys.path.insert(0, PLUGIN_DIR)
    from td2_cache import daily_cache_paths, daily_cache_version, invalidate_stale_daily_cache
    from td2_config import (
        API_TIMEOUT,
        FEED_TIMEOUT,
        GLOBAL_LOOT_LEGENDARY_CACHE_NAME,
        GLOBAL_LOOT_LEGENDARY_GROUP_ZH,
        GLOBAL_LOOT_NOTE_ZH,
        GLOBAL_LOOT_REGION_FILTER_ALIASES,
        GLOBAL_LOOT_REGION_SLUGS,
        GLOBAL_LOOT_REGION_ZH,
        GLOBAL_LOOT_SECTION_GROUP,
        GLOBAL_LOOT_SECTION_ZH,
        IMAGE_DOWNLOAD_TIMEOUT,
        PLATFORM_ALIASES,
        PLATFORM_GAME_IDS,
        PNG_RENDER_OPTIONS,
        PROTOTRACK_GLOBAL_LOOT_URL,
        PROTOTRACK_ROTATION_URL,
        TEMPLATE_FILES,
        WEEKLY_CACHE_META_FILENAME,
        WEEKLY_CACHE_RETRY_SECONDS,
        WEEKLY_JSON_TIMEOUT,
        WEEKLY_RENDER_OPTIONS,
        WEEKLY_VENDORS_URL,
    )
    from td2_db import DB_PATH, PLUGIN_ROOT
    from td2_loot import (
        available_regions_text,
        extract_global_loot_filter_keyword,
        is_legendary_loot_filter,
        lookup_name_zh,
        normalize_region_keyword,
        normalize_target_name,
        normalized_name_map,
        parse_daily_rotation,
        parse_global_target_loot as parse_global_target_loot_text,
        region_slug,
        resolve_global_loot_region,
        split_global_loot_item,
        target_name_candidates,
        translate_global_loot,
        translate_global_mission,
    )
    from td2_render import RenderService
    from td2_stats import build_player_info_data, weapon_family_kills
    from td2_utils import (
        BEIJING_TZ,
        atomic_write_bytes,
        atomic_write_text,
        beijing_now,
        to_utc8,
        weekly_expiry_timestamp,
    )

# 兼容既有外部测试与历史调用方对模块级辅助函数的引用
_weekly_expiry_timestamp = weekly_expiry_timestamp
_atomic_write_bytes = atomic_write_bytes
_atomic_write_text = atomic_write_text


class TheDivision2Plugin(Star):
    @property
    def render_service(self):
        service = getattr(self, "_render_service", None)
        if service is None:
            service = RenderService(self)
            self._render_service = service
        return service

    @render_service.setter
    def render_service(self, value):
        self._render_service = value

    def __init__(self, context: Context, config: AstrBotConfig = None):
        super().__init__(context)
        self.plugin_dir_name = os.path.basename(os.path.dirname(__file__))
        if config is None:
            base = "http://127.0.0.1:8080"
            self.default_platform = "uplay"
        else:
            base = config.get("api_base_url", "http://127.0.0.1:8080")
            self.default_platform = config.get("default_platform", "uplay")
        self.api_base_url = base.rstrip('/')
        logger.info(f"后端基础地址: {self.api_base_url}, 默认平台: {self.default_platform}")

        # ---------- 性能优化：预加载模板 ----------
        self.templates = {}
        for name, path in TEMPLATE_FILES.items():
            full_path = os.path.join(PLUGIN_DIR, path)
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    self.templates[name] = Template(f.read(), autoescape=True)
                logger.debug(f"模板 {name} 加载成功")
            except FileNotFoundError:
                logger.error(f"模板文件未找到: {full_path}")
                self.templates[name] = None
        self.render_service = RenderService(self)

        # ---------- 性能优化：异步预加载名称列表 ----------
        self.name_cache = None  # 未加载状态
        asyncio.create_task(self._load_name_cache_async())

        self.session = aiohttp.ClientSession()

        self.weapon_attributes_map = None  # 初始状态
        asyncio.create_task(self._load_weapon_attributes_map_async())

        # ---------- 性能优化：加载翻译缓存 ----------
        self.activity_cache = self._load_activity_cache_sync()
        self.translations_cache = self._load_translations_cache_sync()
        self.equipment_group_cache = self._load_equipment_group_cache_sync()
        self.weapon_name_cache = self._load_weapon_name_cache_sync()

        # ---------- 性能优化：属性加成反查索引 ----------
        self.attribute_aliases = self._load_attribute_aliases_sync()
        self.equipment_effect_index = self._load_equipment_effect_index_sync()

    async def _load_weapon_attributes_map_async(self):
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            self.weapon_attributes_map = {}
            return
        try:
            async with aiosqlite.connect(db_path) as conn:
                conn.row_factory = aiosqlite.Row
                cursor = await conn.execute("SELECT key, type, entry_name_zh, max_value, named FROM weapon_attributes")
                rows = await cursor.fetchall()
            attr_map = {}
            for row in rows:
                key = row['key']
                typ = row['type']
                if key not in attr_map:
                    attr_map[key] = {}
                attr_map[key][typ] = {
                    'entry_name_zh': row['entry_name_zh'],
                    'max_value': row['max_value'],
                    'named': row['named'] == "TRUE" if row['named'] is not None else False
                }
            self.weapon_attributes_map = attr_map
            logger.info("武器属性映射加载成功")
        except Exception as e:
            logger.error(f"武器属性映射加载失败: {e}")
            self.weapon_attributes_map = {}

    async def _load_name_cache_async(self):
        """异步加载所有名称到内存缓存"""
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            self.name_cache = {"talent": [], "weapon": [], "gear": [], "equipment_group": []}
            return

        tables = {
            "talent": ["talent", "talents"],
            "weapon": ["weapon"],
            "gear": ["gear"],
            "equipment_group": ["equipment_group"]
        }
        cache = {}
        try:
            async with aiosqlite.connect(db_path) as conn:
                for key, table_list in tables.items():
                    names = []
                    for table in table_list:
                        # 检查表是否存在
                        cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,))
                        if await cursor.fetchone():
                            cursor = await conn.execute(f"SELECT name_zh FROM {table}")
                            rows = await cursor.fetchall()
                            names.extend([row[0] for row in rows if row[0]])
                    cache[key] = names
            self.name_cache = cache
            logger.info("名称缓存加载成功")
        except Exception as e:
            logger.error(f"名称缓存加载失败: {e}")
            self.name_cache = {"talent": [], "weapon": [], "gear": [], "equipment_group": []}

    #天赋查询方法
    async def get_talent_data(self, talent_name: str):
        """根据天赋名称（中文或英文）从 data/data.db 中查询完整信息（异步）"""
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            logger.error(f"数据库文件不存在: {db_path}")
            return None

        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row
            # 检查表名
            cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='talent'")
            row = await cursor.fetchone()
            if row:
                table_name = "talent"
            else:
                cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='talents'")
                row = await cursor.fetchone()
                if row:
                    table_name = "talents"
                else:
                    logger.error("数据库中没有 talent 或 talents 表")
                    return None

            query = f"""
                SELECT name_zh, name_en, `icon path`, type, description
                FROM {table_name}
                WHERE LOWER(TRIM(name_zh)) = LOWER(?) OR LOWER(TRIM(name_en)) = LOWER(?)
            """
            cursor = await conn.execute(query, (talent_name, talent_name))
            row = await cursor.fetchone()

        if not row:
            return None

        return {
            "name": row["name_zh"],
            "eng_name": row["name_en"],
            "icon_url": row["icon path"],
            "type": row["type"] or "",
            "description": self.format_description(row["description"] or "")
        }

    # ==================== 描述数值高亮 ====================
    # 普通数值（数字+单位）橙色，PVP 数值红色；数值前后各留一个空格
    _DESC_UNIT_RE = r'(?:%|％|层|秒|米|次|名|发|颗|阶|点|个|人|倍|码|件|段|枚|级)'
    _DESC_PVP_RE = re.compile(r'[（(]\s*PVP\s*[:：]\s*([^）)]*?)\s*[）)]')
    _DESC_VAL_RE = re.compile(
        r'[+\-]?\d+(?:\.\d+)?(?:\s*[-–—~～至到]\s*\d+(?:\.\d+)?)?\s*' + _DESC_UNIT_RE
    )
    _DESC_SPAN_RE = re.compile(r'<span class="td2-(?:val|pvp)">.*?</span>')

    @classmethod
    def _pad_span(cls, m):
        """高亮片段左右各补一个空格（标点前同样留空，与示例一致）"""
        s = m.string
        left = s[m.start() - 1] if m.start() > 0 else ''
        right = s[m.end()] if m.end() < len(s) else ''
        pre = '' if (not left or left.isspace()) else ' '
        post = '' if (not right or right.isspace()) else ' '
        return f'{pre}{m.group(0)}{post}'

    def format_description(self, text):
        """把天赋描述里的数值渲染成带颜色的 span（普通橙色 / PVP 红色）"""
        if not text:
            return text
        if 'td2-val' in text or 'td2-pvp' in text:      # 已处理过，避免重复包裹
            return text

        slots = []

        def _pvp(m):
            slots.append(f'<span class="td2-pvp">(PVP: {m.group(1).strip()} )</span>')
            return f'\x00{len(slots) - 1}\x00'

        # 1) PVP 段先挖空，避免里面的数字被当成普通数值再包一层
        out = self._DESC_PVP_RE.sub(_pvp, text)
        # 2) 普通数值 + 单位
        out = self._DESC_VAL_RE.sub(
            lambda m: f'<span class="td2-val">{m.group(0).strip()}</span>', out
        )
        # 3) 还原 PVP 段
        out = re.sub(r'\x00(\d+)\x00', lambda m: slots[int(m.group(1))], out)
        # 4) 数值前后补空格
        out = self._DESC_SPAN_RE.sub(self._pad_span, out)
        return re.sub(r'[ \t]{2,}', ' ', out)

    _EFFECT_SEG_RE = re.compile(r'\s+(?=[+\-]\s*\d)')

    # 单条套装加成里的「属性名」：数值打头，其后到下一个数字/括号前的中文部分
    _ATTR_NAME_RE = re.compile(r'^[+\-]?\s*\d+(?:\.\d+)?\s*[%％]?\s*([^\d%％（()）＋+\-]+)')

    def format_effect(self, effect):
        """套装加成：一行里多个加成时拆成多行（<br>），并给数值加高亮"""
        lines = []
        for raw in (effect or '').split('\n'):
            raw = raw.strip()
            if not raw:
                continue
            segs = [s.strip() for s in self._EFFECT_SEG_RE.split(raw) if s.strip()]
            if not segs:
                continue
            lines.append('<br>'.join(self.format_description(s) for s in segs))
        return lines

    def _extract_effect_attributes(self, effect):
        """从套装加成文本中抽取属性名列表（去重保序）

        仅保留「数值打头」的加成片段，因此 `每发子弹威胁提高150%`
        这类自由描述不会进入属性词表。
        """
        names = []
        for raw in (effect or '').split('\n'):
            raw = raw.strip()
            if not raw:
                continue
            for seg in self._EFFECT_SEG_RE.split(raw):
                # 先剥离 (PVP:xx%)，避免 PVP 段干扰属性名截取
                seg = self._DESC_PVP_RE.sub('', seg).strip()
                if not seg:
                    continue
                m = self._ATTR_NAME_RE.match(seg)
                if not m:
                    continue
                name = m.group(1).strip(' +、,，')
                if name and name not in names:
                    names.append(name)
        return names

    def parse_number(self, s):
        """安全地将字符串转为数字（支持逗号分隔符）"""
        if s is None or s == '':
            return 0.0
        s = str(s).replace(',', '').strip()
        try:
            return float(s)
        except:
            return 0.0

    def _get_weapon_family_kills(self, stats_obj, family):
        """读取指定武器家族的击杀数。

        兼容两种 stats 结构：直接值 weaponFamilyKills.weaponFamily.<family>，
        以及按 npcFaction 拆分的 weaponFactionKills.weaponFamily.<family>.npcFaction.*。
        直接值存在时优先，避免重复计数。
        """
        return weapon_family_kills(stats_obj, family, self.parse_number)

    # ==================== 搜索建议辅助方法 ====================
    def _get_suggestions(self, table: str, keyword: str, limit: int = 5) -> list:
        """从缓存中获取建议名称列表（同步）"""
        # 如果缓存尚未加载，返回空列表
        if self.name_cache is None:
            return []
        return self._suggest_from_names(self.name_cache.get(table, []), keyword, limit)

    def _suggest_from_names(self, all_names, keyword: str, limit: int = 5) -> list:
        """对任意名称列表做模糊建议（同步）"""
        if not all_names:
            return []

        suggestions = []
        keyword_lower = keyword.lower()

        # 1. difflib 模糊匹配（cutoff=0.4）
        matches = difflib.get_close_matches(keyword, all_names, n=limit, cutoff=0.4)
        suggestions.extend(matches)

        # 2. 包含关系
        for name in all_names:
            if keyword_lower in name.lower() or name.lower() in keyword_lower:
                if name not in suggestions:
                    suggestions.append(name)

        # 3. 共同字符数匹配
        keyword_chars = set(keyword_lower)
        char_matches = []
        for name in all_names:
            if name in suggestions:
                continue
            common = len(keyword_chars & set(name.lower()))
            if common > 0:
                char_matches.append((common, name))
        # 按共同字符数降序排序
        char_matches.sort(key=lambda x: x[0], reverse=True)
        # 补充到 limit 个
        for _, name in char_matches[:limit - len(suggestions)]:
            if name not in suggestions:
                suggestions.append(name)

        # 去重，保留前 limit 个
        seen = set()
        result = []
        for name in suggestions:
            if name not in seen:
                seen.add(name)
                result.append(name)
                if len(result) >= limit:
                    break
        return result

    #武器查询方法
    async def get_weapon_by_name(self, weapon_name: str):
        weapon_name = weapon_name.strip()
        db_path = str(DB_PATH)

        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row
            # 精确匹配
            cursor = await conn.execute("""
                SELECT name_zh, name_en, type, quality, harm, rpm, magazine_capacity,
                    reload, range, head_magnification, sight, muzzle, grip, magazine,
                    attributes, icon, source
                FROM weapon
                WHERE LOWER(TRIM(name_zh)) = LOWER(?) OR LOWER(TRIM(name_en)) = LOWER(?)
            """, (weapon_name, weapon_name))
            row = await cursor.fetchone()

            if row:
                weapon = dict(row)
                def parse(s):
                    if s is None or s == '':
                        return 0.0
                    s = str(s).replace(',', '').strip()
                    try:
                        return float(s)
                    except:
                        return 0.0
                weapon['harm'] = parse(weapon['harm'])
                weapon['rpm'] = int(parse(weapon['rpm']))
                weapon['magazine_capacity'] = int(parse(weapon['magazine_capacity']))
                weapon['reload'] = parse(weapon['reload'])
                weapon['range'] = int(parse(weapon['range']))
                weapon['head_magnification'] = int(parse(weapon['head_magnification']))
                if weapon.get('attributes'):
                    try:
                        weapon['attributes'] = json.loads(weapon['attributes'])
                    except:
                        weapon['attributes'] = []
                else:
                    weapon['attributes'] = []
                return weapon

            # 别名匹配（大小写不敏感）
            cursor = await conn.execute("SELECT name_zh, alias FROM weapon")
            rows = await cursor.fetchall()
            weapon_lower = weapon_name.lower()
            for row in rows:
                alias_str = row['alias']
                if alias_str:
                    aliases = [a.strip() for a in alias_str.split('\n') if a.strip()]
                    if any(a.lower() == weapon_lower for a in aliases):
                        return await self.get_weapon_by_name(row['name_zh'])
        return None

    def get_weapon_attributes_map(self):
        """返回缓存的武器属性映射（同步）"""
        if self.weapon_attributes_map is None:
            return {}
        return self.weapon_attributes_map

    @staticmethod
    def _talent_type_matches(type_value, name):
        """talent.type 逐行匹配：整行等于 name，或 name 后紧跟括号后缀

        type 可能是多装备共用的换行分隔值（如「钻头（突击步枪）\\n蟋蟀（轻机枪）」），
        因此必须逐行比对。要求括号紧邻，可避免「尖兵」误命中「尖兵背包」。
        """
        for part in (type_value or '').split('\n'):
            part = part.strip()
            if not part:
                continue
            if part == name or part.startswith(name + '（') or part.startswith(name + '('):
                return True
        return False

    async def _query_talents_by_owner(self, conn, name):
        """按归属名查天赋：整列精确 → 逐行前缀 → name_zh 精确

        替代原先的 LIKE '%name%' 模糊匹配，消除「装备名是另一装备名前缀」
        造成的天赋串号（如 /装备 尖兵 误显示背包天赋「荣誉点」）。
        """
        columns = "name_zh, name_en, `icon path`, type, description"
        name = (name or '').strip()
        if not name:
            return []

        cursor = await conn.execute(
            f"SELECT {columns} FROM talent WHERE TRIM(type) = ?", (name,)
        )
        rows = await cursor.fetchall()
        if rows:
            return rows

        cursor = await conn.execute(f"SELECT {columns} FROM talent")
        rows = [r for r in await cursor.fetchall() if self._talent_type_matches(r['type'], name)]
        if rows:
            return rows

        cursor = await conn.execute(
            f"SELECT {columns} FROM talent WHERE TRIM(name_zh) = ?", (name,)
        )
        return await cursor.fetchall()

    async def get_talents_by_weapon_name(self, weapon_name: str):
        """根据武器名称获取天赋"""
        db_path = str(DB_PATH)
        talents = []
        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row
            rows = await self._query_talents_by_owner(conn, weapon_name)
        for row in rows:
            talents.append({
                'name_zh': row['name_zh'],
                'name_en': row['name_en'],
                'icon_path': row['icon path'],
                'type': row['type'],
                'description': self.format_description(row['description'])
            })
        return talents
    
    #品牌查询方法
    async def get_equipment_full_data(self, name: str):
        """根据名称或别名查询装备完整信息（包括天赋列表）"""
        db_path = str(DB_PATH)
        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row
            # 1. 精确匹配
            cursor = await conn.execute("""
                SELECT 
                    id, name_zh, name_en, alias, type, effect,
                    set_talent,
                    `enhancetalent _ chestarmor` AS enhancetalent_chestarmor,
                    `enhancetalent _ backpack` AS enhancetalent_backpack
                FROM equipment_group 
                WHERE LOWER(TRIM(name_zh)) = LOWER(?) OR LOWER(TRIM(name_en)) = LOWER(?)
            """, (name, name))
            row = await cursor.fetchone()

            # 2. 别名匹配
            if not row:
                cursor = await conn.execute("SELECT id, name_zh, alias FROM equipment_group")
                all_rows = await cursor.fetchall()
                name_lower = name.lower()
                for r in all_rows:
                    alias_str = r['alias']
                    if alias_str:
                        aliases = [a.strip() for a in alias_str.split('\n') if a.strip()]
                        if any(a.lower() == name_lower for a in aliases):
                            cursor = await conn.execute("""
                                SELECT 
                                    id, name_zh, name_en, alias, type, effect,
                                    set_talent,
                                    `enhancetalent _ chestarmor` AS enhancetalent_chestarmor,
                                    `enhancetalent _ backpack` AS enhancetalent_backpack
                                FROM equipment_group 
                                WHERE id = ?
                            """, (r['id'],))
                            row = await cursor.fetchone()
                            break

            if not row:
                return None

            equipment = dict(row)
            # 套装加成：数值高亮 + 多加成换行
            equipment['effect_lines'] = self.format_effect(equipment.get('effect'))

            # 3. 如果是装备组，构建天赋列表（含英文名、图标、描述）
            if equipment.get('type') == '装备组':
                talents = []
                gear_group_name = (equipment.get('name_zh') or '').strip()
                field_labels = {
                    'set_talent': '装备组四件套天赋',
                    'enhancetalent_chestarmor': '胸甲增强天赋',
                    'enhancetalent_backpack': '背包增强天赋'
                }

                for field, label in field_labels.items():
                    talent_name = equipment.get(field)
                    if not talent_name or talent_name == '无':
                        continue
                    talent_name_clean = talent_name.strip()
                    t_row = None

                    if field == 'set_talent':
                        # 先用 type 精确校准（TRIM 兜底隐藏空格）
                        cursor = await conn.execute(
                            "SELECT name_zh, name_en, `icon path`, description "
                            "FROM talent WHERE TRIM(name_zh) = ? AND TRIM(type) = ?",
                            (talent_name_clean, gear_group_name)
                        )
                        t_row = await cursor.fetchone()
                        # 校准失败则回退到只按名字查
                        if not t_row:
                            cursor = await conn.execute(
                                "SELECT name_zh, name_en, `icon path`, description "
                                "FROM talent WHERE TRIM(name_zh) = ?",
                                (talent_name_clean,)
                            )
                            t_row = await cursor.fetchone()
                    else:
                        # 增强天赋直接按名字查
                        cursor = await conn.execute(
                            "SELECT name_zh, name_en, `icon path`, description "
                            "FROM talent WHERE TRIM(name_zh) = ?",
                            (talent_name_clean,)
                        )
                        t_row = await cursor.fetchone()

                    if t_row:
                        talents.append({
                            'label': label,
                            'name_zh': t_row['name_zh'] or talent_name_clean,
                            'name_en': t_row['name_en'] or '',
                            'icon_path': (t_row['icon path'] or '').strip(),
                            'description': self.format_description(t_row['description']) or '暂无描述'
                        })
                    else:
                        # 天赋表里没查到，也用装备字段兜底展示
                        talents.append({
                            'label': label,
                            'name_zh': talent_name_clean,
                            'name_en': '',
                            'icon_path': '',
                            'description': '暂无描述'
                        })

                equipment['talents'] = talents

            return equipment

    def _load_activity_cache_sync(self):
        """同步加载 activity 表到内存字典"""
        import sqlite3
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            logger.warning(f"数据库文件不存在，activity 缓存为空: {db_path}")
            return {}
        conn = sqlite3.connect(db_path)
        try:
            # 检查表是否存在
            cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='activity'")
            if not cursor.fetchone():
                logger.warning("activity 表不存在，跳过加载")
                return {}
            cursor = conn.execute("SELECT name_en, name_zh FROM activity")
            rows = cursor.fetchall()
            result = {row[0]: row[1] for row in rows if row[0] and row[1]}
            logger.info(f"activity 缓存加载成功，共 {len(result)} 条")
            return result
        except Exception as e:
            logger.error(f"加载 activity 缓存失败: {e}")
            return {}
        finally:
            conn.close()

    def _load_translations_cache_sync(self):
        """同步加载 translations 表到内存字典"""
        import sqlite3
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            logger.warning(f"数据库文件不存在，translations 缓存为空: {db_path}")
            return {}
        conn = sqlite3.connect(db_path)
        try:
            # 检查表是否存在
            cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='translations'")
            if not cursor.fetchone():
                logger.warning("translations 表不存在，跳过加载")
                return {}
            cursor = conn.execute("SELECT name_en, name_zh FROM translations")
            rows = cursor.fetchall()
            result = {row[0]: row[1] for row in rows if row[0] and row[1]}
            logger.info(f"translations 缓存加载成功，共 {len(result)} 条")
            return result
        except Exception as e:
            logger.error(f"加载 translations 缓存失败: {e}")
            return {}
        finally:
            conn.close()

    def _parse_vendor_cache(self, line: str):
        """解析 Vendor Caches 行，返回 (key, value)"""
        line = line.strip()
        if line.startswith("- "):
            line = line[2:]
        if ": " in line:
            key, val = line.split(": ", 1)
            return key.strip(), val.strip()
        return None, None

    def _translate_mission(self, name_en: str) -> str:
        """翻译任务名（从 activity 表）"""
        return self.activity_cache.get(name_en, name_en)

    def _translate_loot(self, name_en: str) -> str:
        """翻译战利品名：优先 translations 表，其次 equipment_group 表"""
        if not name_en:
            return name_en
        # 先查 translations 表
        result = self.translations_cache.get(name_en)
        if result:
            return result
        # 再查 equipment_group 表
        result = self.equipment_group_cache.get(name_en)
        if result:
            return result
        # 都查不到则返回原文
        return name_en

    def _load_equipment_group_cache_sync(self):
        """同步加载 equipment_group 表到内存字典 (name_en -> name_zh)"""
        import sqlite3
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            return {}
        conn = sqlite3.connect(db_path)
        try:
            cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='equipment_group'")
            if not cursor.fetchone():
                return {}
            cursor = conn.execute("SELECT name_en, name_zh FROM equipment_group")
            rows = cursor.fetchall()
            return {row[0]: row[1] for row in rows if row[0] and row[1]}
        finally:
            conn.close()

    def _load_weapon_name_cache_sync(self):
        """同步加载 weapon 表 name_en -> name_zh，用于目标掉落翻译"""
        import sqlite3
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            return {}
        conn = sqlite3.connect(db_path)
        try:
            cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='weapon'")
            if not cursor.fetchone():
                return {}
            cursor = conn.execute("SELECT name_en, name_zh FROM weapon")
            rows = cursor.fetchall()
            return {row[0]: row[1] for row in rows if row[0] and row[1]}
        finally:
            conn.close()

    def _load_attribute_aliases_sync(self):
        """同步加载属性别名映射 (别名 -> 标准属性名)"""
        alias_path = str(PLUGIN_ROOT / "attribute_aliases.json")
        try:
            with open(alias_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, str)}
        except FileNotFoundError:
            logger.warning(f"属性别名文件未找到，已跳过: {alias_path}")
            return {}
        except Exception as e:
            logger.error(f"加载属性别名文件失败: {e}")
            return {}

    def _load_equipment_effect_index_sync(self):
        """同步加载套装加成索引：属性名 -> 装备组/品牌行

        属性词表直接从 equipment_group.effect 文本派生，随赛季数据自动更新，
        无需额外建表或迁移。
        """
        import sqlite3
        empty = {"rows": {}, "index": {}}
        db_path = str(DB_PATH)
        if not os.path.exists(db_path):
            logger.warning(f"数据库文件不存在，套装加成索引为空: {db_path}")
            return empty
        conn = sqlite3.connect(db_path)
        try:
            cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='equipment_group'")
            if not cursor.fetchone():
                logger.warning("equipment_group 表不存在，跳过套装加成索引")
                return empty
            cursor = conn.execute(
                "SELECT id, name_zh, name_en, type, effect FROM equipment_group"
            )
            rows = {}
            index = {}
            for row_id, name_zh, name_en, group_type, effect in cursor.fetchall():
                rows[str(row_id)] = {
                    "id": str(row_id),
                    "name_zh": name_zh or "",
                    "name_en": name_en or "",
                    "type": group_type or "",
                    "effect": effect or "",
                }
                for name in self._extract_effect_attributes(effect):
                    index.setdefault(name, []).append(str(row_id))
            logger.info(f"套装加成索引加载成功，共 {len(index)} 个属性")
            return {"rows": rows, "index": index}
        except Exception as e:
            logger.error(f"加载套装加成索引失败: {e}")
            return empty
        finally:
            conn.close()

    # ==================== 属性加成反查 ====================
    def _normalize_attribute_keyword(self, keyword):
        """属性关键词归一化：去全部空白、拉丁字母小写"""
        return re.sub(r'[\s\u3000]+', '', str(keyword or "")).lower()

    def _resolve_effect_attribute(self, keyword):
        """把用户输入解析为属性名列表

        Returns:
            (归一化后的关键词, 命中的属性名列表)；未命中时属性列表为空
        """
        key = self._normalize_attribute_keyword(keyword)
        if not key:
            return "", []
        # 别名优先（危房 -> 危害防护）
        key = self._normalize_attribute_keyword(self.attribute_aliases.get(key, key))
        all_names = list(self.equipment_effect_index.get("index", {}).keys())
        if not all_names:
            return key, []
        # 1. 精确命中
        exact = [n for n in all_names if self._normalize_attribute_keyword(n) == key]
        if exact:
            return key, exact
        # 2. 包含关系（支持「技能」「伤害」这类粗查）
        partial = [n for n in all_names if key in self._normalize_attribute_keyword(n)
                   or self._normalize_attribute_keyword(n) in key]
        return key, partial

    def _highlight_attributes(self, lines, attr_names):
        """在已渲染的加成行里高亮命中的属性名"""
        terms = [n for n in (attr_names or []) if n]
        if not lines or not terms:
            return lines
        pattern = re.compile('|'.join(re.escape(t) for t in sorted(terms, key=len, reverse=True)))
        return [pattern.sub(lambda m: f'<span class="td2-match">{m.group(0)}</span>', line) for line in lines]

    def _collect_effect_matches(self, attr_names):
        """按属性名收集套装行（品牌在前、装备组在后），供模板渲染"""
        index = self.equipment_effect_index.get("index", {})
        rows = self.equipment_effect_index.get("rows", {})
        matched_ids = []
        for name in attr_names or []:
            for row_id in index.get(name, []):
                if row_id not in matched_ids:
                    matched_ids.append(row_id)

        items = []
        for row_id in matched_ids:
            row = rows.get(row_id)
            if not row:
                continue
            is_brand = row["type"] == "品牌"
            items.append({
                "id": row["id"],
                "name_zh": row["name_zh"],
                "name_en": row["name_en"],
                "type": row["type"],
                "start_num": 1 if is_brand else 2,
                "effect_lines": self._highlight_attributes(self.format_effect(row["effect"]), attr_names),
            })
        items.sort(key=lambda it: (it["type"] != "品牌", int(it["id"]) if it["id"].isdigit() else 0))
        return items

    # ==================== 每日图片缓存与时间转换 ====================
    def _get_daily_cache_paths(self, cache_name):
        """返回缓存图片与日期文件路径（与 /恶化 共用缓存目录）"""
        return daily_cache_paths(get_astrbot_data_path(), self.plugin_dir_name, cache_name)

    @staticmethod
    def _beijing_now():
        """固定东八区当前时间，避免日缓存边界依赖服务器本地时区"""
        return beijing_now()

    @staticmethod
    def _daily_cache_version(cache_name):
        """每日图片缓存版本；模板/解析逻辑变更时递增对应版本"""
        return daily_cache_version(cache_name)

    def _invalidate_stale_daily_cache(self, cache_file, cache_date_file, cache_version):
        """缓存版本不匹配时清理旧图/日期，返回版本文件路径"""
        return invalidate_stale_daily_cache(cache_file, cache_date_file, cache_version, logger=logger)

    def _check_daily_cache(self, cache_file, cache_date_file):
        """与 /恶化 相同的缓存判定：当天缓存直接用；16:00 前旧缓存也先用（北京时间）"""
        now = self._beijing_now()
        today_str = now.strftime("%Y-%m-%d")
        is_after_4pm = now.hour >= 16
        use_cache = False
        if cache_file.exists():
            cached_date = cache_date_file.read_text(encoding="utf-8").strip() if cache_date_file.exists() else ""
            if cached_date == today_str:
                use_cache = True
            elif not is_after_4pm:
                # 下午4点前，即使缓存是旧数据也先用着，避免频繁请求
                use_cache = True
        return use_cache, today_str

    async def _save_image_cache(self, img_url, cache_file, cache_date_file, today_str, label):
        """下载渲染图并写入缓存；成功返回 True，失败返回 False"""
        try:
            async with self.session.get(img_url, timeout=IMAGE_DOWNLOAD_TIMEOUT) as resp:
                if resp.status == 200:
                    _atomic_write_bytes(cache_file, await resp.read())
                    _atomic_write_text(cache_date_file, today_str)
                    logger.info(f"{label}已缓存 (日期: {today_str})")
                    return True
                logger.error(f"下载图片失败，状态码：{resp.status}")
        except Exception as e:
            logger.error(f"下载图片异常: {e}")
        return False

    @staticmethod
    def _to_utc8(raw, source_tz, fmt="%Y-%m-%d %H:%M"):
        """把数据源时间（指定时区）转换为东八区显示，失败时保留原文

        UTC 与东八区使用固定偏移，不依赖系统 tzdata；Europe/Paris 优先使用 ZoneInfo，
        缺失 tzdata 时按欧盟夏令时规则兜底，避免运行环境缺 tzdata 时原样显示未转换时间。
        """
        return to_utc8(raw, source_tz, fmt)

    @filter.command("数据查询")
    async def on_query(self, event: AstrMessageEvent, username: str = None, platform_arg: str = None):
        # 参数缺失提示
        if not username:
            yield event.plain_result("请提供玩家名称或 UID，例如：\n/数据查询 玩家名\n/数据查询 玩家UID ps")
            return
        
        # 平台映射
        platform = None
        if platform_arg:
            p = str(platform_arg).lower().strip()
            platform = PLATFORM_ALIASES.get(p)

        if not platform:
            platform = self.default_platform

        username = str(username).strip()
        logger.info(f"解析后平台: {platform}, 玩家标识: {username}")


        # 平台配置（只需用于获取 game_id）
        # 确保平台合法
        if platform not in PLATFORM_GAME_IDS:
            platform = "uplay"

        game_id = PLATFORM_GAME_IDS[platform]

        found = False
        player_name = None
        uid = None                # ProfileId，用于后续所有查询和展示
        user_id_for_avatar = None # UserId，仅用于头像

        # 1. 尝试通过玩家名查询指定平台（用 params 避免用户名中的空格/&/# 破坏 URL）
        try:
            async with self.session.get(
                f"{self.api_base_url}/profile",
                params={"username": username, "platform": platform},
                timeout=API_TIMEOUT,
            ) as resp:
                    if resp.status == 200:
                        data = (await resp.json()).get("data", {})
                        uid = data.get("ProfileId") or data.get("IdOnPlatform")
                        if uid:
                            player_name = data.get("NameOnPlatform")
                            user_id_for_avatar = data.get("UserId")
                            found = True
                            logger.info(f"通过玩家名 '{username}' 在平台 {platform} 查询成功，ProfileId: {uid}, 玩家名: {player_name}, UserId(头像用): {user_id_for_avatar}")
        except Exception as e:
            logger.warning(f"玩家名查询异常: {e}")

        # 2. 如果未找到，尝试将输入作为 ProfileId 查询
        if not found:
            try:
                async with self.session.get(
                f"{self.api_base_url}/profile",
                params={"uid": username, "platform": platform},
                timeout=API_TIMEOUT,
                ) as resp:
                        if resp.status == 200:
                            data = (await resp.json()).get("data", {})
                            uid = data.get("ProfileId") or data.get("IdOnPlatform")
                            if uid:
                                player_name = data.get("NameOnPlatform")
                                user_id_for_avatar = data.get("UserId")
                                found = True
                                logger.info(f"通过 ProfileId '{username}' 在平台 {platform} 查询成功，玩家名: {player_name}, ProfileId: {uid}, UserId(头像用): {user_id_for_avatar}")
            except Exception as e:
                logger.warning(f"ProfileId 查询异常: {e}")

        if not found or not uid or not user_id_for_avatar:
            yield event.plain_result(f"未在 {platform} 平台找到该玩家，请检查输入")
            return

        # 使用 ProfileId (uid) 请求统计数据
        try:
            async with self.session.get(
                f"{self.api_base_url}/stats",
                params={"gameId": game_id, "platform": platform, "uids": uid},
                timeout=API_TIMEOUT,
            ) as resp:
                    if resp.status != 200:
                        yield event.plain_result(f"获取统计数据失败，状态码：{resp.status}")
                        return
                    stats_data = await resp.json()
                    if not stats_data.get("success"):
                        yield event.plain_result(f"统计数据接口返回失败: {stats_data.get('message', '未知错误')}")
                        return
                    data_list = stats_data.get("data", [])
                    if not data_list:
                        yield event.plain_result("未找到该玩家的统计数据")
                        return
        except Exception as e:
            logger.error(f"请求统计异常: {e}")
            yield event.plain_result("网络错误，请稍后重试")
            return

        # 直接取第一个元素（因为只查询了一个 UID）
        player_data = data_list[0].get("stats")
        if not player_data:
            yield event.plain_result("玩家统计数据为空")
            return

        # ========== 数据解析 ==========
        player_info_data = build_player_info_data(
            player_data,
            player_name=player_name,
            uid=uid,
            platform=platform,
            user_id_for_avatar=user_id_for_avatar,
            parse_number=self.parse_number,
            logger=logger,
            api_base_url=self.api_base_url,
        )

        # 导入渲染模板
        imgurl, err = await self.render_service.render(
            "player_info", player_info_data, PNG_RENDER_OPTIONS,
            missing_message="玩家信息模板未加载", log_label="玩家信息",
        )
        if err:
            yield event.plain_result(err)
            return
        yield event.plain_result("UID:\n" + uid)
        yield event.image_result(imgurl)  

    @filter.command("周商")
    async def weekly_vendor(self, event: AstrMessageEvent):
        cache_dir = Path(get_astrbot_data_path()) / "plugin_data" / self.plugin_dir_name / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / "weekly_vendor.jpg"
        meta_file = cache_dir / WEEKLY_CACHE_META_FILENAME
        retry_seconds = WEEKLY_CACHE_RETRY_SECONDS

        now = time.time()
        meta = {}
        if meta_file.exists():
            try:
                loaded = json.loads(meta_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception as e:
                logger.warning(f"读取周商缓存元数据失败: {e}")
        cached_week = meta.get("week")
        try:
            expiry_value = float(meta["expires_at"]) if meta.get("expires_at") is not None else None
        except (TypeError, ValueError):
            expiry_value = None
        try:
            last_attempt_value = float(meta["last_attempt"]) if meta.get("last_attempt") is not None else None
        except (TypeError, ValueError):
            last_attempt_value = None

        # 缓存未过期：直接返回，不请求 JSON、不渲染
        if cache_file.exists() and expiry_value is not None and now < expiry_value:
            logger.info("使用缓存的周商图片")
            yield event.image_result(str(cache_file))
            return

        # 已过期：30 分钟冷却期内不重复尝试
        if last_attempt_value is not None and 0 <= now - last_attempt_value < retry_seconds:
            if cache_file.exists():
                logger.info("周商缓存已过期，距离上次刷新不足30分钟，继续使用旧缓存")
                yield event.image_result(str(cache_file))
                return
            yield event.plain_result("周商数据正在刷新，请稍后重试")
            return

        # 记录本次刷新尝试时间（保留原有 week/expires_at）
        meta = {"week": cached_week, "expires_at": expiry_value, "last_attempt": now}
        try:
            _atomic_write_text(meta_file, json.dumps(meta, ensure_ascii=False))
        except Exception as e:
            logger.warning(f"写入周商缓存元数据失败: {e}")

        # 拉取 DataAPI 的周商 JSON
        try:
            async with self.session.get(WEEKLY_VENDORS_URL, timeout=WEEKLY_JSON_TIMEOUT) as resp:
                if resp.status != 200:
                    logger.error(f"获取周商数据失败，状态码：{resp.status}")
                    if cache_file.exists():
                        yield event.image_result(str(cache_file))
                    else:
                        yield event.plain_result(f"获取数据失败，状态码：{resp.status}")
                    return
                data = await resp.json(content_type=None)
        except Exception as e:
            logger.error(f"请求周商数据异常：{e}")
            if cache_file.exists():
                yield event.image_result(str(cache_file))
            else:
                yield event.plain_result("网络错误，请稍后重试")
            return

        meta_data = data.get("meta") if isinstance(data, dict) else None
        if not isinstance(meta_data, dict):
            meta_data = {}
        new_week = str(meta_data.get("week") or "")
        new_expiry = _weekly_expiry_timestamp(data)

        # DataAPI 尚未刷新（返回的仍是已过期旧周）：保留旧图，30 分钟后再试
        if cache_file.exists() and new_expiry <= now:
            logger.info(f"周商数据尚未刷新（当前 week={new_week or cached_week}），30分钟后重试")
            yield event.image_result(str(cache_file))
            return

        img_url, err = await self.render_service.render(
            "weekly_report", {"data": data}, WEEKLY_RENDER_OPTIONS,
            missing_message="周商模板未加载", log_label="周商",
        )
        if err:
            if cache_file.exists():
                yield event.image_result(str(cache_file))
            else:
                yield event.plain_result(err)
            return

        try:
            async with self.session.get(img_url, timeout=IMAGE_DOWNLOAD_TIMEOUT) as resp:
                if resp.status != 200:
                    logger.error(f"下载图片失败，状态码：{resp.status}")
                    if cache_file.exists():
                        yield event.image_result(str(cache_file))
                    else:
                        yield event.plain_result("图片下载失败，请稍后重试")
                    return
                _atomic_write_bytes(cache_file, await resp.read())
                logger.info(f"图片已缓存到 {cache_file}")
        except Exception as e:
            logger.error(f"下载图片异常: {e}")
            if cache_file.exists():
                yield event.image_result(str(cache_file))
            else:
                yield event.plain_result("图片下载失败，请稍后重试")
            return

        # 新图写入成功后再更新缓存的周次与过期时间
        meta = {"week": new_week, "expires_at": new_expiry, "last_attempt": now}
        try:
            _atomic_write_text(meta_file, json.dumps(meta, ensure_ascii=False))
        except Exception as e:
            logger.warning(f"写入周商缓存元数据失败: {e}")

        yield event.image_result(str(cache_file))

    @filter.command("天赋")
    async def talent_query(self, event: AstrMessageEvent, talent_name: str = None):
        if not talent_name:
            yield event.plain_result("请提供天赋名称，例如：/天赋 反复")
            return
        talent_name = str(talent_name).strip()
        talent = await self.get_talent_data(talent_name)
        if not talent:
            suggestions = self._get_suggestions("talent", talent_name)
            if suggestions:
                msg = f"🤔未找到名为「{talent_name}」的天赋。\n你可能想找\n" + "\n".join([f"• {s}" for s in suggestions])
                yield event.plain_result(msg)
                return
            yield event.plain_result(f"🤔未找到名为「{talent_name}」的天赋")
            return

        img_url, err = await self.render_service.render(
            "talent_card", {"talent": talent}, PNG_RENDER_OPTIONS,
            missing_message="天赋卡片模板未加载", log_label="天赋卡片",
        )
        if err:
            yield event.plain_result(err)
            return
        yield event.image_result(img_url)

    @filter.command("武器")
    async def weapon_query(self, event: AstrMessageEvent):
        # 获取原始消息字符串（AstrBot 已自动去除 @ 提及）
        text = event.message_str.strip()
        # 正则匹配：/武器 后面的所有内容（支持 /武器 和 武器）
        match = re.search(r'^(?:/)?武器\s+(.+)$', text)
        if not match:
            yield event.plain_result("请提供武器名称，例如：/武器 战术 M1911")
            return
        weapon_name = match.group(1).strip()
        if not weapon_name:
            yield event.plain_result("请提供武器名称，例如：/武器 战术 M1911")
            return

        # 查询武器
        weapon = await self.get_weapon_by_name(weapon_name)
        if not weapon:
            suggestions = self._get_suggestions("weapon", weapon_name)
            if suggestions:
                msg = f"🤔未找到名为「{weapon_name}」的武器。\n你可能想找\n" + "\n".join([f"• {s}" for s in suggestions])
                yield event.plain_result(msg)
                return
            yield event.plain_result(f"🤔未找到名为「{weapon_name}」的武器")
            return

        # 获取属性映射表
        attr_map = self.get_weapon_attributes_map()

        # 构建武器属性列表（根据位置确定类型）
        attributes_list = []
        total = len(weapon['attributes'])
        for idx, attr_key in enumerate(weapon['attributes']):
            is_last = (idx == total - 1)
            attr_type = 'secondary' if is_last else 'core'
            # 获取属性信息（优先根据类型获取，若无则降级）
            attr_info = attr_map.get(attr_key, {}).get(attr_type, {})
            if not attr_info:
                for any_info in attr_map.get(attr_key, {}).values():
                    attr_info = any_info
                    break
            display_name = attr_info.get('entry_name_zh', attr_key)
            max_value = attr_info.get('max_value', '-')
            is_named = attr_info.get('named', False)

            if attr_key == '随机词条':
                display_value = '-'
                prototype_value = '-'
            else:
                display_value = max_value if max_value else '-'
                if weapon['quality'] != '奇特' and display_value != '-':
                    try:
                        if '%' in display_value:
                            num = float(display_value.strip('%'))
                            prototype_num = round(num * 1.5, 1)
                            prototype_value = f"{prototype_num}%"
                        else:
                            num = float(display_value)
                            prototype_value = round(num * 1.5, 1)
                    except:
                        prototype_value = '-'
                else:
                    prototype_value = '-'
            attributes_list.append({
                'name': display_name,
                'value': display_value,
                'prototype': prototype_value,
                'special': is_named,
                'type': attr_type
            })

        # 特殊爆头金色标记（根据属性中是否有名为“爆头伤害”的特殊词条）
        special_headshot = any(attr['name'] == '爆头伤害' and attr.get('special') for attr in attributes_list)

        talents = await self.get_talents_by_weapon_name(weapon['name_zh'])

        # 计算武器图标 URL
        icon_field = (weapon.get('icon') or '').strip()
        if icon_field:
            icon_url = f"https://fastly.jsdelivr.net/gh/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI@main/assets/Weapon/{quote(icon_field)}.png"
        else:
            icon_url = f"https://fastly.jsdelivr.net/gh/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI@main/assets/Main%20icons/{quote(str(weapon['type']))}.png"

        # 解析来源（换行分隔）
        source_raw = (weapon.get('source') or '').strip()
        sources = [s.strip() for s in source_raw.split('\n') if s.strip()]

        # 准备模板数据
        template_data = {
            'weapon': {
                'name_zh': weapon['name_zh'],
                'name_en': weapon['name_en'],
                'type': weapon['type'],
                'quality': weapon['quality'],
                'harm': weapon['harm'],
                'rpm': weapon['rpm'],
                'magazine_capacity': weapon['magazine_capacity'],
                'reload': weapon['reload'],
                'range': weapon['range'],
                'head_magnification': weapon['head_magnification'],
                'special_headshot': special_headshot,
                'sight': weapon['sight'],
                'muzzle': weapon['muzzle'],
                'grip': weapon['grip'],
                'magazine': weapon['magazine'],
                'attributes': attributes_list,
                'talents': talents,
                'icon_url': icon_url,
                'sources': sources
            },
            'attr_map': attr_map
        }

        img_url, err = await self.render_service.render(
            "weapon_card", template_data, PNG_RENDER_OPTIONS,
            missing_message="武器卡片模板未加载", log_label="武器卡片",
            catch_template_errors=False,
        )
        if err:
            yield event.plain_result(err)
            return
        yield event.image_result(img_url)

    @filter.command("套装")
    async def equipment_query(self, event: AstrMessageEvent, name: str = None):
        if not name:
            yield event.plain_result("请提供装备品牌或装备组名称，例如：/套装 核心力量")
            return

        name = str(name).strip()
        equipment = await self.get_equipment_full_data(name)
        if not equipment:
            suggestions = self._get_suggestions("equipment_group", name)
            if suggestions:
                msg = f"🤔未找到名为「{name}」的装备组/品牌。\n你可能想找\n" + "\n".join([f"• {s}" for s in suggestions])
                yield event.plain_result(msg)
                return
            yield event.plain_result(f"🤔未找到名为「{name}」的装备组/品牌")
            return

        img_url, err = await self.render_service.render(
            "equipment_card", {"group": equipment}, PNG_RENDER_OPTIONS,
            missing_message="装备卡片模板未加载", log_label="装备卡片",
            catch_template_errors=False,
        )
        if err:
            yield event.plain_result(err)
            return
        yield event.image_result(img_url)

    @filter.command("筛选", alias={"筛选套装"})
    async def equipment_filter(self, event: AstrMessageEvent):
        """按套装加成反查品牌/装备组，例如：/筛选 危害防护"""
        max_rows = 24

        # 属性名可能含空格，直接解析原始消息文本（与 /武器 一致）
        # 用 search 兼容任意唤醒前缀（/、# 或空）
        text = event.message_str.strip()
        match = re.search(r'筛选(?:套装)?\s+(.+)$', text)
        if not match or not match.group(1).strip():
            yield event.plain_result("请提供属性名称，例如：\n/筛选 危害防护\n/筛选套装 爆率（支持别名）")
            return

        keyword = match.group(1).strip()
        if not self.equipment_effect_index.get("index"):
            yield event.plain_result("属性数据未加载，请检查 data/data.db")
            return

        _, attr_names = self._resolve_effect_attribute(keyword)
        if not attr_names:
            suggestions = self._suggest_from_names(
                sorted(self.equipment_effect_index.get("index", {}).keys()), keyword
            )
            if suggestions:
                msg = f"🤔未找到带有「{keyword}」的装备组/品牌。\n你可能想找\n" + "\n".join(
                    [f"• {s}" for s in suggestions]
                )
                yield event.plain_result(msg)
                return
            yield event.plain_result(f"🤔未找到带有「{keyword}」的装备组/品牌")
            return

        items = self._collect_effect_matches(attr_names)
        if not items:
            yield event.plain_result(f"🤔未找到带有「{keyword}」的装备组/品牌")
            return

        total = len(items)
        truncated = total > max_rows
        if truncated:
            items = items[:max_rows]

        img_url, err = await self.render_service.render(
            "equipment_filter_card", {
                "keyword": keyword,
                "matched": attr_names,
                "items": items,
                "total": total,
                "truncated": truncated,
            }, PNG_RENDER_OPTIONS,
            missing_message="属性反查卡片模板未加载", log_label="属性反查卡片",
            catch_template_errors=False,
        )
        if err:
            yield event.plain_result(err)
            return
        yield event.image_result(img_url)

    @filter.command("装备")
    async def gear_query(self, event: AstrMessageEvent, name: str = None):
        if not name:
            yield event.plain_result("请提供装备名称，例如：/装备 魔鬼回报")
            return
        gear_name = str(name).strip()

        db_path = str(DB_PATH)
        found = False
        gear = None
        attr_map = {}
        talents = []
        set_bonus = None

        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row

            # 1. 查询装备（支持别名）
            cursor = await conn.execute(
                "SELECT * FROM gear WHERE LOWER(TRIM(name_zh)) = LOWER(?) OR LOWER(TRIM(name_en)) = LOWER(?)",
                (gear_name, gear_name)
            )
            row = await cursor.fetchone()
            if row:
                gear = dict(row)
                found = True
            else:
                # 别名匹配
                cursor = await conn.execute("SELECT name_zh, alias FROM gear")
                rows = await cursor.fetchall()
                gear_lower = gear_name.lower()
                for r in rows:
                    alias_str = r['alias']
                    if alias_str:
                        aliases = [a.strip() for a in alias_str.split('\n') if a.strip()]
                        if any(a.lower() == gear_lower for a in aliases):
                            cursor = await conn.execute("SELECT * FROM gear WHERE name_zh = ?", (r['name_zh'],))
                            row = await cursor.fetchone()
                            if row:
                                gear = dict(row)
                                found = True
                                break

            # 只有找到装备才执行后续查询
            if found:
                # 解析 attributes JSON
                if gear.get('attributes'):
                    try:
                        gear['attributes'] = json.loads(gear['attributes'])
                    except:
                        gear['attributes'] = []
                else:
                    gear['attributes'] = []

                # 2. 查询 gear_attributes 映射
                cursor = await conn.execute("SELECT key, type, icon, entry_name_zh, max_value, named FROM gear_attributes")
                attr_rows = await cursor.fetchall()
                for ar in attr_rows:
                    attr_map[ar['key']] = {
                        'type': ar['type'],
                        'icon': ar['icon'],
                        'entry_name_zh': ar['entry_name_zh'],
                        'max_value': ar['max_value'],
                        'named': ar['named']
                    }

                # 3. 查询天赋（整列精确 → 逐行前缀 → name_zh 精确）
                if gear.get('talent') == 'TRUE':
                    rows = await self._query_talents_by_owner(conn, gear["name_zh"])

                    for t_row in rows:
                        talents.append({
                            'name_zh': t_row['name_zh'],
                            'name_en': t_row['name_en'],
                            'icon_path': t_row['icon path'],
                            'type': t_row['type'],
                            'description': self.format_description(t_row['description'])
                        })

                # 4. 查询所属品牌/装备组的套装加成（奇特装备无套装加成，不显示）
                if gear.get('quality') != '奇特':
                    cursor = await conn.execute(
                        "SELECT name_zh, name_en, type, effect FROM equipment_group "
                        "WHERE LOWER(TRIM(name_zh)) = LOWER(?) OR LOWER(TRIM(name_en)) = LOWER(?)",
                        (gear.get('equipment') or '', gear.get('equipment') or '')
                    )
                    eg_row = await cursor.fetchone()
                    if eg_row and (eg_row['effect'] or '').strip():
                        effect_lines = self.format_effect(eg_row['effect'])
                        if effect_lines:
                            set_bonus = {
                                'name_zh': eg_row['name_zh'],
                                'name_en': eg_row['name_en'],
                                'type': eg_row['type'],
                                'start_num': 1 if eg_row['type'] == '品牌' else 2,
                                'lines': effect_lines
                            }

        # ---------- 块外处理 ----------
        if not found:
            # 使用缓存建议
            suggestions = self._get_suggestions("gear", gear_name)
            if suggestions:
                msg = f"🤔未找到名为「{gear_name}」的装备。\n你可能想找\n" + "\n".join([f"• {s}" for s in suggestions])
                yield event.plain_result(msg)
            else:
                yield event.plain_result(f"🤔未找到名为「{gear_name}」的装备")
            return

        # 构建属性列表
        attributes_list = []
        for attr_key in gear['attributes']:
            info = attr_map.get(attr_key, {})
            max_value_raw = info.get('max_value', '0')
            attributes_list.append({
                'key': attr_key,
                'name': info.get('entry_name_zh', attr_key),
                'icon': info.get('icon', '武器属性.png'),
                'max_value': max_value_raw,
                'named': info.get('named', 'FALSE') == 'TRUE'
            })

        quality_to_class = {
            '具名': 'named',
            '奇特': 'exotic',
            '装备组': 'gearset'
        }
        quality_class = quality_to_class.get(gear['quality'], 'named')

        # 解析来源（换行分隔）
        source_raw = (gear.get('source') or '').strip()
        sources = [s.strip() for s in source_raw.split('\n') if s.strip()]
        
        template_data = {
            'gear': {
                'name_zh': gear['name_zh'],
                'name_en': gear['name_en'],
                'part': gear['part'],
                'equipment': gear['equipment'],
                'quality': gear['quality'],
                'quality_class': quality_class,
                'attributes': attributes_list,
                'talents': talents,
                'sources': sources
            },
            'attr_map': attr_map,
            'set_bonus': set_bonus
        }

        img_url, err = await self.render_service.render(
            "gear_card", template_data, PNG_RENDER_OPTIONS,
            missing_message="装备卡片模板未加载", log_label="装备卡片",
            catch_template_errors=False,
        )
        if err:
            yield event.plain_result(err)
            return
        yield event.image_result(img_url)

    @filter.command("恶化")
    async def daily_rotation(self, event: AstrMessageEvent):
        cache_file, cache_date_file = self._get_daily_cache_paths("daily_rotation")
        cache_version = self._daily_cache_version("daily_rotation")
        cache_ver_file = self._invalidate_stale_daily_cache(cache_file, cache_date_file, cache_version)
        use_cache, today_str = self._check_daily_cache(cache_file, cache_date_file)

        # ---------- 1. 判断是否使用缓存 ----------
        if use_cache:
            logger.info("使用缓存的恶化任务图片")
            yield event.image_result(str(cache_file))
            return
        logger.info("缓存未命中，重新获取数据")

        # ---------- 2. 获取远程数据 ----------
        url = PROTOTRACK_ROTATION_URL
        try:
            async with self.session.get(url, timeout=FEED_TIMEOUT) as resp:
                if resp.status != 200:
                    yield event.plain_result(f"获取数据失败，状态码：{resp.status}")
                    return
                text = await resp.text()
        except Exception as e:
            logger.error(f"请求异常：{e}")
            yield event.plain_result("网络错误，请稍后重试")
            return

        # ---------- 3. 解析文本 ----------
        parsed = parse_daily_rotation(
            text,
            translate_mission=self._translate_mission,
            translate_loot=self._translate_loot,
            parse_vendor_cache=self._parse_vendor_cache,
        )
        missions = parsed["missions"]
        lootboxes = parsed["lootboxes"]
        last_updated = parsed["last_updated"]
        source = parsed["source"]
        date_from_data = parsed["date"]

        if not missions and not lootboxes:
            yield event.plain_result("未能解析到有效数据，请检查数据源")
            return

        # ---------- 4. 渲染图片 ----------
        data = {
            "date": today_str,
            "last_updated": last_updated,
            "source": source,
            "missions": missions,
            "lootboxes": lootboxes
        }
        img_url, err = await self.render_service.render(
            "daily_rotation", data, PNG_RENDER_OPTIONS,
            missing_message="轮换模板未加载", log_label="轮换",
            catch_template_errors=False,
        )
        if err:
            yield event.plain_result(err)
            return

        # ---------- 5. 决定是否缓存 ----------
        if date_from_data == today_str:
            # 数据是今天的，写入缓存
            if await self._save_image_cache(img_url, cache_file, cache_date_file, today_str, "恶化任务图片"):
                try:
                    _atomic_write_text(cache_ver_file, cache_version)
                except OSError as e:
                    logger.warning(f"写入恶化缓存版本失败: {e}")
                yield event.image_result(str(cache_file))
            else:
                yield event.image_result(img_url)
        else:
            # 数据不是今天的，不缓存，直接返回远端图片
            logger.info(f"数据日期 {date_from_data} 未更新 {today_str}")
            yield event.image_result(img_url)

    
    @filter.command("每日掉落", alias={"地皮"})
    async def daily_global_loot(self, event: AstrMessageEvent):
        """获取每日全局目标掉落长图；可按区域或“传奇”筛选，例如 /地皮 华盛顿、/地皮 传奇"""
        filter_keyword = self._extract_global_loot_filter_keyword(event)
        filter_region_en = ""
        filter_region_zh = ""
        is_legendary_filter = bool(filter_keyword) and is_legendary_loot_filter(filter_keyword)
        if filter_keyword and not is_legendary_filter:
            filter_region_en, filter_region_zh = self._resolve_global_loot_region(filter_keyword)
            if not filter_region_en:
                available = "、".join(
                    list(self._GLOBAL_LOOT_REGION_ZH.values()) + [GLOBAL_LOOT_LEGENDARY_GROUP_ZH]
                )
                yield event.plain_result(
                    f"未找到区域「{filter_keyword}」，可用区域：{available}\n示例：/地皮 华盛顿 或 /地皮 传奇"
                )
                return

        cache_name = "global_target_loot"
        filter_label = "全部"
        if is_legendary_filter:
            cache_name = GLOBAL_LOOT_LEGENDARY_CACHE_NAME
            filter_label = GLOBAL_LOOT_LEGENDARY_GROUP_ZH
        elif filter_region_en:
            cache_name = f"global_target_loot_{self._global_loot_region_slug(filter_region_en)}"
            filter_label = filter_region_zh
        cache_file, cache_date_file = self._get_daily_cache_paths(cache_name)
        cache_version = self._daily_cache_version(cache_name)
        cache_ver_file = self._invalidate_stale_daily_cache(cache_file, cache_date_file, cache_version)
        use_cache, today_str = self._check_daily_cache(cache_file, cache_date_file)

        # ---------- 1. 判断是否使用缓存 ----------
        if use_cache:
            logger.info(f"使用缓存的每日掉落图片（区域：{filter_label}）")
            yield event.image_result(str(cache_file))
            return
        logger.info(f"每日掉落缓存未命中，重新获取数据（区域：{filter_label}）")

        # ---------- 2. 获取远程数据 ----------
        url = PROTOTRACK_GLOBAL_LOOT_URL
        try:
            async with self.session.get(url, timeout=FEED_TIMEOUT) as resp:
                if resp.status != 200:
                    yield event.plain_result(f"获取数据失败，状态码：{resp.status}")
                    return
                text = await resp.text()
        except Exception as e:
            logger.error(f"请求异常：{e}")
            yield event.plain_result("网络错误，请稍后重试")
            return

        # ---------- 3. 解析、筛选与渲染 ----------
        ctx = self.parse_global_target_loot(text)
        if is_legendary_filter:
            legendary = ctx.get("legendary")
            has_items = bool(
                isinstance(legendary, dict)
                and any(sec.get("items") for sec in legendary.get("sections", []))
            )
            if not has_items:
                yield event.plain_result(
                    f"当前数据源未找到「{GLOBAL_LOOT_LEGENDARY_GROUP_ZH}」分组数据，请稍后重试"
                )
                return
            ctx["regions"] = [legendary]
        else:
            if not ctx.get("regions"):
                yield event.plain_result("未能解析到有效数据，请检查数据源")
                return

            if filter_region_en:
                matched_region = next(
                    (region for region in ctx["regions"] if region.get("name_en") == filter_region_en),
                    None,
                )
                if not matched_region:
                    available = self._global_loot_available_regions_text(ctx.get("regions"))
                    yield event.plain_result(
                        f"当前数据源未找到区域「{filter_region_zh}」的掉落数据，可用区域：{available}"
                    )
                    return
                ctx["regions"] = [matched_region]
            else:
                legendary = ctx.get("legendary")
                if isinstance(legendary, dict) and any(
                    sec.get("items") for sec in legendary.get("sections", [])
                ):
                    ctx["regions"].append(legendary)

        img_url, err = await self.render_service.render(
            "global_target_loot", ctx, PNG_RENDER_OPTIONS,
            missing_message="每日掉落模板未加载", log_label="每日掉落",
            catch_template_errors=False,
        )
        if err:
            yield event.plain_result(err)
            return

        # ---------- 4. 决定是否缓存 ----------
        date_from_data = ctx.get("date")
        if date_from_data == today_str:
            if await self._save_image_cache(img_url, cache_file, cache_date_file, today_str, "每日掉落图片"):
                try:
                    _atomic_write_text(cache_ver_file, cache_version)
                except OSError as e:
                    logger.warning(f"写入每日掉落缓存版本失败: {e}")
                yield event.image_result(str(cache_file))
            else:
                yield event.image_result(img_url)
        else:
            logger.info(f"数据日期 {date_from_data} 未更新 {today_str}")
            yield event.image_result(img_url)

    # ==================== 全局目标掉落解析 ====================
    _GLOBAL_LOOT_REGION_ZH = GLOBAL_LOOT_REGION_ZH
    _GLOBAL_LOOT_REGION_SLUGS = GLOBAL_LOOT_REGION_SLUGS
    _GLOBAL_LOOT_REGION_FILTER_ALIASES = GLOBAL_LOOT_REGION_FILTER_ALIASES
    _GLOBAL_LOOT_SECTION_GROUP = GLOBAL_LOOT_SECTION_GROUP
    _GLOBAL_LOOT_SECTION_ZH = GLOBAL_LOOT_SECTION_ZH
    _GLOBAL_LOOT_NOTE_ZH = GLOBAL_LOOT_NOTE_ZH
    _ZERO_WIDTH_RE = re.compile(r'[\u200b-\u200d\u2060\ufeff]')

    @staticmethod
    def _extract_global_loot_filter_keyword(event):
        """从原始消息中提取 /每日掉落 或 /地皮 后的区域筛选词"""
        return extract_global_loot_filter_keyword(event)

    @staticmethod
    def _normalize_global_loot_region_keyword(keyword):
        """区域筛选词归一化：忽略大小写、空白和常见中英文标点"""
        return normalize_region_keyword(keyword)

    @classmethod
    def _resolve_global_loot_region(cls, keyword):
        """把筛选词解析为 (规范英文区域键, 中文区域名)；未匹配返回 (None, None)"""
        return resolve_global_loot_region(keyword)

    @classmethod
    def _global_loot_region_slug(cls, region_en):
        return region_slug(region_en)

    @classmethod
    def _global_loot_available_regions_text(cls, regions=None):
        return available_regions_text(regions)

    @classmethod
    def _normalize_target_name(cls, name):
        """目标掉落/任务名称归一化：去零宽字符、弯引号转 ASCII、压缩空白、小写、去末尾句点"""
        return normalize_target_name(name)

    @classmethod
    def _target_name_candidates(cls, name):
        """生成用于匹配的候选规范化名称（原形 → 去 pieces → 单数）"""
        return target_name_candidates(name)

    @classmethod
    def _normalized_name_map(cls, mapping):
        """把 name_en -> name_zh 映射转成 规范化 name_en -> name_zh"""
        return normalized_name_map(mapping)

    def _lookup_name_zh(self, name, *name_maps):
        """在若干规范化映射中查找中文译名；未命中返回 None"""
        return lookup_name_zh(name, *name_maps)

    def _translate_global_loot(self, name, equipment_map, weapon_map, translations_map):
        """掉落翻译：equipment_group / weapon 优先，translations 兜底，最后保留原名"""
        return translate_global_loot(name, equipment_map, weapon_map, translations_map)

    def _translate_global_mission(self, name, activity_map, translations_map):
        """地点/任务翻译：activity 优先，translations 兜底，最后保留原名"""
        return translate_global_mission(name, activity_map, translations_map)

    @classmethod
    def _split_global_loot_item(cls, raw_item, loot_lookup):
        """拆分条目为 (地点英文名, 掉落英文名, 是否推荐)"""
        return split_global_loot_item(raw_item, loot_lookup)

    def _format_global_last_updated(self, raw):
        """把数据源的 UTC 时间转换为东八区显示，失败时保留原文"""
        return self._to_utc8(raw, "UTC", "%Y-%m-%d %H:%M UTC")

    def parse_global_target_loot(self, raw_text):
        """解析 ProtoTrack 每日全局目标掉落文本，返回模板上下文

        仅保留四个区域（华盛顿特区 / 纽约 / 布鲁克林 / 中央公园），
        Legendaries & CPs 汇总区单独解析到 legendary；⭐ 行标记 recommended=True。
        """
        return parse_global_target_loot_text(
            raw_text,
            equipment_group_cache=self.equipment_group_cache,
            weapon_name_cache=self.weapon_name_cache,
            translations_cache=self.translations_cache,
            activity_cache=self.activity_cache,
        )

    async def terminate(self):
    
        if hasattr(self, 'session'):
            await self.session.close()
