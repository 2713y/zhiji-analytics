# 织机 (Zhiji) 智能体无缝交接指南 (HANDOFF.md)

> 本文档面向接替继续开发的 AI 智能体编写，汇总了项目当前进度、已探明的源码与环境细节、不可违反的约束边界以及 Step 3～Step 7 精确实施指南。请先通读本文件与同目录的 `SPEC.md` 后直接从 **Step 3** 接力执行，避免重复摸索或返工。

---

## 1. 项目概况与已确认的目标方向

- **仓库根目录**：`c:\Users\yrj\Documents\xwechat_files\wxid_gi54wdgn0p6m22_86fe\msg\file\2026-12\织机-源码(1)\zhiji-source`
- **架构规格书**：同目录下 [`SPEC.md`](./SPEC.md)
- **求职升级路线**：**路线 A（面向 Python / AI 应用后端 & 测试开发实习岗位的生产级重构）**
- **已敲定的公网与开源约束（源自用户 `/grill-me` 拍板）**：
  1. **就地 Git 管理**：不复制独立工作区，直接在原目录就地以 Git 管理，已留存纯原始基线 Commit；
  2. **国内无域名部署**：面向国内低配云服务器（2G/4G 内存，`http://<公网IP>:8000` 访问，无域名、无 HTTPS 证书、无 GPU）；
  3. **免登录浏览 + 一键演示 RBAC**：公网访客免登录即可看全站看板/分析/问数，顶部（含移动端 `/scan` 页）提供一键切换演示 `staff` / `manager` 身份签发 HS256 JWT 解锁写操作；
  4. **云端 LLM**：保持“规则正则优先 + 单意图 JSON 分类 + 确定性模板拼答”稳定架构，支持 OpenAI 兼容云端模型（如硅基流动 / DeepSeek）+ 每日调用配额自动熔断降级规则路由；
  5. **开源目标仓库**：推送至用户 GitHub 账号 `2713y` 下的公开仓库 `2713y/zhiji-analytics` 并保障 GitHub Actions CI 全绿。

---

## 2. 当前已完成进度与环境状态（Step 1 & Step 2 已 100% 验收通过）

### 2.1 Git 提交历史（`main` 分支工作区干净）
1. `3d1e756` `chore: initial baseline of zhiji-source` —— 原始源码完整快照 + `.gitignore`（保留 `zhiji-data-v1/generated_data/` 共 163,938 行基准数据，忽略 `.venv/`、`__pycache__/`、`node_modules/`、`dist/`、`.env`）
2. `955a221` `docs: add production architecture upgrade specification (SPEC.md)` —— 完整技术规格落盘
3. `872ca06` `fix(tests): eliminate wall-clock date flake in test_scan.py` —— 修复原仓库 `test_scan.py` 硬编码过去日期 `"2026-12-24"` 导致超过系统日期后 2 个用例失效的 Time-Bomb Flake
4. `c2efaa6` `docs(spec): refine RBAC permissions for staff and manager roles` —— 将 `staff`（前台店员）扩展为允许 `POST /scan-events` 与 `POST /orders`，`manager` 允许 `POST /garments`
5. `4d28b29` `feat(config): add cloud OpenAI-compatible LLM, Redis, JWT, and Alembic deps` —— 已完成：
   - `pyproject.toml` 与 `uv.lock` 新增 `pyjwt==2.15.1`、`redis==5.3.1`、`alembic==1.20.1` 及开发依赖 `pytest-cov==6.3.0`；
   - `backend/app/core/config.py` 新增 `llm_*`、`redis_url`、`jwt_*`、`auth_enforce_writes`、`admin_reset_token`、`sandbox_auto_reset_hours`、`rate_limit_*`、`seed_data_dir` 等配置，同时**完整保留** `ollama_*` 默认值与行为以兼容 `test_config.py`；
   - `backend/app/core/llm.py` 更新 `_create_client()` 与模型名解析，优先读取 `llm_base_url`/`llm_api_key`/`llm_model`，未配置时无缝回退 `ollama_*`；
   - `.env.example` 已更新为完整生产/本地示例模板。

### 2.2 本地运行环境实测状况
- **Python 环境**：`.venv`（CPython 3.12.13，`uv` 已同步安装全部 64 个依赖包）。
- **基线测试命令与结果**：
  ```powershell
  uv run --no-sync pytest -q
  # 输出：138 passed, 1 warning in 3.47s (0 failed)
  ```
- **已安装 CLI**：`git`（全局已配 `user.name=2713y`, `user.email=2713727735@qq.com`, `init.defaultbranch=main`）、`uv`、`node`、`npm`。
- **缺失 CLI**：**本机未安装 `docker`**。因此 `Dockerfile`、`docker-compose.yml` 编写完需先核对语法并交由 GitHub Actions `.github/workflows/ci.yml` 中的 Ubuntu Runner 执行真实 `docker build` 验证。

---

## 3. 绝对红线与已踩明坑（接力必读！）

1. **严禁修改 `backend/app/importers/csv_import.py`**：一行都不许改动。注意命令行入口 `backend/app/importers/cli.py` 需要传参：`zhiji-import --data-dir zhiji-data-v1/generated_data`。
2. **网络代理配置陷阱（极其关键）**：
   - 本机 Windows 代理在 `http://127.0.0.1:7890`。在 PowerShell 执行 `npm install`、`uv sync`、`git push` 等联网操作时，必须同时带上 `NO_PROXY` 防止本地请求 `127.0.0.1` 误走代理：
     ```powershell
     $env:HTTP_PROXY = 'http://127.0.0.1:7890'
     $env:HTTPS_PROXY = 'http://127.0.0.1:7890'
     $env:NO_PROXY = '127.0.0.1,localhost'
     ```
   - 此前通过插件 `gh.cmd` 访问 GitHub 时，宿主插件后台 OAuth 刷新曾报直连 IPv6 超时提示需重登；若推送前 `gh` 仍不可用，可直接用用户本机 `git` 推送或提示用户在插件卡重新登录 GitHub。
3. **测试兼容性硬约束**：
   - `test_garments.py` 断言新建服装返回 `garment_id == 5`、`garment_code == "LF-000005"`；`test_orders.py` 断言新建首单返回 `order_id == 1`。因此任何**失败校验**（`type_id` 不存在、`garment` 不可租、二维码验签失败、状态冲突）**必须在执行 `session.add` / `session.flush` 之前抛出**，避免空耗数据库自增 ID。
   - `test_analytics.py::test_cache_is_reused_only_within_the_same_data_version` 严格使用 **`assert second is first`**（同一进程下对象引用相等断言）！因此二级缓存设计时，进程内 **L1 本地 `OrderedDict` LRU 必须直接缓存并返回原 Pydantic 对象引用**；L1 未命中时再查 **L2 Redis** 并反序列化后回填 L1。
   - `test_realtime.py` 依赖 `MutationService` 与 `submit_scan_event` 在事务提交**之后**才触发 `event_bus.publish_data_changed(revision)`，且回滚时不递增 `SystemMeta("data_version")`、重复 `event_id` 扫码不递增 `data_version`。
   - `test_errors.py` 严格要求全站所有错误响应体仅含 `{"code", "message", "details"}` 三个键（不能出现 FastAPI 默认的 `"detail"`），所以鉴权 `401/403`、限流 `429` 必须抛 `BusinessError`（不要用 `HTTPException`）。
   - `frontend` 未必已运行过 `npm install`，执行构建前先检查 `frontend/node_modules`（`package.json` 含 `vue-tsc --noEmit && vite build`）。

---

## 4. 剩余工作清单（按 Step 3 → Step 7 顺序执行）

### Step 3：并发锁重构、自增主键安全与 Alembic 迁移
1. **`backend/app/models.py`**：
   - 将 `Garment.garment_id`、`Customer.customer_id`、`RentalOrder.order_id`、`OrderItem.order_item_id`、`InventoryEvent.event_id` 改为 `autoincrement=True`（保持 `GarmentType.type_id` 为 `autoincrement=False`）。
   - 改完立即运行 `uv run --no-sync pytest backend/tests/test_csv_import.py -q` 验证显式 ID 批量导入 100% 兼容。
2. **`backend/app/services/mutations.py`**：
   - 提取 `bump_data_version(session: Session) -> int`：仅在所有前置校验通过、所有业务表写入并 `session.flush()` 完成后的**事务最末尾**，使用 `with_for_update=True` 读取并递增 `SystemMeta("data_version")`（不存在则创建 `"1"`）并 `flush()`。
   - `MutationService.run()` 改为先执行 `value = operation(self.session)`，再调用 `revision = bump_data_version(self.session)`，提交后触发 `self.events.publish_data_changed(revision)`。
3. **`garments.py` / `orders.py` / `scan.py`**：
   - 移除全部 `select(func.max(...)) + 1` 手算主键。
   - `garments.py` (`_insert_garment`)：校验 `garment_type` 存在后，先以 `garment_code=f"TMP-{uuid4().hex}"`、`public_id=f"tmp-{uuid4().hex}"` 插入（不传 `garment_id`）并 `flush()` 获取自增 `garment.garment_id`，同事务内立即赋正式编码 `f"{garment_type.type_code}-{garment.garment_id:06d}"` 与 `f"g{garment.garment_id:08d}"` 并 `flush()`。
   - `orders.py` (`_find_customer`, `_insert_order`)：先 `_lock_garments`（按 `garment_id` 升序 `with_for_update(of=Garment)`），新建 `Customer`/`OrderItem`/`InventoryEvent` 省去主键；`RentalOrder` 先以临时 `order_no=f"TMP-{uuid4().hex}"` 插入并 `flush()` 拿自增 `order_id`，随即将 `order.order_no` 改为 `f"ZJ{payload.rented_at:%Y%m%d}{order.order_id:06d}"`。
   - `scan.py` (`submit_scan_event`, `_process_new_scan`, `_checkout`)：
     - 事务开头**移除 `_lock_data_version`**；
     - 先查 `ScanEvent` (`with_for_update`)：已存在则直接 `_replay_response` 返回（0 全局锁）；
     - 新事件按顺序执行：`verify_qr_payload` -> `_lock_garment` -> `_validate_transition` -> `_checkout` / `_return_order`（`OrderItem` 与 `InventoryEvent` 均不传主键走自增）-> `session.flush()` -> 事务最末尾 `revision = bump_data_version(session)` -> 写入 `ScanEvent` 并提交。
   - 在 `scan.py` 新增**纯只读**辅助函数 `get_demo_scan_samples(session, secret)`：为 `RETURN`（在租服装 + 订单 ID + 合法签名 `qr_code`）、`CLEAN_DONE`、`CLEAN`、`STOCK_IN` 及 `CHECK_OUT`（找 `due_at > utc_now()` 的 `ACTIVE` 订单，若历史基准库截至 `2026-06-30` 无未逾期活跃单，则返回 2 件 `AVAILABLE` 服装供前端一键先建今日活跃演示单后再追加出租）返回合法签名样本。
4. **Alembic 初始化与校验**：生成 `alembic.ini`、`backend/alembic/env.py`（接入 `get_settings().database_url` 和 `Base.metadata`）及 `backend/alembic/versions/0001_initial_schema.py`，在临时 SQLite 库验证 `uv run --no-sync alembic upgrade head` 成功。
5. 运行 `uv run --no-sync pytest -q` 验证 138/138 全绿后提交原子 Commit。

### Step 4：Redis 二级缓存、限流、JWT/RBAC 鉴权与沙盒定时自愈
1. **`backend/app/core/cache.py` & `backend/app/services/analytics.py`**：
   - 保留进程内按 `Engine` WeakKey 的 L1 LRU 缓存（保障 `second is first`），L1 未命中且配置了有效 `settings.redis_url` 时查 L2 Redis（Key `zhiji:v1:analytics:rev{revision}:{hash}`，TTL 600s，不可用自动降级不报错），命中则用 Pydantic `model_validate_json` 反序列化回填 L1。
2. **`backend/app/core/ratelimit.py`**：
   - 基于 Redis 原子计数器/滑窗（未配 Redis 或断连时退化内存线程安全滑窗字典）实现 IP 限流（超限抛 `BusinessError(429, "RATE_LIMITED", ...)`）与 `consume_llm_quota()` 每日云端模型调用配额控制（超额返回 `False` 并在 `POST /assistant/query` 向 `query_assistant` 传 `use_llm=False` 平滑降级，同时检查 `assistant.py` 的 `query_assistant` 加个可选关键字参数 `use_llm: bool = True` 透传给 `route_question`）。
3. **`backend/app/core/auth.py` & `backend/app/api/auth.py`**：
   - `POST /api/v1/auth/demo-token`：为 `"staff"` 或 `"manager"` 签发 HS256 JWT（密钥使用 `settings.resolved_jwt_secret`）；
   - `GET /api/v1/auth/me`：无 Token 返回 `viewer`，非法/过期 Token 抛 `BusinessError(401, "INVALID_TOKEN", ...)`；
   - `POST /api/v1/admin/sandbox-reset`：校验 `X-Admin-Token` 与 `settings.admin_reset_token`（一致时运行 `import_csv_data(engine, settings.seed_data_dir, replace=True)` 并清缓存，不配或不一致抛 `403`）；
   - 权限矩阵与挂载：
     - `POST /api/v1/scan-events`：`require_roles("staff", "manager")` + 写限流；
     - `POST /api/v1/orders`：`require_roles("staff", "manager")` + 写限流；
     - `POST /api/v1/garments`：`require_roles("manager")` + 写限流；
     - `POST /api/v1/garments/labels`：**免登开放**（支持 `viewer` 预览下载二维码图片用于扫码上传测试），挂载写限流；
     - `POST /api/v1/assistant/query`：免登开放，挂载 LLM 限流与每日配额降级；
     - `GET /api/v1/scan-events/demo-samples`：免登只读。
   - 在 `backend/tests/conftest.py` 顶部补充 `os.environ.setdefault("ZHIJI_AUTH_ENFORCE_WRITES", "false")` 确保原 19 个测试文件全绿。
   - 在 `backend/app/main.py` 注册 `auth` 路由，并在 `lifespan` 中当 `settings.sandbox_auto_reset_hours > 0` 时启动 `APScheduler`（`AsyncIOScheduler`）定时自动恢复基准数据。

### Step 5：前端 UI 精修（遵循织机五色体系：`#2F2321`/`#AA4F23`/`#F8EBDC`/`#FFD875`/`#6C627A`）
1. 新增 `frontend/src/stores/auth.ts` 与 `frontend/src/api/auth.ts`，并在 `frontend/src/api/client.ts` 请求拦截器注入 `Authorization: Bearer <token>`，处理 `401/403/429` 错误提示（收到 `401 INVALID_TOKEN` 自动清空过期 Token）。
2. 修改 `frontend/src/App.vue`：在桌面端 `top-right` 及移动端 `standalone-shell` 顶部新增「演示身份一键切换胶囊」（`访客只读` / `店员扫码` / `店长全权`）。
3. 修改 `frontend/src/views/ScanView.vue` 与 `frontend/src/api/scan.ts`：
   - 新增「一键填入在库演示样本」按钮（若选中 `CHECK_OUT` 且当前无未逾期活跃单且已切换 `staff`/`manager` 身份，自动/一键先调 `POST /orders` 创建今日活跃演示订单，再填入第二件 `AVAILABLE` 服装签名二维码）；
   - 新增「上传二维码图片识别」（调用 `Html5Qrcode.scanFile` 解码本地 PNG 图片），彻底解决国内无域名 `http://<IP>:8000` 浏览器禁用摄像头问题。

### Step 6：新测试、并发压测报告与实景核验
1. 新增 `backend/tests/test_auth_and_ratelimit.py`（显式开启 `auth_enforce_writes=True` 验证全部 RBAC/401/403/429/Admin Reset/LLM 配额降级）；
2. 新增 `backend/tests/test_concurrency_and_cache.py`（验证同件服装并发抢租仅 1 成功其余 `409`、并发不同服装写无主键冲突、二级缓存命中与版本号递增失效）；
3. 运行全量覆盖率：`uv run --no-sync pytest --cov=backend/app --cov-report=term-missing`（目标 100% 通过）；
4. 编写并运行 `backend/scripts/benchmark_concurrency.py`（导入 `zhiji-data-v1/generated_data` 163,938 条记录，实测对比“看板/地形冷查 vs 二级缓存命中 QPS/P95/P99”与“旧首行全局锁 vs 新细粒度锁并发写吞吐”），将真实输出数据落盘 `docs/BENCHMARK.md`；
5. 前端运行 `npm install`（带系统代理）与 `npm run build`；启动带 `ZHIJI_FRONTEND_DIST=frontend/dist` 与 `ZHIJI_AUTH_ENFORCE_WRITES=true` 的本地后端，用无头浏览器验证看板、身份切换、一键样本扫码与问数，确保 **0 Console Errors**。

### Step 7：低内存 Docker Compose、GitHub Actions CI、`README.md` 与 GitHub 发布
1. 创建多阶段 `Dockerfile`（Node 22 build frontend + Python 3.12-slim + uv）与 `docker/entrypoint.sh`（等待 MySQL 就绪 -> `zhiji-import --data-dir zhiji-data-v1/generated_data` 幂等初始化 -> `uvicorn --workers 2`）；
2. 创建 `docker-compose.yml`（针对 2G/4G 国内学生机：`mysql:8.0` 配 `--innodb-buffer-pool-size=256M --max-connections=100`、`redis:7-alpine` 配 `--maxmemory 64mb --maxmemory-policy allkeys-lru`、`zhiji-app` 暴露 `${ZHIJI_PUBLIC_PORT:-8000}:8000`）及国内云主机部署脚本 `deploy-cn.sh`；
3. 创建 `.github/workflows/ci.yml`（`backend-test`、`frontend-build`、`docker-build` 三大 Job）；
4. 编写面向技术面试官的 `README.md`（架构图、四大后端工程亮点、实测 `docs/BENCHMARK.md` 数据、3 分钟无域名上线步骤、团队原型致谢说明）；
5. 推送至 `https://github.com/2713y/zhiji-analytics` 并确认 GitHub Actions 三个 Job 全绿。
