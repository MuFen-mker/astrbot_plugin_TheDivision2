from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star
from astrbot.api import logger, AstrBotConfig 
from jinja2 import Template
from astrbot.core.utils.astrbot_path import get_astrbot_data_path
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import time
import json
import aiohttp
import asyncio
import os
import aiosqlite
import difflib
from urllib.parse import quote

class TheDivision2Plugin(Star):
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
        template_files = {
            "player_info": "templates/player_info.html",
            "talent_card": "templates/talent_card.html",
            "weapon_card": "templates/weapon_card.html",
            "equipment_card": "templates/equipment_card.html",
            "gear_card": "templates/gear_card.html",
            "weekly_report": "templates/weekly_report.html",
            "daily_rotation": "templates/daily_rotation.html",
            "equipment_filter_card": "templates/equipment_filter_card.html",
            "global_target_loot": "templates/global_target_loot.html",
        }
        for name, path in template_files.items():
            full_path = os.path.join(os.path.dirname(__file__), path)
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    self.templates[name] = Template(f.read())
                logger.debug(f"模板 {name} 加载成功")
            except FileNotFoundError:
                logger.error(f"模板文件未找到: {full_path}")
                self.templates[name] = None

        # ---------- 性能优化：异步预加载名称列表 ----------
        self.name_cache = None  # 未加载状态
        asyncio.create_task(self._load_name_cache_async())

        self.session = aiohttp.ClientSession()

        self.weapon_attributes_map = None  # 初始状态
        asyncio.create_task(self._load_weapon_attributes_map_async())

        # ---------- 性能优化：加载翻译缓存 ----------
        self.translations = self._load_translations_sync()
        self.activity_cache = self._load_activity_cache_sync()
        self.translations_cache = self._load_translations_cache_sync()
        self.equipment_group_cache = self._load_equipment_group_cache_sync()
        self.weapon_name_cache = self._load_weapon_name_cache_sync()

        # ---------- 性能优化：属性加成反查索引 ----------
        self.attribute_aliases = self._load_attribute_aliases_sync()
        self.equipment_effect_index = self._load_equipment_effect_index_sync()

    async def _load_weapon_attributes_map_async(self):
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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

    def _load_translations_sync(self):
        """同步加载翻译文件到内存"""
        trans_path = os.path.join(os.path.dirname(__file__), "translations.json")
        try:
            with open(trans_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"加载翻译文件失败: {e}")
            return {}

    #武器查询方法
    async def get_weapon_by_name(self, weapon_name: str):
        weapon_name = weapon_name.strip()
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")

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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        alias_path = os.path.join(os.path.dirname(__file__), "attribute_aliases.json")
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
        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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
        cache_dir = Path(get_astrbot_data_path()) / "plugin_data" / self.plugin_dir_name / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir / f"{cache_name}.jpg", cache_dir / f"{cache_name}.date"

    def _check_daily_cache(self, cache_file, cache_date_file):
        """与 /恶化 相同的缓存判定：当天缓存直接用；16:00 前旧缓存也先用"""
        today_str = time.strftime("%Y-%m-%d", time.localtime())
        is_after_4pm = time.localtime().tm_hour >= 16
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
            async with self.session.get(img_url) as resp:
                if resp.status == 200:
                    with open(cache_file, "wb") as f:
                        f.write(await resp.read())
                    cache_date_file.write_text(today_str, encoding="utf-8")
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
        try:
            value = str(raw).strip()
            parse_fmt = fmt
            if parse_fmt.endswith(" UTC"):
                parse_fmt = parse_fmt[:-4]
                if value.upper().endswith(" UTC"):
                    value = value[:-4].strip()
            dt = datetime.strptime(value, parse_fmt)
            utc8 = timezone(timedelta(hours=8))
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
                    # 欧盟夏令时：3 月最后一个周日 02:00 至 10 月最后一个周日 03:00
                    def _last_sunday(year, month):
                        last_day = datetime(year, month, 31)
                        return last_day.replace(day=31 - (last_day.weekday() + 1) % 7)

                    dst_start = _last_sunday(dt.year, 3).replace(hour=2)
                    dst_end = _last_sunday(dt.year, 10).replace(hour=3)
                    tz = timezone(timedelta(hours=2 if dst_start <= dt < dst_end else 1))
            return dt.replace(tzinfo=tz).astimezone(utc8).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return raw

    @filter.command("数据查询")
    async def on_query(self, event: AstrMessageEvent, username: str = None, platform_arg: str = None):
        # 参数缺失提示
        if not username:
            yield event.plain_result("请提供玩家名称或 UID，例如：\n/数据查询 玩家名\n/数据查询 玩家UID ps")
            return
        
        # 平台映射
        platform_map = {
            'uplay': 'uplay',
            'ubi': 'uplay',
            'xbl': 'xbl',
            'xbox': 'xbl',
            'psn': 'psn',
            'ps': 'psn'
        }

        platform = None
        if platform_arg:
            p = str(platform_arg).lower().strip()
            platform = platform_map.get(p)

        if not platform:
            platform = self.default_platform

        username = str(username).strip()
        logger.info(f"解析后平台: {platform}, 玩家标识: {username}")


        # 平台配置（只需用于获取 game_id）
        platforms = {
            "uplay": "60859c37-949d-49e2-8fc8-6d8dc40f1a9e",
            "xbl":   "902e9524-f2bb-4039-8dc5-a36f7d261987",
            "psn":   "8aecdffb-6372-48b6-a684-8085a288069f"
        }
        # 确保平台合法
        if platform not in platforms:
            platform = "uplay"

        game_id = platforms[platform]

        found = False
        player_name = None
        uid = None                # ProfileId，用于后续所有查询和展示
        user_id_for_avatar = None # UserId，仅用于头像

        # 1. 尝试通过玩家名查询指定平台
        profile_url = f"{self.api_base_url}/profile?username={username}&platform={platform}"
        try:
            async with self.session.get(profile_url, timeout=10) as resp:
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
            profile_url = f"{self.api_base_url}/profile?uid={username}&platform={platform}"
            try:
                async with self.session.get(profile_url, timeout=10) as resp:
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
        stats_url = f"{self.api_base_url}/stats?gameId={game_id}&platform={platform}&uids={uid}"
        try:
            async with self.session.get(stats_url, timeout=10) as resp:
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
        #时间格式化函数
        def format_duration(seconds):
            try:
                seconds = int(seconds)
            except (ValueError, TypeError):
                return "0秒"
            if seconds <= 0:
                return "0秒"
            h = seconds // 3600
            m = (seconds % 3600) // 60
            s = seconds % 60
            parts = []
            if h:
                parts.append(f"{h}小时")
            if m:
                parts.append(f"{m}分钟")
            if s:
                parts.append(f"{s}秒")
            return "".join(parts) if parts else "0秒"

        #武器击杀求和
        def get_weapon_total(stats_obj, family):
            total = 0
            prefix = f"weaponFactionKills.weaponFamily.{family}.npcFaction."
            for key, value in stats_obj.items():
                if key.startswith(prefix):
                    total += int(self.parse_number(value.get("value")))
            return total

        #=================== 提取各项数据 ===================
        #头像
        avatar_url = f"https://ubisoft-avatars.akamaized.net/{user_id_for_avatar}/default_146_146.png"
        logger.info(f"avatar_url type: {type(avatar_url)}, value: {avatar_url}")
        #游戏时长
        playtime_seconds = int(self.parse_number(player_data.get("Playtime", {}).get("value")))
        gametime = round(playtime_seconds / 3600, 1) if playtime_seconds else 0
        #功勋
        CurrComm = player_data.get("LatestCommendationScore", {}).get("value", "0")
        #物品拾取数量
        ItemsLooted = player_data.get("SumItemsLooted", {}).get("value", "0")
        #玩家击杀
        PvpKills = int(self.parse_number(player_data.get("SumPvpKills", {}).get("value")) + self.parse_number(player_data.get("numberOfRoguePlayerKills", {}).get("value")))
        #NPC击杀
        NpcKills = int(self.parse_number(player_data.get("SumNpcKills", {}).get("value")))
        #技能击杀
        SkillKills = player_data.get("SumSkillKills", {}).get("value", "0")
        #爆头数量
        Headshots = int(self.parse_number(player_data.get("SumHeadShots", {}).get("value")))
        #E点数
        ECreditBalance = int(self.parse_number(player_data.get("LatestWalletBalanceSplit.currencyName.E-Credits", {}).get("value")))
        #PVE经验
        PveXP = player_data.get("TotalXpOw", {}).get("value", "0")
        #具名击杀
        NamedKills = player_data.get("specialRoleKills.npcSpecialRole.named", {}).get("value", "0")
        #鬣狗击杀
        HyenaKills = int(self.parse_number(player_data.get("factionDarkZoneKills.npcFaction.Blackbloc", {}).get("value")) + self.parse_number(player_data.get("factionKills.npcFaction.Blackbloc", {}).get("value")))
        #流亡者击杀
        OutCastsKills = int(self.parse_number(player_data.get("factionDarkZoneKills.npcFaction.Cultists", {}).get("value")) + self.parse_number(player_data.get("factionKills.npcFaction.Cultists", {}).get("value")))
        #真实之子击杀
        TrueSonsKills = int(self.parse_number(player_data.get("factionDarkZoneKills.npcFaction.Militia", {}).get("value")) + self.parse_number(player_data.get("factionKills.npcFaction.Militia", {}).get("value")))
        #黯牙击杀
        BlackTuskKills = int(self.parse_number(player_data.get("factionKills.npcFaction.Endgame", {}).get("value")))
        #暗区时长
        dzplaytime_seconds = int(self.parse_number(player_data.get("TotalPlaytimeDarkzone", {}).get("value")))
        dzPlaytime = round(dzplaytime_seconds / 3600, 1) if dzplaytime_seconds else 0
        #暗区经验
        DzXp = player_data.get("TotalXpDz", {}).get("value", "0")
        #冲突战等级
        conflict_span = player_data.get("LatestLevel.rankType.OrganizedPvpXP", {}).get("value", "0")
        #叛变击杀
        RoguesKilled = player_data.get("numberOfRoguePlayerKills", {}).get("value", "0")
        #叛变时长
        RogueTimePlayed_seconds = player_data.get("TotalPlaytimeRogue", {}).get("value", 0)
        RogueTimePlayed = format_duration(RogueTimePlayed_seconds)
        #最长叛变时间
        RogueLongestTimePlayed_seconds = player_data.get("MaxRogueTime", {}).get("value", 0)
        RogueLongestTimePlayed = format_duration(RogueLongestTimePlayed_seconds)
        #流血击杀
        BleedingKills = player_data.get("bleedingKills", {}).get("value", "0")
        #燃烧击杀
        BurningKills = player_data.get("burningKills", {}).get("value", "0")
        #爆头击杀
        HeadshotKills = player_data.get("headshotKills", {}).get("value", "0")
        #冲锋枪击杀
        SMGKills = get_weapon_total(player_data, "SubMachinegun")
        #霰弹枪击杀
        ShotgunKills = get_weapon_total(player_data, "Shotgun")
        #步枪击杀
        RifleKills = player_data.get("weaponFamilyKills.weaponFamily.MountedWeapon", {}).get("value", "0")
        #手枪击杀
        PistolKills = player_data.get("weaponFamilyKills.weaponFamily.Pistol", {}).get("value", "0")
        #总命中数
        hit = int(self.parse_number(player_data.get("SumHits", {}).get("value")))
        #身体命中数
        bodyHit = hit - Headshots
        #头部命中率（防除零）
        HeadHitRate = f"{Headshots/hit*100:.1f}%" if hit > 0 else "0.0%"
        #爆头和身体命中比（防除零）
        if Headshots > 0:
            ratio = bodyHit / Headshots
            ratio_str = f"{int(ratio)}" if ratio.is_integer() else f"{ratio:.1f}"
            HeadshotToBodyshotRatio = f"{ratio_str}次身体:1次头部"
        else:
            HeadshotToBodyshotRatio = "0次身体:1次头部"
        #每小时击杀数（防除零）
        KillRatePerHour = int(NpcKills / gametime) if gametime > 0 else 0
        #每小时爆头命中数（防除零）
        HourlyHeadcountHits = int(Headshots / gametime) if gametime > 0 else 0
        #每小时身体命中数（防除零）
        HourlyBodyHits = int(bodyHit / gametime) if gametime > 0 else 0
        #当日击杀数
        DailyKills = player_data.get("npckillsperiodic", {}).get("value", "0")
        #当日爆头数
        DailyHeadcount = player_data.get("DailySumHeadShots", {}).get("value", "0")
        #华盛顿大酒店
        mm01_grandhyatt = player_data.get("MissionCompleted.missionName.mm01_grandhyatt.missionState.Completed", {}).get("value", 0)
        #林肯纪念堂
        mm02_lincolnmemorial = player_data.get("MissionCompleted.missionName.mm02_lincolnmemorial.missionState.Completed", {}).get("value", 0)
        #杰斐逊贸易中心
        mm03_ronaldreagan = player_data.get("MissionCompleted.missionName.mm03_ronaldreagan.missionState.Completed", {}).get("value", 0)
        #银行总部
        mm04_worldbank = player_data.get("MissionCompleted.missionName.mm04_worldbank.missionState.Completed", {}).get("value", 0)
        #联邦急难地下碉堡
        mm05_coldwarbunker = player_data.get("MissionCompleted.missionName.mm05_coldwarbunker.missionState.Completed", {}).get("value", 0)
        #疾管局总部
        mm06_redcross = player_data.get("MissionCompleted.missionName.mm06_redcross.missionState.Completed", {}).get("value", 0)
        #美国历史博物馆
        mm07_americanhistory = player_data.get("MissionCompleted.missionName.mm07_americanhistory.missionState.Completed", {}).get("value", 0)
        #杰斐逊广场
        mm08_lenfantplaza = player_data.get("MissionCompleted.missionName.mm08_lenfantplaza.missionState.Completed", {}).get("value", 0)
        #航空航天博物馆
        mm09_airspace = player_data.get("MissionCompleted.missionName.mm09_airspace.missionState.Completed", {}).get("value", 0)
        #航天局总部
        mm10_nasahq = player_data.get("MissionCompleted.missionName.mm10_nasahq.missionState.Completed", {}).get("value", 0)
        #观点博物馆
        mm11_newseum = player_data.get("MissionCompleted.missionName.mm11_newseum.missionState.Completed", {}).get("value", 0)
        #区域联盟体育馆
        mm12_verizoncenter = player_data.get("MissionCompleted.missionName.mm12_verizoncenter.missionState.Completed", {}).get("value", 0)
        #波托马克活动中心
        mm13_jfkcenter = player_data.get("MissionCompleted.missionName.mm13_jfkcenter.missionState.Completed", {}).get("value", 0)
        #罗斯福岛
        mm14_roosevelt = player_data.get("MissionCompleted.missionName.mm14_roosevelt.missionState.Completed", {}).get("value", 0)
        #国会大厦
        mm15_capitol = player_data.get("MissionCompleted.missionName.mm15_capitol.missionState.Completed", {}).get("value", 0)
        #潮汐之潭
        mm16_tidalbasin = player_data.get("MissionCompleted.missionName.mm16_tidalbasin.missionState.Completed", {}).get("value", 0)
        #H5炼油厂
        mm40_unitedmetroenergy = player_data.get("MissionCompleted.missionName.mm40_unitedmetroenergy.missionState.Completed", {}).get("value", 0)
        #艺术博物馆
        mm41_brooklynmuseum = player_data.get("MissionCompleted.missionName.mm41_brooklynmuseum.missionState.Completed", {}).get("value", 0)
        #陆军码头
        mm42_armyterminal = player_data.get("MissionCompleted.missionName.mm42_armyterminal.missionState.Completed", {}).get("value", 0)
        #悬赏
        SumBountyMissionsCompleted = player_data.get("SumBountyMissionsCompleted.missionState.Completed", {}).get("value", 0)
        #呼叫支援
        MatchmakeCallForBackup = player_data.get("MatchmakeCallForBackup.matchmakingActivity.call for backup", {}).get("value", 0)
        #计划
        CountProjectsCompleted = player_data.get("CountProjectsCompleted.projectStatus.Completed", {}).get("value", 0)

        logger.info(f"数据字典已生成，数据来源：UBI-GO URL:{self.api_base_url}")

        #整理字典
        player_info_data = {
            "playername": player_name,
            "avatarimg": avatar_url,
            "gametime": gametime,
            "CurrComm":CurrComm,
            "ItemsLooted":ItemsLooted,
            "PvpKills":PvpKills,
            "NpcKills":NpcKills,
            "SkillKills":SkillKills,
            "Headshots":Headshots,
            "ECreditBalance":ECreditBalance,
            "PveXP":PveXP,
            "NamedKills":NamedKills,
            "HyenaKills":HyenaKills,
            "OutCastsKills":OutCastsKills,
            "TrueSonsKills":TrueSonsKills,
            "BlackTuskKills":BlackTuskKills,
            "dzPlaytime":dzPlaytime,
            "DzXp":DzXp,
            "conflict_span":conflict_span,
            "RoguesKilled":RoguesKilled,
            "RogueTimePlayed":RogueTimePlayed,
            "RogueLongestTimePlayed":RogueLongestTimePlayed,
            "BleedingKills":BleedingKills,
            "BurningKills":BurningKills,
            "HeadshotKills":HeadshotKills,
            "SMGKills":SMGKills,
            "ShotgunKills":ShotgunKills,
            "RifleKills":RifleKills,
            "PistolKills":PistolKills,
            "hit":hit,
            "bodyHit":bodyHit,
            "HeadHitRate":HeadHitRate,
            "HeadshotToBodyshotRatio":HeadshotToBodyshotRatio,
            "KillRatePerHour":KillRatePerHour,
            "HourlyHeadcountHits":HourlyHeadcountHits,
            "HourlyBodyHits":HourlyBodyHits,
            "DailyKills":DailyKills,
            "DailyHeadcount":DailyHeadcount,
            "uid":uid,
            "platform":platform,
            "mm01_grandhyatt":mm01_grandhyatt,
            "mm02_lincolnmemorial":mm02_lincolnmemorial,
            "mm03_ronaldreagan":mm03_ronaldreagan,
            "mm04_worldbank":mm04_worldbank,
            "mm05_coldwarbunker":mm05_coldwarbunker,
            "mm06_redcross":mm06_redcross,
            "mm07_americanhistory":mm07_americanhistory,
            "mm08_lenfantplaza":mm08_lenfantplaza,
            "mm09_airspace":mm09_airspace,
            "mm10_nasahq":mm10_nasahq,
            "mm11_newseum":mm11_newseum,
            "mm12_verizoncenter":mm12_verizoncenter,
            "mm13_jfkcenter":mm13_jfkcenter,
            "mm14_roosevelt":mm14_roosevelt,
            "mm15_capitol":mm15_capitol,
            "mm16_tidalbasin":mm16_tidalbasin,
            "mm40_unitedmetroenergy":mm40_unitedmetroenergy,
            "mm41_brooklynmuseum":mm41_brooklynmuseum,
            "mm42_armyterminal":mm42_armyterminal,
            "SumBountyMissionsCompleted":SumBountyMissionsCompleted,
            "MatchmakeCallForBackup":MatchmakeCallForBackup,
            "CountProjectsCompleted":CountProjectsCompleted
        }

        #导入渲染模板
        template = self.templates.get("player_info")
        if not template:
            yield event.plain_result("玩家信息模板未加载")
            return
        html = template.render(player_info_data) 
        
        options = {
            "type": "png", 
            "full_page":True,
            "scale":"css",
            "omit_background": True
        }
        imgurl = await self.html_render(html, {}, options=options)
        yield event.plain_result("UID:\n" + uid)
        yield event.image_result(imgurl)  

    @filter.command("周商")
    async def weekly_vendor(self, event: AstrMessageEvent):
        # 缓存文件路径
        cache_dir = Path(get_astrbot_data_path()) / "plugin_data" / self.plugin_dir_name / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / "weekly_vendor.jpg"
        cache_ttl = 3600  # 1小时

        # 检查缓存是否有效
        if cache_file.exists():
            mtime = cache_file.stat().st_mtime
            if time.time() - mtime < cache_ttl:
                logger.info("使用缓存的周商图片")
                yield event.image_result(str(cache_file))
                return
            else:
                logger.info("缓存已过期，重新生成")
        # 1. 获取原始 JSON 数据
        url = "https://raw.githubusercontent.com/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI/refs/heads/main/all_vendors.json"
        try:
            async with self.session.get(url, timeout=10) as resp:
                    if resp.status != 200:
                        yield event.plain_result(f"获取数据失败，状态码：{resp.status}")
                        return
                    data = await resp.json(content_type=None)
        except Exception as e:
            logger.error(f"请求异常：{e}")
            yield event.plain_result("网络错误，请稍后重试")
            return

        # 2. 加载翻译文件
        groups = self.translations
        if not groups:
            yield event.plain_result("翻译文件加载失败")
            return

        # 分类映射表
        armor_map = {}
        weapon_map = {}
        brand_map = {}
        part_map = {}
        attributes_map = {}
        talent_map = {}
        mods_map = {}
        skill_map = {}
        merchant_map = {}
        predefined_id = {}
        attr_max_map = {}

        for group_name, items in groups.items():
            if not isinstance(items, list):
                continue
            for item in items:
                if "en" not in item or "zh" not in item:
                    continue
                if group_name == "armor":
                    armor_map[item["en"]] = item["zh"]
                elif group_name == "weapon":
                    weapon_map[item["en"]] = item["zh"]
                elif group_name == "brand":
                    brand_map[item["en"]] = item["zh"]
                elif group_name == "part":
                    part_map[item["en"]] = item["zh"]
                elif group_name == "attributes":
                    attributes_map[item["en"]] = item["zh"]
                    if "max" in item:
                        key_clean = re.sub(r'\s+', '', item["zh"])
                        attr_max_map[key_clean] = item["max"]
                elif group_name == "talent":
                    talent_map[item["en"]] = item["zh"]
                    if "id" in item:
                        predefined_id[item["en"]] = item["id"]
                elif group_name == "mods":
                    mods_map[item["en"]] = item["zh"]
                elif group_name == "skill":
                    skill_map[item["en"]] = item["zh"]
                elif group_name == "merchant":
                    merchant_map[item["en"]] = item["zh"]

        USE_PREDEFINED_MAX_FOR = ["暴击机率","暴击伤害","爆头伤害","武器控制力","危害防护","爆炸抗性","装甲回复","技能加速","技能伤害","状态效果","修复技能","武器伤害","技能分阶","装甲"]
        USE_PREDEFINED_MAX_FOR_CLEAN = [re.sub(r'\s+', '', name) for name in USE_PREDEFINED_MAX_FOR]

        SPECIAL_ATTRIBUTE2_MAX = {
            "生命值伤害": 21,
            "暴击机率": 21,
            "对装甲的伤害": 12,
            "暴击伤害": 17,
            "爆头伤害": 111,
            "对离开掩体目标的伤害": 12
        }

        SPECIAL_ATTRIBUTE3_MAX = {
            "生命值伤害": 10,
            "暴击机率": 9.5,
            "对装甲的伤害": 6,
            "暴击伤害": 10,
            "爆头伤害": 10,
            "对离开掩体目标的伤害": 10
        }

        # 递归翻译函数（带分类映射）
        def translate_value(obj, context=None, key=None):
            if isinstance(obj, str):
                # 根据字段名和上下文选择映射表
                target_map = None
                if key == 'name':
                    if context == 'gears':
                        target_map = armor_map
                    elif context == 'weapons':
                        target_map = weapon_map
                    elif context == 'mods':
                        target_map = mods_map
                elif key == 'brand':
                    target_map = brand_map
                elif key == 'type':
                    if context == 'mods':
                        target_map = skill_map
                    else:
                        target_map = part_map
                elif key in ('Core', 'attribute1', 'attribute2', 'attribute3', 'attributes'):
                    target_map = attributes_map
                elif key == 'talent':
                    target_map = talent_map

                if target_map:
                    result = obj
                    for en_word in sorted(target_map.keys(), key=len, reverse=True):
                        if en_word in result:
                            result = result.replace(en_word, target_map[en_word])
                    return result
                else:
                    return obj
            elif isinstance(obj, list):
                return [translate_value(item, context, key) for item in obj]
            elif isinstance(obj, dict):
                new_dict = {}
                current_context = context
                for k, v in obj.items():
                    # 更新上下文
                    if k == 'gears':
                        sub_context = 'gears'
                    elif k == 'weapons':
                        sub_context = 'weapons'
                    elif k == 'mods':
                        sub_context = 'mods'
                    else:
                        sub_context = current_context
                    # 递归，并传递字段名 k
                    new_dict[k] = translate_value(v, sub_context, k)

                    # 处理 talent 添加 id
                    if k == "talent":
                        original = v
                        translated = new_dict[k]
                        if original in predefined_id:
                            raw_id = predefined_id[original]
                        elif "Perfect" in original or "Perfectly" in original:
                            id_candidate = re.sub(r'^完美\s*', '', translated)
                            raw_id = id_candidate if id_candidate else translated
                        else:
                            raw_id = translated
                        new_dict["id"] = raw_id.replace(' ', '_')

                    # 处理属性字段添加 max
                    if k in ['Core', 'attribute1', 'attribute2', 'attribute3', 'attributes']:
                        translated_val = new_dict[k]
                        num_match = re.search(r'([\d,]+(?:\.\d+)?)', translated_val)
                        if num_match:
                            raw_num = num_match.group(1).replace(',', '')
                            try:
                                extracted_num = float(raw_num)
                            except ValueError:
                                extracted_num = 0
                        else:
                            extracted_num = 0

                        # 提取属性名称
                        attr_name_clean = None
                        attr_match = re.search(r'\d+(?:\.\d+)?%\s*(.+)', translated_val)
                        if attr_match:
                            attr_name = attr_match.group(1).strip()
                            attr_name_clean = re.sub(r'\s+', '', attr_name)
                        else:
                            name_match = re.search(r'[^\d,\s%]+(?:\s+[^\d,\s%]+)*', translated_val)
                            if name_match:
                                attr_name = name_match.group(0).strip()
                                attr_name_clean = re.sub(r'\s+', '', attr_name)

                        if attr_name_clean:
                            use_predefined = False
                            if current_context == 'gears':
                                if attr_name_clean in USE_PREDEFINED_MAX_FOR_CLEAN:
                                    use_predefined = True
                            else:
                                use_predefined = True

                            if current_context == 'weapons' and k == 'attribute2':
                                is_pistol = False
                                if 'attribute1' in new_dict and "手枪伤害" in new_dict['attribute1']:
                                    is_pistol = True
                                if is_pistol:
                                    rule_map = SPECIAL_ATTRIBUTE3_MAX
                                else:
                                    rule_map = SPECIAL_ATTRIBUTE2_MAX
                                if attr_name_clean in rule_map:
                                    value_num = max(extracted_num, rule_map[attr_name_clean])
                                elif use_predefined and attr_name_clean in attr_max_map:
                                    value_num = max(extracted_num, attr_max_map[attr_name_clean])
                                else:
                                    value_num = extracted_num
                            elif current_context == 'weapons' and k == 'attribute3':
                                if attr_name_clean in SPECIAL_ATTRIBUTE3_MAX:
                                    value_num = max(extracted_num, SPECIAL_ATTRIBUTE3_MAX[attr_name_clean])
                                elif use_predefined and attr_name_clean in attr_max_map:
                                    value_num = max(extracted_num, attr_max_map[attr_name_clean])
                                else:
                                    value_num = extracted_num
                            else:
                                if use_predefined and attr_name_clean in attr_max_map:
                                    value_num = max(extracted_num, attr_max_map[attr_name_clean])
                                else:
                                    value_num = extracted_num
                        else:
                            value_num = extracted_num
                        new_dict[f"{k}_max"] = value_num
                return new_dict
            else:
                return obj

        # 翻译整个数据
        translated_data = translate_value(data)

        # 提取数字和颜色的辅助函数
        def extract_number(s):
            match = re.search(r'([\d,]+(?:\.\d+)?)', s)
            if match:
                return float(match.group(1).replace(',', ''))
            return 0

        def get_attribute_color(attr_str):
            if any(kw in attr_str for kw in ['装甲回复', '危害防护', '爆炸抗性', '生命值']):
                return '#289eff'
            elif any(kw in attr_str for kw in ['爆头伤害', '暴击机率', '暴击伤害', '生命值伤害', '对装甲的伤害', '对离开掩体目标的伤害', '武器伤害', '手枪伤害', '武器控制力', '准确度', '稳定度', '弹药容量']):
                return '#ff4242'
            elif any(kw in attr_str for kw in ['技能加速', '技能伤害', '修复技能', '技能持续时间']):
                return '#f6ff42'
            else:
                return '#fba000'

        # 预处理数据（添加数值、颜色等）
        for vendor_data in translated_data.values():
            # 护甲
            for gear in vendor_data.get('gears', []):
                gear['Core_value'] = extract_number(gear['Core'])
                if '装甲' in gear['Core']:
                    gear['gradient_color'] = '#289eff'
                    gear['Core_color'] = '#289eff'
                elif '武器伤害' in gear['Core']:
                    gear['gradient_color'] = '#ff2e2e'
                    gear['Core_color'] = '#ff2e2e'
                elif '技能分阶' in gear['Core']:
                    gear['gradient_color'] = '#f18600'
                    gear['Core_color'] = '#f18600'
                else:
                    gear['gradient_color'] = '#289eff'
                    gear['Core_color'] = '#289eff'

                if gear.get('attribute1') and gear['attribute1'] != '-':
                    gear['attribute1_value'] = extract_number(gear['attribute1'])
                    gear['attribute1_color'] = get_attribute_color(gear['attribute1'])
                if gear.get('attribute2') and gear['attribute2'] != '-':
                    gear['attribute2_value'] = extract_number(gear['attribute2'])
                    gear['attribute2_color'] = get_attribute_color(gear['attribute2'])

            # 武器
            for weapon in vendor_data.get('weapons', []):
                for attr in ['attribute1', 'attribute2', 'attribute3']:
                    if weapon.get(attr) and weapon[attr] != '-':
                        weapon[f'{attr}_value'] = extract_number(weapon[attr])

            # 模组
            for mod in vendor_data.get('mods', []):
                if mod.get('type') == '护甲模组':
                    mod['attributes_value'] = extract_number(mod['attributes'])
                    mod['attributes_color'] = get_attribute_color(mod['attributes'])
                    if '攻击协定' in mod['name']:
                        mod['gradient_color'] = '#770000'
                        mod['icon_prefix'] = '攻击协定'
                    elif '防御协定' in mod['name']:
                        mod['gradient_color'] = '#003f73'
                        mod['icon_prefix'] = '防御协定'
                    elif '性能协定' in mod['name']:
                        mod['gradient_color'] = '#ab5f00'
                        mod['icon_prefix'] = '性能协定'
                    else:
                        mod['gradient_color'] = '#fba000'
                        # 仓库暂无「护甲模组」图标，退回已存在的通用改造模块图标
                        mod['icon_prefix'] = '装备系统改造模块'

        # 加载模板并渲染
        template = self.templates.get("weekly_report")
        if not template:
            yield event.plain_result("周商模板未加载")
            return
        html = template.render(data=translated_data, vendor_name_map=merchant_map)

        options = {
            "type": "jpeg",
            "quality": 75,
            "device_scale_factor": 1,
        }
        try:
            img_url = await self.html_render(html, {},options=options)  # 可加 options
        except Exception as e:
            logger.error(f"图片渲染失败: {e}")
            yield event.plain_result("生成图片失败，请稍后重试")
            return

        # 下载图片到缓存文件
        try:
            async with self.session.get(img_url) as resp:
                    if resp.status == 200:
                        with open(cache_file, "wb") as f:
                            f.write(await resp.read())
                        logger.info(f"图片已缓存到 {cache_file}")
                    else:
                        logger.error(f"下载图片失败，状态码：{resp.status}")
                        yield event.plain_result("图片下载失败，请稍后重试")
                        return
        except Exception as e:
            logger.error(f"下载图片异常: {e}")
            yield event.plain_result("图片下载失败，请稍后重试")
            return

        # 发送本地缓存图片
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

        template = self.templates.get("talent_card")
        if not template:
            yield event.plain_result("天赋卡片模板未加载")
            return
        html = template.render(talent=talent)

        # 生成图片
        options = {
            "type": "png", 
            "full_page":True,
            "scale":"css",
            "omit_background": True
        }
        img_url = await self.html_render(html, {}, options=options)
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

        # 渲染模板
        template = self.templates.get("weapon_card")
        if not template:
            yield event.plain_result("武器卡片模板未加载")
            return
        html = template.render(**template_data)

        options = {
            "type": "png",
            "full_page": True,
            "scale": "css",
            "omit_background": True
        }
        try:
            img_url = await self.html_render(html, {}, options=options)
            yield event.image_result(img_url)
        except Exception as e:
            logger.error(f"武器卡片渲染失败: {e}")
            yield event.plain_result("生成图片失败，请稍后重试")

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

        # 渲染模板
        template = self.templates.get("equipment_card")
        if not template:
            yield event.plain_result("装备卡片模板未加载")
            return
        html = template.render(group=equipment)

        # 生成图片
        options = {
            "type": "png",
            "full_page": True,
            "scale": "css",
            "omit_background": True
        }
        try:
            img_url = await self.html_render(html, {}, options=options)
            yield event.image_result(img_url)
        except Exception as e:
            logger.error(f"装备卡片渲染失败: {e}")
            yield event.plain_result("生成图片失败，请稍后重试")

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

        template = self.templates.get("equipment_filter_card")
        if not template:
            yield event.plain_result("属性反查卡片模板未加载")
            return
        html = template.render(
            keyword=keyword,
            matched=attr_names,
            items=items,
            total=total,
            truncated=truncated,
        )

        options = {
            "type": "png",
            "full_page": True,
            "scale": "css",
            "omit_background": True
        }
        try:
            img_url = await self.html_render(html, {}, options=options)
            yield event.image_result(img_url)
        except Exception as e:
            logger.error(f"属性反查卡片渲染失败: {e}")
            yield event.plain_result("生成图片失败，请稍后重试")

    @filter.command("装备")
    async def gear_query(self, event: AstrMessageEvent, name: str = None):
        if not name:
            yield event.plain_result("请提供装备名称，例如：/装备 魔鬼回报")
            return
        gear_name = str(name).strip()

        db_path = os.path.join(os.path.dirname(__file__), "data", "data.db")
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

        template = self.templates.get("gear_card")
        if not template:
            yield event.plain_result("装备卡片模板未加载")
            return
        html = template.render(**template_data)

        options = {"type": "png", "full_page": True, "scale": "css", "omit_background": True}
        try:
            img_url = await self.html_render(html, {}, options=options)
            yield event.image_result(img_url)
        except Exception as e:
            logger.error(f"装备卡片渲染失败: {e}")
            yield event.plain_result("生成图片失败，请稍后重试")

    @filter.command("恶化")
    async def daily_rotation(self, event: AstrMessageEvent):
        cache_file, cache_date_file = self._get_daily_cache_paths("daily_rotation")
        cache_ver_file = cache_file.with_suffix(".ver")
        cache_version = "2"
        if cache_file.exists():
            cached_version = cache_ver_file.read_text(encoding="utf-8").strip() if cache_ver_file.exists() else ""
            if cached_version != cache_version:
                # 旧版缓存不含示意图条目，失效后重新拉取
                try:
                    cache_file.unlink()
                    if cache_date_file.exists():
                        cache_date_file.unlink()
                except OSError as e:
                    logger.warning(f"清理旧版恶化缓存失败: {e}")
        use_cache, today_str = self._check_daily_cache(cache_file, cache_date_file)

        # ---------- 1. 判断是否使用缓存 ----------
        if use_cache:
            logger.info("使用缓存的恶化任务图片")
            yield event.image_result(str(cache_file))
            return
        logger.info("缓存未命中，重新获取数据")

        # ---------- 2. 获取远程数据 ----------
        url = "https://prototrack.gg/target-loot/target-loot-current.txt"
        try:
            async with self.session.get(url, timeout=15) as resp:
                if resp.status != 200:
                    yield event.plain_result(f"获取数据失败，状态码：{resp.status}")
                    return
                text = await resp.text()
        except Exception as e:
            logger.error(f"请求异常：{e}")
            yield event.plain_result("网络错误，请稍后重试")
            return

        # ---------- 3. 解析文本 ----------
        lines = text.splitlines()
        missions = []
        lootboxes = []
        current_section = None
        last_updated = None
        source = None
        date_from_data = None
        schematic_icon_urls = {
            "talent_schematics": "https://fastly.jsdelivr.net/gh/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI@main/assets/other/" + quote("天赋示意图") + ".png",
            "attribute_schematics": "https://fastly.jsdelivr.net/gh/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI@main/assets/other/" + quote("词条示意图") + ".png",
        }

        for line in lines:
            line = line.strip()
            if not line:
                continue
            if line.startswith("Missions:"):
                current_section = "missions"
                continue
            elif line.startswith("Vendor Caches:"):
                current_section = "vendor"
                continue
            elif line.startswith("Talent Schematics:"):
                current_section = "talent_schematics"
                continue
            elif line.startswith("Attribute Schematics:"):
                current_section = "attribute_schematics"
                continue
            elif line.startswith("Date:"):
                date_from_data = line.replace("Date:", "").strip()
                continue
            elif line.startswith("Rotation:"):
                continue
            elif line.startswith("Last updated:"):
                raw = line.replace("Last updated:", "").strip()
                # 数据源为欧洲中部时间（自动处理夏令时/冬令时），转换为东八区
                last_updated = self._to_utc8(raw, "Europe/Paris", "%Y-%m-%d %H:%M")
                continue
            elif line.startswith("Source:"):
                source = line.replace("Source:", "").strip()
                continue

            if current_section == "missions" and line.startswith("- "):
                parts = line[2:].split(": ", 1)
                if len(parts) == 2:
                    mission_en, loot_en = parts
                    missions.append({
                        "name": self._translate_mission(mission_en.strip()),
                        "loot": self._translate_loot(loot_en.strip()),
                        "icon": self._translate_loot(loot_en.strip()),
                    })
            elif current_section == "vendor" and line.startswith("- "):
                key, val = self._parse_vendor_cache(line)
                if key and val:
                    # 数据源用复数（MMRs / Rifles / Gloves），逐个候选尝试翻译，命中即用
                    if key == "Weapons":
                        candidates = [val, val.rstrip('s')]
                    elif key == "Gear":
                        base = val.replace(" Pieces", "").strip()
                        candidates = [base, base.rstrip('s')]
                    else:
                        candidates = [val]

                    translated = candidates[0]
                    for cand in candidates:
                        if not cand:
                            continue
                        hit = self._translate_loot(cand)
                        if hit != cand:        # 命中翻译表
                            translated = hit
                            break
                    lootboxes.append({
                        "type": translated,
                        "icon": translated,
                        "icon_url": "",
                    })
            elif current_section in ("talent_schematics", "attribute_schematics") and line.startswith("- "):
                schematic_en = line[2:].strip()
                if schematic_en:
                    schematic_zh = self._translate_loot(schematic_en)
                    lootboxes.append({
                        "type": schematic_zh,
                        "icon": schematic_zh,
                        "icon_url": schematic_icon_urls[current_section],
                    })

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
        template = self.templates.get("daily_rotation")
        if not template:
            yield event.plain_result("轮换模板未加载")
            return
        html = template.render(**data)

        options = {"type": "png", "full_page": True, "scale": "css", "omit_background": True}
        try:
            img_url = await self.html_render(html, {}, options=options)
        except Exception as e:
            logger.error(f"图片渲染失败: {e}")
            yield event.plain_result("生成图片失败，请稍后重试")
            return

        # ---------- 5. 决定是否缓存 ----------
        if date_from_data == today_str:
            # 数据是今天的，写入缓存
            if await self._save_image_cache(img_url, cache_file, cache_date_file, today_str, "恶化任务图片"):
                try:
                    cache_ver_file.write_text(cache_version, encoding="utf-8")
                except OSError as e:
                    logger.warning(f"写入恶化缓存版本失败: {e}")
                yield event.image_result(str(cache_file))
            else:
                yield event.image_result(img_url)
        else:
            # 数据不是今天的，不缓存，直接返回远端图片
            logger.info(f"数据日期 {date_from_data} 未更新 {today_str}")
            yield event.image_result(img_url)

    
    @filter.command("每日掉落")
    async def daily_global_loot(self, event: AstrMessageEvent):
        """获取每日全局目标掉落长图（缓存策略同 /恶化）"""
        cache_file, cache_date_file = self._get_daily_cache_paths("global_target_loot")
        use_cache, today_str = self._check_daily_cache(cache_file, cache_date_file)

        # ---------- 1. 判断是否使用缓存 ----------
        if use_cache:
            logger.info("使用缓存的每日掉落图片")
            yield event.image_result(str(cache_file))
            return
        logger.info("每日掉落缓存未命中，重新获取数据")

        # ---------- 2. 获取远程数据 ----------
        url = "https://prototrack.gg/target-loot/global-target-loot-current.txt"
        try:
            async with self.session.get(url, timeout=15) as resp:
                if resp.status != 200:
                    yield event.plain_result(f"获取数据失败，状态码：{resp.status}")
                    return
                text = await resp.text()
        except Exception as e:
            logger.error(f"请求异常：{e}")
            yield event.plain_result("网络错误，请稍后重试")
            return

        # ---------- 3. 解析与渲染 ----------
        ctx = self.parse_global_target_loot(text)
        if not ctx.get("regions"):
            yield event.plain_result("未能解析到有效数据，请检查数据源")
            return

        template = self.templates.get("global_target_loot")
        if not template:
            yield event.plain_result("每日掉落模板未加载")
            return
        html = template.render(**ctx)

        options = {"type": "png", "full_page": True, "scale": "css", "omit_background": True}
        try:
            img_url = await self.html_render(html, {}, options=options)
        except Exception as e:
            logger.error(f"图片渲染失败: {e}")
            yield event.plain_result("生成图片失败，请稍后重试")
            return

        # ---------- 4. 决定是否缓存 ----------
        date_from_data = ctx.get("date")
        if date_from_data == today_str:
            if await self._save_image_cache(img_url, cache_file, cache_date_file, today_str, "每日掉落图片"):
                yield event.image_result(str(cache_file))
            else:
                yield event.image_result(img_url)
        else:
            logger.info(f"数据日期 {date_from_data} 未更新 {today_str}")
            yield event.image_result(img_url)

    # ==================== 全局目标掉落解析 ====================
    _GLOBAL_LOOT_REGION_ZH = {
        "Washington, D.C.": "华盛顿特区",
        "New York": "纽约",
        "Brooklyn": "布鲁克林",
        "Central Park": "中央公园",
    }
    _GLOBAL_LOOT_SECTION_GROUP = {
        "Strongholds": "Missions",
        "Missions": "Missions",
        "Main Missions": "Missions",
        "Off-site Main Missions": "Missions",
        "Replayable World Missions": "Missions",
    }
    _GLOBAL_LOOT_SECTION_ZH = {
        "Missions": "任务",
        "Districts": "区域",
        "Dark Zones": "暗区",
    }
    _GLOBAL_LOOT_NOTE_ZH = {
        "Central Park area: player-selected loot. The main mission rotates daily.":
            "中央公园区域：玩家自选掉落，主线任务每日轮换。",
    }
    _ZERO_WIDTH_RE = re.compile(r'[\u200b-\u200d\u2060\ufeff]')

    @classmethod
    def _normalize_target_name(cls, name):
        """目标掉落/任务名称归一化：去零宽字符、弯引号转 ASCII、压缩空白、小写、去末尾句点"""
        s = cls._ZERO_WIDTH_RE.sub('', str(name or ''))
        s = s.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
        s = re.sub(r'\s+', ' ', s).strip().lower()
        return s.rstrip('. ').strip()

    @classmethod
    def _target_name_candidates(cls, name):
        """生成用于匹配的候选规范化名称（原形 → 去 pieces → 单数）"""
        norm = cls._normalize_target_name(name)
        candidates = []
        for cand in (
            norm,
            norm[:-len(' pieces')].strip() if norm.endswith(' pieces') else '',
            norm[:-1].strip() if norm.endswith('s') and not norm.endswith('ss') else '',
        ):
            if cand and cand not in candidates:
                candidates.append(cand)
        return candidates

    @classmethod
    def _normalized_name_map(cls, mapping):
        """把 name_en -> name_zh 映射转成 规范化 name_en -> name_zh"""
        result = {}
        for key, value in (mapping or {}).items():
            if not key or not value:
                continue
            norm = cls._normalize_target_name(key)
            if norm and norm not in result:
                result[norm] = value
        return result

    def _lookup_name_zh(self, name, *name_maps):
        """在若干规范化映射中查找中文译名；未命中返回 None"""
        for cand in self._target_name_candidates(name):
            for name_map in name_maps:
                value = name_map.get(cand)
                if value:
                    return value
        return None

    def _translate_global_loot(self, name, equipment_map, weapon_map, translations_map):
        """掉落翻译：equipment_group / weapon 优先，translations 兜底，最后保留原名"""
        found = self._lookup_name_zh(name, equipment_map, weapon_map)
        if found:
            return found
        found = self._lookup_name_zh(name, translations_map)
        return found or name

    def _translate_global_mission(self, name, activity_map, translations_map):
        """地点/任务翻译：activity 优先，translations 兜底，最后保留原名"""
        found = self._lookup_name_zh(name, activity_map)
        if found:
            return found
        found = self._lookup_name_zh(name, translations_map)
        return found or name

    @classmethod
    def _split_global_loot_item(cls, raw_item, loot_lookup):
        """拆分条目为 (地点英文名, 掉落英文名, 是否推荐)"""
        recommended = '⭐' in raw_item
        item = raw_item.replace('⭐', '').strip()
        match = re.match(r'^(.*)\(([^()]+)\)\s*:\s*(.+)$', item)
        if match:
            return match.group(1).strip(), match.group(3).strip(), recommended
        parts = item.split(': ')
        if len(parts) > 1:
            for idx in range(len(parts) - 1, 0, -1):
                loot_candidate = ': '.join(parts[idx:]).strip()
                if loot_lookup(loot_candidate) is not None:
                    return ': '.join(parts[:idx]).strip(), loot_candidate, recommended
            return parts[0].strip(), ': '.join(parts[1:]).strip(), recommended
        return item, '', recommended

    def _format_global_last_updated(self, raw):
        """把数据源的 UTC 时间转换为东八区显示，失败时保留原文"""
        return self._to_utc8(raw, "UTC", "%Y-%m-%d %H:%M UTC")

    def parse_global_target_loot(self, raw_text):
        """解析 ProtoTrack 每日全局目标掉落文本，返回模板上下文

        仅保留四个区域（华盛顿特区 / 纽约 / 布鲁克林 / 中央公园），
        开头的 Legendaries & CPs 汇总区跳过；⭐ 行标记 recommended=True。
        """
        equipment_map = self._normalized_name_map(self.equipment_group_cache)
        weapon_map = self._normalized_name_map(self.weapon_name_cache)
        translations_map = self._normalized_name_map(self.translations_cache)
        activity_map = self._normalized_name_map(self.activity_cache)

        def loot_lookup(name):
            return (self._lookup_name_zh(name, equipment_map, weapon_map)
                    or self._lookup_name_zh(name, translations_map))

        context = {
            "date": "",
            "revision": "",
            "maps": "",
            "last_updated": "",
            "source": "",
            "regions": [],
        }
        current_region = None
        current_section = None

        for raw_line in str(raw_text or '').lstrip('\ufeff').splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith('===') and line.endswith('==='):
                region_key = line.strip('= ').strip()
                if region_key in self._GLOBAL_LOOT_REGION_ZH:
                    region_zh = (self._lookup_name_zh(region_key, translations_map)
                                 or self._GLOBAL_LOOT_REGION_ZH[region_key])
                    current_region = {
                        "name_zh": region_zh,
                        "name_en": region_key,
                        "note": "",
                        "sections": [],
                    }
                    context["regions"].append(current_region)
                    current_section = None
                else:
                    # Legendaries & CPs 等非区域分区不展示
                    current_region = None
                    current_section = None
                continue

            meta_match = re.match(r'^(Date|Revision|Maps|Last updated|Source):\s*(.+)$', line)
            if meta_match:
                key, value = meta_match.group(1), meta_match.group(2).strip()
                if key == "Date":
                    context["date"] = value
                elif key == "Revision":
                    context["revision"] = value
                elif key == "Maps":
                    context["maps"] = value
                elif key == "Last updated":
                    context["last_updated"] = self._format_global_last_updated(value)
                elif key == "Source":
                    context["source"] = value
                continue
            if line.startswith('⭐'):
                continue
            if current_region is None:
                continue

            if line.startswith('- '):
                if current_section is None:
                    continue
                location_en, loot_en, recommended = self._split_global_loot_item(line[2:].strip(), loot_lookup)
                loot_zh = self._translate_global_loot(loot_en, equipment_map, weapon_map, translations_map)
                current_section["items"].append({
                    "location": self._translate_global_mission(location_en, activity_map, translations_map),
                    "location_en": location_en,
                    "loot": loot_zh,
                    "loot_en": loot_en,
                    "icon": loot_zh,
                    "recommended": recommended,
                })
            elif line.endswith(':'):
                raw_section_key = line[:-1].strip()
                section_key = self._GLOBAL_LOOT_SECTION_GROUP.get(raw_section_key, raw_section_key)
                current_section = next(
                    (sec for sec in current_region["sections"] if sec["name_en"] == section_key),
                    None,
                )
                if current_section is None:
                    section_zh = (self._GLOBAL_LOOT_SECTION_ZH.get(section_key)
                                  or self._lookup_name_zh(section_key, translations_map)
                                  or section_key)
                    current_section = {"name_zh": section_zh, "name_en": section_key, "items": []}
                    current_region["sections"].append(current_section)
            else:
                current_region["note"] = self._GLOBAL_LOOT_NOTE_ZH.get(line, line)

        return context

    async def terminate(self):
    
        if hasattr(self, 'session'):
            await self.session.close()
