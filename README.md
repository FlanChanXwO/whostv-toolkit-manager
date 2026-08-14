# Whos Toolkit

whos.tv 多账号工具箱 —— 批量注册、自动签到、图片搜片、番号检索的可视化控制面板。

## 特性

- **批量注册**：自动生成用户名密码，支持代理/代理池轮换；库中已有账号时自动随机使用其邀请码参与邀请注册，实现账号自繁殖。
- **自动签到**：一键遍历全部账号每日签到（+10 积分/天，连续签到有奖励）。
- **图片搜片**：上传截图，AI 识别返回候选番号列表（异步任务轮询）。
- **番号检索**：番号 / 演员 / 关键词全文搜索，解析 SSR 结果页提取结构化数据。
- **账号管理**：每个账号独立配置代理、查看积分/邀请码/签到记录，账号状态跟踪。
- **WebUI 面板**：可视化操作全部功能（`http://127.0.0.1:8000`）。
- **双请求引擎**：
  - `fingerprint`：curl_cffi TLS 指纹库（接住宅代理时可用）
  - `browser`：playwright 真实浏览器页面内 fetch（实测唯一能绕过 whos.tv Cloudflare 拦截的路径，无需 flaresolverr）

## 安装

要求 [uv](https://docs.astral.sh/uv/)（Python 3.10+）：

```bash
uv sync                    # 安装依赖（自动创建 .venv）
uv run playwright install chromium   # 安装浏览器引擎所需的 Chromium
```

国内网络下 Chromium 下载慢/失败时，使用镜像源：

```bash
PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright \
  uv run playwright install chromium
```

若下载器仍卡住，可手动下载后解压（文件结构需与 playwright 期望一致）：

```bash
# chromium（完整版，路径 chromium-1234/chrome-mac-arm64/）
# headless shell（路径 chromium_headless_shell-1234/chrome-headless-shell-mac-arm64/）
curl -sL -o /tmp/chrome.zip "https://cdn.npmmirror.com/binaries/playwright/builds/cft/151.0.7922.34/mac-arm64/chrome-mac-arm64.zip"
curl -sL -o /tmp/shell.zip "https://cdn.npmmirror.com/binaries/playwright/builds/cft/151.0.7922.34/mac-arm64/chrome-headless-shell-mac-arm64.zip"
```

playwright 要求的 exact revision 用 `uv run playwright install --dry-run` 查看。

## 快速开始

```bash
# 1. 启动面板（默认引擎）
uv run whostv

# 浏览器引擎（绕过 Cloudflare 拦截）
uv run whostv manager --engine browser

# 2. 打开 http://127.0.0.1:8000
```

`whostv` 是统一命令入口，等价于 `whostv-manager`：

```bash
uv run whostv                       # 启动面板（无参数默认 manager）
uv run whostv manager --port 8080   # 指定端口
uv run whostv register --count 5 --engine browser   # 注册 5 个账号
uv run whostv signin --engine browser               # 全部签到
```

也可直接用独立命令：

```bash
uv run whostv-manager --engine browser
uv run whostv-register --engine browser --count 5
uv run whostv-signin --engine browser
```

开发模式（修改源码即时生效）：

```bash
uv run --editable . python -m whostv_toolkit.manager --engine browser
```

## 数据与配置

- **账号数据库**：`~/.whostv-toolkit/accounts.db`（绝对路径，与启动目录无关；`WHOSTV_DB` 可覆盖）
- **数据安全**：启动时自动检测并迁移历史版本散落在项目目录/包目录的 `accounts.db`（仅当新库不存在时，避免覆盖）
- **引擎**：`--engine fingerprint|browser`（或环境变量 `WHOSTV_ENGINE`）
- **指纹**：环境变量 `WHOSTV_FINGERPRINT` 指定 curl_cffi 指纹
- **面板展示**：WebUI 总览页显示数据库绝对路径，找不到数据时先看这里

## WebUI 功能

| 页面 | 功能 |
|---|---|
| 总览 | 账号数 / 积分池 / 签到状态 / 引擎状态 |
| 账号库 | 表格管理：配置代理、单账号签到、删除、手动添加 |
| 批量注册 | 数量、引擎、间隔、代理/代理池，实时日志输出，支持**暂停 / 继续 / 中止** |
| 自动签到 | 一键全部签到，逐账号结果 |
| 搜图 | 拖拽/粘贴/点击上传截图，返回候选番号卡片 |
| 番号检索 | 关键词搜索，返回番号列表，点击跳转详情 |

## HTTP API

| 接口 | 说明 |
|---|---|
| `GET /api/health` | 健康检查（账号数、引擎） |
| `GET /api/accounts` | 账号列表 |
| `POST /api/accounts` | 手动添加 `{username,password,proxy}` |
| `PATCH /api/accounts/<id>` | 更新 `{proxy}` / `{password}` |
| `DELETE /api/accounts/<id>` | 删除账号 |
| `POST /api/register` | 创建注册任务 `{count,engine,proxy,proxies,interval}` → 返回 `task_id` |
| `GET /api/register/tasks` | 任务列表 |
| `GET /api/register/tasks/<id>` | 任务状态（进度/结果） |
| `GET /api/register/tasks/<id>/log?since=N` | 增量日志轮询 |
| `POST /api/register/tasks/<id>/pause` | 暂停（当前账号完成后停止） |
| `POST /api/register/tasks/<id>/resume` | 继续 |
| `POST /api/register/tasks/<id>/abort` | 中止（当前账号收尾后退出） |
| `DELETE /api/register/tasks/<id>` | 删除已结束任务 |
| `POST /api/signin/all` | 全部签到 |
| `GET /api/accounts/<id>/signin` | 单账号签到 |
| `GET /api/accounts/<id>/profile` | 拉取积分/邀请码 |
| `POST /api/search/image` | 搜图 `-F file=@x.jpg [-F poll=1]` |
| `GET /api/search/text?q=番号` | 文字搜索 |

```bash
# 搜图示例
curl -X POST http://127.0.0.1:8000/api/search/image -F file=@screenshot.jpg
# 返回 {result_url, matches: [{code, url}, ...]}
```

## 数据库

账号存于 `~/.whostv-toolkit/accounts.db`（sqlite）：

```sql
accounts(id, username, password, whos_id, nickname, invite_code,
         points_balance, proxy, status, last_signin_at,
         last_signin_result, created_at)
```

## 工作原理

- **注册**：`POST /api/register` → 自动登录 → `GET /api/user/profile` 取积分/邀请码 → 入库。注册即送 30 积分，邀请双方额外得积分。
- **签到**：`POST /api/user/tasks/signin`，重复签到返回 `406008`。
- **图片搜片**：`POST /upload-search` → 返回异步任务页 `/search-wait/<id>` → 轮询 `/search-status/<id>` → 拿到结果页 `/search-img/<id>?g=1` → 解析出候选番号。
- **文字搜索**：`GET /result?search=xxx`（SSR），正则提取 `/videos/<code>` 列表。

## 已知限制

- `fingerprint` 引擎在无代理直连时被 whos.tv 的 Cloudflare 在 TLS 握手期拒绝（curl / curl_cffi 全部指纹 / tls-client 均验证过）；接住宅代理后可能可通，可用环境变量 `WHOSTV_ENGINE` / `WHOSTV_FINGERPRINT` 调整。
- 图片搜片为异步任务，默认轮询超时 120 秒。
- 搜片/签到依赖账号积分系统。
