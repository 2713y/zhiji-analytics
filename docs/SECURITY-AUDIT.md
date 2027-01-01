# 依赖安全审计

> 记录时间：2026-07-01（本地实测，锁文件为 `uv.lock` / `frontend/package-lock.json`）
> 审计方式：OSV.dev 漏洞库（`https://api.osv.dev/v1/querybatch`），不依赖任何第三方 CLI。

## 1. 审计工具

```bash
uv run --no-sync python -m backend.scripts.dependency_audit            # 输出报告
uv run --no-sync python -m backend.scripts.dependency_audit --json     # 机器可读
uv run --no-sync python -m backend.scripts.dependency_audit --fail-on-vuln  # 有漏洞则退出码 1（可接 CI）
```

脚本只读 `uv.lock` 与 `package-lock.json`，把每个包的 `名/版本` 批量提交给 OSV，命中后取
`/v1/vulns/{id}` 补严重级别与修复版本，再按 `/v1/vulns/{id}` 的 `affected` 字段反查
「修复版本」，因此结论可复现，不依赖人工比对。

前端侧用官方命令对照：

```bash
cd frontend && npm audit --json
```

## 2. 审计结论

| 生态 | 包 | 版本 | 级别 | 漏洞 | 修复版本 | 处置 |
| --- | --- | --- | --- | --- | --- | --- |
| Python | `pillow` | 13.0.0 | — | `GHSA-rr9w-vmjp-9cg9` | 无（上游未发布修复） | **接受风险**，见 §3 |
| Python | `pytest` | 8.4.2 | — | `GHSA-6w46-j5rx-g56g` / `PYSEC-2026-1845` | 9.0.3 | **已修复**：升级到 pytest 9.2.0 |
| npm | `echarts` | 5.6.0 | moderate | Apache ECharts XSS（`<6.1.0`） | 6.1.0 | **已修复**：升级到 6.1.0 |

修复后复跑：Python 侧只剩 `pillow` 一条（无修复版本），npm 侧 `npm audit` 为 **0 漏洞**。

## 3. 残余风险与判断

**`pillow 13.0.0`（无修复版本）**

- 本项目的 Pillow 用途仅限于 `backend/app/core/qr.py` 用 `qrcode` 生成二维码图片，
  **不解析、不转换任何用户上传的图片**；服务端也没有图片上传接口。
- 触发该漏洞需要「攻击者控制的图片被 Pillow 解码」，本项目不存在该入口。
- 结论：暂不阻塞交付，等上游发布修复版本后随依赖升级一并处理；升级方式为
  `uv lock --upgrade-package pillow && uv sync`，无需改代码。

**pytest 8.x（GHSA-6w46-j5rx-g56g）**

- 仅影响测试进程（`pytest` 的临时目录/断言重写相关），不进入运行时镜像。
- 已升级到 9.2.0，`uv run pytest -q` 全量 161 项通过。

**echarts 5.6.0（moderate XSS）**

- 前端图表库，漏洞位于 `<6.1.0` 的富文本/自定义标签渲染路径；本项目图表标题、
  类目轴、tooltip 文案全部来自后端结构化数字或固定中文文案，不接受用户可写的 HTML。
- 仍按建议升级到 6.1.0，并做了等价性验证：`npm run typecheck`、`npm run build` 通过，
  `node scripts/smoke_browser.mjs` 六页零错误，逐页截图与升级前一致（三维柱状地形、
  Holt-Winters 折线+置信带无视觉回归）。

## 4. 供应链与镜像侧的既定约束

- 容器镜像基于 `python:3.12-slim`，应用以非 root 用户 `app` 运行（`Dockerfile`）。
- 生产部署只暴露 22/80/443，应用端口绑定 `127.0.0.1`（`ZHIJI_PUBLIC_PORT=127.0.0.1:8000`），
  见 `docs/DEPLOY-ALIYUN.md`。
- `/docs`、`/redoc`、`/openapi.json` 默认关闭（`ZHIJI_ENABLE_DOCS=false`），公网不暴露接口文档。
- 密钥类配置（`ZHIJI_QR_SECRET`、`ZHIJI_JWT_SECRET`、`ZHIJI_ADMIN_RESET_TOKEN`、
  MySQL 密码）在 `.env` 中随机生成，仓库内只有占位符，见 `docs/DEPLOY-ALIYUN.md` §1。

## 5. 复跑建议

依赖变更（`uv lock`、`npm install`）后重跑一次审计，把新增条目补进上表；
若出现「有修复版本」的条目，优先升级而不是接受风险。
