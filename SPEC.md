# 织机 (Zhiji) 生产级架构演进与公网沙盒落地规格说明书 (SPEC.md)

## 1. 背景与目标
“织机（Zhiji）”是一套面向演出服装租赁场景的全栈经营分析与智能问数平台（FastAPI + SQLAlchemy 2.0 + MySQL + Vue 3 + ECharts）。为将原课程实训原型升级为可直接面向 IT 技术面试官演示的 **GitHub 开源作品 + 国内无域名云服务器可部署公网沙盒**，本规格确立以下路线 A（Python/AI 后端 & 测试开发方向）核心架构改造与工程验收标准。

---

## 2. 不可违背的工程与范围边界
1. **原始基线可溯源**：就地初始化 Git 仓库并将原始代码存为首个干净基线 Commit（`chore: initial baseline of zhiji-source`）。
2. **数据导入契约冻结**：`backend/app/importers/csv_import.py` 与 `zhiji-data-v1/generated_data/`（6 张 CSV 共 163,938 条记录）**保持现状不做逻辑修改**，确保全量三层核验与 SHA-256 幂等语义兼容。
3. **测试向下兼容**：原 `backend/tests/` 下全部 19 个测试套件必须在改造后 100% 保持绿灯（内存测试夹具允许通过 `ZHIJI_AUTH_ENFORCE_WRITES=false` 保持兼容性）。
4. **国内无域名 `http://<IP>:端口` 友好**：不强依赖 HTTPS 域名与付费 GPU 服务器。

---

## 3. 核心架构设计决策

### 3.1 后端并发锁重构与自增主键安全（`models.py` / `mutations.py` / `scan.py` / `orders.py` / `garments.py`）
- **原系统痛点**：
  1. `MutationService.run()` 与 `submit_scan_event()` 在事务首行执行 `session.get(SystemMeta, "data_version", with_for_update=True)`，导致不同服装的独立扫码、建单操作在数据库层被迫**全局串行排队**，且验签失败或重复请求也会争用行锁；
  2. `garments.py`、`orders.py`、`scan.py` 通过 `select(func.max(id)) + 1` 手工分配主键，并发请求下易发生主键碰撞。
- **改造方案**：
  1. 开启业务实体与明细/流水表（`garments.garment_id`、`customers.customer_id`、`rental_orders.order_id`、`order_items.order_item_id`、`inventory_events.event_id`）数据库原生 `autoincrement=True`（保持 `garment_types.type_id` `autoincrement=False` 以兼容品类显式 ID 导入）；
  2. 所有前置校验（二维码验签、品类/服装/订单存在性检查、状态机合法性转移、同单防重与可租库存检查）在任何 `INSERT` / `flush()` **之前**完成，保证无效请求零锁占用、不消耗自增 ID；
  3. 仅在事务内对涉及的特定服装与订单加细粒度行锁（并按 `garment_id` 升序锁定防止死锁），新增 `Garment` / `RentalOrder` 先以临时 UUID 唯一码插入拿到数据库分配的 `id`，随即 `flush()` 格式化正式业务编码（如 `ZJ20261222000001`、`LF-000005`）；
  4. **末尾版本号推进**：抽取 `bump_data_version(session)` 仅在业务写入全部 `flush()` 成功后的**事务最末尾**推进 `SystemMeta("data_version")`，把全局锁持有窗口压缩至事务尾部的毫秒级原子递增。

### 3.2 Redis 版本化二级缓存与本地 LRU 自动回退（`core/cache.py` / `services/analytics.py`）
- **Cache Key 规范**：`zhiji:v1:analytics:rev{data_version}:{key_hash}`，TTL 600 秒。
- **失效策略**：基于 `SystemMeta("data_version")` 的只增版本号天然实现写后自动失效（Zero Stale Read），无需复杂的键前缀模糊删除；同时清理过期版本号键值并保持进程内 LRU 缓存，当未配置 `ZHIJI_REDIS_URL`、测试内存库或 Redis 瞬断时自动平滑回退至本地线程安全 `OrderedDict` 缓存。

### 3.3 滑动窗口限流与云端 LLM 额度熔断（`core/ratelimit.py` / `core/llm.py` / `services/assistant_router.py`）
- **接口限流**：基于 Redis（单机无 Redis 时自动退化为线程安全内存滑窗字典）按客户端 IP 对写接口（默认 `30 req/min`）与问数接口（默认 `10 req/min`）实施限流，超限统一返回 `429 RATE_LIMITED`。
- **云端 OpenAI 兼容 LLM**：保留“确定性正则优先 + 单意图严格 JSON 白名单校验 + 确定性数据库模板生成答案”零幻觉路由架构；`llm.py` 支持通用 `ZHIJI_LLM_BASE_URL` / `ZHIJI_LLM_API_KEY` / `ZHIJI_LLM_MODEL`（适配硅基流动 / DeepSeek 等免费与低成本云端模型，未配置时向下兼容 `ZHIJI_OLLAMA_*`）；接入每日总调用次数配额熔断（`ZHIJI_LLM_DAILY_QUOTA`），超额时自动传 `use_llm=False` 降级为规则引擎，确保公网成本可控且永不报错。

### 3.4 公网沙盒鉴权（免登录浏览 + 一键演示 JWT/RBAC + 定时自愈）
- **角色与权限矩阵**：

| 角色 | 登录要求 | 允许访问范围 | 限流保护 |
| :--- | :--- | :--- | :--- |
| `viewer` | 免登录默认 | 全部 `GET` 查询接口、`POST /api/v1/assistant/query`、`POST /api/v1/garments/labels`（只读二维码 PNG 预览）、`GET /api/v1/scan-events/demo-samples` | 问数 `10/min` |
| `staff` | 一键签发 JWT | 继承 `viewer` + `POST /api/v1/scan-events`（扫码）与 `POST /api/v1/orders`（开单） | 写操作 `30/min` |
| `manager` | 一键签发 JWT | 继承 `staff` + `POST /api/v1/garments`（新建服装资产） | 写操作 `30/min` |
| `admin` | `X-Admin-Token` Header | `POST /api/v1/admin/sandbox-reset`（触发基准数据重置） | — |

- **认证接口**：
  - `POST /api/v1/auth/demo-token`：为公网访客一键签发 HS256 JWT（支持 `staff` / `manager`）；
  - `GET /api/v1/auth/me`：解析当前 Bearer JWT 返回角色与权限列表（无 Token 返回 `viewer`，过期或篡改返回 `401 INVALID_TOKEN`）；
  - 当 `ZHIJI_AUTH_ENFORCE_WRITES=true` 时，写接口缺失 Token 报 `401 AUTH_REQUIRED`，角色不足报 `403 FORBIDDEN_ROLE`。
- **定时沙盒自愈**：通过 `APScheduler` 在 `ZHIJI_SANDBOX_AUTO_RESET_HOURS > 0` 时周期调用 `import_csv_data(..., replace=True)` 恢复 163,938 条基准演示数据。

### 3.5 前端公网体验闭环（`App.vue` / `ScanView.vue` / `stores/auth.ts`）
- 保持“织机”既有的五色设计语言（墨褐 `#2F2321`、陶土棕 `#AA4F23`、米杏 `#F8EBDC`、暖金 `#FFD875`、灰紫 `#6C627A`）。
- 桌面端顶部栏及移动端独立扫码页顶部均加入紧凑的「演示身份一键切换胶囊」（访客只读 / 店员扫码 / 店长全权）。
- `/scan` 扫码页增加**“一键填入在库演示样本”**与**“上传二维码图片解码”**（`Html5Qrcode.scanFile`），彻底绕开国内无域名 `http://IP:端口` 下浏览器禁用摄像头的问题。

---

## 4. 工程化部署与验收标准
1. **Alembic 迁移**：配置 `alembic.ini` 与初始全表迁移 `0001_initial_schema.py`，验证空库 `alembic upgrade head` 一次成功。
2. **自动化测试与压测**：新增 `test_auth_and_ratelimit.py` 与 `test_concurrency_and_cache.py`，全量 `pytest` 100% 通过且统计行覆盖率；通过 `backend/scripts/benchmark_concurrency.py` 基于 163,938 条真实数据集生成 `docs/BENCHMARK.md`（记录锁重构前后并发写对比及 Redis 二级缓存前后查询对比）。
3. **浏览器实景核验**：构建生产前端并用内置无头浏览器实测驾驶舱、身份切换、扫码样本流转与问数交互，确保 0 Console Error。
4. **低内存 Docker Compose & GitHub Actions CI**：适配 2G/4G 国内学生机（MySQL 缓冲池 256MB + Redis 64MB LRU + 容器启动自动幂等灌库），配置包含后端测试、前端构建与 `docker build` 三步检查的 CI 工作流。
