# Whos Toolkit

whos.tv 多账号工具箱，提供 WebUI 与 CLI，用于账号管理、批量注册、签到、图片搜索和关键词检索。

> 本项目适合本地研究与个人自动化使用。请仅对你有权访问的账号和服务执行操作，并遵守目标站点的服务条款、速率限制和当地法律法规。

## 功能概览

- **WebUI 管理面板**：在浏览器中查看账号、积分、签到状态与任务进度。
- **账号管理**：添加、更新、删除账号，并为单个账号配置代理。
- **批量注册**：支持数量、间隔、代理与代理池配置，可查看实时日志并暂停、继续或中止任务。
- **自动签到**：支持单账号或全部账号签到，并记录最近签到结果。
- **图片搜索**：上传截图后执行异步搜索并返回候选番号。
- **文字搜索**：按番号、演员或关键词检索结果。
- **双请求引擎**：支持 `fingerprint` 与 `browser` 两种请求方式，可按实际网络环境选择。

## 环境要求

- Python 3.10+
- [uv](https://docs.astral.sh/uv/)
- 使用 `browser` 引擎时需要 Playwright Chromium

## 安装

克隆仓库后安装依赖：

```bash
uv sync
```

如果需要使用浏览器引擎，再安装 Chromium：

```bash
uv run playwright install chromium
```

国内网络环境下如果 Playwright 下载较慢，可以临时指定镜像：

```bash
PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright \
  uv run playwright install chromium
```

如需确认当前 Playwright 期望的浏览器版本，可执行：

```bash
uv run playwright install --dry-run
```

## 快速开始

启动 WebUI：

```bash
uv run whostv
```

默认监听：

```text
http://127.0.0.1:8000
```

指定端口：

```bash
uv run whostv manager --port 8080
```

使用浏览器引擎：

```bash
uv run whostv manager --engine browser
```

`whostv` 是统一命令入口；不带子命令时默认启动 `manager`。

## CLI 使用

### 启动管理面板

```bash
uv run whostv manager
uv run whostv manager --host 127.0.0.1 --port 8080
uv run whostv manager --engine browser
```

### 批量注册

```bash
uv run whostv register --count 5
uv run whostv register --count 5 --engine browser
```

可用选项包括：

```text
--count       注册数量
--proxy       单个代理
--proxies     代理列表
--engine      fingerprint | browser
--db          自定义数据库路径
--interval    注册间隔
--json        JSON 输出
```

### 签到

全部账号签到：

```bash
uv run whostv signin
```

指定账号 ID：

```bash
uv run whostv signin --id 1 2 3
```

其他常用参数：

```text
--db          自定义数据库路径
--engine      fingerprint | browser
--interval    账号间隔
--dry-run     仅演练，不执行实际签到
--json        JSON 输出
```

也可以使用独立命令：

```bash
uv run whostv-manager
uv run whostv-register --count 5
uv run whostv-signin
```

## 数据与配置

默认数据目录：

```text
~/.whostv-toolkit/
```

默认数据库：

```text
~/.whostv-toolkit/accounts.db
```

支持以下环境变量：

| 变量 | 作用 | 默认值 |
|---|---|---|
| `WHOSTV_DATA` | 数据目录 | `~/.whostv-toolkit` |
| `WHOSTV_DB` | SQLite 数据库路径 | `$WHOSTV_DATA/accounts.db` |
| `WHOSTV_ENGINE` | 默认请求引擎 | `fingerprint` |
| `WHOSTV_FINGERPRINT` | curl_cffi 指纹 | `chrome136` |

启动时会尝试迁移历史版本散落在项目目录、包目录或家目录中的 `accounts.db`，但只会在目标数据库不存在时执行，避免覆盖已有数据。

WebUI 的健康状态中也会显示当前数据库绝对路径，排查“账号数据不见了”时可以先确认这里。

## WebUI 页面

| 页面 | 功能 |
|---|---|
| 总览 | 账号数量、积分、签到状态、引擎与数据库状态 |
| 账号库 | 添加、编辑、删除账号，配置代理，执行单账号签到 |
| 批量注册 | 设置数量、间隔、引擎和代理，查看实时日志并控制任务 |
| 自动签到 | 批量执行签到并查看结果 |
| 搜图 | 上传截图并获取候选结果 |
| 番号检索 | 按番号、演员或关键词搜索 |

## HTTP API

WebUI 后端同时提供 HTTP API。

### 状态与账号

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/health` | 健康检查，返回账号数、引擎和数据库路径 |
| `GET` | `/api/accounts` | 获取账号列表 |
| `POST` | `/api/accounts` | 手动添加账号 |
| `GET` | `/api/accounts/<id>` | 获取单个账号 |
| `PATCH` | `/api/accounts/<id>` | 更新账号配置 |
| `DELETE` | `/api/accounts/<id>` | 删除账号 |
| `GET` | `/api/accounts/<id>/profile` | 拉取账号资料 |
| `GET` | `/api/accounts/<id>/signin` | 单账号签到 |
| `POST` | `/api/signin/all` | 全部账号签到 |

添加账号示例：

```bash
curl -X POST http://127.0.0.1:8000/api/accounts \
  -H 'Content-Type: application/json' \
  -d '{"username":"demo","password":"secret","proxy":null}'
```

### 注册任务

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/register` | 创建批量注册任务 |
| `GET` | `/api/register/tasks` | 获取任务列表 |
| `GET` | `/api/register/tasks/<id>` | 查看任务状态 |
| `GET` | `/api/register/tasks/<id>/log?since=N` | 增量获取任务日志 |
| `POST` | `/api/register/tasks/<id>/pause` | 暂停任务 |
| `POST` | `/api/register/tasks/<id>/resume` | 继续任务 |
| `POST` | `/api/register/tasks/<id>/abort` | 中止任务 |
| `DELETE` | `/api/register/tasks/<id>` | 删除已结束任务 |

### 搜索

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/search/image` | 上传图片执行搜索 |
| `GET` | `/api/search/text?q=关键词` | 文字搜索 |

图片搜索示例：

```bash
curl -X POST http://127.0.0.1:8000/api/search/image \
  -F file=@screenshot.jpg
```

## 请求引擎

项目支持两种请求引擎：

### `fingerprint`

基于 `curl_cffi`，启动开销小，适合普通 HTTP 请求场景。

```bash
uv run whostv manager --engine fingerprint
```

### `browser`

基于 Playwright Chromium，在需要完整浏览器环境时使用。

```bash
uv run whostv manager --engine browser
```

浏览器模式会占用更多内存和启动时间，长期运行时建议关注资源占用。

## 数据库

账号数据存储在 SQLite 中，核心表结构包括：

```sql
accounts(
    id,
    username,
    password,
    whos_id,
    nickname,
    invite_code,
    points_balance,
    proxy,
    status,
    last_signin_at,
    last_signin_result,
    created_at
)
```

数据库可能包含账号凭据，请妥善保护文件权限，不要将真实数据库提交到 Git 仓库或分享给不受信任的第三方。

## 项目结构

```text
.
├── README.md
├── pyproject.toml
├── src/
│   └── whostv_toolkit/
│       ├── cli.py        # 统一 CLI 入口
│       ├── client.py     # 请求客户端与引擎
│       ├── config.py     # 数据目录、数据库和引擎配置
│       ├── db.py         # SQLite 数据访问
│       ├── manager.py    # WebUI 与 HTTP API
│       ├── register.py   # 注册流程
│       ├── signin.py     # 签到流程
│       └── static/       # WebUI 静态资源
└── uv.lock
```

## 开发

以 editable 模式启动：

```bash
uv run --editable . python -m whostv_toolkit.manager --engine browser
```

项目提供 `pytest` 开发依赖：

```bash
uv sync --extra dev
uv run pytest
```

## 已知限制

- `fingerprint` 与 `browser` 两种引擎在不同网络环境下表现可能不同。
- 图片搜索采用异步任务流程，结果返回速度取决于远端服务状态。
- 搜索、签到和账号相关功能依赖远端服务及账号状态，目标站点接口变化可能导致功能暂时失效。
- 批量操作应设置合理间隔，避免对目标服务造成不必要的负载。

## 免责声明

本项目与 whos.tv 官方无关联，仅作为第三方工具与技术研究项目提供。使用者应自行确保拥有相关账号和数据的合法使用权限，并自行承担因使用本项目产生的风险。
