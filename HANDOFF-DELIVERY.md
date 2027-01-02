# 交接文档 · 织机 Analytics 生产化改造与上线

> 交接时间：**2027-01-02** ｜ 读者：接手本项目的下一位工程师 / agent
> 配套文档：[SPEC.md](SPEC.md)（需求与验收）、[HANDOFF.md](HANDOFF.md)（原始任务书，Step 1–2 已完成）、[README.md](README.md)（对外介绍）
> 一句话现状：**Step 3–7 全部完成并已上线阿里云香港**。后端并发锁重构、Redis 缓存与限流、JWT 沙盒、前端扫码与身份切换、16.4 万行压测报告、低内存 Docker Compose + GitHub Actions CI 均已交付；仓库 `2713y/zhiji-analytics@045b269`，CI 全绿，线上 HTTPS 可用、数据完整、每日自动备份。

---

## 1. 交付状态速览

| 维度 | 状态 | 证据 |
|---|---|---|
| 代码 | `main @ 045b269`，工作区干净 | `git status` 为空，本地 = `origin/main` |
| 提交量 | 自基线 `3d1e756` 起 **22 个提交**，82 个文件变更（+6,699 / −475），其中新增 47 个 | `git diff --shortstat 3d1e756..HEAD` |
| 后端测试 | **161 passed**（含新增并发/缓存/鉴权/运维脚本用例） | `uv run --no-sync python -m pytest -q` |
| 前端 | `vue-tsc` 类型检查 + `vite build` 通过；headless Chrome 六页冒烟 0 错误 | `npm run build`、`node scripts/smoke_browser.mjs` |
| CI | 3 个 job（后端测试+迁移+压测冒烟 / 前端类型检查+构建 / 镜像构建）全绿 | GitHub Actions，`045b269` 及之前三连绿 |
| 压测 | `docs/BENCHMARK.md` 可复现，含修复前后三实现对照 | `benchmark_concurrency.py` |
| 线上 | `https://47-238-245-188.sslip.io`，容器 healthy，HTTPS 200 | `/api/v1/health` → `{"status":"ok","database":"ok"}` |
| 数据 | 种子 163,938 行（garments 1,200 / orders 10,000 / events 120,228） | 容器内 `/data/zhiji.db` |
| 备份 | 每日 03:30 自动备份 + 7 天保留，已实测产出 20 MB dump | `/var/backups/zhiji/` |

---

## 2. 不可逾越的红线与遵守证据

原始任务书（`HANDOFF.md`）规定了四条红线，本阶段全部遵守，后续改动请继续遵守：

1. **不得修改 `backend/app/importers/csv_import.py`**（导入语义由数据契约决定，改它会让压测基线失真）。
   证据：`git log 3d1e756..HEAD -- backend/app/importers/csv_import.py` 为空。
2. **不得破坏既有单元测试**。新增测试只能新建文件；修改既有断言需说明理由。
   证据：原有 138 条全部保留并通过，净增 23 条（161 总数）。
3. **必须保留 `NO_PROXY` 代理规避**（本机/CI 里 `127.0.0.1` 不走系统代理，否则 TestClient 与健康检查被劫持）。
   证据：`backend/tests/conftest.py` 内置 `setdefault`；`.github/workflows/ci.yml` 顶部 `NO_PROXY: 127.0.0.1,localhost`（**只能写一个**，`NO_PROXY` 与 `no_proxy` 同时出现会让整个 workflow 解析失败，踩过）。
4. **技术选型按 SPEC**：SQLite 主库 + Redis 缓存/限流 + HS256 JWT + html5-qrcode，不擅自换栈。

---

## 3. 工作轨迹（22 个提交，按时间倒序）

| 提交 | 内容 | 为什么 |
|---|---|---|
| `045b269` | `.gitignore` 忽略 `.dsh-pilot/`（本地截图产物） | 保持仓库干净 |
| `b6c9050` | Dockerfile 内创建 `/data` 并 `chown appuser` | 命名卷首建属 root，容器 uid 10001 写不进 SQLite，线上真实踩坑的根因修复 |
| `24b1b77` | 生产加固：`ENABLE_DOCS` 文档开关、TLS 探针、备份/恢复/拨测脚本、部署文档 | 上线前把运维能力补齐 |
| `35c7478` | 依赖审计修复（pytest 9.2、echarts 6.1） | 消除已知漏洞 |
| `da7b47f` | `start-local.ps1/.cmd` 一键本地启动（自动建库播种+开浏览器） | 让非技术用户双击即用 |
| `2ffb81c` | `scripts/smoke_browser.mjs` 零依赖 headless Chrome 冒烟 + 截图 | 前端没有测试框架，用 CDP 补一条可视回归 |
| `12d6cfc` | compose MySQL healthcheck 读容器内 env | 修 `MYSQL_ROOT_PASSWORD` 在 healthcheck 里取不到 |
| `30007c6` | 前端路由未匹配路径回落到看板 | 直接访问 `/dashboard` 曾 404 白屏 |
| `972ae3f` | README：架构图、亮点、实测数字、中文部署指引 | 交付物的门面 |
| `78618f2` | 容器 entrypoint、可选 MySQL profile、`deploy-cn.sh` 一键部署 | 容器要能等待 DB→播种→启动 |
| `0b4ad7c` | 压测脚本输出 p99 与 L1 QPS | p95 不足以描述尾延迟 |
| `50882a8` | README 错别字 | — |
| `9c96f8a` | CI 测试密钥下沉到具体 step | workflow 级 env 会顶掉 conftest 的 `setdefault`，导致 25 条鉴权用例在 CI 上红 |
| `24c77ff` | 删除重复的 `no_proxy` 键 | 大小写不敏感，重复键让 workflow 直接 0 job |
| `d1b3a82` | 低内存镜像 + compose + CI | 交付要求 |
| `ffc4774` | 前端摄像头扫码 + 演示身份切换 | 交付要求 |
| `452b188` | 后端串行化扫码写入、Redis 缓存、JWT、LLM 沙盒 | 交付要求 |
| `ab2fd81` | `HANDOFF.md` | 交接 |
| `4d28b29` | 依赖：云端 LLM、Redis、JWT、Alembic | 支撑上述功能 |
| `c2efaa6` | SPEC：细化 staff/manager 权限 | 权限边界 |
| `872ca06` | 修 `test_scan.py` 挂钟日期抖动 | 测试稳定性 |
| `955a221` | `SPEC.md` | 需求基线 |

---

## 4. 关键设计决策与理由（改之前请先读这一节）

### 4.1 并发锁：先取锁、后校验，并强制 `BEGIN IMMEDIATE`
- **问题**：SQLite **忽略 `SELECT ... FOR UPDATE`**，默认延迟事务允许两个事务都先读到同一件 `PENDING` 服装，于是同一件衣可被成功 `STOCK_IN` 多次（`legacy` 实现实测 **2 次越权状态迁移**）。
- **修法**：`backend/app/services/scan.py` 在整个事务开头先 `_lock_garment`（`.with_for_update(of=Garment)`）+ `_lock_order`，把校验窗口整体纳入锁内；数据库层用 `BEGIN IMMEDIATE` 串行化写。
- **结果**：`current` 实现越权迁移 **0**、409 冲突 63、无 5xx（`docs/BENCHMARK.md` §4.2）。
- **代价**：SQLite 单写者，16 线程吞吐 275 成功/s（1 线程 755/s）。这是**用吞吐换正确性**的自觉选择；换 MySQL/PostgreSQL 走 InnoDB 行锁即不受此限（compose 里有 `mysql` profile，但未做实战压测）。
- **幂等**：同一 `ScanEvent.event_id` 重放直接返回既有结果，不重复写。

### 4.2 缓存：版本化 L1 + L2，Redis 可缺席
- `backend/app/core/cache.py`：键 `zhiji:v1:analytics:rev{data_version}:{key_hash}`，TTL 600 s。
- **版本号驱动失效**：任何写操作 `bump_data_version()`（行锁 + flush），旧版本键自然失效，不做显式删除。
- Redis 未配置/不可达/中途断连 → 自动降级为进程内 L1，功能不中断；`WORKERS>1` 时 L1 不共享，L2 才共享。

### 4.3 限流：Redis 滑动窗口 + 内存兜底
- `backend/app/core/ratelimit.py`：`WINDOW_SECONDS = 60`，Redis pipeline（`ZADD`/`ZREMRANGEBYSCORE`/`ZCARD`）实现滑动窗口；Redis 缺席时用 `_LIMITERS` 内存实现。
- 开关 `ZHIJI_RATE_LIMIT_ENABLED`。

### 4.4 鉴权：三种演示角色 + 管理员 Header
- `backend/app/core/auth.py`：`Role = viewer|staff|manager|admin`，`ROLE_ORDER`，`require_roles(min_role)` 依赖；`viewer` 免登录只读；staff/manager 由 `POST /api/v1/auth/demo-token` 签发 `type="demo"` 的 HS256 JWT，claims 只有 `sub/role/iat/exp`，默认有效期 480 分钟（`ZHIJI_JWT_EXPIRE_MINUTES`）。**没有 jti、没有吊销名单**——要让已发 token 全部失效只能轮换 `ZHIJI_JWT_SECRET`。
- 管理重置走 `X-Admin-Token` 与 `ZHIJI_ADMIN_RESET_TOKEN` 比对（`require_admin_token`）。
- **没有账号密码体系**——这是演示站的设计，别误当成登录系统。

### 4.5 沙盒：定时重置
- `backend/app/services/sandbox.py` + `SANDBOX_AUTO_RESET_HOURS`（线上 6h）：到点清空业务表并重播种子，演示环境始终保持干净。
- 真实业务部署请设 0 并关 `SEED_ON_BOOT`。

### 4.6 压测脚本自带三实现对照
- `backend/scripts/benchmark_concurrency.py --mode legacy|baseline|current`：三种配置复用同一 `_process_new_scan`，只差锁顺序与事务隔离，便于把「锁顺序」和「事务隔离」两个变量分开归因。
- 每次新建临时 SQLite 库，用冻结导入器灌入 `zhiji-data-v1/generated_data` 全量 163,938 行，结果与仓库数据版本一一对应。

### 4.7 前端扫码
- `html5-qrcode` 取摄像头（**必须 HTTPS 或 localhost**，这是上线时上 TLS 的直接原因）。
- 二维码协议 `ZJ1.<public_id>.<hmac>`，前端只负责采集，验签在后端。
- 只有 staff 及以上能提交写入（`AUTH_ENFORCE_WRITES=true`），viewer 扫码会收到 403 提示。

### 4.8 容器与 CI
- 单镜像多阶段（Node 构建前端 → Python 运行时），`uid 10001 appuser`，`/data` 卷存 SQLite。
- `docker/entrypoint.sh`：等 DB → 可选 seeding → `exec uvicorn`（**必须 exec**，否则信号传不到，容器停不干净）。
- CI 三个 job 串行依赖：`backend` → `frontend` → `docker`（镜像构建但不推 registry）。

---

## 5. 新增文件地图（47 个）

**后端能力**
- `backend/app/core/{auth,cache,ratelimit}.py` — JWT/角色、版本化缓存、滑动窗口限流
- `backend/app/api/{auth,admin}.py`、`backend/app/schemas/auth.py` — 发 token、管理端点
- `backend/app/services/sandbox.py` — 沙盒重置
- `backend/app/services/scan.py`（改造）— 锁顺序 + 幂等 + 版本号

**脚本**
- `backend/scripts/benchmark_concurrency.py` — 压测（三实现 / p50-p95-p99 / L1 QPS / `--out`）
- `backend/scripts/backup_db.py`、`scripts/{backup,restore,healthcheck}.sh` — 备份、恢复、拨测
- `backend/scripts/data_status.py` — 数据体检
- `backend/scripts/dependency_audit.py` — 依赖漏洞审计
- `scripts/smoke_browser.mjs` — 零依赖 headless Chrome 六页冒烟 + 截图
- `start-local.ps1` / `start-local.cmd` — 一键本地启动（**PS1 必须带 UTF-8 BOM**，否则 Windows PowerShell 5.1 按 GBK 解码中文变乱码）

**部署**
- `Dockerfile`、`.dockerignore`、`docker-compose.yml`（app + redis + 可选 mysql profile）、`docker/entrypoint.sh`、`deploy-cn.sh`
- `.github/workflows/ci.yml`
- `alembic.ini`、`migrations/`（`0001_initial_schema.py`）
- `docs/{BENCHMARK,DEPLOY-ALIYUN,SECURITY-AUDIT}.md`、`docs/screenshots/*.png`

**前端**
- `frontend/src/api/{auth,token}.ts`、`stores/identity.ts`、`components/IdentitySwitcher.vue`；`ScanView` 接入摄像头

**测试**
- `backend/tests/{test_concurrency_and_cache,test_auth_and_ratelimit,test_ops_scripts}.py`

---

## 6. 验证证据（可复跑）

```bash
# 后端
uv run --no-sync python -m pytest -q                     # 161 passed
# 前端
cd frontend && npm ci && npm run build                   # vue-tsc + vite build 通过
# 浏览器冒烟（需本机 Chrome；会自动截图到指定目录）
node scripts/smoke_browser.mjs --base http://127.0.0.1:8000 --out docs/screenshots
# 压测
uv run --no-sync python backend/scripts/benchmark_concurrency.py --out docs/BENCHMARK.md
# 迁移可执行性
uv run --no-sync alembic upgrade head
```

实测数字（本机 32 核 / SQLite 3.53 / Python 3.12）：
- 查询 L1 命中：`summary` 0.30 ms、`category-rank` 0.32 ms（冷路径 34.11 ms → **106×**）
- 写入：1 线程 755 成功/s（p95 1.31 ms）；16 线程 275 成功/s（p99 784 ms）
- 热点行 8 线程：成功 1、409 冲突 63、越权迁移 0

线上验收（服务器端脚本 `verify-server.sh` + 公网冒烟）：容器 healthy、`/api/v1/health` ok、首页/`/scan`/JS 包 200、`/docs` 与 `/openapi.json` **404**、六页冒烟 0 控制台错误 / 0 失败请求。

---

## 7. 已知偏差与限制（诚实清单，别当成已完成）

1. **SQLite 是单写者**：`BEGIN IMMEDIATE` 把写串行化，多线程吞吐下降是正确性的代价。要多写并发必须上 MySQL/PostgreSQL；compose 里有 profile，但**没有实战压测**。
2. **L1 缓存是进程内 dict**：`WORKERS=2` 时两个 worker 各有一份，命中率打折；跨 worker 一致靠 L2 Redis。Redis 挂了自动降级 L1，不会报错但会变慢。
3. **`ALEMBIC 迁移只在 SQLite 上验证过**：与 ORM 模型 parity 已用 `alembic revision --autogenerate` 验证为空，但 MySQL DDL 未经实测。
4. **演示站没有密码登录**：三种角色切换即身份；`admin` 靠 Header 令牌。生产化需要接 SSO/密码体系。
5. **沙盒 6 小时自动重置**：演示用；真实业务请关（`SANDBOX_AUTO_RESET_HOURS=0` + `SEED_ON_BOOT=0`）。
6. **前端没有单元/E2E 测试框架**，只有 `smoke_browser.mjs` 的页面级冒烟（断言"无控制台错误/无失败请求/有内容"）。
7. **备份只在本机盘 7 天**，没有异地/对象存储；灾备需自行接 OSS。
8. **镜像只构建不推送**：CI 里 `push: false`，没有 registry。
9. **`docker compose ps --format` 在 Compose v5 下行为异常**（把 `{{.Status}}` 当服务名），运维脚本改用 `docker ps` / 裸 `compose ps`。
10. **压测数字来自本地 Windows 32 核**，未在 2C4G 服务器上复测（会污染演示库）。
11. **LLM 默认走模板**：只有配了 `ZHIJI_LLM_BASE_URL`/`ZHIJI_LLM_API_KEY` 才走云端 OpenAI 兼容端点；没配时是规则模板回复，属预期行为。
12. **域名是 sslip.io 临时域名**，证书 90 天自动续；用户已明确"不需要自有域名"。
13. **JWT 无吊销名单**：签发后 8 小时内有效，无法逐个撤销；轮换 `ZHIJI_JWT_SECRET` 会让所有端同时掉线（演示场景可接受）。

---

## 8. 本地怎么跑

三种方式，任选：

```powershell
# A. 一键（推荐给最终用户，双击也行）
.\start-local.cmd                  # 自动建 .venv、装依赖、播种 SQLite、开浏览器

# B. 手动
uv sync
uv run uvicorn app.main:app --reload --port 8000 --app-dir backend
cd frontend; npm ci; npm run dev   # 5173 端口，代理到 8000

# C. 容器
docker compose up -d --build       # http://127.0.0.1:8000
```

本地默认 `zhiji.local.db`，首次启动自动从 `zhiji-data-v1/generated_data` 播种 163,938 行。

---

## 9. 服务器怎么运维

- 站点：**https://47-238-245-188.sslip.io**（HTTP 301 → HTTPS）
- 登录：`ssh -i %USERPROFILE%\.ssh\zhiji_ecs root@47.238.245.188`（仅密钥）
- 目录：`/opt/zhiji`（git clone，当前 `045b269`）；数据卷 `zhiji_zhiji-data:/data`
- 常驻：Docker Compose `app`（uvicorn ×2 worker）+ `redis`；宿主 nginx 反代 80/443 → 127.0.0.1:8000
- 定时：`/etc/cron.d/zhiji`（03:30 备份 / 每 5 分钟拨测 / 周日清日志）
- 更新：`cd /opt/zhiji && git pull --ff-only && docker compose up -d --build && ./scripts/healthcheck.sh`

完整 runbook 见 [docs/DEPLOY-ALIYUN.md](docs/DEPLOY-ALIYUN.md)（含安全组、证书、故障排查）。

> 服务器上的**真实凭据**（`.env`）与本机运维包不在仓库里，位置：本机 `C:\Users\yrj\zhiji-ops\`（含 `OPS-README.md`、`zhiji.env`、`nginx-zhiji.conf`、`cron-zhiji`、`verify-server.sh`）。轮换与恢复流程写在该目录的 README 中。

---

## 10. 给下一任的建议顺序

1. 先跑 `pytest -q` 与 `npm run build`，确认基线绿。
2. 读 [SPEC.md](SPEC.md) 的验收条目，对照 [docs/BENCHMARK.md](docs/BENCHMARK.md) 的结论。
3. 想改扫码写入，务必先读 `backend/app/services/scan.py` 的事务结构（锁必须在事务最前面），并重跑压测热点行用例。
4. 想加分析接口，走 `analytics` 服务 + `VersionedRedisCache`，别绕过 `data_version`。
5. 想上生产，先解决第 7 节的 1/2/4/5/7 条。

**交接确认清单**：仓库 `045b269` 干净 ✅ ｜ CI 绿 ✅ ｜ 线上 health ok ✅ ｜ 备份可产出 ✅ ｜ 凭据位置已知 ✅
