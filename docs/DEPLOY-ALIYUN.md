# 阿里云香港部署（免备案 + 免费 HTTPS）

本机 Docker 未实测（见 README「已知限制」），所以下面每一步都写了**验收命令**：命令输出对得上再进入下一步。

> 为什么选中国香港：香港地域不需要 ICP 备案，域名解析过来即可访问。浏览器只在 **HTTPS（或 localhost）** 下允许调用摄像头，扫码页必须走 HTTPS 才能用。

## 0. 规格建议（2C2G 足够）

| 项 | 建议 |
| --- | --- |
| 地域 | 中国香港 |
| 镜像 | Ubuntu 24.04 LTS（或 22.04） |
| 规格 | 2 vCPU / 2 GiB / 40 GiB ESSD |
| 带宽 | 按量 3~5 Mbps，或固定带宽 5 Mbps |
| 端口 | 安全组只放 **22 / 80 / 443**；8000 不要对外 |

内存参考：应用容器 512 MiB + Redis 96 MiB，实测常驻约 0.45~0.55 GiB，剩余给系统。

## 1. 首次登录与基础加固

```bash
# 本机
ssh root@<公网IP>

# 服务器：建普通用户 + 拷贝密钥
adduser --disabled-password --gecos "" deploy
mkdir -p /home/deploy/.ssh && cp ~/.ssh/authorized_keys /home/deploy/.ssh/
chown -R deploy:deploy /home/deploy/.ssh && chmod 700 /home/deploy/.ssh && chmod 600 /home/deploy/.ssh/authorized_keys
usermod -aG sudo deploy

# 禁用 root 密码登录（确认密钥登录可用后再改）
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/;s/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart ssh

# 防火墙：只开 22/80/443
apt-get update && apt-get install -y ufw
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable
```

验收：新开一个终端用 `deploy` 用户能免密登录，老会话再退出。

## 2. 安装 Docker

```bash
# 阿里云镜像脚本（含 docker compose 插件）
curl -fsSL https://get.docker.com | bash -s -- --mirror Aliyun
sudo usermod -aG docker deploy   # 重新登录生效
```

验收：

```bash
docker version && docker compose version && docker run --rm hello-world
```

## 3. 拉代码、写配置

```bash
sudo mkdir -p /opt && sudo chown deploy:deploy /opt
git clone https://github.com/2713y/zhiji-analytics.git /opt/zhiji
cd /opt/zhiji

cp .env.example .env
# 生成三把随机密钥（各 48 字节），逐个填进 .env
python3 -c 'import secrets;print(secrets.token_urlsafe(48))'   # 跑三次
```

`.env` 至少要改这几行（其余保持默认即可）：

```dotenv
# 演示用 SQLite 最省内存；要 MySQL 再切 compose --profile mysql
ZHIJI_DATABASE_URL=sqlite+pysqlite:////data/zhiji.db
ZHIJI_QR_SECRET=<随机1>
ZHIJI_JWT_SECRET=<随机2>
ZHIJI_ADMIN_RESET_TOKEN=<随机3>
ZHIJI_AUTH_ENFORCE_WRITES=true
ZHIJI_SANDBOX_AUTO_RESET_HOURS=6
ZHIJI_ENABLE_DOCS=false
# 大模型留空也能用：助手会回退规则引擎
ZHIJI_LLM_BASE_URL=https://api.siliconflow.cn/v1
ZHIJI_LLM_API_KEY=sk-xxxx
ZHIJI_LLM_MODEL=Qwen/Qwen2.5-7B-Instruct
```

> 密钥不要带空格和引号；`ZHIJI_CORS_ORIGINS` 保持 JSON 数组格式。

## 4. 启动

```bash
cd /opt/zhiji
docker compose up -d --build       # 首次约 5~8 分钟（前端构建 + 依赖）
docker compose ps                  # app/redis 都应为 healthy
docker compose logs -f app         # 看到 "Uvicorn running on http://0.0.0.0:8000" 再 Ctrl+C 退出
```

验收（**8080 换成你给安全组放的端口；默认 8000 只监听容器内网，见下一步**）：

```bash
curl -s localhost:8000/api/v1/health    # 期望 {"status":"ok","database":"ok",...}
curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/docs   # 期望 404
```

## 5. 域名与 HTTPS

### 5.1 解析

在域名控制台加 A 记录：`zhiji.example.com → <公网IP>`。等 `ping zhiji.example.com` 能解析到 IP 再继续。

### 5.2 Nginx 反代 + certbot（推荐）

```bash
sudo apt-get install -y nginx certbot python3-certbot-nginx

sudo tee /etc/nginx/sites-available/zhiji <<'NGINX'
server {
    listen 80;
    server_name zhiji.example.com;

    client_max_body_size 20m;
    proxy_read_timeout 120s;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        # 用 $remote_addr 覆盖而不是追加：限流按 X-Forwarded-For 取客户端 IP，
        # $proxy_add_x_forwarded_for 会把客户端自带的伪造值留在最左边。
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
NGINX

sudo ln -sf /etc/nginx/sites-available/zhiji /etc/nginx/sites-enabled/zhiji
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

# 免费证书（自动续期由 certbot.timer 负责）
sudo certbot --nginx -d zhiji.example.com --redirect -m you@example.com --agree-tos -n
sudo certbot renew --dry-run
```

**为什么 compose 默认只绑 127.0.0.1 并开启信任代理头**：`docker-compose.yml` 的端口是 `${ZHIJI_PUBLIC_PORT:-8000}:8000`，直接 `8000:8000` 会把容器端口暴露到公网、绕过 Nginx 和 HTTPS。同时后端限流默认不采信 `X-Forwarded-For`（防止直连端口伪造 IP）。套 Nginx 反代时把 `.env` 改成：

```dotenv
ZHIJI_PUBLIC_PORT=127.0.0.1:8000
ZHIJI_TRUST_PROXY_HEADERS=true
```

再 `docker compose up -d` 重建容器。这样只有本机 Nginx 能访问应用，且后端限流器会读取 Nginx 覆盖写入的真实访客 IP（`proxy_set_header X-Forwarded-For $remote_addr;`）。

### 5.3 不想装 Nginx 的替代方案（uvicorn 直连 TLS）

先在宿主机用 standalone 模式签证书（需要临时停掉 80 端口的 Nginx）：

```bash
sudo certbot certonly --standalone -d zhiji.example.com -m you@example.com --agree-tos -n
```

把证书目录挂进容器（`docker-compose.yml` 里 volumes 已留注释行，取消注释并把域名换成你的），然后 `.env` 写：

```dotenv
ZHIJI_SSL_CERTFILE=/etc/zhiji/certs/fullchain.pem
ZHIJI_SSL_KEYFILE=/etc/zhiji/certs/privkey.pem
ZHIJI_PUBLIC_PORT=443
```

`docker compose up -d` 后 `docker compose logs app | grep HTTPS` 应看到「启用 HTTPS 直连」。证书续期后需要 `docker compose restart app` 重新加载（uvicorn 只在启动时读证书）。两条路线**只选一条**，同时开会互相抢端口。

## 6. 摄像头扫码验收

1. 手机 Chrome/Safari 打开 `https://zhiji.example.com/scan`；
2. 浏览器地址栏应显示🔒，页面提示「允许使用摄像头」时点允许；
3. 对准扫码页打印的标签（看板 → 扫码标签 → 打印），识别后跳到对应订单；
4. 电脑端打开同一订单，能看到扫码后新增的库存事件。

若摄像头仍不弹窗：确认是 `https://` 而不是 `http://`；iOS 需要 16+；企业微信/微信内置浏览器建议点「在浏览器中打开」。

## 7. 备份与恢复

```bash
sudo mkdir -p /var/backups/zhiji && sudo chown deploy:deploy /var/backups/zhiji

# 手动跑一次
cd /opt/zhiji && ZHIJI_BACKUP_DIR=/var/backups/zhiji ./scripts/backup.sh

# 每天 03:10 自动备份、保留 7 天
( crontab -l 2>/dev/null; echo '10 3 * * * cd /opt/zhiji && ZHIJI_BACKUP_DIR=/var/backups/zhiji ZHIJI_BACKUP_KEEP_DAYS=7 ./scripts/backup.sh >> /var/log/zhiji-backup.log 2>&1' ) | crontab -
```

恢复（会短暂停机，脚本会二次确认）：

```bash
cd /opt/zhiji && ./scripts/restore.sh /var/backups/zhiji/zhiji-2026-01-02-031000.db
```

备份文件是完整 SQLite 库（MySQL 分支是 gzip 的 SQL），可直接下载到本地留档：

```bash
scp deploy@<IP>:/var/backups/zhiji/zhiji-*.db ~/Desktop/
```

## 8. 监控与告警

服务器侧健康检查（任一失败非 0 退出，适合挂 cron + 邮件/企业微信机器人）：

```bash
BASE_URL=https://zhiji.example.com /opt/zhiji/scripts/healthcheck.sh
```

云侧建议两条：

- **站点监控**：阿里云「云监控 → 站点监控」加 HTTPS 拨测 `https://zhiji.example.com/api/v1/health`，间隔 1 分钟，匹配 `"status":"ok"`；
- **告警规则**：CPU > 80% 持续 5 分钟、内存 > 90% 持续 5 分钟、磁盘 > 85%，通知到手机。

日志：

```bash
docker compose logs --tail=200 app          # 应用日志（已按 10m×3 轮转，不会写满磁盘）
docker stats --no-stream                    # 内存/CPU 实时占用
df -h /var/lib/docker                       # 镜像与卷占用
```

## 9. 升级与回滚

```bash
cd /opt/zhiji
git pull
docker compose up -d --build      # 入口脚本会自动 alembic upgrade head
docker compose ps                 # 再次确认 healthy
```

回滚：`git checkout <上一个commit>` 后同样 `docker compose up -d --build`。数据库结构变更由 Alembic 管，回滚代码不会自动降级表结构；跨大版本回滚前先用 `scripts/backup.sh` 留一份。

## 10. 单实例说明（重要）

- 入口脚本在容器启动时串行执行 `alembic upgrade head`，**多副本同时启动会并发跑迁移**；要横向扩容请先把迁移拆成独立 job（或只在一个副本上跑），再起多副本。
- SQLite 单写者：并发写会退化成排队，保持 `ZHIJI_WORKERS=1`，需要更高写入并发时切 MySQL（`--profile mysql`）。
- 2G 机器别把 `ZHIJI_WORKERS` 调到 2 以上；每个 worker 约 120 MiB。

## 11. 常见问题

| 现象 | 处理 |
| --- | --- |
| `docker compose up` 报端口占用 | `ss -lntp | grep 8000` 找到占用进程；或改 `.env` 的 `ZHIJI_PUBLIC_PORT` |
| 容器 `unhealthy` 但日志正常 | 首次导入 16.4 万行需要时间，`start_period` 已放宽到 60s，耐心等 1~2 分钟；再看 `docker compose logs app` |
| 页面白屏、`/api` 404 | 说明前端没构建进镜像：确认 `docker compose build` 成功，`docker compose exec app ls frontend/dist` 有 `index-*.js` |
| 扫码提示摄像头不可用 | 必须 HTTPS；Safari 需 16+；别用微信内置浏览器 |
| 看板全 0 | 种子数据只灌到 2026-06-30，看板按「最新业务日」锚定；`docker compose exec app python -c "import sqlite3;print(sqlite3.connect('/data/zhiji.db').execute('select max(rental_time) from rental_orders').fetchone())"` |
| 内存吃满被 OOM | 确认 `ZHIJI_WORKERS=1`、`mem_limit: 512m` 生效；`docker stats` 看实际占用 |
| 演示数据被改乱需立即恢复 | 携带请求头 `X-Admin-Token: <ZHIJI_ADMIN_RESET_TOKEN>` 调用 `POST /api/v1/admin/sandbox-reset` 一键重置回基准数据（演示站无密码体系，staff/manager 直接在顶栏切换） |
| 日志刷 `数据库未就绪（第 N 次）：OperationalError` | 命名卷 `/data` 属主是 root，容器里跑的是 uid 10001 的 appuser，写不了 SQLite。镜像已 `chown /data`；若用的是旧镜像建的卷，执行 `docker run --rm -v zhiji_zhiji-data:/data alpine:3 chown -R 10001:10001 /data` 后 `docker compose restart app` |
| 启动报 `error parsing value for field "cors_origins"` | `.env` 里 `ZHIJI_CORS_ORIGINS` 少了双引号或不是合法 JSON，写成 `ZHIJI_CORS_ORIGINS=["http://<公网IP>"]`；同域反代其实可以不设，留空走 compose 默认值 |
