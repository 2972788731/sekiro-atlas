# -*- coding: utf-8 -*-
"""狼迹 · 只狼 Steam 云存档观测台

一个只读的本地小应用：
- 识别本机 Steam 安装、登录账号与 Steam Cloud 缓存（remotecache.vdf）
- 解析 %APPDATA%\\Sekiro\\<SteamID64>\\S0000.sl2
- 按存档内的事件 flag 统计 Boss 击败情况

运行：python app.py        （启动本地服务并打开浏览器）
      python app.py --scan-only  （只生成 static/data.js，不启动服务）

不会写入、修复或上传任何存档文件。
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import struct
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

if getattr(sys, "frozen", False):
    # PyInstaller 单文件模式：静态资源解包在临时目录 _MEIPASS 下
    APP_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
SEKIRO_APPID = "814380"
STEAM_BASE = 76561197960265728
DEFAULT_PORT = 8765

# ---------------------------------------------------------------------------
# 静态知识：地区 / Boss / 剧情节点
# 结构与 flag 来自 FromSoftSaveManager (iLLiCiTiT) 对只狼 1.06 存档的整理：
# Boss{flagIds, area, name}，flag 坐标解码见 EventFlags.cpp。
# ---------------------------------------------------------------------------

AREAS = [
    # (index, 中文, English)
    (0, "苇名城城邑", "Ashina Outskirts"),
    (1, "苇名城主城", "Ashina Castle"),
    (2, "废弃地牢", "Abandoned Dungeon"),
    (3, "金刚山 仙峰寺", "Senpou Temple, Mt. Kongo"),
    (4, "坠落之谷", "Sunken Valley"),
    (5, "苇名之底", "Ashina Depths"),
    (6, "源之宫", "Fountainhead Palace"),
    (7, "平田宅邸", "Hirata Estate"),
    (8, "苇名城 贮水城区", "Ashina Reservoir"),
]

# (flag ids, area index, 中文名, 英文名, 是否计入 Boss 统计, 备注)
BOSSES = [
    ([9301, 0], 0, "鬼庭形部雅孝", "Gyoubu Oniwa", True, ""),
    ([9313, 0], 0, "怨恨之鬼", "Demon of Hatred", True, ""),
    ([9300, 0], 1, "苇名弦一郎", "Genichiro Ashina", False, "序章剧情必经，非击败计数"),
    ([9303, 9311], 1, "苇名弦一郎 · 巴流", "Genichiro, Way of Tomoe", True, ""),
    ([9308, 0], 1, "巨型忍者 枭", "Great Shinobi - Owl", True, ""),
    ([9315, 0], 1, "柔剑 · 永真", "Emma, the Gentle Blade", True, ""),
    ([9316, 0], 1, "苇名一心", "Isshin Ashina", True, ""),
    ([9305, 0], 3, "屏风猿猴", "Folding Screen Monkeys", True, ""),
    ([9304, 0], 4, "狮子猿", "Guardian Ape", True, ""),
    ([9306, 0], 5, "幻影破戒僧", "Corrupted Monk", True, ""),
    ([9307, 0], 5, "断头狮子猿", "Headless Ape", True, ""),
    ([9309, 0], 6, "宫内破戒僧", "True Corrupted Monk", True, ""),
    ([9310, 9318], 6, "樱龙", "Divine Dragon", True, ""),
    ([9302, 0], 7, "幻影之蝶", "Lady Butterfly", True, ""),
    ([9317, 0], 7, "义父 · 枭", "Owl (Father)", True, ""),
    ([9312, 0], 8, "剑圣 · 苇名一心", "Isshin, the Sword Saint", True, ""),
]

OUTSKIRTS, CASTLE, DUNGEON, SENPOU, SUNKEN, DEPTHS, FOUNTAIN, HIRATA, RESERVOIR = range(9)

# 精英头目 / 迷你 Boss：37 个有独立击败 flag 的精英怪。
# flag 来自 NYA-Core-Assets / Sekiro-Practice-CT 的 Bosses 列表，并已用本机 5 个存档交叉核对
# （例如河原田直盛 11100300 在五个存档均为 1，而山内典膳 11100301 只在推进更远的存档为 1）。
# (flag id, area index, 中文名, English, 是否计入, 备注)
MINIBOSSES = [
    ([11100300], OUTSKIRTS, "武士大将 河原田直盛", "General Naomori Kawarada", True, ""),
    ([11100301], OUTSKIRTS, "武士大将 山内典膳", "General Tenzen Yamauchi", True, ""),
    ([11100310], OUTSKIRTS, "赤鬼 · 城邑", "Chained Ogre (Outskirts)", True, ""),
    ([11100330], OUTSKIRTS, "无首 · 城邑", "Headless (Ako)", True, "掉落 阿攻糖"),
    ([11100480], OUTSKIRTS, "赤备重吉", "Shigekichi of the Red Guard", True, "内府入侵后出现"),
    ([11110440], CASTLE, "火牛", "Blazing Bull", True, ""),
    ([11110620], CASTLE, "赤鬼 · 主城", "Chained Ogre (Ashina Castle)", True, ""),
    ([11110410], CASTLE, "武士大将 松本内藏佑", "General Kuranosuke Matsumoto", True, ""),
    ([11110504], CASTLE, "苇名流 佐濑甚助", "Ashina Elite - Jinsuke Saze", True, ""),
    ([11110511], CASTLE, "苇名流 水尾氏成", "Ashina Elite - Ujinari Mizuo", True, "内府入侵后出现"),
    ([11110316], CASTLE, "孤影众 枪足正长 · 主城", "Lone Shadow Masanaga (Ashina Castle)", True, ""),
    ([11110305], CASTLE, "孤影众 忌手", "Lone Shadow Vilehand", True, ""),
    ([11110660], CASTLE, "无首 · 主城", "Headless (Ungo)", True, "掉落 吽护糖"),
    ([11300200], DUNGEON, "七面武士 · 废弃地牢", "Shichimen Warrior (Abandoned Dungeon)", True, ""),
    ([12000400], SENPOU, "铠甲武士", "Armored Warrior", True, ""),
    ([12000279], SENPOU, "长手百足 仙云", "Long-arm Centipede Sen'un", True, ""),
    ([11700425], SUNKEN, "长手百足 蜈蚣", "Long-arm Centipede Giraffe", True, ""),
    ([11700200], SUNKEN, "蛇眼 白藤", "Snake Eyes Shirafuji", True, ""),
    ([11700201], SUNKEN, "蛇眼 白萩", "Snake Eyes Shirahagi", True, ""),
    ([11700500], SUNKEN, "无首 · 坠落之谷", "Headless (Gokan)", True, "掉落 刚躯糖"),
    ([11700520], SUNKEN, "七面武士 · 坠落之谷", "Shichimen Warrior (Sunken Valley)", True, ""),
    ([11500200], DEPTHS, "雾隐贵人", "Mist Noble", True, ""),
    ([11500490], DEPTHS, "大胃王 德次郎", "Tokujiro the Glutton", True, ""),
    ([11500680], DEPTHS, "无首 · 苇名之底", "Headless (Gachiin)", True, "掉落 月隐糖"),
    ([11500690], DEPTHS, "水生的凛", "O'Rin of the Water", True, ""),
    ([12500570], FOUNTAIN, "樱牛", "Sakura Bull of the Palace", True, ""),
    ([12500406], FOUNTAIN, "淤加美首领 静", "Okami Leader Shizu", True, ""),
    ([12500550], FOUNTAIN, "无首 · 源之宫", "Headless (Yashariku)", True, "掉落 夜叉戮糖"),
    ([12500580], FOUNTAIN, "七面武士 · 源之宫", "Shichimen Warrior (Fountainhead Palace)", True, ""),
    ([11000330], HIRATA, "忍者猎人 弥山院圆真", "Shinobi Hunter Enshin of Misen", True, ""),
    ([11000300], HIRATA, "蚺蛇重藏", "Juzou the Drunkard (Three Years Ago)", True, "平田宅邸 · 三年前"),
    ([11000353], HIRATA, "孤影众 枪足正长 · 平田", "Lone Shadow Masanaga (Hirata Estate)", True, ""),
    ([11000301], HIRATA, "蚺蛇重藏 · 再访", "Juzou the Drunkard (Hirata Estate Revisit)", True, "平田宅邸 · 再访"),
    ([11120450], RESERVOIR, "孤影众 太刀足", "Lone Shadow Longswordsman", True, ""),
    ([11120390], RESERVOIR, "武士大将 山内重则", "Leader Shigenori Yamauchi", False, "序章必经，非战斗计数"),
    ([11120530], RESERVOIR, "苇名七本枪 山内式部利胜", "Seven Ashina Spears - Shikibu Toshikatsu Yamauchi", True, ""),
    ([11120521], RESERVOIR, "苇名七本枪 鬼庭主马雅次", "Seven Ashina Spears - Shume Masaji Oniwa", True, ""),
]

# 连战（Gauntlet of Strength，1.05 更新加入）：4 条路线。
# 前三条以「心中的 X」收尾，踏破后会置位对应最终 Boss 的击败 flag：
#   9345 心中的弦一郎（夺回神子）、9346 心中的义父（修罗）、9347 心中的一心（断绝不死）。
# 第四条「跨越死斗」没有任何奖励，也没有独立可辨认的保存标记，无法从存档判定（cleared = None）。
GAUNTLETS = [
    {
        "id": "divine_heir",
        "name": "夺回神子",
        "nameEn": "Divine Heir",
        "chain": ["鬼庭形部雅孝", "幻影之蝶", "心中的弦一郎"],
        "flagIds": [9345],
        "reward": "秘传·樱舞 · 记忆·心中的弦一郎",
    },
    {
        "id": "shura",
        "name": "修罗",
        "nameEn": "Shura",
        "chain": ["柔剑 永真", "苇名一心", "怨恨之鬼", "心中的义父"],
        "flagIds": [9346],
        "reward": "外装 修罗 · 记忆·心中的义父",
    },
    {
        "id": "severance",
        "name": "断绝不死",
        "nameEn": "Severance",
        "chain": ["狮子猿", "巨型忍者 枭", "宫内破戒僧", "巴流 苇名弦一郎", "心中的一心"],
        "flagIds": [9347],
        "reward": "外装 天狗 · 记忆·心中的一心",
    },
    {
        "id": "mortal_journey",
        "name": "跨越死斗",
        "nameEn": "Mortal Journey",
        "chain": ["全部 17 位首领（含三位心中的强者）"],
        "flagIds": [],
        "reward": "无奖励 · 无法从存档判定通关",
    },
]

# ---------------------------------------------------------------------------
# 统一收集进度：流派招式 / 义手忍具 / 技能 / 佛珠 / 葫芦种子 / 鬼佛
# 数据表来自 FromSoftSaveManager（Items.cpp / SkillTree.cpp / WorldProgress.cpp），
# 顺序与游戏内列表、技能树、流程顺序一致；是否已获得只读解析存档得到。
# ---------------------------------------------------------------------------
# 流派招式：19 个（Items.cpp order 5100–7700）。秘传招式在存档里还会多一个 goods 习得标记，任一在库即算已习得。
COMBAT_ARTS = [
    ([0x13ec], '旋风斩', 'Whirlwind Slash'),
    ([0x1450], '寄鹰斩', 'Nightjar Slash'),
    ([0x14b4], '一字斩', 'Ichimonji'),
    ([0x1518, 0xa3d18], '绝技·龙闪', 'Dragon Flash'),
    ([0x157c], '绝技·苇名十字斩', 'Ashina Cross'),
    ([0x15e0, 0xa4100], '绝技·飞渡浮舟', 'Floating Passage'),
    ([0x1644, 0xa3930], '绝技·不死斩', 'Mortal Draw'),
    ([0x16a8], '仙峰脚', 'Senpou Leaping Kicks'),
    ([0x170c], '叩拜连击拳', 'Praying Strikes'),
    ([0x1770], '绝技·巨型忍者突刺', 'Shadowrush'),
    ([0x17d4, 0xa44e8], '秘传·一心', 'One Mind'),
    ([0x1b58], '寄鹰斩·反向回旋', 'Nightjar Slash Reversal'),
    ([0x1bbc], '一字斩·二连', 'Ichimonji: Double'),
    ([0x1c20], '秘传·飞渡漩涡云', 'Spiral Cloud Passage'),
    ([0x1c84], '秘传·不死斩', 'Empowered Mortal Draw'),
    ([0x1ce8], '绝技·仙峰寺菩萨脚', 'High Monk'),
    ([0x1d4c], '叩拜连击拳·破魔', 'Praying Strikes - Exorcism'),
    ([0x1db0], '秘传·巨型忍者落杀', 'Shadowfall'),
    ([0x1e14, 0xa48d0], '秘传·樱舞', 'Sakura Dance'),
]

# 义手忍具：10 棵忍具树（weaponId 70000–79000），每项是 [基础忍具, 强化…]，顺序即游戏内改造顺序。
# 存档在 normalItems 里同时保存基础忍具（0x11170…）与强化后的义手忍具（同表 7x100…）。
PROSTHETIC_TREES = [
    (70000, '手里剑', 'Loaded Shuriken', [
        (0x11170, '手里剑', 'Loaded Shuriken'),
        (0x111d4, '陀螺手里剑', 'Spinning Shuriken'),
        (0x11238, '刺穿陀螺', 'Gouging Top'),
        (0x1129c, '幻影苦无', 'Phantom Kunai'),
        (0x11300, '金钱镖', 'Sen Throw'),
        (0x11364, '琉璃手里剑', 'Lazulite Shuriken'),
    ]),
    (71000, '爆竹', 'Shinobi Firecracker', [
        (0x11558, '爆竹', 'Shinobi Firecracker'),
        (0x115bc, '弹簧式爆竹', 'Spring-load Firecracker'),
        (0x11620, '长效火花', 'Long Spark'),
        (0x11684, '紫烟火花', 'Purple Fume Spark'),
    ]),
    (72000, '吹火筒', 'Flame Vent', [
        (0x11940, '吹火筒', 'Flame Vent'),
        (0x119a4, '弹簧式吹火筒', 'Spring-load Flame Vent'),
        (0x11a08, '气长吹火筒', "Okinaga's Flame Vent"),
        (0x11a6c, '琉璃之净火', 'Lazulite Sacred Flame'),
    ]),
    (73000, '机关斧', 'Loaded Axe', [
        (0x11d28, '机关斧', 'Loaded Axe'),
        (0x11d8c, '弹簧式机关斧', 'Spring-load Axe'),
        (0x11df0, '火镰式机关斧', 'Sparking Axe'),
        (0x11e54, '琉璃斧', 'Lazulite Axe'),
    ]),
    (74000, '雾鸦', 'Mist Raven', [
        (0x12110, '雾鸦', 'Mist Raven'),
        (0x12174, '老羽雾鸦', 'Aged Feather Mist Raven'),
        (0x121d8, '神羽雾鸦', 'Great Feather Mist Raven'),
    ]),
    (75000, '锈丸', 'Sabimaru', [
        (0x124f8, '锈丸', 'Sabimaru'),
        (0x1255c, '表里锈丸', 'Improved Sabimaru'),
        (0x125c0, '穿刺锈丸', 'Piercing Sabimaru'),
        (0x12624, '琉璃锈丸', 'Lazulite Sabimaru'),
    ]),
    (76000, '机关伞', 'Loaded Umbrella', [
        (0x128e0, '机关伞', 'Loaded Umbrella'),
        (0x12944, '磁铁轴机关伞', 'Loaded Umbrella - Magnet'),
        (0x129a8, '朱雀红莲伞', "Suzaku's Lotus Umbrella"),
        (0x12a0c, '凤凰紫青伞', "Phoenix's Lilac Umbrella"),
    ]),
    (77000, '神隐', 'Divine Abduction', [
        (0x12cc8, '神隐', 'Divine Abduction'),
        (0x12d2c, '二度神隐', 'Double Divine Abduction'),
        (0x12d90, '捐赠簿', 'Golden Vortex'),
    ]),
    (78000, '机关长枪', 'Loaded Spear', [
        (0x130b0, '机关长枪', 'Loaded Spear'),
        (0x13114, '突刺式机关长枪', 'Loaded Spear Thrust type'),
        (0x13178, '回旋式机关长枪', 'Loaded Spear Cleave type'),
        (0x131dc, '螺旋号', 'Spiral Spear'),
        (0x13240, '火舌', 'Leaping Flame'),
    ]),
    (79000, '口哨', 'Finger Whistle', [
        (0x13498, '口哨', 'Finger Whistle'),
        (0x134fc, '回声口哨', 'Mountain Echo'),
        (0x13560, '爱哭鬼', 'Malcontent'),
    ]),
]

# 技能：技能树里的非流派招式节点（忍者体术 / 常时效果）+ 不在技能树上的 8 个特殊常时效果。
# 顺序按技能树（tree, column, row）排列：忍者招式 → 忍者义手招式 → 苇名流 → 仙峰寺拳法 → 特殊习得。
SKILL_TREES = [
    ('忍者招式', 'Shinobi Arts', [
        (0x30e6c, '识破', 'Mikiri Counter', '体术'),
        (0x9eb10, '忍者之恶业·身业', "A Shinobi's Karma: Body", '常时'),
        (0x30da4, '空中弹开', 'Mid-air Deflection', '体术'),
        (0x30ed0, '冲刺隐蔽', 'Run and Slide', '体术'),
        (0x975e0, '屏息', 'Suppress Presence', '常时'),
        (0xa1220, '护命呼吸·阳', 'Breath of Life: Light', '常时'),
        (0x9eb74, '忍者之恶业·心业', "A Shinobi's Karma: Mind", '常时'),
        (0x30f34, '空中流派招式', 'Mid-air Combat Arts', '体术'),
        (0xa13b0, '忍者之眼', 'Shinobi Eyes', '常时'),
        (0x97644, '消音', 'Suppress Sound', '常时'),
        (0x30f98, '失衡绕袭', 'Vault Over', '体术'),
    ]),
    ('忍者义手招式', 'Prosthetic Arts', [
        (0x497c8, '派生攻击·追斩', 'Chasing Slice', '体术'),
        (0x30d40, '钩绳攻击', 'Grappling Hook Attack', '体术'),
        (0x4982c, '派生攻击·连斩', 'Fang and Blade', '体术'),
        (0x30e08, '空中义手忍具', 'Mid-air Prosthetic Tool', '体术'),
        (0x49890, '派生攻击·释放斩', 'Projected Force', '体术'),
        (0x498f4, '绝技·附牙斩', 'Living Force', '体术'),
        (0x9ebd8, '佛雕师之恶业·血锈', "Sculptor's Karma: Blood", '常时'),
        (0x9ec3c, '佛雕师之恶业·刻伤', "Sculptor's Karma: Scars", '常时'),
        (0x9c400, '特效药（味）', "Emma's Medicine: Potency", '常时'),
        (0x9c464, '特效药（香）', "Emma's Medicine: Aroma", '常时'),
    ]),
    ('苇名流', 'Ashina Arts', [
        (0xa12e8, '躯干吐息·阳', 'Breath of Nature: Light', '常时'),
        (0xa1478, '蹬鲤', 'Ascending Carp', '常时'),
        (0xa14dc, '下鲤', 'Descending Carp', '常时'),
        (0xa1540, '流水', 'Flowing Water', '常时'),
    ]),
    ('仙峰寺拳法', 'Temple Arts', [
        (0x99cf0, '功德', 'Virtuous Deed', '常时'),
        (0x99d54, '大功德', 'Most Virtuous Deed', '常时'),
        (0xa1414, '信仰', 'Devotion', '常时'),
    ]),
    ('特殊习得', 'Latent Skills', [
        (0x9c4c8, '忍者之药理知识·甲', 'Shinobi Medicine Rank 1', '常时'),
        (0x9c52c, '忍者之药理知识·乙', 'Shinobi Medicine Rank 2', '常时'),
        (0x9c590, '忍者之药理知识·丙', 'Shinobi Medicine Rank 3', '常时'),
        (0x9eca0, '兽之恶业', "A Beast's Karma", '常时'),
        (0xa1284, '护命呼吸·阴', 'Breath of Life: Shadow', '常时'),
        (0xa134c, '躯干吐息·阴', 'Breath of Nature: Shadow', '常时'),
        (0xa6040, '水生呼吸术', 'Mibu Breathing Technique', '常时'),
        (0xa6428, '对空忍杀', 'Anti-air Deathblow', '常时'),
    ]),
]

# 佛珠：每 4 颗佛珠自动合成 1 条佛珠项链，共 10 条（40 颗）。顺序为第 1 条 → 第 10 条。
PRAYER_NECKLACES = [
    (0x40001004, '第 1 条项链', 'First Prayer Necklace'),
    (0x40001005, '第 2 条项链', 'Second Prayer Necklace'),
    (0x40001006, '第 3 条项链', 'Third Prayer Necklace'),
    (0x40001007, '第 4 条项链', 'Fourth Prayer Necklace'),
    (0x40001008, '第 5 条项链', 'Fifth Prayer Necklace'),
    (0x40001009, '第 6 条项链', 'Sixth Prayer Necklace'),
    (0x4000100a, '第 7 条项链', 'Seventh Prayer Necklace'),
    (0x4000100b, '第 8 条项链', 'Eighth Prayer Necklace'),
    (0x4000100c, '第 9 条项链', 'Ninth Prayer Necklace'),
    (0x4000100d, '第 10 条项链', 'Final Prayer Necklace'),
]

# 葫芦种子：共 9 颗（7 个拾取/掉落 + 2 个祭奠帮购买），各对应一个事件 flag。
# 顺序按流程：城邑 → 主城 → 破旧寺院 → 仙峰寺 → 坠落之谷 → 苇名之底 → 源之宫。
GOURD_SEEDS = [
    (6760, '武士大将 河原田直盛掉落', '城邑外围 · 城门道'),
    (6725, '城楼内拾取', '城邑外围 · 虎口阶梯'),
    (6721, '祭奠帮购买（1000 钱）', '城邑外围 · 大手门城楼'),
    (6726, '武士待命室宝箱', '主城 · 天守阁上层'),
    (6722, '情报贩子藤冈购买（2000 钱）', '破旧寺院'),
    (6727, '正殿前附虫者僧人旁', '金刚山 仙峰寺'),
    (6724, '社下山谷小屋', '坠落之谷'),
    (6728, '村中大树根旁', '苇名之底 · 水生村'),
    (6729, '宫殿广场宝箱', '源之宫'),
]

# 鬼佛：55 个，顺序为 WorldProgress.cpp IDOLS 原序（按区域：城邑 → 主城 → 地牢 → 仙峰寺 → 坠落之谷 → 苇名之底 → 源之宫 → 平田宅邸）。
# 进入下一周目（NG+）时鬼佛 / 首领 / 精英的出没 flag 会重置，只有本周目的进度可读。
# (flagId, 区域序号, 中文名, 英文名)
IDOLS = [
    (11100000, 0, '破旧寺院', 'Dilapidated Temple'),
    (11100001, 0, '城邑外围 城门道', 'Outskirts Wall - Gate Path'),
    (11100002, 0, '城邑外围 虎口阶梯', 'Outskirts Wall - Stairway'),
    (11100003, 0, '桥下山谷', 'Underbridge Valley'),
    (11100004, 0, '大手门城楼', 'Ashina Castle Gate Fortress'),
    (11100005, 0, '苇名城 正门', 'Ashina Castle Gate'),
    (11100006, 0, '苇名城 城邑', 'Ashina Outskirts'),
    (11100007, 0, '怨恨之火', 'Flames of Hatred'),
    (11110000, 1, '苇名城 主城', 'Ashina Castle'),
    (11110001, 1, '天守阁上层 武士待命室', 'Upper Tower - Antechamber'),
    (11110002, 1, '天守阁望楼', 'Castle Tower Lookout'),
    (11110003, 1, '天守阁上层 皇子居室', "Upper Tower - Kuro's Room"),
    (11110004, 1, '白蛇神社', 'Great Serpent Shrine'),
    (11110005, 1, '地牢入口', 'Abandoned Dungeon Entrance'),
    (11110006, 1, '遗冢', 'Old Grave'),
    (11110007, 1, '天守阁上层 苇名流道场', 'Upper Tower - Ashina Dojo'),
    (11120000, 1, '暗道前', 'Near Secret Passage'),
    (11120001, 1, '贮水城区', 'Ashina Reservoir'),
    (11300000, 2, '地下水道', 'Underground Waterway'),
    (11300001, 2, '投身之所', 'Bottomless Hole'),
    (12000000, 3, '金刚山 仙峰寺', 'Senpou Temple, Mt. Kongo'),
    (12000001, 3, '修炼道', 'Shugendo'),
    (12000002, 3, '寺院境内', 'Temple Grounds'),
    (12000003, 3, '正殿', 'Main Hall'),
    (12000004, 3, '内殿', 'Inner Sanctum'),
    (12000005, 3, '坠落之谷洞窟', 'Sunken Valley Cavern'),
    (12000006, 3, '钟鬼佛堂', "Bell Demon's Temple"),
    (11700000, 4, '坠落之谷', 'Sunken Valley'),
    (11700001, 4, '铁炮要塞', 'Gun Fort'),
    (11700002, 4, '裂缝洞窟', 'Riven Cave'),
    (11700003, 4, '狮子猿饮水处', "Guardian Ape's Watering Hole"),
    (11700007, 4, '社下山谷', 'Under-Shrine Valley'),
    (11700008, 4, '菩萨谷', 'Bodhisattva Valley'),
    (11500000, 5, '隐藏森林', 'Hidden Forest'),
    (11500001, 5, '水生村', 'Mibu Village'),
    (11500002, 5, '水车小屋', 'Water Mill'),
    (11500003, 5, '乘轿石洞', 'Wedding Cave Door'),
    (11700004, 5, '毒沼', 'Poison Pool'),
    (11700005, 5, '苇名之底', 'Ashina Depths'),
    (11700006, 5, '狮子猿巢穴', "Guardian Ape's Burrow"),
    (12500000, 6, '源之宫', 'Fountainhead Palace'),
    (12500001, 6, '朱桥', 'Vermilion Bridge'),
    (12500002, 6, '赏花舞台', 'Flower Viewing Stage'),
    (12500003, 6, '大樱树', 'Great Sakura'),
    (12500004, 6, '宫殿广场', 'Palace Grounds'),
    (12500005, 6, '神域', 'Sanctuary'),
    (12500006, 6, '水生宅邸', 'Mibu Manor'),
    (12500007, 6, '喂食场', 'Feeding Grounds'),
    (12500008, 6, '坛子贵人旁', 'Near Pot Noble'),
    (11000000, 7, '龙泉河畔 平田宅邸', 'Dragonspring - Hirata Estate'),
    (11000001, 7, '宅邸街', 'Estate Path'),
    (11000002, 7, '竹林坡', 'Bamboo Thicket Slope'),
    (11000003, 7, '平田宅邸 主宅', 'Hirata Estate - Main Hall'),
    (11000004, 7, '隐藏佛堂', 'Hirata Estate - Hidden Temple'),
    (11000005, 7, '平田宅邸 会客间', 'Hirata Audience Chamber'),
]

# 结局：WorldProgress.cpp NpcStep 的 6830–6833。与首领 / 鬼佛不同，结局 flag 在进入下一周目后仍保留，
# 因此在二周目及以后的存档里可以回看往周目达成过哪些结局（同一结局重复达成不会重复记录）。
ENDINGS = [
    (6830, '断绝不死', 'Immortal Severance'),
    (6831, '复归常人', 'Purification'),
    (6832, '龙之还乡', 'Return'),
    (6833, '修罗', 'Shura'),
]


# 主线 + 精英混排的流程时间线：三年前（平田宅邸）与主线分开。
# (group id, 中文分组名, English, era, [按遭遇顺序排列的 flag id])
# flag 取每条目 flagIds 的第一个；era="memory" 的组在前端归入「三年前」分隔区。
TIMELINE = [
    ("prologue", "序章 · 贮水城区", "Prologue · Ashina Reservoir", "main",
     [11120390, 9300]),
    ("outskirts", "苇名城城邑", "Ashina Outskirts", "main",
     [11100300, 11100310, 11100301, 9301, 11100330]),
    ("castle", "苇名城主城", "Ashina Castle", "main",
     [11110440, 11110620, 11110410, 11110504, 9303, 11110660, 9308, 9315, 9316]),
    ("dungeon", "废弃地牢", "Abandoned Dungeon", "main",
     [11300200]),
    ("senpou", "金刚山 · 仙峰寺", "Senpou Temple, Mt. Kongo", "main",
     [12000279, 12000400, 9305]),
    ("sunken", "坠落之谷", "Sunken Valley", "main",
     [11700200, 11700500, 11700425, 9304, 11700520]),
    ("depths", "苇名之底 · 水生村", "Ashina Depths", "main",
     [11700201, 11500680, 11500490, 11500690, 11500200, 9306, 9307]),
    ("fountain", "源之宫", "Fountainhead Palace", "main",
     [9309, 12500406, 12500550, 12500580, 12500570, 9310]),
    ("invasion", "内府入侵", "Ashina Under Siege", "main",
     [11100480, 9313, 11110305, 11110316, 11110511]),
    ("endgame", "终局 · 贮水城区", "Endgame · Ashina Reservoir", "main",
     [11120450, 11120521, 11120530, 9312]),
    ("hirata", "平田宅邸", "Hirata Estate", "memory",
     [11000330, 11000300, 9302]),
    ("hirata2", "平田宅邸 · 再访", "Hirata Estate · Revisit", "memory",
     [11000353, 11000301, 9317]),
]

# flag id -> (group id, 组名, 英文组名, era, 时间序号)
TIMELINE_INDEX = {}
for _gi, _g in enumerate(TIMELINE):
    for _fi, _fid in enumerate(_g[4]):
        TIMELINE_INDEX[_fid] = (_g[0], _g[1], _g[2], _g[3], _gi * 100 + _fi)
TIMELINE_GROUP_META = [{"id": g[0], "name": g[1], "nameEn": g[2], "era": g[3]} for g in TIMELINE]


PLACE_ZH = {
    1000: ("平田宅邸", "Hirata Estate"),
    1100: ("苇名城城邑", "Ashina Outskirts"),
    1110: ("苇名城主城", "Ashina Castle"),
    1120: ("苇名城 贮水城区", "Ashina Reservoir"),
    1300: ("废弃地牢", "Abandoned Dungeon"),
    1500: ("水生村", "Mibu Village"),
    1510: ("苇名之底", "Ashina Depths"),
    1700: ("坠落之谷", "Sunken Valley"),
    1710: ("坠落之谷 蛇谷", "Sunken Valley Passage"),
    2000: ("金刚山 仙峰寺", "Senpou Temple, Mt. Kongo"),
    2500: ("源之宫", "Fountainhead Palace"),
}

# 事件 flag 位图布局（EventFlags.cpp）
EVENT_HEADER_SIZE = 0x10
FLAG_SLOT_SIZE = 0x500
FLAG_CHUNK_SIZE = 0x80
FLAG_GROUP_SLOTS = [1, 33, 33, 0, 0, 33, 33, 33, 0, 0]
MAP_SLOTS = {
    (0, 0): 0,
    (10, 0): 1,   # 平田宅邸
    (11, 0): 2,   # 苇名城邑
    (11, 1): 3,   # 苇名城主城
    (11, 2): 4,   # 贮水城区
    (13, 0): 7,   # 废弃地牢
    (15, 0): 8,   # 水生村
    (17, 0): 10,  # 坠落之谷 / 苇名之底
    (20, 0): 12,  # 仙峰寺
    (25, 0): 13,  # 源之宫
}

FILETIME_UNIX_OFFSET = 11644473600

# ---------------------------------------------------------------------------
# Mod 阵亡记录：mod/xinput1_3.dll（Mod）把首领血条状态与阵亡写入
# %LOCALAPPDATA%\WolfAtlas\tracker.log；这里只读地汇总成每位首领的阵亡次数。
# ---------------------------------------------------------------------------

# 首领血条实体 id → 存档里的击败 flag（Sekiro 1.06 BossGauge 实体表，取自 sekiro-coop bosses.rs）
# 同一场战斗会切换实体（阶段 / 协战），都归到同一位首领。
MOD_BOSS_ENTITY = {
    1000800: 9302, 1000810: 9302,                   # 幻影之蝶
    1100800: 9301,                                  # 鬼庭形部雅孝
    1100900: 9313,                                  # 怨恨之鬼
    1110800: 9303, 1110801: 9303,                   # 苇名弦一郎 · 巴流
    1110850: 9308,                                  # 巨型忍者 枭
    1110900: 9315, 1110920: 9316,                   # 柔剑 永真 → 苇名一心（修罗）
    1120800: 9300,                                  # 序章 · 苇名弦一郎（教学战）
    1120830: 9312, 1120860: 9312,                   # 剑圣 · 苇名一心（开场弦一郎计入此战）
    1500800: 9306,                                  # 幻影破戒僧
    1700800: 9304, 1700801: 9304,                   # 狮子猿
    1700850: 9307, 1700851: 9307, 1700852: 9307,    # 断头狮子猿
    2000800: 9305, 2000801: 9305, 2000802: 9305, 2000803: 9305, 2000804: 9305,  # 屏风猿猴
    1000900: 9317, 1000901: 9317,                   # 义父 · 枭
    2500850: 9309, 2500851: 9309, 2500853: 9309, 2500854: 9309,  # 宫内破戒僧
    2500800: 9310,                                  # 樱龙
}


def tracker_log_path() -> str:
    local = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(local, "WolfAtlas", "tracker.log")


def read_tracker() -> dict:
    """读取 Mod 日志，返回全部角色的首领阵亡汇总（只认这份日志，不写任何文件）。"""
    path = tracker_log_path()
    info = {
        "available": False,
        "logPath": path,
        "runs": 0,
        "events": 0,
        "bossDeaths": {},
        "remnantDeaths": {},
        "unattributed": 0,
        "lastDeath": None,
        "updatedAt": None,
        "updatedAtText": None,
    }
    try:
        st = os.stat(path)
        if not os.path.isfile(path) or st.st_size == 0:
            return info
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(16 * 1024 * 1024)
    except OSError:
        return info

    info["available"] = True
    info["updatedAt"] = int(st.st_mtime)
    info["updatedAtText"] = fmt_local(st.st_mtime)

    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        ts, kind = parts[0], parts[1]
        kv = {}
        for p in parts[2:]:
            if "=" in p:
                k, v = p.split("=", 1)
                kv[k] = v
        if kind == "INIT":
            info["runs"] += 1
        elif kind == "DEATH":
            try:
                ent = int(kv.get("entity", "0"))
                deaths = int(kv.get("deaths", "0"))
            except ValueError:
                continue
            remnant = kv.get("remnant") == "1"
            flag = MOD_BOSS_ENTITY.get(ent)
            info["events"] += 1
            bucket = info["remnantDeaths"] if remnant else info["bossDeaths"]
            if flag:
                key = str(flag)
                bucket[key] = bucket.get(key, 0) + 1
            elif not remnant:
                info["unattributed"] += 1
            info["lastDeath"] = {
                "time": ts,
                "timeText": ts[5:16].replace("T", " ") if len(ts) >= 16 else ts,
                "entity": ent,
                "flag": flag,
                "remnant": remnant,
                "deaths": deaths,
            }
    return info



def steamid64_to_3(steamid64: int) -> str:
    return str(int(steamid64) - STEAM_BASE)


def steamid3_to_64(account_id: int) -> int:
    return int(account_id) + STEAM_BASE


# ---------------------------------------------------------------------------
# Valve KeyValues（VDF）极简解析：只读取我们需要的字段
# ---------------------------------------------------------------------------

_KV_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


class VdfNode(dict):
    def __init__(self):
        super().__init__()
        self.children = []  # [(key, VdfNode)] 保序，保留重复键

    def child(self, key):
        for k, v in self.children:
            if k == key:
                return v
        return None

    def children_named(self, key):
        return [v for k, v in self.children if k == key]


def parse_vdf(text: str) -> VdfNode:
    tokens = []
    pos = 0
    while True:
        m = _KV_TOKEN.search(text, pos)
        if not m:
            break
        pos = m.end()
        if m.group(1) is not None:
            tokens.append(("str", m.group(1)))
        else:
            tokens.append(("brace", m.group(2)))
    root = VdfNode()
    stack = [root]
    i = 0
    pending_key = None
    while i < len(tokens):
        kind, val = tokens[i]
        if kind == "str":
            if i + 1 < len(tokens) and tokens[i + 1] == ("brace", "{"):
                pending_key = val
                node = VdfNode()
                stack[-1].children.append((pending_key, node))
                stack.append(node)
                i += 2
            else:
                if i + 1 < len(tokens) and tokens[i + 1][0] == "str":
                    stack[-1][val] = tokens[i + 1][1]
                    i += 2
                else:
                    i += 1
        elif val == "}":
            if len(stack) > 1:
                stack.pop()
            i += 1
        else:
            i += 1
    return root


# ---------------------------------------------------------------------------
# SL2 / BND4 解析
# ---------------------------------------------------------------------------

def _u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def _u64(d, o):
    return struct.unpack_from("<Q", d, o)[0]


def _i32(d, o):
    return struct.unpack_from("<i", d, o)[0]


def parse_sl2_entries(data: bytes):
    """返回 [(name, content_bytes)]，Sekiro PC 存档为 BND4，条目内容无加密。"""
    if len(data) < 64 or data[:4] != b"BND4":
        raise ValueError("不是 BND4 容器（缺少 BND4 文件头）")
    count = _u32(data, 12)
    if count > 64:
        raise ValueError("BND4 条目数量异常")
    is_utf16 = data[48] != 0
    entries = []
    for i in range(count):
        hs = 64 + i * 32
        if hs + 32 > len(data):
            break
        _pad, size, data_off, name_off, _footer = struct.unpack_from("<QQIIQ", data, hs)
        content = data[data_off + 16:data_off + size]
        name = ""
        if name_off:
            raw = data[name_off:name_off + 32]
            if is_utf16:
                name = raw.decode("utf-16le", "ignore").split("\x00", 1)[0]
            else:
                name = raw.split(b"\x00", 1)[0].decode("utf-8", "ignore")
        entries.append((name, content))
    return entries


def parse_record_stream(content: bytes):
    """角色条目是一串记录：[flags u32, id i32, version u32, size u32, reserved 16B] + payload。"""
    records = {}
    pos = 0
    n = len(content)
    while pos + 0x20 <= n:
        flags, rid, ver, size = struct.unpack_from("<IiII", content, pos)
        if size > n - pos - 0x20:
            break
        payload = content[pos + 0x20:pos + 0x20 + size]
        if rid not in records:
            records[rid] = payload
        pos += 0x20 + size
        if rid == -1:
            break
    return records


def get_event_flag(flags: bytes, flag_id: int):
    if flag_id >= 100_000_000:
        return None
    group = flag_id // 10_000_000 % 10
    area = flag_id // 100_000 % 100
    block = flag_id // 10_000 % 10
    thousands = flag_id // 1000 % 10
    bit = flag_id % 1000
    slot = MAP_SLOTS.get((area, block))
    if slot is None or slot >= FLAG_GROUP_SLOTS[group]:
        return None
    base = sum(FLAG_GROUP_SLOTS[g] * FLAG_SLOT_SIZE for g in range(group))
    off = base + slot * FLAG_SLOT_SIZE + thousands * FLAG_CHUNK_SIZE + (bit >> 5) * 4
    if off + 4 > len(flags):
        return None
    word = _u32(flags, off)
    return (word >> (31 - (bit & 31))) & 1


def extract_event_flags(records) -> bytes:
    ev = records.get(1000)
    if not ev or len(ev) < EVENT_HEADER_SIZE + 4:
        return b""
    size = _u32(ev, EVENT_HEADER_SIZE)
    start = EVENT_HEADER_SIZE + 4
    size = min(size, len(ev) - start)
    return ev[start:start + size]


def fmt_playtime(seconds: int) -> str:
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    if h:
        return f"{h} 小时 {m} 分钟"
    if m:
        return f"{m} 分钟"
    return f"{seconds} 秒"


def fmt_local(ts) -> str:
    if not ts:
        return ""
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _build_entries(table, flags: bytes, kind: str):
    out = []
    for flag_ids, area, zh, en, counted, note in table:
        raw = [get_event_flag(flags, f) for f in flag_ids if f]
        defeated = any(v == 1 for v in raw) if raw else False
        meta = TIMELINE_INDEX.get(flag_ids[0])
        if meta:
            group_id, group_name, group_name_en, era, order = meta
        else:
            group_id, group_name, group_name_en, era, order = (
                f"area-{area}", f"地区 {area}", "", "main", 90000 + area * 100 + len(out))
        out.append({
            "flagIds": flag_ids,
            "area": area,
            "name": zh,
            "nameEn": en,
            "kind": kind,          # boss = 主线首领，mini = 精英头目
            "group": group_id,
            "groupName": group_name,
            "groupNameEn": group_name_en,
            "era": era,            # main = 主线，memory = 三年前
            "order": order,        # 流程时间顺序
            "counted": counted,
            "note": note,
            "defeated": bool(defeated),
        })
    return out


def build_bosses(flags: bytes):
    return _build_entries(BOSSES, flags, "boss")


def build_minibosses(flags: bytes):
    return _build_entries(MINIBOSSES, flags, "mini")


def build_gauntlets(flags: bytes):
    out = []
    for g in GAUNTLETS:
        if g["flagIds"]:
            cleared = any(get_event_flag(flags, fid) == 1 for fid in g["flagIds"]) if flags else False
        else:
            cleared = None  # 没有可靠标记：未知
        out.append({
            "id": g["id"],
            "name": g["name"],
            "nameEn": g["nameEn"],
            "chain": list(g["chain"]),
            "flagIds": list(g["flagIds"]),
            "reward": g["reward"],
            "cleared": cleared,
        })
    return out


def parse_inventory(g: bytes) -> dict:
    """GaitemData(1003) 的背包 + 仓库：返回 {itemId: 数量}（只读）。

    偏移来自 FromSoftSaveManager SaveData.h：
      GaitemData.gaitems[0x1800] (60B) → PlayerInventory(+0x5a000)
        ItemList at +0x64+0x84: normalItems[0x700] (+0x10)、keyItems[0x100] (+0x7010)、unk_items[0x100] (+0x8010)
      storage ItemList at +0x917c 之后同样布局。
    每项 16 字节：sortKey, handle, itemId, quantity；handle / itemId 为 0 或 0xFFFFFFFF 表示空位。
    """
    owned = {}
    if not g:
        return owned
    ranges = (
        (0x5a0f8, 0x700),  # inventory.normalItems
        (0x610f8, 0x100),  # inventory.keyItems
        (0x620f8, 0x100),  # inventory.unk_items
        (0x6318c, 0x700),  # storage.normalItems
        (0x6a18c, 0x100),  # storage.keyItems
        (0x6b18c, 0x100),  # storage.unk_items
    )
    for base, count in ranges:
        for k in range(count):
            off = base + k * 16
            if off + 16 > len(g):
                break
            _sort, handle, item, qty = struct.unpack_from("<IIII", g, off)
            if handle in (0, 0xFFFFFFFF) or item in (0, 0xFFFFFFFF) or qty == 0:
                continue
            owned[item] = owned.get(item, 0) + qty
    return owned


def build_collection(records, flags: bytes) -> dict:
    """按游戏顺序汇总六类收集进度：流派招式 / 义手忍具 / 技能 / 佛珠 / 葫芦种子 / 鬼佛。"""
    owned = parse_inventory(records.get(1003, b""))

    arts = [{
        "ids": ["0x%08x" % i for i in ids],
        "name": zh,
        "nameEn": en,
        "obtained": any(owned.get(i, 0) > 0 for i in ids),
    } for ids, zh, en in COMBAT_ARTS]
    arts_done = sum(1 for a in arts if a["obtained"])

    prost = []
    p_done = p_total = 0
    for wid, zh, en, its in PROSTHETIC_TREES:
        rows = [{
            "id": "0x%08x" % i,
            "name": n,
            "nameEn": e,
            "obtained": owned.get(i, 0) > 0,
        } for i, n, e in its]
        done = sum(1 for r in rows if r["obtained"])
        p_done += done
        p_total += len(rows)
        prost.append({"weaponId": wid, "name": zh, "nameEn": en, "items": rows,
                      "owned": done, "total": len(rows)})

    skills = []
    s_done = s_total = 0
    for zh, en, its in SKILL_TREES:
        rows = [{
            "id": "0x%08x" % i,
            "name": n,
            "nameEn": e,
            "kind": k,
            "obtained": owned.get(i, 0) > 0,
        } for i, n, e, k in its]
        done = sum(1 for r in rows if r["obtained"])
        s_done += done
        s_total += len(rows)
        skills.append({"name": zh, "nameEn": en, "items": rows,
                       "owned": done, "total": len(rows)})

    necklaces = [{
        "id": "0x%08x" % i,
        "name": zh,
        "nameEn": en,
        "obtained": owned.get(i, 0) > 0,
    } for i, zh, en in PRAYER_NECKLACES]
    neck_done = sum(1 for n in necklaces if n["obtained"])
    beads_per = 4
    bead_held = owned.get(0x40000FA0, 0)
    bead_earned = min(len(necklaces) * beads_per, neck_done * beads_per + min(bead_held, beads_per - 1))

    seeds = [{
        "flag": fid,
        "source": src,
        "location": loc,
        "obtained": get_event_flag(flags, fid) == 1 if flags else False,
    } for fid, src, loc in GOURD_SEEDS]
    seeds_done = sum(1 for s in seeds if s["obtained"])

    idol_groups = []
    i_done = i_total = 0
    for area_idx, azh, aen in AREAS:
        rows = [{
            "flag": fid,
            "name": zh,
            "nameEn": en,
            "obtained": get_event_flag(flags, fid) == 1 if flags else False,
        } for fid, aidx, zh, en in IDOLS if aidx == area_idx]
        if not rows:
            continue
        done = sum(1 for r in rows if r["obtained"])
        i_done += done
        i_total += len(rows)
        idol_groups.append({"area": area_idx, "name": azh, "nameEn": aen, "items": rows,
                            "owned": done, "total": len(rows)})

    total_beads = len(necklaces) * beads_per
    parts = [
        {"key": "combatArts", "name": "流派招式", "owned": arts_done, "total": len(arts)},
        {"key": "prosthetics", "name": "义手忍具", "owned": p_done, "total": p_total},
        {"key": "skills", "name": "技能", "owned": s_done, "total": s_total},
        {"key": "beads", "name": "佛珠", "owned": bead_earned, "total": total_beads},
        {"key": "gourdSeeds", "name": "葫芦种子", "owned": seeds_done, "total": len(seeds)},
        {"key": "idols", "name": "鬼佛", "owned": i_done, "total": i_total},
    ]
    return {
        "combatArts": {"items": arts, "owned": arts_done, "total": len(arts)},
        "prosthetics": {"groups": prost, "owned": p_done, "total": p_total},
        "skills": {"groups": skills, "owned": s_done, "total": s_total},
        "beads": {
            "necklaces": necklaces,
            "necklaceOwned": neck_done,
            "necklaceTotal": len(necklaces),
            "beadHeld": bead_held,
            "beadsPerNecklace": beads_per,
            "beadsEarned": bead_earned,
            "beadsTotal": total_beads,
        },
        "gourdSeeds": {"items": seeds, "owned": seeds_done, "total": len(seeds)},
        "idols": {"groups": idol_groups, "owned": i_done, "total": i_total},
        "totals": {
            "owned": arts_done + p_done + s_done + bead_earned + seeds_done + i_done,
            "total": len(arts) + p_total + s_total + total_beads + len(seeds) + i_total,
            "parts": parts,
        },
    }


def parse_profile_summary(system_records):
    payload = system_records.get(2)
    if not payload:
        return {}
    stride = 0x218
    out = {}
    for slot in range(10):
        base = slot * stride
        if base + 0x218 > len(payload):
            break
        active = _u32(payload, base + 0x34)
        if active != 1:
            continue
        ft = _u64(payload, base + 0x210)
        out[slot] = {
            "playTime": _u32(payload, base + 0x38),
            "placeId": _u32(payload, base + 0x44),
            # 游戏把本地墙上时间按 FILETIME 写入，这里抵消本机时区后得到正确时间戳
            "saveTime": int(ft / 10_000_000) - FILETIME_UNIX_OFFSET + time.timezone if ft else 0,
        }
    return out


def parse_slot(content: bytes, index: int, summary: dict):
    records = parse_record_stream(content)
    flags = extract_event_flags(records)

    # 属性：PlayerGameData 记录（偏移来自 FromSoftSaveManager）
    pg = records.get(1002, b"")
    def pg_u32(off, default=0):
        return _u32(pg, off) if off + 4 <= len(pg) else default

    hp_cur = pg_u32(0x4C4)
    hp_max = pg_u32(0x4C8)
    hp_base = pg_u32(0x4CC)
    posture_cur = pg_u32(0x4E0)
    posture_max = pg_u32(0x4E4)
    attack = pg_u32(0x4F4)
    sen = pg_u32(0x528)

    # 累计阵亡：GameDataMan（记录 1001）+0x100，uint32；空值 0xFFFFFFFF 表示还没死过
    gm = records.get(1001, b"")
    deaths = _u32(gm, 0x100) if len(gm) >= 0x104 else 0
    if deaths == 0xFFFFFFFF:
        deaths = 0

    # 兼容旧偏移（槽内容内固定偏移，来自社区编辑器）
    emblem = content[0x3459A] if len(content) > 0x3459A else 0
    ng_plus = content[0x33F34] if len(content) > 0x33F34 else 0

    bosses = build_bosses(flags) if flags else []
    counted = [b for b in bosses if b["counted"]]
    defeated_counted = sum(1 for b in counted if b["defeated"])

    minibosses = build_minibosses(flags) if flags else []
    mini_counted = [b for b in minibosses if b["counted"]]
    mini_defeated = sum(1 for b in mini_counted if b["defeated"])

    gauntlets = build_gauntlets(flags)
    gauntlet_cleared = sum(1 for g in gauntlets if g["cleared"] is True)

    collection = build_collection(records, flags)

    # 周目信息：进入 NG+ 后首领 / 精英 / 鬼佛 / 连战 flag 会重置，只保留本周目进度；
    # 结局 flag（6830–6833）、攻击力、阵亡、游玩时长与大部分收集物跨周目保留。
    endings = [{
        "flag": fid,
        "name": zh,
        "nameEn": en,
        "achieved": get_event_flag(flags, fid) == 1 if flags else False,
    } for fid, zh, en in ENDINGS]
    endings_achieved = [e for e in endings if e["achieved"]]
    cycle_text = "一周目" if ng_plus == 0 else f"{ng_plus + 1} 周目"
    idol_part = next((p for p in collection["totals"]["parts"] if p["key"] == "idols"), {"owned": 0, "total": 0})
    carry_owned = collection["totals"]["owned"] - idol_part["owned"]
    carry_total = collection["totals"]["total"] - idol_part["total"]
    cycle = {
        "ngPlus": ng_plus,
        "cycleText": cycle_text,
        "isNgPlus": ng_plus > 0,
        "endings": endings,
        "endingsAchieved": endings_achieved,
        "attackPower": attack,
        "deaths": deaths,
        "playTime": summary.get("playTime", 0),
        "bossDefeated": defeated_counted,
        "bossTotal": len(counted),
        "miniDefeated": mini_defeated,
        "miniTotal": len(mini_counted),
        "idolsOwned": idol_part["owned"],
        "idolsTotal": idol_part["total"],
        "carryOwned": carry_owned,
        "carryTotal": carry_total,
    }

    place_id = summary.get("placeId", 0)
    place_zh, place_en = PLACE_ZH.get(place_id, ("未知地点", "Unknown"))
    play_sec = summary.get("playTime", 0)
    save_time = summary.get("saveTime", 0)
    if not save_time and bosses:
        save_time = 0

    return {
        "index": index,
        "active": True,
        "playTime": play_sec,
        "playTimeText": fmt_playtime(play_sec),
        "placeId": place_id,
        "place": place_zh,
        "placeEn": place_en,
        "saveTime": save_time,
        "saveTimeText": fmt_local(save_time),
        "ngPlus": ng_plus,
        "cycleText": cycle_text,
        "cycle": cycle,
        "hp": hp_cur,
        "hpMax": hp_max,
        "hpBase": hp_base,
        "posture": posture_cur,
        "postureMax": posture_max,
        "attackPower": attack,
        "sen": sen,
        "deaths": deaths,
        "maxEmblems": emblem,
        "bosses": bosses,
        "bossCounted": len(counted),
        "bossDefeated": defeated_counted,
        "bossTotal": len(counted),
        "minibosses": minibosses,
        "miniCounted": len(mini_counted),
        "miniDefeated": mini_defeated,
        "miniTotal": len(mini_counted),
        "gauntlets": gauntlets,
        "gauntletCleared": gauntlet_cleared,
        "collection": collection,
        "flagBytes": len(flags),
        "recordCount": len(records),
    }


def parse_save_bytes(raw: bytes, path: str = "", modified=None):
    """解析一个 S0000.sl2 的原始字节，返回存档记录。"""
    entries = parse_sl2_entries(raw)
    if len(entries) < 11:
        raise ValueError("存档条目不足（期望 10 个角色槽 + 系统数据 + 全局数据）")

    # 系统条目：名称以 USER_DATA010 结尾，或按下标 10 兜底
    sys_index = 10
    for i, (name, _c) in enumerate(entries):
        if name.upper().endswith("010"):
            sys_index = i
            break
    summaries = parse_profile_summary(parse_record_stream(entries[sys_index][1]))

    slots = []
    for i in range(min(10, len(entries))):
        content = entries[i][1]
        if not any(content):
            continue
        try:
            slot = parse_slot(content, i, summaries.get(i, {}))
            slots.append(slot)
        except Exception as exc:  # 单个槽位损坏不应拖垮整个文件
            slots.append({"index": i, "active": False, "error": str(exc)})

    # SteamID：取第一个有效槽位内容内固定偏移
    steam_id = 0
    for i in range(min(10, len(entries))):
        content = entries[i][1]
        if len(content) > 0x33E5C and any(content):
            cand = _u64(content, 0x33E54)
            if 76561197960265728 < cand < 76561202255233024:
                steam_id = cand
                break

    # 校验第一条目的 MD5（位于槽位内容前 16 字节）
    md5_checked = None
    first = struct.unpack_from("<QQIIQ", raw, 64)
    ds, sz = first[2], first[1]
    if ds + sz <= len(raw) and sz > 16:
        digest = raw[ds:ds + 16]
        body = raw[ds + 16:ds + sz]
        md5_checked = digest == hashlib.md5(body).digest()

    rec = {
        "id": hashlib.sha1(path.encode("utf-8", "ignore")).hexdigest()[:12] if path else "upload",
        "path": path,
        "fileName": os.path.basename(path) if path else "拖入的存档",
        "dirName": os.path.basename(os.path.dirname(path)) if path else "",
        "size": len(raw),
        "modified": int(modified) if modified else 0,
        "modifiedText": fmt_local(modified) if modified else "",
        "sha1": hashlib.sha1(raw).hexdigest(),
        "md5Checked": md5_checked,
        "steamId64": str(steam_id) if steam_id else "",
        "steamId3": steamid64_to_3(steam_id) if steam_id else "",
        "entryCount": len(entries),
        "slots": slots,
        "slotCount": len(slots),
        "error": "",
    }
    return rec


# ---------------------------------------------------------------------------
# 环境扫描：Steam / 云缓存 / 存档目录
# ---------------------------------------------------------------------------

def true_case_path(path: str) -> str:
    """把注册表里小写的 d://steam 还原成磁盘上真实的 D://Steam。"""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetLongPathNameW(path, buf, 1024)
        if 0 < n < 1024:
            out = buf.value
            if len(out) >= 2 and out[1] == ":":
                out = out[0].upper() + out[1:]
            return out
    except Exception:
        pass
    if len(path) >= 2 and path[1] == ":":
        path = path[0].upper() + path[1:]
    return path


def find_steam_path():
    try:
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    for name in ("SteamPath", "InstallPath"):
                        try:
                            val, _ = winreg.QueryValueEx(k, name)
                            if val and os.path.isdir(val):
                                return true_case_path(os.path.normpath(val))
                        except FileNotFoundError:
                            continue
            except OSError:
                continue
    except ImportError:
        pass
    for p in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam", r"D:\Steam", r"E:\Steam"):
        if os.path.isdir(p):
            return p
    return ""


def parse_login_users(steam_path: str):
    users = {}
    vdf = os.path.join(steam_path, "config", "loginusers.vdf") if steam_path else ""
    if not vdf or not os.path.isfile(vdf):
        return users
    try:
        root = parse_vdf(Path(vdf).read_text(encoding="utf-8", errors="replace"))
        node = root.child("users")
        if node is not None:
            for sid, u in node.children:
                users[sid] = {
                    "persona": u.get("PersonaName", ""),
                    "account": u.get("AccountName", ""),
                    "autoLogin": u.get("AutoLogin", "0") == "1",
                }
    except Exception:
        pass
    return users


def parse_remotecache(vdf_path: str):
    text = Path(vdf_path).read_text(encoding="utf-8", errors="replace")
    root = parse_vdf(text)
    node = root.child(SEKIRO_APPID)
    if node is None:
        node = root.children[0][1] if root.children else VdfNode()
    app = node
    files = []
    for key, node in app.children:
        files.append({
            "remotePath": key,
            "size": int(node.get("size", "0") or 0),
            "sha": node.get("sha", ""),
            "localtime": int(node.get("localtime", "0") or 0),
            "time": int(node.get("time", "0") or 0),
            "remotetime": int(node.get("remotetime", "0") or 0),
            "syncstate": node.get("syncstate", ""),
            "persiststate": node.get("persiststate", ""),
        })
    return {"changeNumber": app.get("ChangeNumber", ""), "ostype": app.get("ostype", ""), "files": files}


def scan_steam(steam_path: str, login_users: dict, saves_by_steamid: dict):
    steam = {
        "found": bool(steam_path and os.path.isdir(steam_path)),
        "path": steam_path or "",
        "cloudAccounts": [],   # 有 814380 云缓存的 userdata 账号
        "loggedIn": [],
    }
    # 登录过（loginusers.vdf）的账号
    for sid, u in login_users.items():
        steam["loggedIn"].append({
            "steamId64": sid,
            "steamId3": steamid64_to_3(int(sid)),
            "persona": u["persona"],
            "account": u["account"],
            "autoLogin": u["autoLogin"],
        })
    if not steam["found"]:
        return steam

    ud = os.path.join(steam_path, "userdata")
    if os.path.isdir(ud):
        for name in sorted(os.listdir(ud)):
            app_dir = os.path.join(ud, name, SEKIRO_APPID)
            if not os.path.isdir(app_dir):
                continue
            vdf = os.path.join(app_dir, "remotecache.vdf")
            if not os.path.isfile(vdf):
                continue
            try:
                cache = parse_remotecache(vdf)
            except Exception:
                continue
            sid64 = str(steamid3_to_64(int(name)))
            persona = login_users.get(sid64, {}).get("persona", "")
            acc = {
                "accountId": name,
                "steamId64": sid64,
                "persona": persona,
                "vdfPath": vdf,
                "changeNumber": cache["changeNumber"],
                "files": cache["files"],
                "sekiroSave": None,
            }
            # 将云端清单中 Sekiro/<steamid>/S0000.sl2 与本地存档比对
            for f in cache["files"]:
                m = re.match(r"Sekiro/(\d+)/S0000\.sl2$", f["remotePath"])
                if not m:
                    continue
                target_sid = m.group(1)
                local = saves_by_steamid.get(target_sid)
                f["localSteamId64"] = target_sid
                f["localPath"] = local["path"] if local else ""
                f["localExists"] = bool(local)
                f["match"] = bool(local and local["sha1"].lower() == f["sha"].lower())
                f["localSha1"] = local["sha1"] if local else ""
                f["localSize"] = local["size"] if local else 0
                f["localMtime"] = local["modified"] if local else 0
                f["localtimeText"] = fmt_local(f["localtime"])
                f["remotetimeText"] = fmt_local(f["remotetime"])
                if target_sid == sid64 and local:
                    acc["sekiroSave"] = target_sid
            steam["cloudAccounts"].append(acc)
    steam["cloud"] = next((a for a in steam["cloudAccounts"] if a.get("sekiroSave")), None)
    return steam


def scan_all():
    appdata = os.environ.get("APPDATA", "")
    sekiro_dir = os.path.join(appdata, "Sekiro") if appdata else ""
    steam_path = find_steam_path()
    login_users = parse_login_users(steam_path)

    saves = []
    errors = []
    if sekiro_dir and os.path.isdir(sekiro_dir):
        for dirname in sorted(os.listdir(sekiro_dir)):
            d = os.path.join(sekiro_dir, dirname)
            if not os.path.isdir(d):
                continue
            f = os.path.join(d, "S0000.sl2")
            if not os.path.isfile(f):
                continue
            try:
                raw = Path(f).read_bytes()
                rec = parse_save_bytes(raw, f, os.path.getmtime(f))
                archives = [x for x in os.listdir(d) if x.lower().startswith("s0000")]
                rec["filesInDir"] = sorted(archives)
                rec["hasBak"] = any(x.lower() == "s0000.sl2.bak" for x in archives)
                saves.append(rec)
            except Exception as exc:
                errors.append({"path": f, "error": str(exc)})

    saves_by_steamid = {s["steamId64"]: s for s in saves if s["steamId64"]}
    steam = scan_steam(steam_path, login_users, saves_by_steamid)

    cloud_account = steam.get("cloud")
    cloud_sid = cloud_account["sekiroSave"] if cloud_account and cloud_account.get("sekiroSave") else (
        cloud_account["steamId64"] if cloud_account else "")

    for s in saves:
        sid = s["steamId64"]
        lu = login_users.get(sid, {})
        s["persona"] = lu.get("persona", "")
        s["accountName"] = lu.get("account", "")
        s["isLoggedIn"] = bool(lu)
        s["isCloud"] = bool(cloud_account and sid == cloud_sid)
        if s["isCloud"]:
            # 取该账号下与本地文件匹配的云端文件
            cfiles = [f for f in cloud_account["files"] if f.get("localSteamId64") == sid]
            s["cloud"] = {
                "accountId": cloud_account["accountId"],
                "vdfPath": cloud_account["vdfPath"],
                "changeNumber": cloud_account["changeNumber"],
                "file": cfiles[0] if cfiles else None,
            }
        else:
            s["cloud"] = None
        # 为槽位补充展示用标题
        for slot in s["slots"]:
            if not slot.get("active"):
                continue
            slot["title"] = f"槽位 {slot['index'] + 1}"

    # 排序：当前云同步账号置顶，其次已击败 Boss 数多的、最后修改时间新的
    saves.sort(key=lambda s: (
        0 if s["isCloud"] else 1,
        -(max([sl.get("bossDefeated", 0) for sl in s["slots"]] or [0])),
        -s["modified"],
    ))

    total_slots = sum(len([x for x in s["slots"] if x.get("active")]) for s in saves)
    total_defeated = sum(sl.get("bossDefeated", 0) for s in saves for sl in s["slots"] if sl.get("active"))
    total_mini = sum(sl.get("miniDefeated", 0) for s in saves for sl in s["slots"] if sl.get("active"))
    total_deaths = sum(sl.get("deaths", 0) for s in saves for sl in s["slots"] if sl.get("active"))
    total_gauntlets = sum(sl.get("gauntletCleared", 0) for s in saves for sl in s["slots"] if sl.get("active"))

    data = {
        "app": {"name": "狼迹", "subtitle": "SEKIRO SAVE ATLAS", "version": "1.5.0"},
        "scannedAt": int(time.time()),
        "scannedAtText": fmt_local(time.time()),
        "sekiroDir": sekiro_dir,
        "areas": [{"index": i, "name": zh, "nameEn": en} for i, zh, en in AREAS],
        "timelineGroups": TIMELINE_GROUP_META,
        "steam": steam,
        "saves": saves,
        "tracker": read_tracker(),
        "errors": errors,
        "totals": {
            "accounts": len(saves),
            "slots": total_slots,
            "bossDefeated": total_defeated,
            "miniDefeated": total_mini,
            "deaths": total_deaths,
            "gauntletCleared": total_gauntlets,
            "cloudMatched": bool(
                cloud_account and any(f.get("match") for f in cloud_account["files"])),
        },
    }
    return data


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------

DATA_CACHE = {"data": None, "lock": threading.Lock()}
UPLOAD_LIMIT = 64 * 1024 * 1024


def refresh_data(write_file=True):
    with DATA_CACHE["lock"]:
        data = scan_all()
        DATA_CACHE["data"] = data
        if write_file:
            try:
                write_data_js(data)
            except OSError:
                pass
        return data


def write_data_js(data):
    js = "// 由 app.py 自动生成：本机 Steam 云存档与只狼存档扫描结果（只读）\n"
    js += "window.__SEKIRO_DATA__ = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n"
    (STATIC_DIR / "data.js").write_text(js, encoding="utf-8")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, fmt, *args):
        sys.stderr.write("[atlas] " + fmt % args + "\n")

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            data = DATA_CACHE["data"] or refresh_data(write_file=False)
            data = dict(data)
            data["tracker"] = read_tracker()
            return self._json(data)
        if parsed.path == "/api/scan":
            return self._json(refresh_data())
        if parsed.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/scan":
            return self._json(refresh_data())
        if parsed.path == "/api/parse":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > UPLOAD_LIMIT:
                return self._json({"error": "文件为空或超过 64MB 上限"}, 400)
            raw = self.rfile.read(length)
            try:
                rec = parse_save_bytes(raw, "", None)
                rec["imported"] = True
                rec["persona"] = ""
                rec["isCloud"] = False
                rec["cloud"] = None
                for slot in rec["slots"]:
                    if slot.get("active"):
                        slot["title"] = f"槽位 {slot['index'] + 1}"
                return self._json({"save": rec})
            except Exception as exc:
                return self._json({"error": f"解析失败：{exc}"}, 400)
        self.send_error(404)


def main():
    ap = argparse.ArgumentParser(description="狼迹 · 只狼 Steam 云存档观测台")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--scan-only", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    data = refresh_data()
    if args.scan_only:
        print(f"扫描完成：{data['totals']['accounts']} 个账号 / {data['totals']['slots']} 个槽位"
              f" / 累计击败 {data['totals']['bossDefeated']} 位首领、{data['totals']['miniDefeated']} 位精英")
        for s in data["saves"]:
            tag = "云同步" if s["isCloud"] else "本地"
            parts = []
            for x in s["slots"]:
                if not x.get("active"):
                    continue
                parts.append("%d/%d 首领 + %d/%d 精英 · 阵亡 %d" % (
                    x.get("bossDefeated", 0), x.get("bossTotal", 15),
                    x.get("miniDefeated", 0), x.get("miniTotal", 36),
                    x.get("deaths", 0)))
            print(f"  [{tag}] {s['persona'] or '未登录账号':<10} {s['steamId64']}  "
                  f"槽位 {s['slotCount']}  {parts}")
        return

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"狼迹 · 只狼云存档观测台 已启动：{url}")
    print("按 Ctrl+C 结束。只读解析，不会修改任何存档。")
    if not args.no_open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # 双击 exe 时别让窗口一闪而过
        if getattr(sys, "frozen", False):
            print("\n启动失败：%s" % exc)
            try:
                input("按回车键退出…")
            except EOFError:
                pass
        else:
            raise
