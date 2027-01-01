# AstrBot TheDivision2 数据查询插件

[![AstrBot](https://img.shields.io/badge/AstrBot-插件-blue?style=flat&logo=github)](https://github.com/AstrBotDevs/AstrBot)
[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=flat&logo=python)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-AGPL--3.0-blue?style=flat&logo=gnu)](https://www.gnu.org/licenses/agpl-3.0.html)

> 为 AstrBot 提供《全境封锁2》国际服玩家数据、装备、天赋、周商等查询功能，支持用户名/UID 查询，内置智能搜索建议。

---

## 📖 功能介绍

- **玩家数据查询**：支持通过玩家名或 ProfileId 查询，自动缓存数据，提升响应速度。
- **天赋查询**：支持模糊搜索，输入不完整或相似名称时自动推荐。
- **武器/装备/套装查询**：支持别名及模糊搜索，可快速找到所需道具。
- **属性加成反查**：按套装加成（如危害防护）反查所有品牌/装备组，支持别名与模糊建议。
- **周商信息**：数据来自 ProtoTrack.gg 公开接口，由 DataAPI 仓库每周自动抓取并翻译，插件生成长图分享。
- **智能搜索建议**：输入不准确或部分关键词时，系统会基于相似度推荐可能的目标。
- **多平台支持**：QQ、OneBot 等 AstrBot 支持的平台均可使用。

### 部署UBI-GO（Docker）

> ⚠️ **本插件本身不直接调用育碧 API，数据查询依赖 `ubi-go` 后端服务。** 使用前请先部署 `ubi-go`。

`ubi-go` 是一个 Go 语言编写的育碧 Connect API 封装服务，负责处理育碧的风控认证和数据获取。

克隆 `ubi-go` 仓库：

```bash
mkdir ubi-go && cd ubi-go

curl -O https://raw.githubusercontent.com/MuFen-mker/ubi-go/origin/docker-compose.yml
curl -O https://raw.githubusercontent.com/MuFen-mker/ubi-go/origin/env_sample
```

编辑 `env_sample` 文件，填入你的育碧账号（建议使用专用小号）：

```
UBISOFT_ACCOUNTS=[{"email": "your_email@example.com", "password": "your_password"}]
# 用于查询数据用的育碧账号，推荐使用专门的小号
API_PORT=8080 
# 容器监听端口，正常无需修改
```

启动服务

```
docker compose --env-file env_sample up -d
```

验证服务是否正常运行

```
curl http://localhost:8080/health
```

返回 `{"success": true}` 即表示启动成功。

### 配置插件

在 AstrBot 的插件配置界面，填写以下信息：


| 配置项                               | 说明                                      |
| ------------------------------------ | ----------------------------------------- |
| `ubi-go服务器地址`                   | 用于数据查询功能                          |
| `默认查询平台（当用户未指定时使用）` | （`uplay` / `xbl` / `psn`，默认 `uplay`） |

### 部署文转图服务（可选）

插件生成图片依赖于 AstrBot 的文转图服务。推荐**自行部署**以获得更稳定、更快速的体验：

👉 [自行部署文转图服务 | AstrBot 文档](https://docs.astrbot.app/others/self-host-t2i.html)

---

## 📋 命令列表


| 命令格式                    | 说明                                                | 示例                            |
| --------------------------- | --------------------------------------------------- | ------------------------------- |
| `/数据查询 <玩家名> [平台]` | 查询玩家数据，支持 UID。平台可选`uplay`/`xbl`/`psn` | `/数据查询 name/uid psn`        |
| `/天赋 <天赋名>`            | 查询天赋详情（支持模糊搜索）                        | `/天赋 完美拳拳到肉`            |
| `/武器 <武器名>`            | 查询武器详情（支持别名、模糊搜索）                  | `/武器 鸟` <br />/`/武器 F2000` |
| `/装备 <装备名>`            | 查询装备详情（支持别名）                            | `/装备 天平包`                  |
| `/套装 <套装名>`            | 查询装备组/品牌详情（支持别名）                     | `/套装 影子`                    |
| `/筛选 <属性名>`            | 按套装加成反查品牌/装备组（支持别名、模糊建议）     | `/筛选 危害防护` <br />`/筛选套装 爆率` |
| `/周商`                     | 获取本周商人商品长图                                | `/周商`                         |
| `/恶化`                     | 获取每周恶化轮换和掉落                              | `/恶化`                         |
| `/每日掉落` / `/地皮`       | 获取每日全局目标掉落长图；默认全量底部附带传奇任务/白牙区域，也可按区域筛选（华盛顿、纽约、布鲁克林、中央公园）或筛选“传奇”单独查看 | `/每日掉落` <br />`/地皮 华盛顿` <br />`/每日掉落 传奇` |

---

## 🧩 文件结构

```
astrbot_plugin_TheDivision2/
├── data/
│   └── data.db                  # 本地数据库（天赋/武器/装备/翻译数据）
├── templates/                   # HTML 渲染模板
│   ├── daily_rotation.html
│   ├── equipment_card.html
│   ├── equipment_filter_card.html
│   ├── gear_card.html
│   ├── global_target_loot.html
│   ├── player_info.html
│   ├── talent_card.html
│   ├── weapon_card.html
│   └── weekly_report.html
├── .gitignore
├── LICENSE                      # AGPL-3.0 许可证
├── README.md
├── _conf_schema.json            # 插件配置定义
├── attribute_aliases.json       # 属性别名映射（危房 → 危害防护）
├── logo.png
├── main.py                      # 插件主入口
├── td2_config.py                # 配置常量（URL/平台/区域/超时/渲染选项）
├── td2_utils.py                 # 北京时间、时区转换、原子写入、周商过期计算
├── td2_cache.py                 # 每日图片缓存路径/版本与失效清理
├── td2_db.py                    # 数据库路径
├── td2_stats.py                 # 玩家统计字段与武器家族击杀提取
├── td2_loot.py                  # 每日掉落/恶化轮换文本解析
├── td2_render.py                # 模板渲染服务（统一异常处理）
├── tests/                       # 仓库内回归测试与匿名样本 fixture
│   ├── fixtures/
│   ├── helpers.py
│   └── test_*.py
├── metadata.yaml                # 插件元信息
└── requirements.txt             # 依赖清单
```

---

## 🤖 已搭载此插件的 Bot

- **Yukina Minato** (QQ: `4015249404`)

---

## 📚 依赖

* `aiohttp` —— 异步 HTTP 客户端
* `jinja2` —— 模板渲染引擎
* `aiosqlite` —— 异步 SQLite 驱动
* `difflib` —— 内置模糊匹配（Python 标准库）
* `tzdata` —— 时区数据（数据源欧洲夏令时时间解析）

---

## 🧪 开发与测试

仓库内测试使用 Python 标准库 `unittest`，通过 `tests/helpers.py` 注入 AstrBot/aiohttp/aiosqlite 测试桩，并使用匿名样本 fixture，不访问实时网络、不需要真实账号：

```bash
python -m py_compile main.py td2_*.py
python -m unittest discover -s tests -t . -v
```

测试环境只需安装 `jinja2`（运行插件本身仍需 `aiohttp`、`aiosqlite`、`tzdata`）。测试覆盖玩家查询、`/每日掉落`（含 `/地皮` 区域筛选）、`/周商` 缓存与重试门控、天赋/武器/装备/筛选卡片、缓存版本、北京时间边界与模板自动转义。

开发注意：插件内部模块（`td2_*.py`）在 AstrBot 包加载时必须使用包内相对导入（`from .td2_config import ...`），独立加载时保留绝对导入回退；这样 AstrBot 热更新才能按插件包命名空间清理旧模块缓存，避免更新后仍加载旧版模块。

---

## 🙏 致谢

* 数据来源：[育碧](https://www.ubisoft.com/)、[ProtoTrack.gg](https://prototrack.gg/)（周商数据）
* 数据查询后端：[alexanderthegreat96/ubi-go: Ubisoft Connect API Wrapper](https://github.com/alexanderthegreat96/ubi-go)
* 部分数据整理自社区玩家及 [Division 2 Gear Spreadsheet](https://docs.google.com/spreadsheets/d/1nrPBmOrtpkEW1j5fbcRT7L-AXgsGOqMqxXoVtopsiGM/edit?usp=sharing) ， [ProtoTrack · Escalation Target Loot](https://prototrack.gg/target-loot/target-loot.php)
* 感谢 AstrBot 提供的机器人框架支持
* 全体致力于《全境封锁2》CN社区发展的特工，参与使用Bot的特工

---

## 💬 交流反馈

- GitHub Issues: [提交问题](https://github.com/MuFen-mker/astrbot_plugin_TheDivision2/issues)

---

## 📄 许可证

本项目采用 [GNU Affero General Public License v3.0](LICENSE) 授权。

Copyright (C) 2026 MuFen-mker

这意味着你可以自由使用、修改和分发本插件，但**如果你修改后通过网络提供服务**（例如部署为公开的 AstrBot 实例），你必须以同样的 AGPL-3.0 协议公开你的修改源码。详见 [LICENSE](LICENSE) 全文。
