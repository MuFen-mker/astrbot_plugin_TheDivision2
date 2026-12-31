"""集中配置与常量（Phase 2 抽取，行为保持与 main.py 原值一致）。"""
from urllib.parse import quote

WEEKLY_VENDORS_URL = "https://raw.githubusercontent.com/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI/refs/heads/main/weekly_vendors.json"
WEEKLY_CACHE_RETRY_SECONDS = 1800
WEEKLY_CACHE_META_FILENAME = "weekly_vendor_meta.json"

TEMPLATE_FILES = {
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

PLATFORM_ALIASES = {
    "uplay": "uplay",
    "ubi": "uplay",
    "xbl": "xbl",
    "xbox": "xbl",
    "psn": "psn",
    "ps": "psn",
}

PLATFORM_GAME_IDS = {
    "uplay": "60859c37-949d-49e2-8fc8-6d8dc40f1a9e",
    "xbl": "902e9524-f2bb-4039-8dc5-a36f7d261987",
    "psn": "8aecdffb-6372-48b6-a684-8085a288069f",
}

PROTOTRACK_GLOBAL_LOOT_URL = "https://prototrack.gg/target-loot/global-target-loot-current.txt"
PROTOTRACK_ROTATION_URL = "https://prototrack.gg/target-loot/target-loot-current.txt"
SCHEMATIC_ICON_URLS = {
    "talent_schematics": "https://fastly.jsdelivr.net/gh/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI@main/assets/other/" + quote("天赋示意图") + ".png",
    "attribute_schematics": "https://fastly.jsdelivr.net/gh/MuFen-mker/astrbot_plugin_TheDivision2_DataAPI@main/assets/other/" + quote("词条示意图") + ".png",
}

PNG_RENDER_OPTIONS = {
    "type": "png",
    "full_page": True,
    "scale": "css",
    "omit_background": True,
}
WEEKLY_RENDER_OPTIONS = {
    "type": "jpeg",
    "quality": 75,
    "device_scale_factor": 1,
}

API_TIMEOUT = 10
FEED_TIMEOUT = 15
IMAGE_DOWNLOAD_TIMEOUT = 15
WEEKLY_JSON_TIMEOUT = 10

DAILY_CACHE_VERSIONS = {
    "daily_rotation": "2",
}
DAILY_CACHE_DEFAULT_VERSION = "1"

GLOBAL_LOOT_REGION_ZH = {
    "Washington, D.C.": "华盛顿特区",
    "New York": "纽约",
    "Brooklyn": "布鲁克林",
    "Central Park": "中央公园",
}
GLOBAL_LOOT_REGION_SLUGS = {
    "Washington, D.C.": "washington_dc",
    "New York": "new_york",
    "Brooklyn": "brooklyn",
    "Central Park": "central_park",
}
GLOBAL_LOOT_REGION_FILTER_ALIASES = {
    "华盛顿": "Washington, D.C.",
    "华盛顿特区": "Washington, D.C.",
    "华盛顿dc": "Washington, D.C.",
    "washington": "Washington, D.C.",
    "washington dc": "Washington, D.C.",
    "washington, d.c.": "Washington, D.C.",
    "washingtondc": "Washington, D.C.",
    "纽约": "New York",
    "new york": "New York",
    "newyork": "New York",
    "布鲁克林": "Brooklyn",
    "brooklyn": "Brooklyn",
    "中央公园": "Central Park",
    "central park": "Central Park",
    "centralpark": "Central Park",
}
GLOBAL_LOOT_SECTION_GROUP = {
    "Strongholds": "Missions",
    "Missions": "Missions",
    "Main Missions": "Missions",
    "Off-site Main Missions": "Missions",
    "Replayable World Missions": "Missions",
}
GLOBAL_LOOT_SECTION_ZH = {
    "Missions": "任务",
    "Districts": "区域",
    "Dark Zones": "暗区",
}
GLOBAL_LOOT_NOTE_ZH = {
    "Central Park area: player-selected loot. The main mission rotates daily.":
        "中央公园区域：玩家自选掉落，主线任务每日轮换。",
}

GLOBAL_LOOT_LEGENDARY_CACHE_NAME = "global_target_loot_legendary"
GLOBAL_LOOT_LEGENDARY_FILTER_KEYWORDS = {"传奇", "legendary"}
GLOBAL_LOOT_LEGENDARY_GROUP_EN = "Legendaries & CPs"
GLOBAL_LOOT_LEGENDARY_GROUP_ZH = "传奇"
GLOBAL_LOOT_LEGENDARY_SECTION_MAP = {
    "Legendary Strongholds": {"name_zh": "传奇任务", "name_en": "Legendary Missions"},
    "Legendary Main Missions": {"name_zh": "传奇任务", "name_en": "Legendary Missions"},
    "Legendary Missions": {"name_zh": "传奇任务", "name_en": "Legendary Missions"},
    "White Tusk control points (Legendary Open World)": {"name_zh": "白牙区域", "name_en": "White Tusk Districts"},
    "White Tusk Districts": {"name_zh": "白牙区域", "name_en": "White Tusk Districts"},
}
GLOBAL_LOOT_CP_SUFFIX_FORMAT = "（{count}个控制点）"
