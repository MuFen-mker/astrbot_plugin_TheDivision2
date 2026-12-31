"""玩家统计辅助（Phase 2 抽取，行为保持与 main.py 原逻辑一致）。"""


def weapon_family_kills(stats_obj, family, parse_number):
    """读取指定武器家族的击杀数。

    兼容两种 stats 结构：直接值 weaponFamilyKills.weaponFamily.<family>，
    以及按 npcFaction 拆分的 weaponFactionKills.weaponFamily.<family>.npcFaction.*。
    直接值存在时优先，避免重复计数。
    """
    if not isinstance(stats_obj, dict):
        return 0
    direct = stats_obj.get(f"weaponFamilyKills.weaponFamily.{family}")
    if isinstance(direct, dict) and direct.get("value") is not None:
        return int(parse_number(direct.get("value")))
    for prefix in (
        f"weaponFactionKills.weaponFamily.{family}.npcFaction.",
        f"weaponFamilyKills.weaponFamily.{family}.npcFaction.",
    ):
        total = 0.0
        matched = False
        for key, value in stats_obj.items():
            if isinstance(key, str) and key.startswith(prefix) and isinstance(value, dict):
                total += parse_number(value.get("value"))
                matched = True
        if matched:
            return int(total)
    return 0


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

def build_player_info_data(player_data, *, player_name, uid, platform, user_id_for_avatar,
                           parse_number, logger=None, api_base_url=""):
    """从 ubi-go stats 提取玩家卡片模板上下文（与 main.py 原实现逐字段一致）。"""
    # 头像
    avatar_url = f"https://ubisoft-avatars.akamaized.net/{user_id_for_avatar}/default_146_146.png"
    if logger is not None:
        logger.info(f"avatar_url type: {type(avatar_url)}, value: {avatar_url}")
    # 游戏时长
    playtime_seconds = int(parse_number(player_data.get("Playtime", {}).get("value")))
    gametime = round(playtime_seconds / 3600, 1) if playtime_seconds else 0
    # 功勋
    CurrComm = player_data.get("LatestCommendationScore", {}).get("value", "0")
    # 物品拾取数量
    ItemsLooted = player_data.get("SumItemsLooted", {}).get("value", "0")
    # 玩家击杀
    PvpKills = int(parse_number(player_data.get("SumPvpKills", {}).get("value")) + parse_number(player_data.get("numberOfRoguePlayerKills", {}).get("value")))
    # NPC击杀
    NpcKills = int(parse_number(player_data.get("SumNpcKills", {}).get("value")))
    # 技能击杀
    SkillKills = player_data.get("SumSkillKills", {}).get("value", "0")
    # 爆头数量
    Headshots = int(parse_number(player_data.get("SumHeadShots", {}).get("value")))
    # E点数
    ECreditBalance = int(parse_number(player_data.get("LatestWalletBalanceSplit.currencyName.E-Credits", {}).get("value")))
    # PVE经验
    PveXP = player_data.get("TotalXpOw", {}).get("value", "0")
    # 具名击杀
    NamedKills = player_data.get("specialRoleKills.npcSpecialRole.named", {}).get("value", "0")
    # 鬣狗击杀
    HyenaKills = int(parse_number(player_data.get("factionDarkZoneKills.npcFaction.Blackbloc", {}).get("value")) + parse_number(player_data.get("factionKills.npcFaction.Blackbloc", {}).get("value")))
    # 流亡者击杀
    OutCastsKills = int(parse_number(player_data.get("factionDarkZoneKills.npcFaction.Cultists", {}).get("value")) + parse_number(player_data.get("factionKills.npcFaction.Cultists", {}).get("value")))
    # 真实之子击杀
    TrueSonsKills = int(parse_number(player_data.get("factionDarkZoneKills.npcFaction.Militia", {}).get("value")) + parse_number(player_data.get("factionKills.npcFaction.Militia", {}).get("value")))
    # 黯牙击杀
    BlackTuskKills = int(parse_number(player_data.get("factionKills.npcFaction.Endgame", {}).get("value")))
    # 暗区时长
    dzplaytime_seconds = int(parse_number(player_data.get("TotalPlaytimeDarkzone", {}).get("value")))
    dzPlaytime = round(dzplaytime_seconds / 3600, 1) if dzplaytime_seconds else 0
    # 暗区经验
    DzXp = player_data.get("TotalXpDz", {}).get("value", "0")
    # 冲突战等级
    conflict_span = player_data.get("LatestLevel.rankType.OrganizedPvpXP", {}).get("value", "0")
    # 叛变击杀
    RoguesKilled = player_data.get("numberOfRoguePlayerKills", {}).get("value", "0")
    # 叛变时长
    RogueTimePlayed_seconds = player_data.get("TotalPlaytimeRogue", {}).get("value", 0)
    RogueTimePlayed = format_duration(RogueTimePlayed_seconds)
    # 最长叛变时间
    RogueLongestTimePlayed_seconds = player_data.get("MaxRogueTime", {}).get("value", 0)
    RogueLongestTimePlayed = format_duration(RogueLongestTimePlayed_seconds)
    # 流血击杀
    BleedingKills = player_data.get("bleedingKills", {}).get("value", "0")
    # 燃烧击杀
    BurningKills = player_data.get("burningKills", {}).get("value", "0")
    # 爆头击杀
    HeadshotKills = player_data.get("headshotKills", {}).get("value", "0")
    # 冲锋枪击杀
    SMGKills = weapon_family_kills(player_data, "SubMachinegun", parse_number)
    # 霰弹枪击杀
    ShotgunKills = weapon_family_kills(player_data, "Shotgun", parse_number)
    # 架设武器击杀（ubi-go 当前无 Rifle 家族字段，使用 MountedWeapon）
    RifleKills = weapon_family_kills(player_data, "MountedWeapon", parse_number)
    # 手枪击杀
    PistolKills = weapon_family_kills(player_data, "Pistol", parse_number)
    # 总命中数
    hit = int(parse_number(player_data.get("SumHits", {}).get("value")))
    # 身体命中数
    bodyHit = hit - Headshots
    # 头部命中率（防除零）
    HeadHitRate = f"{Headshots/hit*100:.1f}%" if hit > 0 else "0.0%"
    # 爆头和身体命中比（防除零）
    if Headshots > 0:
        ratio = bodyHit / Headshots
        ratio_str = f"{int(ratio)}" if ratio.is_integer() else f"{ratio:.1f}"
        HeadshotToBodyshotRatio = f"{ratio_str}次身体:1次头部"
    else:
        HeadshotToBodyshotRatio = "0次身体:1次头部"
    # 每小时击杀数（防除零）
    KillRatePerHour = int(NpcKills / gametime) if gametime > 0 else 0
    # 每小时爆头命中数（防除零）
    HourlyHeadcountHits = int(Headshots / gametime) if gametime > 0 else 0
    # 每小时身体命中数（防除零）
    HourlyBodyHits = int(bodyHit / gametime) if gametime > 0 else 0
    # 当日击杀数
    DailyKills = player_data.get("npckillsperiodic", {}).get("value", "0")
    # 当日爆头数
    DailyHeadcount = player_data.get("DailySumHeadShots", {}).get("value", "0")
    # 华盛顿大酒店
    mm01_grandhyatt = player_data.get("MissionCompleted.missionName.mm01_grandhyatt.missionState.Completed", {}).get("value", 0)
    # 林肯纪念堂
    mm02_lincolnmemorial = player_data.get("MissionCompleted.missionName.mm02_lincolnmemorial.missionState.Completed", {}).get("value", 0)
    # 杰斐逊贸易中心
    mm03_ronaldreagan = player_data.get("MissionCompleted.missionName.mm03_ronaldreagan.missionState.Completed", {}).get("value", 0)
    # 银行总部
    mm04_worldbank = player_data.get("MissionCompleted.missionName.mm04_worldbank.missionState.Completed", {}).get("value", 0)
    # 联邦急难地下碉堡
    mm05_coldwarbunker = player_data.get("MissionCompleted.missionName.mm05_coldwarbunker.missionState.Completed", {}).get("value", 0)
    # 疾管局总部
    mm06_redcross = player_data.get("MissionCompleted.missionName.mm06_redcross.missionState.Completed", {}).get("value", 0)
    # 美国历史博物馆
    mm07_americanhistory = player_data.get("MissionCompleted.missionName.mm07_americanhistory.missionState.Completed", {}).get("value", 0)
    # 杰斐逊广场
    mm08_lenfantplaza = player_data.get("MissionCompleted.missionName.mm08_lenfantplaza.missionState.Completed", {}).get("value", 0)
    # 航空航天博物馆
    mm09_airspace = player_data.get("MissionCompleted.missionName.mm09_airspace.missionState.Completed", {}).get("value", 0)
    # 航天局总部
    mm10_nasahq = player_data.get("MissionCompleted.missionName.mm10_nasahq.missionState.Completed", {}).get("value", 0)
    # 观点博物馆
    mm11_newseum = player_data.get("MissionCompleted.missionName.mm11_newseum.missionState.Completed", {}).get("value", 0)
    # 区域联盟体育馆
    mm12_verizoncenter = player_data.get("MissionCompleted.missionName.mm12_verizoncenter.missionState.Completed", {}).get("value", 0)
    # 波托马克活动中心
    mm13_jfkcenter = player_data.get("MissionCompleted.missionName.mm13_jfkcenter.missionState.Completed", {}).get("value", 0)
    # 罗斯福岛
    mm14_roosevelt = player_data.get("MissionCompleted.missionName.mm14_roosevelt.missionState.Completed", {}).get("value", 0)
    # 国会大厦
    mm15_capitol = player_data.get("MissionCompleted.missionName.mm15_capitol.missionState.Completed", {}).get("value", 0)
    # 潮汐之潭
    mm16_tidalbasin = player_data.get("MissionCompleted.missionName.mm16_tidalbasin.missionState.Completed", {}).get("value", 0)
    # H5炼油厂
    mm40_unitedmetroenergy = player_data.get("MissionCompleted.missionName.mm40_unitedmetroenergy.missionState.Completed", {}).get("value", 0)
    # 艺术博物馆
    mm41_brooklynmuseum = player_data.get("MissionCompleted.missionName.mm41_brooklynmuseum.missionState.Completed", {}).get("value", 0)
    # 陆军码头
    mm42_armyterminal = player_data.get("MissionCompleted.missionName.mm42_armyterminal.missionState.Completed", {}).get("value", 0)
    # 悬赏
    SumBountyMissionsCompleted = player_data.get("SumBountyMissionsCompleted.missionState.Completed", {}).get("value", 0)
    # 呼叫支援
    MatchmakeCallForBackup = player_data.get("MatchmakeCallForBackup.matchmakingActivity.call for backup", {}).get("value", 0)
    # 计划
    CountProjectsCompleted = player_data.get("CountProjectsCompleted.projectStatus.Completed", {}).get("value", 0)

    if logger is not None:
        logger.info(f"数据字典已生成，数据来源：UBI-GO URL:{api_base_url}")

    # 整理字典
    return {
        "playername": player_name,
        "avatarimg": avatar_url,
        "gametime": gametime,
        "CurrComm": CurrComm,
        "ItemsLooted": ItemsLooted,
        "PvpKills": PvpKills,
        "NpcKills": NpcKills,
        "SkillKills": SkillKills,
        "Headshots": Headshots,
        "ECreditBalance": ECreditBalance,
        "PveXP": PveXP,
        "NamedKills": NamedKills,
        "HyenaKills": HyenaKills,
        "OutCastsKills": OutCastsKills,
        "TrueSonsKills": TrueSonsKills,
        "BlackTuskKills": BlackTuskKills,
        "dzPlaytime": dzPlaytime,
        "DzXp": DzXp,
        "conflict_span": conflict_span,
        "RoguesKilled": RoguesKilled,
        "RogueTimePlayed": RogueTimePlayed,
        "RogueLongestTimePlayed": RogueLongestTimePlayed,
        "BleedingKills": BleedingKills,
        "BurningKills": BurningKills,
        "HeadshotKills": HeadshotKills,
        "SMGKills": SMGKills,
        "ShotgunKills": ShotgunKills,
        "RifleKills": RifleKills,
        "PistolKills": PistolKills,
        "hit": hit,
        "bodyHit": bodyHit,
        "HeadHitRate": HeadHitRate,
        "HeadshotToBodyshotRatio": HeadshotToBodyshotRatio,
        "KillRatePerHour": KillRatePerHour,
        "HourlyHeadcountHits": HourlyHeadcountHits,
        "HourlyBodyHits": HourlyBodyHits,
        "DailyKills": DailyKills,
        "DailyHeadcount": DailyHeadcount,
        "uid": uid,
        "platform": platform,
        "mm01_grandhyatt": mm01_grandhyatt,
        "mm02_lincolnmemorial": mm02_lincolnmemorial,
        "mm03_ronaldreagan": mm03_ronaldreagan,
        "mm04_worldbank": mm04_worldbank,
        "mm05_coldwarbunker": mm05_coldwarbunker,
        "mm06_redcross": mm06_redcross,
        "mm07_americanhistory": mm07_americanhistory,
        "mm08_lenfantplaza": mm08_lenfantplaza,
        "mm09_airspace": mm09_airspace,
        "mm10_nasahq": mm10_nasahq,
        "mm11_newseum": mm11_newseum,
        "mm12_verizoncenter": mm12_verizoncenter,
        "mm13_jfkcenter": mm13_jfkcenter,
        "mm14_roosevelt": mm14_roosevelt,
        "mm15_capitol": mm15_capitol,
        "mm16_tidalbasin": mm16_tidalbasin,
        "mm40_unitedmetroenergy": mm40_unitedmetroenergy,
        "mm41_brooklynmuseum": mm41_brooklynmuseum,
        "mm42_armyterminal": mm42_armyterminal,
        "SumBountyMissionsCompleted": SumBountyMissionsCompleted,
        "MatchmakeCallForBackup": MatchmakeCallForBackup,
        "CountProjectsCompleted": CountProjectsCompleted,
    }
