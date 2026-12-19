# 项目札记 · Folio Relay

轻量的本地项目记录与交接工具。集中展示项目结构、目标、逻辑周日进度和下一步，让人和外部 agent 能连续接手。

应用提供存储与展示，不内置 agent，不设置登录，也不依赖云端服务。不同项目的工作方式、角色和内容保存在各自资料中。

## 版本记录

| 版本 | 主要变化 | 代码 |
| --- | --- | --- |
| [v2.0.0](https://github.com/bujidaovO/folio-relay/releases/tag/v2.0.0) | 可一键检查资料。单个项目或历史周出错时，其他记录仍可用。换周前检查冲突，整包导入导出支持 100 MB，Agent 默认精简已失效信息。 | [与 v1.2.1 对比](https://github.com/bujidaovO/folio-relay/compare/v1.2.1...v2.0.0) |
| [v1.2.1](https://github.com/bujidaovO/folio-relay/tree/v1.2.1) | 防止把 HTTP 预演误当成正式写入，保护已定稿的周记录。 | [与 v1.2.0 对比](https://github.com/bujidaovO/folio-relay/compare/v1.2.0...v1.2.1) |
| [v1.2.0](https://github.com/bujidaovO/folio-relay/tree/v1.2.0) | 开放本机 Agent 接口，支持接续读取、交接去重、版本检查和写入预演。 | [查看源码](https://github.com/bujidaovO/folio-relay/tree/v1.2.0) |

## 工程与个人资料分开

本仓库只包含通用软件工程。真实项目、备份、用户设置、私人开发笔记和真实截图独立保存，不参与源码提交或应用打包。新取得的源码从空项目开始，不附带任何人的学习记录。

```text
本地工作目录/
├── 工程文件/                 此源码仓库
├── 项目札记.app              Mac 构建产物
├── 项目札记/                 Windows 构建产物目录
├── 项目资料/                 用户选择的资料目录，不入库
│   └── projects/<项目ID>/
│       ├── 正在使用文件/
│       └── 备份资料/
└── 本地开发资料/              私人笔记、截图等本地工作材料，不入库
```

目录名称可改变。源码、程序和用户资料的职责及模块依赖见 [架构与文件边界](docs/architecture.md)。

## 使用应用

Mac 上双击构建得到的 `项目札记.app`，可在独立窗口操作，不需要另外安装 Python。关闭窗口时会结束应用自己启动的本地服务。

Windows x64 可从 [GitHub Releases](https://github.com/bujidaovO/folio-relay/releases) 下载对应版本的 `Windows-x64.zip` 便携包。解压整个文件夹，保留 `_internal`，双击 `项目札记.exe`。桌面窗口需要 Microsoft WebView2 Runtime，便携包已包含 Python。

### Windows 更新与核对

1. 在旧版“资料 → 打开资料文件夹”确认资料根目录，退出旧版。将新版解压到空目录，保留旧程序和原资料，尤其留意旧程序目录里面的“项目资料”。
2. 运行新程序，核对窗口标题里的版本号。若项目列表与原来不同，用“资料 → 选择资料目录…”选中原来包含 `projects` 的目录。原有 JSON 无需转换。
3. 核对当前周日和最近一条交接，再运行“本地资料 → 检查资料完整性”。检查只报告发现的问题。确认后可移除旧程序，保留资料和备份。

Windows 的目录及外观偏好保存在 `%LOCALAPPDATA%\项目札记\settings.json`。Agent 在应用运行期间可用本机 HTTP 接口，离线命令行请从源码运行 `python agent_cli.py`。

### 日常使用

日常使用直接打开程序；下文的源码运行与构建面向开发维护，`scripts/` 里的脚本只用于从源码生成程序。

窗口右上角“使用说明”按开始与交接、首次设置、续接与换周、查看与补记、资料与迁移说明操作、目的和完成标志。日常闭环是：确认起点、开展工作、管理者保存交接、在页面核对、下次从最新记录继续。

窗口右上角可切换日间与夜间模式。首次使用默认夜间，以黑色、墨蓝为底色；外观选择保存在本机应用设置中，与项目资料分开，重新打开或切换资料目录后保留。浏览器版在当前浏览器记住选择。

应用默认识别程序旁边的“项目资料”；Windows 文件夹版也检查程序目录上一级。可通过系统菜单“资料 → 选择资料目录…”指定另一份包含 `projects/` 的资料根目录。同一程序位置下会记住该选择；仅有程序而没有旁边资料时，使用用户 Documents 下的“项目札记/项目资料”。

## 从源码运行

建议使用 Python 3.12。在源码根目录建立独立环境：

```sh
python3.12 -m venv .venv
```

Mac 激活环境后启动独立窗口：

```sh
source .venv/bin/activate
python -m pip install -r requirements-desktop.txt
python desktop.py
```

Windows 使用 `.venv\Scripts\activate` 激活环境，再执行相同的安装与启动命令；桌面窗口需要 Microsoft WebView2 Runtime。

仅使用浏览器界面和本地接口时，标准库即可运行：

```sh
python local_server.py --open
```

默认本机地址为 `http://127.0.0.1:4173`，端口占用时选择后续空闲端口。可用 `--data-dir "资料根目录"` 指定独立资料；在源码根目录执行 `python local_server.py --stop` 可停止浏览器开发服务。程序只监听本机。

## 构建

先退出正在更新的应用。分别在目标系统安装构建依赖并运行：

```sh
python -m pip install -r requirements-build.txt
python build_app.py
```

也可以使用集中放在 `scripts/` 的构建入口：

- Mac：[构建Mac应用.command](scripts/构建Mac应用.command)。
- Windows：[构建Windows应用.cmd](scripts/构建Windows应用.cmd)。

这两个脚本会在源码根目录创建或复用 `.venv/`、安装构建依赖，再调用 `build_app.py`；从其他目录启动时也按脚本位置定位工程。默认产物仍输出到源码目录的上一级，`--output "程序输出目录"` 可通过 `build_app.py` 另行指定。构建只收集程序、前端、通用记录说明和运行依赖；中间文件在临时目录完成后清理。

| 平台 | 产物 | 验证范围 |
| --- | --- | --- |
| macOS | `项目札记.app` | Apple Silicon 已构建和运行；其他架构需分别构建验证 |
| Windows x64 | `项目札记/项目札记.exe`，保留同目录 `_internal/` | `windows-build` 分支在 Windows 上执行后端测试、打包及独立资料目录检查。桌面交互需在目标电脑核对 |

图标的唯一设计源为 `assets/app.svg`；修改后运行 `python assets/create_icon.py`，统一生成 PNG、Mac ICNS、Windows ICO 和应用内的 `dist/brand.svg`。生成器不依赖系统字体，resvg-py 与 Pillow 仅用于开发工具，不进入应用运行依赖。Mac 对外分发时按目标系统要求处理签名与发布验证。

## 源码导航

```text
源码仓库/
├── *.py                     运行模块、构建入口和 Python 测试
├── test_*.js                前端行为检查
├── dist/                    页面与界面源码，随程序打包
├── assets/                  图标设计源及生成工具
├── scripts/                 开发构建入口
│   ├── 构建Mac应用.command
│   └── 构建Windows应用.cmd
├── docs/                    架构与文件边界说明
├── requirements-*.txt       桌面运行与构建依赖
├── project_notes.spec       打包清单
└── README.md、AGENTS.md、记录读写说明.md
```

| 位置 | 职责 |
| --- | --- |
| `desktop.py` | 原生窗口、应用生命周期、系统对话框及资料选择 |
| `local_server.py` | 本机 HTTP 接口与静态资源 |
| `agent_cli.py` / `operations.py` | 离线命令行和与本机接口共用的 Agent 操作 |
| `storage.py` | 通用 JSON 校验、保存、版本检查、备份和归档 |
| `app_paths.py` / `platform_support.py` | 路径定位与系统差异 |
| `dist/` | 页面、日夜配色与外观切换、角色读取清单和给人的使用说明 |
| `assets/` | 程序图标与生成工具 |
| `build_app.py` / `project_notes.spec` | Mac 与 Windows 打包 |
| `scripts/` | 仅供开发者使用的 Mac / Windows 构建入口 |
| `test_*.py` / `test_*.js` | 临时资料、虚构项目与外观偏好验证 |
| `AGENTS.md` | 软件开发约定 |
| `记录读写说明.md` | 被管理项目共用的记录格式及保存协议 |

## 项目资料与交接

每个项目的“正在使用文件”保存项目概况 `project.json`、目标 `roadmap.json`、当前周 `current/` 及正式历史周 `history/`。“备份资料”保存该项目的旧副本，按用途和时间分类，由使用者手动清理，不自动删除。

项目的技术限制、协作规则和角色职责来自它自己的 JSON。软件的开发约定不决定被管理项目的业务要求。格式及写入时机见 [记录读写说明](记录读写说明.md)。

### 给外部 Agent 接入

从 v1.2.0 起，打开“协作说明 → Agent 接口 → 复制接入说明”，交给同一台电脑上的外部 Agent。Mac 应用包含命令入口，退出窗口后仍可使用。源码命令仅需 Python 标准库。以下示例使用虚构项目。

```sh
python3 agent_cli.py get-context demo --role writer --data-dir "资料根目录"
python3 agent_cli.py add-report demo --dry-run --data-dir "资料根目录" < request.json
```

`get-context` 返回当日接续内容和版本。管理者可以独立调用 `add-report`、`advance-day`、`update-project` 和 `update-rules`。写入命令从标准输入接收 JSON，预演加 `--dry-run`。应用运行时同样的操作可通过本机 `/api/projects/<ID>/agent/<操作名>` 访问。请求示例、字段范围、版本冲突及预演方法见 [Agent 接口](记录读写说明.md#agent-接口)。

从 v1.2.1 起，HTTP 写入网址附带参数会被拒绝。Agent 预演请在 JSON 正文中使用 `"dryRun": true`。周交接已定稿时，若要补记或切换逻辑日，先点“编辑本周交接”，将状态改为“进行中”并保存。

### v2.0.0 的变化

- **减少 Agent 重复阅读的内容。** `get-context` 完整返回待复核标记。已失效标记默认保留 ID、状态、条目和现行说明位置。追溯原因时加 `--flags all` 或使用 `?flags=all`。原始记录和页面中的标记全文都保留。
- **让当前工作独立于历史文件。** 写入当日交接和推进逻辑日无需逐周检查旧记录。历史周有误时，查看周记录会提示问题文件，其他正常周仍可查看。整项目导出会重新检查正式记录，避免遗漏损坏的历史周。
- **按需检查全部项目。** 打开“本地资料 → 检查资料完整性”，查看格式、逻辑日、周文件配对和阶段引用问题。检查不会修复或删除文件。已有项目无需迁移。
- **隔离项目错误。** 某个项目缺少概况或当前周文件时，其他项目仍能使用。修复后重新读取即可。当前项目在编辑期间变得不可用时，需明确选择要切换的项目。
- **统一资料校验。** 导入、检查和导出都要求历史周早于当前周，周交接定稿时所有逻辑日都已完成或休息。归档前检查全部目标位置，遇到冲突不会写入部分记录。
- **扩大整项目导入导出容量。** 桌面和浏览器的整项目 JSON 包上限为 100 MB，单份记录仍为 5 MB。超过整包上限时可复制整个项目目录迁移。

### 通用文件接口

单文件接口从“正在使用文件”目录起算相对文件名：

- `GET /api/projects/<ID>/files/<文件名>` 获取 JSON 和 ETag。
- `PUT` 同一路径，提交完整 JSON、`Content-Type: application/json` 和读取到的 `If-Match`。
- `GET /api/projects/<ID>/locations` 获取当前机器上的实际文件位置。
- `GET /api/integrity` 只读检查所有项目，返回 `ok`、`projectCount` 和 `issues`。
- `GET /api/projects/<ID>/export` 在同一文件锁内读取并校验项目，返回可导入的完整正式记录。
- `POST /api/projects` 创建空项目；`POST /api/import` 导入项目 JSON 包。
- `POST /api/projects/<ID>/next-week` 在记录满足归档条件后建立下一周。

项目 JSON 导出只包含正式记录。连同备份一起迁移时复制整个项目目录；整体搬迁时复制应用与资料，打开后核对实际路径和最新记录，再重新复制接续清单。外部代码仓库、数据库和开发环境按需另行迁移。

## 验证

测试自行创建临时目录和虚构记录，不需要真实项目：

```sh
python -m unittest discover -s . -p 'test_*.py'
node --test test_reading_plan.js test_theme.js test_week_lock.js
```

Node 只用于此项前端逻辑检查，应用运行不依赖 Node。资料和打包资源检查可显式选择独立资料目录：

```sh
python desktop.py --check --data-dir "独立资料目录"
```

提交和发布范围只限工程文件。真实资料、私人工作记录和旧站点历史不进入源码或 Git 历史；运行包作为单独的构建产物交付。
