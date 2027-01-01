param(
    [int]$Port = 8000,
    [string]$HostAddress = "127.0.0.1",
    [string]$DatabaseUrl = "",
    [switch]$Rebuild,
    [switch]$NoBrowser,
    [switch]$ReplaceData
)

# 本地开发用一键启动：SQLite + 自动迁移 + 首次自动灌入 16.4 万行种子 + 起前后端同源服务。
# 与 start-windows.ps1 的区别：那个是换 MySQL/HTTPS 的正式演示入口，这个只求“双击就能看”。

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not $DatabaseUrl) {
    $DatabaseUrl = "sqlite+pysqlite:///./zhiji-local.db"
}

# 本地固定密钥：保证每次启动二维码签名一致（公网部署请换成随机值）
if (-not $env:ZHIJI_QR_SECRET) { $env:ZHIJI_QR_SECRET = "zhiji-local-dev-qr-secret-0123456789" }
if (-not $env:ZHIJI_JWT_SECRET) { $env:ZHIJI_JWT_SECRET = "zhiji-local-dev-jwt-secret-0123456789" }
if (-not $env:ZHIJI_ADMIN_RESET_TOKEN) { $env:ZHIJI_ADMIN_RESET_TOKEN = "zhiji-local-dev-admin-token" }
if (-not $env:ZHIJI_AUTH_ENFORCE_WRITES) { $env:ZHIJI_AUTH_ENFORCE_WRITES = "true" }

$env:ZHIJI_DATABASE_URL = $DatabaseUrl
$env:ZHIJI_FRONTEND_DIST = (Join-Path $PSScriptRoot "frontend\dist")

$busy = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
if ($busy) {
    $owner = (Get-Process -Id $busy[0].OwningProcess -ErrorAction SilentlyContinue).ProcessName
    throw "端口 $Port 已被占用（进程 $owner）。若那是旧安装版 D:\Zhiji\Zhiji.exe，先运行 D:\Zhiji\stop-zhiji.ps1，或改用 -Port 8100。"
}

$distIndex = Join-Path $env:ZHIJI_FRONTEND_DIST "index.html"
if ($Rebuild -or -not (Test-Path $distIndex)) {
    Write-Host "[1/3] 构建前端…" -ForegroundColor Cyan
    Push-Location frontend
    try {
        if (-not (Test-Path "node_modules")) { & npm.cmd ci; if ($LASTEXITCODE -ne 0) { throw "前端依赖安装失败" } }
        & npm.cmd run build; if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
    }
    finally { Pop-Location }
}
else {
    Write-Host "[1/3] 复用已有前端构建（要重建加 -Rebuild）" -ForegroundColor DarkGray
}

Write-Host "[2/3] 迁移数据库并检查种子…" -ForegroundColor Cyan
& uv run --no-sync alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "alembic upgrade 失败" }

$status = & uv run --no-sync python backend/scripts/data_status.py
if ($LASTEXITCODE -ne 0) { throw "读取数据状态失败" }
$parts = (($status | Select-Object -Last 1) -split '\s+')
$garmentCount = [int]$parts[0]
$eventCount = [int]$parts[1]
$orderCount = [int]$parts[2]
Write-Host "    当前数据：$garmentCount 件服装 / $orderCount 张订单 / $eventCount 条库存事件" -ForegroundColor DarkGray

if ($ReplaceData -or $garmentCount -eq 0) {
    Write-Host "    导入 zhiji-data-v1 种子数据（16.4 万行，约 3–5 秒）…" -ForegroundColor DarkGray
    $importArgs = @("zhiji-import", "--data-dir", "zhiji-data-v1/generated_data")
    if ($ReplaceData) { $importArgs += "--replace" }
    & uv run --no-sync @importArgs
    if ($LASTEXITCODE -ne 0) { throw "种子数据导入失败" }
}

Write-Host "[3/3] 启动服务：http://${HostAddress}:$Port" -ForegroundColor Cyan
Write-Host "       电脑看板 http://${HostAddress}:$Port/    手机扫码页 http://${HostAddress}:$Port/scan"
Write-Host "       Ctrl+C 结束进程" -ForegroundColor DarkGray

if (-not $NoBrowser) {
    $url = "http://${HostAddress}:$Port/"
    $job = Start-Job -ScriptBlock {
        param($u)
        for ($i = 0; $i -lt 60; $i++) {
            Start-Sleep -Milliseconds 500
            try {
                $r = Invoke-WebRequest "$u/api/v1/health" -UseBasicParsing -TimeoutSec 2
                if ($r.StatusCode -eq 200) { Start-Process $u; return }
            }
            catch { }
        }
    } -ArgumentList $url
}

& uv run --no-sync uvicorn backend.app.main:app --host $HostAddress --port $Port --log-level warning
