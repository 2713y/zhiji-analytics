param(
    [string]$DatabaseUrl = $env:ZHIJI_DATABASE_URL,
    [string]$FrontendDir = (Join-Path $PSScriptRoot "frontend"),
    [string]$HostAddress = "0.0.0.0",
    [int]$Port = 8443,
    [string]$SslCertFile = $env:ZHIJI_SSL_CERTFILE,
    [string]$SslKeyFile = $env:ZHIJI_SSL_KEYFILE
)

$ErrorActionPreference = "Stop"
if (-not $DatabaseUrl) {
    throw "请先设置 ZHIJI_DATABASE_URL，例如 mysql+pymysql://zhiji_user:YOUR_MYSQL_PASSWORD@127.0.0.1:3306/zhiji?charset=utf8mb4"
}
if ([bool]$SslCertFile -ne [bool]$SslKeyFile) {
    throw "ZHIJI_SSL_CERTFILE 与 ZHIJI_SSL_KEYFILE 必须同时设置"
}

$FrontendDir = (Resolve-Path $FrontendDir).Path
Push-Location $FrontendDir
try {
    $env:VITE_USE_MOCK = "false"
    & npm.cmd ci
    if ($LASTEXITCODE -ne 0) { throw "前端依赖安装失败" }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
}
finally {
    Pop-Location
}

$env:ZHIJI_DATABASE_URL = $DatabaseUrl
$env:ZHIJI_FRONTEND_DIST = (Join-Path $FrontendDir "dist")
$env:ZHIJI_HOST = $HostAddress
$env:ZHIJI_PORT = [string]$Port
if ($SslCertFile) {
    $env:ZHIJI_SSL_CERTFILE = (Resolve-Path $SslCertFile).Path
    $env:ZHIJI_SSL_KEYFILE = (Resolve-Path $SslKeyFile).Path
}

$scheme = if ($SslCertFile) { "https" } else { "http" }
Write-Host "后端监听：${scheme}://${HostAddress}:$Port"
Write-Host "局域网扫码页：${scheme}://PC-IP:$Port/scan"
& uv run python -m backend.app.main
