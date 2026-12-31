"""每日全局目标掉落文本解析（Phase 2 抽取，行为保持与 main.py 原逻辑一致）。"""
import re

if __package__:
    from .td2_config import (
        GLOBAL_LOOT_CP_SUFFIX_FORMAT,
        GLOBAL_LOOT_LEGENDARY_FILTER_KEYWORDS,
        GLOBAL_LOOT_LEGENDARY_GROUP_EN,
        GLOBAL_LOOT_LEGENDARY_GROUP_ZH,
        GLOBAL_LOOT_LEGENDARY_SECTION_MAP,
        GLOBAL_LOOT_NOTE_ZH,
        GLOBAL_LOOT_REGION_FILTER_ALIASES,
        GLOBAL_LOOT_REGION_SLUGS,
        GLOBAL_LOOT_REGION_ZH,
        GLOBAL_LOOT_SECTION_GROUP,
        GLOBAL_LOOT_SECTION_ZH,
        SCHEMATIC_ICON_URLS,
    )
    from .td2_utils import to_utc8
else:
    from td2_config import (
        GLOBAL_LOOT_CP_SUFFIX_FORMAT,
        GLOBAL_LOOT_LEGENDARY_FILTER_KEYWORDS,
        GLOBAL_LOOT_LEGENDARY_GROUP_EN,
        GLOBAL_LOOT_LEGENDARY_GROUP_ZH,
        GLOBAL_LOOT_LEGENDARY_SECTION_MAP,
        GLOBAL_LOOT_NOTE_ZH,
        GLOBAL_LOOT_REGION_FILTER_ALIASES,
        GLOBAL_LOOT_REGION_SLUGS,
        GLOBAL_LOOT_REGION_ZH,
        GLOBAL_LOOT_SECTION_GROUP,
        GLOBAL_LOOT_SECTION_ZH,
        SCHEMATIC_ICON_URLS,
    )
    from td2_utils import to_utc8

_ZERO_WIDTH_RE = re.compile(r'[\u200b-\u200d\u2060\ufeff]')
_CP_COUNT_RE = re.compile(r'\(\s*(\d+)\s*CPs?\s*\)', re.IGNORECASE)


def extract_global_loot_filter_keyword(event):
    text = str(getattr(event, "message_str", "") or "").strip()
    match = re.search(r'(?:每日掉落|地皮)(?:\s+(.+))?$', text)
    if not match:
        return ""
    return (match.group(1) or "").strip()


def normalize_region_keyword(keyword):
    return re.sub(r'[\s,，.。:：]+', '', str(keyword or '').strip().lower())


def resolve_global_loot_region(keyword):
    normalized = normalize_region_keyword(keyword)
    if not normalized:
        return None, None
    for alias, region_en in GLOBAL_LOOT_REGION_FILTER_ALIASES.items():
        if normalize_region_keyword(alias) == normalized:
            return region_en, GLOBAL_LOOT_REGION_ZH.get(region_en, region_en)
    for region_en, region_zh in GLOBAL_LOOT_REGION_ZH.items():
        if normalized in (
            normalize_region_keyword(region_en),
            normalize_region_keyword(region_zh),
        ):
            return region_en, region_zh
    return None, None


def is_legendary_loot_filter(keyword):
    """判断筛选词是否为“传奇”筛选（兼容大小写 legendary）。"""
    normalized = normalize_region_keyword(keyword)
    if not normalized:
        return False
    return any(normalize_region_keyword(item) == normalized
               for item in GLOBAL_LOOT_LEGENDARY_FILTER_KEYWORDS)


def extract_cp_count(raw_item):
    """从条目文本中提取控制点数量，如 (3 CPs) -> 3；没有则返回 None。"""
    match = _CP_COUNT_RE.search(str(raw_item or ''))
    return int(match.group(1)) if match else None


def format_cp_location(location, cp_count):
    """把控制点数量追加到地点中文名后，例如 雾谷（3个控制点）。"""
    if not cp_count:
        return location
    return f"{location}{GLOBAL_LOOT_CP_SUFFIX_FORMAT.format(count=cp_count)}"


def region_slug(region_en):
    slug = GLOBAL_LOOT_REGION_SLUGS.get(region_en)
    if slug:
        return slug
    return re.sub(r'[^a-z0-9]+', '_', str(region_en or '').lower()).strip('_') or 'region'


def available_regions_text(regions=None):
    if regions:
        names = [
            str(region.get("name_zh") or region.get("name_en") or "").strip()
            for region in regions
            if isinstance(region, dict)
        ]
        names = [name for name in names if name]
        if names:
            return "、".join(names)
    return "、".join(GLOBAL_LOOT_REGION_ZH.values())


def normalize_target_name(name):
    s = _ZERO_WIDTH_RE.sub('', str(name or ''))
    s = s.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
    s = re.sub(r'\s+', ' ', s).strip().lower()
    return s.rstrip('. ').strip()


def target_name_candidates(name):
    norm = normalize_target_name(name)
    candidates = []
    for cand in (
        norm,
        norm[:-len(' pieces')].strip() if norm.endswith(' pieces') else '',
        norm[:-1].strip() if norm.endswith('s') and not norm.endswith('ss') else '',
    ):
        if cand and cand not in candidates:
            candidates.append(cand)
    return candidates


def normalized_name_map(mapping):
    """把 name_en -> name_zh 映射转成候选名 -> name_zh。

    除原形外同时索引去 pieces / 单数候选，使数据源单复数与数据库不一致时仍能命中
    （例如 feed 的 "Alps Summit Armament" 与数据库的 "Alps Summit Armaments"）。
    同一候选只保留先出现的译名，保持原有确定性。
    """
    result = {}
    for key, value in (mapping or {}).items():
        if not key or not value:
            continue
        for cand in target_name_candidates(key):
            if cand and cand not in result:
                result[cand] = value
    return result


def lookup_name_zh(name, *name_maps):
    for cand in target_name_candidates(name):
        for name_map in name_maps:
            value = name_map.get(cand)
            if value:
                return value
    return None


def translate_global_loot(name, equipment_map, weapon_map, translations_map):
    found = lookup_name_zh(name, equipment_map, weapon_map)
    if found:
        return found
    found = lookup_name_zh(name, translations_map)
    return found or name


def translate_global_mission(name, activity_map, translations_map):
    found = lookup_name_zh(name, activity_map)
    if found:
        return found
    found = lookup_name_zh(name, translations_map)
    return found or name


def split_global_loot_item(raw_item, loot_lookup):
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


def parse_global_target_loot(raw_text, *, equipment_group_cache, weapon_name_cache,
                             translations_cache, activity_cache):
    """解析 ProtoTrack 每日全局目标掉落文本。

    `regions` 仅包含四个常规区域；`Legendaries & CPs` 汇总区单独解析到
    `legendary`，其中 Legendary Strongholds 与 Legendary Missions 合并为
    “传奇任务”，White Tusk 分组显示为“白牙区域”，控制点数量追加中文后缀。
    """
    equipment_map = normalized_name_map(equipment_group_cache)
    weapon_map = normalized_name_map(weapon_name_cache)
    translations_map = normalized_name_map(translations_cache)
    activity_map = normalized_name_map(activity_cache)

    def loot_lookup(name):
        return (lookup_name_zh(name, equipment_map, weapon_map)
                or lookup_name_zh(name, translations_map))

    context = {
        "date": "",
        "revision": "",
        "maps": "",
        "last_updated": "",
        "source": "",
        "regions": [],
        "legendary": None,
    }
    current_region = None
    current_section = None
    in_legendary = False

    for raw_line in str(raw_text or '').lstrip('\ufeff').splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith('===') and line.endswith('==='):
            region_key = line.strip('= ').strip()
            if region_key in GLOBAL_LOOT_REGION_ZH:
                region_zh = (lookup_name_zh(region_key, translations_map)
                             or GLOBAL_LOOT_REGION_ZH[region_key])
                current_region = {
                    "name_zh": region_zh,
                    "name_en": region_key,
                    "note": "",
                    "sections": [],
                }
                context["regions"].append(current_region)
                in_legendary = False
                current_section = None
            elif region_key == GLOBAL_LOOT_LEGENDARY_GROUP_EN:
                current_region = {
                    "name_zh": GLOBAL_LOOT_LEGENDARY_GROUP_ZH,
                    "name_en": region_key,
                    "note": "",
                    "sections": [],
                }
                context["legendary"] = current_region
                in_legendary = True
                current_section = None
            else:
                current_region = None
                current_section = None
                in_legendary = False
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
                context["last_updated"] = to_utc8(value, "UTC", "%Y-%m-%d %H:%M UTC")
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
            raw_item = line[2:].strip()
            location_en, loot_en, recommended = split_global_loot_item(raw_item, loot_lookup)
            loot_zh = translate_global_loot(loot_en, equipment_map, weapon_map, translations_map)
            location_zh = translate_global_mission(location_en, activity_map, translations_map)
            item = {
                "location": location_zh,
                "location_en": location_en,
                "loot": loot_zh,
                "loot_en": loot_en,
                "icon": loot_zh,
                "recommended": recommended,
            }
            if in_legendary:
                cp_count = extract_cp_count(raw_item)
                if cp_count:
                    item["location"] = format_cp_location(location_zh, cp_count)
                    item["cp_count"] = cp_count
            current_section["items"].append(item)
        elif line.endswith(':'):
            raw_section_key = line[:-1].strip()
            section_zh = None
            if in_legendary:
                section_info = GLOBAL_LOOT_LEGENDARY_SECTION_MAP.get(raw_section_key)
                if section_info:
                    section_key = section_info["name_en"]
                    section_zh = section_info["name_zh"]
                else:
                    section_key = raw_section_key
            else:
                section_key = GLOBAL_LOOT_SECTION_GROUP.get(raw_section_key, raw_section_key)
            current_section = next(
                (sec for sec in current_region["sections"] if sec["name_en"] == section_key),
                None,
            )
            if current_section is None:
                if section_zh is None:
                    section_zh = (GLOBAL_LOOT_SECTION_ZH.get(section_key)
                                  or lookup_name_zh(section_key, translations_map)
                                  or section_key)
                current_section = {"name_zh": section_zh, "name_en": section_key, "items": []}
                current_region["sections"].append(current_section)
        else:
            current_region["note"] = GLOBAL_LOOT_NOTE_ZH.get(line, line)

    return context


def parse_daily_rotation(raw_text, *, translate_mission, translate_loot, parse_vendor_cache):
    """解析 ProtoTrack 每日轮换文本，返回 (missions, lootboxes, date, last_updated, source)。"""
    lines = raw_text.splitlines()
    missions = []
    lootboxes = []
    current_section = None
    last_updated = None
    source = None
    date_from_data = None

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
            last_updated = to_utc8(raw, "Europe/Paris", "%Y-%m-%d %H:%M")
            continue
        elif line.startswith("Source:"):
            source = line.replace("Source:", "").strip()
            continue

        if current_section == "missions" and line.startswith("- "):
            parts = line[2:].split(": ", 1)
            if len(parts) == 2:
                mission_en, loot_en = parts
                missions.append({
                    "name": translate_mission(mission_en.strip()),
                    "loot": translate_loot(loot_en.strip()),
                    "icon": translate_loot(loot_en.strip()),
                })
        elif current_section == "vendor" and line.startswith("- "):
            key, val = parse_vendor_cache(line)
            if key and val:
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
                    hit = translate_loot(cand)
                    if hit != cand:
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
                schematic_zh = translate_loot(schematic_en)
                lootboxes.append({
                    "type": schematic_zh,
                    "icon": schematic_zh,
                    "icon_url": SCHEMATIC_ICON_URLS[current_section],
                })

    return {
        "missions": missions,
        "lootboxes": lootboxes,
        "date": date_from_data,
        "last_updated": last_updated,
        "source": source,
    }
