# 织机 · 演出服装租赁数据分析平台

面向演出服装租赁门店的一体化后台：**扫码入库/出库**、订单与库存联动、经营看板、以及带沙盒隔离的 LLM 数据助手。
后端 FastAPI + SQLAlchemy 2.0，前端 Vue 3 + Element Plus + ECharts，生产形态是单容器（前后端同源）+ Redis 缓存/限流。

## 功能一览

| 能力 | 说明 |
| --- | --- |
| 扫码流转 | 前端 html5-qrcode 扫服装二维码，`POST /api/v1/scan-events` 幂等落库，库存事件与服装状态在一个事务内更新 |
| 订单与库存 | 订单项、可用库存、状态机迁移（`PENDING → STOCK_IN → RENTED → RETURNED …`），非法迁移返回 409 |
| 经营看板 | 汇总、趋势、品类排行、30 天地形、利用率；进程内 L1 + 版本化 L2（Redis 可选）双层缓存 |
| LLM 助手 | 自然语言问数，走沙盒只读库；支持云端 OpenAI 兼容端点 / 本地 Ollama / 纯规则兜底，带每日配额 |
| 身份与权限 | JWT（demo 身份切换）+ 角色（staff/manager/admin），写请求可强制鉴权 |
| 通知 | SSE 推送数据版本变更，前端看板自动刷新 |

## 目录结构

```
backend/app
  api/          # 路由：scan_events / garments / orders / dashboard / assistant / auth / admin
  core/         # 配置、数据库、缓存、限流、JWT、LLM 客户端
  importers/    # 冻结 CSV 导入器（勿改，见「红线」）
  services/     # 业务服务：scan / mutations / orders / garments / analytics / sandbox …
  schemas/      # Pydantic 请求响应模型
backend/scripts # benchmark_concurrency.py 压测脚本
backend/tests   # pytest 用例
frontend/src    # Vue 3 应用（views / api / composables / stores）
migrations      # Alembic 迁移（alembic upgrade head）
zhiji-data-v1   # 163,938 行冻结数据集（CSV + JSON）
docs/BENCHMARK.md
```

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

## 测试与压测

```bash
uv run pytest -q                                   # 156 passed
uv run python backend/scripts/benchmark_concurrency.py --out docs/BENCHMARK.md
```

压测脚本自建临时 SQLite 库、用冻结导入器灌满 163,938 行真实数据，依次测：
分析查询冷/L1/L2 延迟、1/4/8/16 线程并发扫码写入、以及「同一件服装被并发抢扫」的热点行竞争。
结论与全部数字见 [docs/BENCHMARK.md](docs/BENCHMARK.md)，其中包含并发写冲突的**修复前后对照**：旧实现在「同一件服装被 8 线程抢扫」时稳定复现越权状态迁移（多次运行复现 2–4 次，取决于调度），当前实现恒为 0 次。

## 低内存 Docker 部署

```bash
docker build -t zhiji-analytics:local .          # 多阶段：node 构建前端 → python 运行
docker compose up -d                              # app 512MB / 1 CPU，redis 96MB LRU
docker compose logs -f app
```

容器侧的低内存措施：`MALLOC_ARENA_MAX=2`、`OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=1`、uvicorn 单 worker、
`--limit-concurrency 64`、前端静态资源由后端同源托管（省一套 nginx）、SQLite 落 `/data` 卷。
`ZHIJI_DATABASE_URL`、`ZHIJI_REDIS_URL`、`ZHIJI_SEED_DATA_DIR` 均可在 compose 或 `.env` 中覆盖。

## CI

`.github/workflows/ci.yml` 三个 job：

1. **backend** —— `uv sync --frozen` → `pytest` → `alembic upgrade head`（SQLite）→ 压测脚本小规模冒烟；
2. **frontend** —— Node 20 `npm ci` → `npm run build`（含 `vue-tsc` 类型检查）；
3. **docker** —— buildx 构建镜像（不推送），用 GHA 缓存。

CI 环境统一注入 `NO_PROXY=127.0.0.1,localhost` 与测试用的 `ZHIJI_*` 密钥，避免本地回环请求被系统代理劫持。

## 主要配置项

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ZHIJI_DATABASE_URL` | 必填 | MySQL 或 SQLite 连接串 |
| `ZHIJI_REDIS_URL` | 空 | 为空时 L2 缓存与限流降级为进程内实现 |
| `ZHIJI_QR_SECRET` | 必填 | 扫码载荷 HMAC 签名密钥 |
| `ZHIJI_JWT_SECRET` / `ZHIJI_JWT_EXPIRE_MINUTES` | 必填 / 480 | JWT 签名与有效期 |
| `ZHIJI_AUTH_ENFORCE_WRITES` | `true` | 写请求是否强制鉴权 |
| `ZHIJI_ADMIN_RESET_TOKEN` | 空 | `X-Admin-Token` 头所需的管理员令牌 |
| `ZHIJI_SANDBOX_AUTO_RESET_HOURS` | 6 | LLM 沙盒定期重置间隔，0 关闭 |
| `ZHIJI_RATE_LIMIT_WRITE_PER_MIN` / `_LLM_PER_MIN` | 30 / 10 | 写请求与 LLM 的滑动窗口限流 |
| `ZHIJI_LLM_BASE_URL` / `_API_KEY` / `_MODEL` | 空 | OpenAI 兼容端点；留空回退 Ollama → 规则引擎 |
| `ZHIJI_LLM_DAILY_QUOTA` | 300 | LLM 每日调用配额 |
| `ZHIJI_CACHE_TTL_SECONDS` | 600 | L2 缓存 TTL |
| `ZHIJI_FRONTEND_DIST` | 空 | 填入 `frontend/dist` 即由后端托管前端 |

完整清单见 `.env.example`。

## 红线与约定

- **不要修改 `backend/app/importers/csv_import.py`**：它是与 16.4 万行冻结数据集绑定的契约，导入结果被压测与 CI 复用。
- **保持既有单测通过**：改动业务逻辑前后都跑 `uv run pytest -q`；新增能力请补用例而不是放宽断言。
- **代理环境**：所有本地回环调用（前端代理、健康检查、CI 冒烟）必须守住 `NO_PROXY=127.0.0.1,localhost`，否则会被系统代理拦成 502。
- **SQLite 并发**：`backend/app/core/database.py` 把 SQLite 的写事务改为 `BEGIN IMMEDIATE`，并让业务事务在开头就拿 `system_meta.data_version` 行锁——两层缺一不可（SQLite 会静默忽略 `SELECT ... FOR UPDATE`）。改锁顺序前请先跑 `docs/BENCHMARK.md` 里的热点行场景。
