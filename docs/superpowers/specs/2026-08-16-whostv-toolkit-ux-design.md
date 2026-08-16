# Whos Toolkit 全功能体验重构设计

**状态：待评审（仅设计，未实施）**  
**日期：2026-08-16**  
**定位：个人本地工具，单进程 FastAPI + Vue/Vite + SQLite**

## 1. 目标与边界

将现有 Flask、单文件 WebUI 和内存任务重构为可持久化、可恢复观察的本地工具，同时保留 `uv run whostv`。HTTP API 切换到 `/api/v1`，不承诺旧 `/api/*` 兼容。

本设计覆盖后端、数据模型、任务/SSE、Vue UX、响应式、迁移、安全、工程化、测试和回滚。评审通过前不实现 FastAPI/Vue/SQLite 迁移、不安装依赖、不创建实现任务。

不引入主密码、系统钥匙串、多用户认证、多进程 worker 或远程部署支持。默认只监听回环地址；非回环监听仅给出明确风险警告，不宣称具备公网安全性。

现有源码事实：`manager.py` 同时承载 Flask 路由、内存注册任务、内存计划、搜索与 CRUD；`accounts` 是唯一 SQLite 表；定时签到的到期判断不会触发；账号新增使用 `INSERT OR REPLACE`；普通 API 返回 password 和完整 proxy；搜索静默裁剪到 20/50 条；单页 UI 依赖图标 CDN、浏览器原生确认框和轮询。

## 2. 架构

```text
uv run whostv
  -> FastAPI lifespan
     -> /api/v1 routers + Pydantic DTOs
     -> TaskService / AccountService / ScheduleService / DiagnosticService
     -> TaskExecutor + SchedulerLoop
     -> SQLite repositories + migrations
     -> fingerprint/browser adapters
     -> Vue/Vite production build
```

- Router 只负责 HTTP 输入、状态码和脱敏 DTO；不得直接打开 SQLite、调用引擎或写业务日志。
- Service 负责事务、状态转换、账号互斥和稳定错误映射；所有账号写入走 repository。
- 保留现有 fingerprint/browser 引擎作为 adapter；同步调用只在受控 worker 执行，不进入 API router。
- 明确单进程约束：keyed lock 不能跨 FastAPI worker 共享，README/诊断必须说明。

建议目录：

```text
src/whostv_toolkit/{api,application,domain,infrastructure,static}
frontend/{src,tests}
```

`static` 存放 Vite production build；开发时 Vite proxy API，生产时 FastAPI 提供 SPA 静态资源和已知前端路由 fallback。

## 3. SQLite 模型

时间统一存 UTC ISO-8601；计划额外保存 IANA timezone 与本地日期。SQLite 启用 WAL、foreign keys 和短事务。

### `accounts`

| 字段 | 语义 |
|---|---|
| `id INTEGER PRIMARY KEY` | 迁移时保留旧 ID |
| `username TEXT UNIQUE NOT NULL` | 账号名 |
| `password TEXT NOT NULL` | 内部 credential，仅显式动作/引擎读取 |
| `whos_id,nickname,invite_code,points_balance` | 资料与积分 |
| `proxy TEXT` | 内部完整代理；普通 DTO 仅安全摘要 |
| `status,last_signin_at,last_signin_result` | 内部账号/签到状态 |
| `created_at,updated_at` | 追踪字段 |

账户更新使用按字段 `UPDATE`，禁止 `INSERT OR REPLACE`。profile sync 必须区分远端未返回字段和显式空字段，避免意外覆盖资料。

### `tasks`

```text
id TEXT PRIMARY KEY
kind TEXT NOT NULL              # register|signin|profile_sync|search_image|search_text
status TEXT NOT NULL
phase TEXT
current INTEGER NOT NULL DEFAULT 0
total INTEGER                   # 未知时为 NULL
account_scope_json TEXT
input_json TEXT NOT NULL        # 脱敏、可重试快照
result_json TEXT                # 脱敏汇总
error_code TEXT
error_message TEXT
created_at,started_at,updated_at,finished_at,interrupted_at TEXT
retry_of TEXT REFERENCES tasks(id)
```

索引至少覆盖 `(status,created_at)`、`(kind,created_at)`、`retry_of`。历史任务默认保留，清理由显式维护动作完成。

### `task_events`

```text
task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE
seq INTEGER NOT NULL
event_type TEXT NOT NULL         # created|phase|progress|log|result|state|error
phase TEXT
level TEXT                       # info|success|warning|error
payload_json TEXT NOT NULL       # 已脱敏
created_at TEXT NOT NULL
PRIMARY KEY(task_id,seq)
```

事件与任务摘要在同一事务内提交；SSE 只能发布已提交事件。payload 禁止原始异常、password、完整 proxy、headers 或 cookies。

### `schedules` 与 `app_settings`

```text
schedules(id, kind UNIQUE, enabled, local_time, timezone, next_run_at,
          last_run_at, last_run_local_date, running_task_id, last_summary_json, updated_at)
app_settings(key PRIMARY KEY, value_json, updated_at)
```

`PRAGMA user_version` 是 schema 版本权威值；`app_settings` 保存迁移、默认引擎、初始化和安全摘要，禁止保存 credential。

## 4. 任务、重启、互斥和计划

```text
queued -> running -> succeeded | partial | failed | cancelled | interrupted
                  -> paused -> running
running/paused -> cancelling -> cancelled
```

- 创建先写 `queued` 和 `created` event，再返回 202。
- pause 只在可暂停边界生效；cancelling 等待不可中断调用收尾后如实进入 cancelled/failed。
- 启动恢复把 `running/paused/cancelling` 标为 `interrupted` 并写 `process_restart` event，不自动续跑。
- `queued` 重启后保持可见但不自行执行；显式 `resume` 才 claim 并开始。failed/partial/interrupted 的 retry 新建 task 并设置 `retry_of`，不改原历史。
- 所有控制动作幂等，非法状态转换返回稳定冲突错误。

签到、资料同步、password/proxy 写入和凭据相关写操作按 account ID 使用 keyed async lock。批量任务在 service 内按排序 ID 原子 claim，并查询 active scope 二次确认；冲突为 `409 account_operation_in_progress`。搜索默认不抢写锁，除非 adapter 声明会改变账号会话/积分。

计划使用 `zoneinfo` 校验 IANA timezone。tick 在短事务内检查 enabled、`next_run_at <= now`、`last_run_local_date != current_local_date`、`running_task_id IS NULL`，然后创建 signin task 并写日期/任务 ID，因此跨日、重启和重复 tick 只触发一次。启动清理指向终态/不存在任务的 running_task_id；当日逾期最多补一次，不追补过去日期。

## 5. API v1

### 任务

```text
POST /api/v1/tasks/register
POST /api/v1/tasks/signin
POST /api/v1/tasks/profile-sync
POST /api/v1/tasks/search-image
POST /api/v1/tasks/search-text
GET  /api/v1/tasks
GET  /api/v1/tasks/{id}
GET  /api/v1/tasks/{id}/events?after_seq={n}
GET  /api/v1/tasks/{id}/result?cursor={opaque}
POST /api/v1/tasks/{id}/pause
POST /api/v1/tasks/{id}/resume
POST /api/v1/tasks/{id}/cancel
POST /api/v1/tasks/{id}/retry
```

五种创建操作成功均返回 HTTP 202：

```json
{"task_id":"…","status":"queued","events_url":"/api/v1/tasks/…/events"}
```

- register 保存校验后且脱敏的数量、engine、代理和间隔等输入；生成 credential 不出现在普通 task/result/event。
- signin/profile-sync 接受一个或多个 account ID；scope 冲突返回 409。
- search-image 接受 multipart，持久化受控输入引用，不把无界 bytes 放 task JSON；search-text 保存 query 与 continuation。
- task list 支持 kind/status/account/cursor；详情给进度、阶段、汇总、安全错误与中断记录；大结果走明确 result cursor。

### SSE

`GET /tasks/{id}/events` 返回 `text/event-stream`：先发 `after_seq` 后的持久化 backlog，再发 live event。每条事件 `id=seq`、`event=event_type`、data 是脱敏 JSON。客户端用 `Last-Event-ID` 或 `after_seq` 重连并按 `(task_id,seq)` 去重。

历史已清理导致无法补拉时返回明确 `cursor_expired`，客户端先获取 task snapshot/可用范围并提示历史缺口，不能静默跳过。SSE 失败只能显式离线并允许手动 snapshot/reconnect，禁止暗退回固定轮询。

### 支撑接口

```text
GET  /api/v1/accounts?query=&status=&cursor=
GET  /api/v1/accounts/{id}
PATCH /api/v1/accounts/{id}
DELETE /api/v1/accounts/{id}
POST /api/v1/accounts/{id}/credentials/reveal
GET  /api/v1/schedules/signin
PUT  /api/v1/schedules/signin
GET  /api/v1/diagnostics
POST /api/v1/maintenance/backups
POST /api/v1/maintenance/exports
POST /api/v1/maintenance/cleanup/preview
POST /api/v1/maintenance/cleanup
```

所有 cursor/筛选/排序字段必须由 DTO 明示。credentials reveal 是唯一可返回 password/完整 proxy 的显式动作；复制在前端消费一次性结果。普通列表、详情、任务、日志、错误和默认导出均禁止 credential；记录不含 secret 的本地审计摘要。

错误固定为：

```json
{"code":"stable_machine_code","message":"可读原因","details":{"field":"…","retryable":true}}
```

分类 validation、not found、state conflict、engine unavailable、network、remote business、cancelled 和 internal；不得返回 repr、堆栈、cookie、headers、password 或完整 proxy。

## 6. Vue/Vite 体验

### 四工作区

| 工作区 | 主要内容 |
|---|---|
| 总览 | 账号健康、积分、签到、引擎/连接、计划、最近任务、空库引导 |
| 账号 | 搜索/筛选/分页、表格/卡片、批量签到/资料同步、代理摘要、详情 drawer、诊断 |
| 任务 | 注册/签到/资料/搜索统一列表、进度、事件、结果、错误、重试和中断记录 |
| 搜索 | 搜图/文字 Tab、账号/引擎/积分预检、任务进度、结果复制/详情/分页 |

AppShell 内的 `TaskTray` 不随路由卸载，显示活跃任务、阶段和 `connected/reconnecting/offline/cursor-expired`。连接中断时显示“正在恢复事件流，任务仍在后台运行”，不把 task 改为 failed。

FormDrawer/FormSheet 替换所有 prompt/alert；ConfirmDialog 承担删除/取消/清理；Toast 只做短提示且不抢焦点。loading、empty、partial、failed、cancelled、interrupted 和可恢复失败均有统一状态组件与下一步动作。

### 响应式与可访问性

| 断点 | 体验 |
|---|---|
| `>=1200px` | 232–256px sidebar、高密度表格、右侧 drawer、右下 tray |
| `768–1199px` | 72px 可展开 rail、隐藏次要列、底部浮条 tray |
| `<768px` | 四项文字底部导航、单列卡片、全宽 sheet、底部批量栏 |

390px 是强制验收视口：主页面只纵向滚动，`scrollWidth <= clientWidth`，fixed nav/tray/batch bar 预留 safe-area 与内容 offset。长 URL/错误/日志可换行或展示层折叠，但不得裁剪持久化数据。

- 使用系统字体和构建时本地 SVG/`LocalIcon`，不依赖远程字体或 CDN；图标缺失有文字兜底。
- 使用语义 color/spacing/z-index/motion token；普通文本对比度至少 4.5:1；状态使用图标+文字+颜色。
- 提供 skip link、单一 h1、连续 headings、语义 nav/main/section/button、label、aria-label、caption/scope/aria-sort。
- 触控目标至少 44×44px，间隔至少 8px；focus ring 2–4px；drawer 支持 focus trap、Esc、遮罩关闭和焦点返回。
- `aria-live=polite` 播报任务/SSE/复制，字段错误使用 role=alert；动效仅 opacity/transform、150–320ms，遵守 reduced motion，不禁用缩放。

## 7. 搜索、分页与恢复

搜图阶段为 `selecting -> preflight -> uploading -> remote_pending -> parsing -> succeeded/partial/failed/cancelled/interrupted`；`empty` 是 succeeded 结果中的 `result_state`，不是新的任务状态。未知进度不得伪造百分比。搜图支持键盘 label、点击、拖放和粘贴等价路径，预览可替换/移除。

结果契约为 `items`、`loaded_count`、`complete`、`next_cursor`/`has_more`；total 未知为 null。远端只有 page 时由 adapter 映射 continuation。UI 可加载更多、按需渲染或虚拟 DOM，但不得使用 20/50 或其他固定数字静默丢弃；追加失败保留已有结果并给重试动作。

搜索输入只保存为受控临时/持久引用，绝不写入 task list/localStorage 或 URL；完成、取消、清理按生命周期处理。query/tab/cursor 的 URL 状态不含 credential，查询写 URL 必须是用户可控的本地偏好，并避免进入敏感日志。

## 8. 迁移、维护、诊断和安全

### 迁移

只有目标 `WHOSTV_DB`/默认文件**不存在**才发现 legacy `accounts.db`。目标存在（包括空库）绝不覆盖、替换或合并。

迁移在同目录临时 DB 执行：只读验证 legacy schema，显式插入旧 `id,username,password,whos_id,nickname,invite_code,points_balance,proxy,status,last_signin_at,last_signin_result,created_at`，补 `updated_at`，校验行数/ID/username/积分摘要，更新 sqlite_sequence，最后原子 rename。失败删除临时目标、保留源库、记录 migration_failed 并显示真实原因；不得静默创建空库冒充成功。已有目标但 schema 旧时走独立版本 migration，先备份/临时验证再更新 user_version，绝不混用 legacy copy。

### 维护

- backup 用 SQLite 一致性快照，临时写入、可打开校验、原子命名，默认不覆盖。
- 默认 export 是安全 JSON/CSV，禁止 password/proxy auth；credential export 是明确高风险动作，展示路径、风险和确认。
- cleanup 先 preview 资源/状态/范围/计数，用户显式选择；不设无依据默认保留天数或数量。非终态任务、未确认搜索输入和账号不能被连带删除。

### 诊断与监听

诊断展示 runtime、DB/schema/WAL/外键/计数、迁移、依赖/浏览器、引擎、计划/任务/SSE、安全与监听地址。远端连通性只由用户触发；错误分类且脱敏。

默认监听 `127.0.0.1`。`0.0.0.0` 或其他非回环地址时，启动日志、health/diagnostics 和总览 banner 同时警告“服务可被局域网访问”，给出改回回环动作。数据库、备份和 credential 文件采用本地用户私有权限。

## 9. 工程化、文档和兼容启动

- Python 侧加入 FastAPI/ASGI 所需依赖，保留 `whostv`、`whostv-register`、`whostv-signin` CLI 名称。`uv run whostv` 默认启动新版服务，`--host --port --db --engine` 仍可完成日常启动。
- 前端 scripts 至少提供 `dev`、`build`、`preview`、`test`、`typecheck`、`lint`。Vite dev proxy 仅开发期使用，production build 由 FastAPI 提供。
- `.pre-commit-config.yaml` 包含无网络通用检查、ruff format/check；pyright、前端 lint/typecheck 与完整回归作为本地/CI 门禁，hook 不下载依赖。
- README 重写为架构/单进程边界、安装启动、四工作区/任务/SSE、`/api/v1`、迁移维护、安全、测试和引擎限制。旧 `/api/*` 文档删除或明确标记为历史不兼容。

## 10. 测试与验收

| 编号 | 覆盖与证据 |
|---|---|
| 1 | 空库、依赖诊断、初始化：pytest integration + Playwright |
| 2 | 注册刷新/切页/pause/cancel/retry/restart：TaskService、SQLite 复启、E2E |
| 3 | 批量签到成功/已签到/partial/网络失败：engine fake、事件与 UI 断言 |
| 4 | 计划跨日/timezone/restart/一次性：时钟注入和 SQLite claim 测试 |
| 5 | 账号筛选/分页/批量和移动：API cursor + 390px `scrollWidth` |
| 6 | SSE 断线/重连/补拉/乱序/cursor expired：mock SSE + store/E2E |
| 7 | 普通接口/日志/错误脱敏：DTO 契约 + 递归 secret scanner |
| 8 | 搜图/文字完整/empty/分页/可恢复失败：adapter fake + UI 加载更多 |
| 9 | CLI/构建：`uv run whostv --help`、db/engine 参数、Vite build、FastAPI static smoke |

门禁：`pytest`、`ruff`、`pyright`、Vitest、TypeScript、ESLint、Vite build、Playwright（桌面和 390px），另加 axe/对比度/键盘/reduced-motion。设计中的预期不等于测试已通过。

## 11. 实施顺序与回滚

评审通过后按依赖拆分：

1. FastAPI/lifespan、SQLite migrations/repositories、诊断、CLI。
2. 任务状态机、事件/SSE、executor、重启恢复、计划和互斥。
3. v1 DTO/脱敏/credential/维护 API 与后端测试。
4. Vue/Vite 壳、router/store/TaskTray/local icons。
5. 总览、账号、任务、搜索、抽屉与响应式。
6. 迁移副本、备份恢复、SSE/安全/E2E、README/pre-commit/CI。

迁移回滚依赖“源库不改 + 临时目标 + 原子 rename + 备份”；应用回滚切换整套构建与数据库备份，禁止混用新旧 schema。提交、发布和推送不属于本设计阶段。

## 12. 评审清单

- [x] `/api/v1` 不兼容边界与 CLI 保留范围已作为默认设计决策记录。
- [x] queued 不自动执行、重启 interrupted、retry 新建任务的语义已冻结；`empty` 仅是结果子状态。
- [x] 本地 credential reveal 安全模型已明确为无主密码/无用户认证下的显式本机动作。
- [x] 目标存在时不迁移 legacy 的严格规则已明确，旧库源文件保留。
- [x] account/result cursor、查询隐私、输入生命周期和 reveal 审计字段已给出实现前必须冻结的契约边界。
- [x] 迁移副本、SSE、脱敏、390px、计划时区和备份恢复已进入验收矩阵。

## 13. T8 终审结论

基于当前源码盘点、四份设计工作稿和 C1/C2 集中检查，本 spec 已逐项覆盖用户提出的架构、API、状态、迁移、安全、UX、响应式、搜索、SSE、工程门禁和九类验收要求；未发现需要改写总体方案的遗漏。实现证据、真实迁移副本、浏览器布局、SSE、脱敏和性能测试仍属于后续实施门禁，不能从本设计推断为已通过。

本 goal 在“设计交付完成”处结束：下一步应由用户/项目评审确认本 spec，确认后再另行拆分实现任务；本轮不提交、不发布、不推送，也不改业务代码。
