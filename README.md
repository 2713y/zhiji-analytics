# 织机 · 演出服装租赁数据分析平台

面向演出服装租赁门店的一体化后台：**扫码入库/出库**、订单与库存联动、经营看板、以及带沙盒隔离的 LLM 数据助手。
后端 FastAPI + SQLAlchemy 2.0，前端 Vue 3 + Element Plus + ECharts；生产形态是单容器（前后端同源）+ Redis 缓存/限流，为 2G/4G 国内学生机设计。

## 架构

```
                     ┌──────────────────────────── 单个 Docker 容器（512 MiB）────────────────────────────┐
  浏览器 ──────────► │  FastAPI (uvicorn)                                                                  │
  (桌面 /scan 手机)   │   ├── /api/v1/scan-events   扫码事件（幂等、行锁、状态机）   staff / manager        │
                     │   ├── /api/v1/orders        订单 + 订单项 + 库存事件，同一事务                       │
                     │   ├── /api/v1/garments      服装档案 / 二维码标签签发                                │
                     │   ├── /api/v1/dashboard     看板聚合（L1 进程内 + L2 Redis 两级缓存）               │
                     │   ├── /api/v1/analytics     趋势 / 品类排行 / 地形 / 利用率                          │
                     │   ├── /api/v1/assistant     自然语言问数（沙盒只读库 + 云端 LLM / Ollama / 规则兜底）│
                     │   ├── /api/v1/auth          演示身份 JWT（viewer / staff / manager）                 │
                     │   └── /api/v1/events        SSE 推送数据版本变更                                      │
                     │  静态资源：frontend/dist（同源托管，省一套 nginx）                                   │
                     └───────────┬──────────────────────────────────────────────┬──────────────────────────┘
                                 │                                             │
                        ┌────────▼────────┐                          ┌─────────▼─────────┐
                        │ SQLite / MySQL  │                          │ Redis（可选）      │
                        │ 16.4 万行冻结库 │                          │ L2 缓存 + 限流计数 │
                        └─────────────────┘                          └───────────────────┘
```

## 功能一览

| 能力 | 说明 |
| --- | --- |
| 扫码流转 | 前端 html5-qrcode 扫服装二维码（摄像头 / 上传图片 / 一键演示样本 / 手动输入四通道），`POST /api/v1/scan-events` 幂等落库，库存事件与服装状态在一个事务内更新 |
| 订单与库存 | 订单项、可用库存、状态机迁移（`PENDING → STOCK_IN → RENTED → RETURNED …`），非法迁移返回 409 |
| 经营看板 | 汇总、趋势、品类排行、30 天地形、利用率；进程内 L1 + 版本化 L2（Redis 可选）双层缓存 |
| LLM 助手 | 自然语言问数，走沙盒只读库；支持云端 OpenAI 兼容端点 / 本地 Ollama / 纯规则兜底，带每日配额熔断 |
| 身份与权限 | JWT（demo 身份一键切换）+ 角色（viewer/staff/manager/admin），写请求可强制鉴权 |
| 通知 | SSE 推送数据版本变更，前端看板自动刷新 |

## 四大后端工程亮点

1. **并发写入的顺序即正确性**：所有写路径统一“事务开头先取行锁、再跑状态机校验”，`system_meta.data_version` 的递增放在事务末尾；SQLite 额外开启 `BEGIN IMMEDIATE`。压测里旧实现（先校验后加锁 + 延迟事务）在同一件服装被 8 线程抢扫时**实测出现过 2–4 次越权状态迁移**，当前实现恒为 0 次——细节与三档对照见 [docs/BENCHMARK.md](docs/BENCHMARK.md)。
2. **自增主键替代 `max(id)+1`**：服装/订单先用临时编码插入拿自增 ID，同事务内回填正式编码（`LF-000123` / `ZJ20260101000123`），并发下不会撞主键，且失败校验全部前置、不浪费自增号（既有单测的 `garment_id == 5` 断言仍然成立）。
3. **两级缓存与按需降级**：L1 是进程内弱引用 LRU（保证 `second is first` 的对象身份断言），L2 是带 `data_version` 的 Redis 键；Redis 不可达自动降级不报错，写操作推进版本号后旧缓存自然失效。
4. **鉴权、限流、沙盒三件套都在异常体系内**：401/403/429 一律抛 `BusinessError`，全站错误体固定为 `{code, message, details}`；LLM 每日配额耗尽时平滑降级到规则路由；管理员可凭 `X-Admin-Token` 一键把库重置回基准数据，沙盒按小时自动自愈。

## 目录结构

```
backend/app
  api/          # 路由：scan / garments / orders / dashboard / analytics / assistant / auth / admin / events
  core/         # 配置、数据库、缓存、限流、JWT、LLM 客户端
  importers/    # 冻结 CSV 导入器（勿改，见「红线」）
  services/     # 业务服务：scan / mutations / orders / garments / analytics / sandbox …
  schemas/      # Pydantic 请求响应模型
backend/scripts # benchmark_concurrency.py 压测脚本
backend/tests   # pytest 用例（161 passed，覆盖率 89%）
frontend/src    # Vue 3 应用（views / api / composables / stores）
migrations      # Alembic 迁移（alembic upgrade head）
docker/         # entrypoint.sh：等库 -> 迁移 -> 空库才导种子 -> 启 uvicorn
scripts/        # backup.sh / restore.sh / healthcheck.sh / smoke_browser.mjs
zhiji-data-v1   # 163,938 行冻结数据集（CSV + JSON）
docs/BENCHMARK.md
docs/DEPLOY-ALIYUN.md  # 阿里云香港部署手册（免备案 + HTTPS + 备份 + 监控）
docs/SECURITY-AUDIT.md # 依赖安全审计报告（OSV 真扫，含残余风险判断）
deploy-cn.sh    # 国内低配服务器三分钟上线脚本
HANDOFF-DELIVERY.md  # 交接文档：交付内容、关键决策、运维手册、已知限制
```

## 实测数据（节选）

完整方法与全部数字见 [docs/BENCHMARK.md](docs/BENCHMARK.md)，以下为本机实测（16.4 万行真实数据、SQLite WAL）：

| 场景 | 结果 |
| --- | --- |
| 分析查询冷路径 | 1.3–53 ms（重聚合接口最慢：利用率 ~53 ms、品类排行 ~34 ms） |
| L1 命中 | 0.3–0.6 ms（≈1,800–3,300 QPS），相对冷路径提速 4–106× |
| 并发扫码写入 | 1/4/8/16 线程全部成功，`data_version`、事件表行数、服装状态三方一致 |
| 热点行抢扫（8 线程同扫一件） | 成功 1 次 / 409 冲突 63 次 / 5xx 0 次；旧实现出现 2–4 次越权迁移 |

## 快速开始

### 1. 配置

```bash
cp .env.example .env    # 至少替换 ZHIJI_DATABASE_URL / ZHIJI_QR_SECRET / ZHIJI_JWT_SECRET
```

`ZHIJI_DATABASE_URL` 支持 MySQL（`mysql+pymysql://user:pass@host:3306/zhiji?charset=utf8mb4`）与 SQLite（`sqlite+pysqlite:///./zhiji.db`）。
本地无 MySQL 时用 SQLite 最省事：

```bash
export ZHIJI_DATABASE_URL="sqlite+pysqlite:///./zhiji.db"
export ZHIJI_QR_SECRET="dev-qr-secret-at-least-16-chars"
export ZHIJI_JWT_SECRET="dev-jwt-secret-at-least-32-chars-long"
```

### 2. 后端

```bash
uv sync                                   # 依赖（含 dev 组）
uv run alembic upgrade head               # 建表
uv run zhiji-import --data-dir zhiji-data-v1/generated_data --replace   # 导入 16.4 万行种子数据
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```

- 健康检查：`GET /api/v1/health`
- 演示身份/令牌：`POST /api/v1/auth/demo-token`

### 3. 前端

```bash
cd frontend
npm ci
npm run dev        # http://127.0.0.1:5173，Vite 代理 /api 到 8000
# 或 npm run build，产物由 ZHIJI_FRONTEND_DIST=frontend/dist 挂载到后端同源提供
```

Windows 上也可用 `./start-windows.ps1 -DatabaseUrl "mysql+pymysql://..."` 一键构建前端并起服务。

只想在本机看一眼、不想碰 MySQL 和手工导数据时，Windows 上双击 `start-local.cmd`（或 `powershell -File ./start-local.ps1`）即可：脚本自动建表、首次启动导入 16.4 万行种子、复用已有前端构建，启动成功后自动打开 `http://127.0.0.1:8000`。
可用 `-Port 8100` 换端口、`-Rebuild` 强制重建前端、`-ReplaceData` 重置演示数据；QR/JWT 等密钥使用固定开发值，请勿带到公网。

## 三分钟无域名上线（2G/4G 国内云服务器）

不需要域名、不需要 HTTPS、不需要 GPU，一台 `http://<公网IP>:8000` 的机器即可对外演示：

```bash
# 服务器上（root 或 sudo）
git clone --depth 1 https://github.com/2713y/zhiji-analytics.git
cd zhiji-analytics
./deploy-cn.sh
```

`deploy-cn.sh` 会：装 Docker（阿里云镜像源）→ 生成带随机密钥的 `.env` → `docker compose up -d --build`（多阶段构建，前端在 Node 22 阶段构建、运行时只有 Python）→ 健康检查 → 打印访问地址与管理令牌。

手工等价步骤：

```bash
docker compose up -d --build          # app 512 MiB / 1 CPU + redis 96 MiB LRU
docker compose logs -f app
```

- 默认 SQLite 落在 `zhiji-data` 卷；换 MySQL：`docker compose --profile mysql up -d`，并把 `ZHIJI_DATABASE_URL` 指到 `mysql:3306`（`--innodb-buffer-pool-size=256M --max-connections=100`）。
- 容器启动流程见 [docker/entrypoint.sh](docker/entrypoint.sh)：等库 → `alembic upgrade head` → **空库才导入**种子数据（重启不会重复灌）→ 起 uvicorn。
- 低内存措施：`MALLOC_ARENA_MAX=2`、`OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=1`、默认 1 worker（`ZHIJI_WORKERS=2` 可开双 worker，约多 120 MiB）、`--limit-concurrency 64`、前端静态资源后端同源托管。
- 云厂商安全组只需放行 **22/80/443**；套 Nginx 时把 `ZHIJI_PUBLIC_PORT` 写成 `127.0.0.1:8000`，不要让 8000 直接对公网开放。
- 公网部署默认关闭接口文档（`/docs`、`/redoc`、`/openapi.json` 全部 404），本地调试再设 `ZHIJI_ENABLE_DOCS=true`。
- 无域名时手机浏览器会禁用摄像头，扫码页提供「上传二维码图片」兜底；要真正用摄像头扫码，按 [docs/DEPLOY-ALIYUN.md](docs/DEPLOY-ALIYUN.md) 在中国香港地域绑定域名并签免费 HTTPS 证书。
- 运维脚本：`./scripts/backup.sh`（SQLite 在线备份 / MySQL `mysqldump`，自动清理 7 天前）、`./scripts/restore.sh <备份文件>`、`BASE_URL=https://… ./scripts/healthcheck.sh`（存活拨测，可直接挂云监控）。

## 测试与压测

```bash
uv run pytest -q                                   # 161 passed
uv run pytest --cov=backend/app -q                 # 覆盖率 89%
uv run python backend/scripts/benchmark_concurrency.py --out docs/BENCHMARK.md
uv run --no-sync python -m backend.scripts.dependency_audit  # 依赖漏洞扫描（OSV）
node scripts/smoke_browser.mjs --base http://127.0.0.1:8000   # 无头浏览器冒烟
```

压测脚本自建临时 SQLite 库、用冻结导入器灌满 163,938 行真实数据，依次测：
分析查询冷/L1/L2 延迟（median/p95/p99）、1/4/8/16 线程并发扫码写入、以及「同一件服装被并发抢扫」的热点行竞争，
并给出 `legacy`（旧加锁顺序 + 延迟事务）/ `baseline`（只修数据库层）/ `current` 三档对照，把“锁顺序”与“事务隔离”两个变量分开验证。

`scripts/smoke_browser.mjs` 用本机 Chrome 的无头模式（零依赖，走 CDP）逐页打开六个路由，
采集控制台错误、未捕获异常、4xx/5xx 与失败请求，并把 1440×900 截图写到 `docs/screenshots/`；
任何一页出现错误即退出码 1。最近一次运行：6 页全部通过，控制台错误 0 条、失败请求 0 条。

## CI

`.github/workflows/ci.yml` 三个 job：

1. **后端测试 + 迁移** —— `uv sync --frozen` → `pytest` → `alembic upgrade head`（SQLite）→ 压测脚本小规模冒烟；
2. **前端类型检查 + 构建** —— Node 22 `npm ci` → `vue-tsc --noEmit` → `vite build`；
3. **镜像构建** —— buildx 构建镜像（不推送），用 GHA 缓存。

CI 统一注入 `NO_PROXY=127.0.0.1,localhost`，避免本地回环请求被宿主代理劫持；需要凭据的步骤（迁移、压测冒烟）在自己步骤内声明 `ZHIJI_*` 密钥，
测试步骤保持干净环境，这样 `conftest.py` 注入的 pytest 专用密钥不会被顶掉。

## 主要配置项

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ZHIJI_DATABASE_URL` | 必填 | MySQL 或 SQLite 连接串 |
| `ZHIJI_REDIS_URL` | 空 | 为空时 L2 缓存与限流降级为进程内实现 |
| `ZHIJI_QR_SECRET` | 必填 | 扫码载荷 HMAC 签名密钥 |
| `ZHIJI_JWT_SECRET` / `ZHIJI_JWT_EXPIRE_MINUTES` | 必填 / 480 | JWT 签名与有效期 |
| `ZHIJI_AUTH_ENFORCE_WRITES` | `true` | 写请求是否强制鉴权 |
| `ZHIJI_ADMIN_RESET_TOKEN` | 空 | `X-Admin-Token` 头所需的管理员令牌 |
| `ZHIJI_SANDBOX_AUTO_RESET_HOURS` | 0（Compose 为 6） | 演示沙盒定期重置回基准种子数据的间隔（小时），0 关闭 |
| `ZHIJI_RATE_LIMIT_WRITE_PER_MIN` / `_LLM_PER_MIN` | 30 / 10 | 写请求与 LLM 的滑动窗口限流 |
| `ZHIJI_TRUST_PROXY_HEADERS` | `false` | 仅在可信反代（如 Nginx）后设为 `true`，防止直连伪造 `X-Forwarded-For` 绕过限流 |
| `ZHIJI_LLM_BASE_URL` / `_API_KEY` / `_MODEL` | 空 | OpenAI 兼容端点；留空回退 Ollama → 规则引擎 |
| `ZHIJI_LLM_DAILY_QUOTA` | 300 | LLM 每日调用配额 |
| `ZHIJI_CACHE_TTL_SECONDS` | 600 | L2 缓存 TTL |
| `ZHIJI_ENABLE_DOCS` | `false` | 公网默认关闭 `/docs`、`/redoc`、`/openapi.json` |
| `ZHIJI_PUBLIC_PORT` | 8000 | 宿主机端口；套 Nginx 时写 `127.0.0.1:8000` |
| `ZHIJI_FRONTEND_DIST` | 空 | 填入 `frontend/dist` 即由后端托管前端 |
| `ZHIJI_WORKERS` / `ZHIJI_LIMIT_CONCURRENCY` | 1 / 64 | 容器内 uvicorn worker 数与并发上限 |
| `TZ` | `Asia/Shanghai` | 容器时区（镜像内已装 tzdata） |

完整清单见 `.env.example`。

## 红线与约定

- **不要修改 `backend/app/importers/csv_import.py`**：它是与 16.4 万行冻结数据集绑定的契约，导入结果被压测与 CI 复用。
- **保持既有单测通过**：改动业务逻辑前后都跑 `uv run pytest -q`；新增能力请补用例而不是放宽断言。
- **代理环境**：所有本地回环调用（前端代理、健康检查、CI 冒烟）必须守住 `NO_PROXY=127.0.0.1,localhost`，否则会被系统代理拦成 502。
- **SQLite 与行锁并发**：`backend/app/core/database.py` 把 SQLite 的写事务改为 `BEGIN IMMEDIATE`，业务写路径统一在事务开头先锁目标业务行（`Garment` / `RentalOrder`）、校验通过并写入后再于事务末尾递增 `system_meta.data_version`——MySQL 靠前置业务行锁防并发越权，SQLite 靠 `BEGIN IMMEDIATE` 串行化写事务（SQLite 会静默忽略 `SELECT ... FOR UPDATE`），两层缺一不可。改锁顺序前请先跑 `docs/BENCHMARK.md` 里的热点行场景。

## 致谢

界面与业务原型来自课程团队作业（织机演出服装租赁），本仓库在此基础上完成了生产化重构：并发正确性、两级缓存与限流、JWT/RBAC 与沙盒、扫码与身份切换、16.4 万行压测与单容器部署。感谢原型团队把数据模型与交互先跑通。
