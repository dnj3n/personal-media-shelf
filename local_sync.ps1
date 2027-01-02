$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$envFile = Join-Path $Root ".env.local"
if (-not (Test-Path $envFile)) {
    Write-Host "未找到 .env.local，请先完成初始化上线。" -ForegroundColor Red
    exit 1
}

Get-Content $envFile | ForEach-Object {
    if ($_ -match "^([^=]+)=(.*)$") {
        Set-Item -Path "Env:$($matches[1].Trim())" -Value $matches[2].Trim()
    }
}

foreach ($p in @(7897,7895,7892,7890,10808,10809)) {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $ar = $c.BeginConnect("127.0.0.1", $p, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne(200, $false) -and $c.Connected) {
            $env:HTTPS_PROXY = "http://127.0.0.1:$p"
            $env:HTTP_PROXY = "http://127.0.0.1:$p"
            $env:NODE_USE_ENV_PROXY = "1"
            $c.Close()
            break
        }
        $c.Close()
    } catch {}
}

Write-Host "[1/2] 正在走本机梯子抓取最新日本与欧美片单..." -ForegroundColor Yellow
python (Join-Path $Root "scraper\build_data.py") --password $env:MEDIA_RADAR_PASSWORD --jable-pages 8

Write-Host "[2/2] 正在推送加密片单到 GitHub Pages..." -ForegroundColor Yellow
node (Join-Path $Root "tools\push_github.mjs") --repo $env:MEDIA_RADAR_REPO --token $env:SYNC_GIST_TOKEN --only-data --message "chore: manual local sync"

Write-Host "同步完成！约 20 秒后手机刷新网页即可看到最新片单。" -ForegroundColor Green