param(
    [string]$Password = "",
    [string]$RepoName = "personal-media-shelf"
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "   Media Shelf 一键初始化并发布到 GitHub Pages" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan

# 1. 检查 gh 登录状态
$token = (& gh auth token 2>$null)
if (-not $token) {
    Write-Host "[1/6] 请先登录你的 GitHub 账号..." -ForegroundColor Yellow
    gh auth login --web -s repo,gist,workflow
    $token = (& gh auth token)
}
$token = $token.Trim()
$owner = (& gh api user --jq ".login").Trim()
$repoFull = "$owner/$RepoName"
Write-Host "[1/6] GitHub 账号已就绪: $owner" -ForegroundColor Green

# 2. 设置私人访问密码
if (-not $Password) {
    $Password = Read-Host "`n[2/6] 请设置你的看片网页访问密码（iPhone和电脑以后都用这个密码解锁）"
}
if (-not $Password -or $Password.Trim().Length -lt 4) {
    throw "密码至少需要 4 个字符。"
}
$Password = $Password.Trim()

# 3. 创建 Secret Gist（手机和电脑双向云端同步）
Write-Host "`n[3/6] 正在创建私人 Secret Gist 用于手机/电脑同步..." -ForegroundColor Yellow
$statePath = Join-Path $Root ".cache\init_state.json"
New-Item -ItemType Directory -Force -Path (Join-Path $Root ".cache") | Out-Null
$initState = @{
    version = 1
    watched = @()
    hidden = @()
    custom_jp_add = @()
    custom_jp_remove = @()
    custom_west_add = @()
    custom_west_remove = @()
    updated_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
} | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText($statePath, $initState, (New-Object System.Text.UTF8Encoding($false)))

$gistPayload = @{
    description = "Media Shelf Sync State (Private)"
    public = $false
    files = @{
        "media_radar_state.json" = @{
            content = $initState
        }
    }
} | ConvertTo-Json -Depth 5

$gistPayloadPath = Join-Path $Root ".cache\gist_req.json"
[System.IO.File]::WriteAllText($gistPayloadPath, $gistPayload, (New-Object System.Text.UTF8Encoding($false)))
$gistId = (& gh api -X POST /gists --input $gistPayloadPath --jq ".id").Trim()
Remove-Item $gistPayloadPath, $statePath -Force -ErrorAction SilentlyContinue
Write-Host "      已创建 Secret Gist: $gistId" -ForegroundColor Green

# 将 sync 配置用同一密码加密成 docs/sync.enc（仓库无明文 Token）
$syncPlainPath = Join-Path $Root ".cache\sync_plain.json"
$syncJson = (@{ gistId = $gistId; token = $token } | ConvertTo-Json -Compress)
[System.IO.File]::WriteAllText($syncPlainPath, $syncJson, (New-Object System.Text.UTF8Encoding($false)))
node (Join-Path $Root "tools\encrypt.mjs") encrypt $syncPlainPath (Join-Path $Root "docs\sync.enc") $Password
Remove-Item $syncPlainPath -Force -ErrorAction SilentlyContinue

# 4. 首次抓片并加密生成 docs/data.enc
Write-Host "`n[4/6] 正在首次抓取日本 Jable 与欧美精选片单（约 30-60 秒）..." -ForegroundColor Yellow
$env:SYNC_GIST_ID = $gistId
$env:SYNC_GIST_TOKEN = $token
python (Join-Path $Root "scraper\build_data.py") --password $Password --jable-pages 5

# 5. 创建或复用 GitHub 仓库并推送全部文件
Write-Host "`n[5/6] 正在创建/推送 GitHub 仓库 $repoFull ..." -ForegroundColor Yellow
$exists = $true
try {
    & gh api "/repos/$repoFull" >$null 2>$null
    if ($LASTEXITCODE -ne 0) { $exists = $false }
} catch {
    $exists = $false
}
if (-not $exists) {
    gh repo create $RepoName --public --description "Personal Media Shelf" | Out-Null
    Start-Sleep -Seconds 2
}

node (Join-Path $Root "tools\push_github.mjs") --repo $repoFull --token $token --message "feat: initial media shelf release"

# 6. 配置 GitHub Actions Secrets 与开启 GitHub Pages
Write-Host "`n[6/6] 正在写入自动更新密钥并启用 GitHub Pages..." -ForegroundColor Yellow
$Password | gh secret set MEDIA_RADAR_PASSWORD --repo $repoFull
$gistId   | gh secret set SYNC_GIST_ID --repo $repoFull
$token    | gh secret set SYNC_GIST_TOKEN --repo $repoFull

$pagesPayload = '{"source":{"branch":"main","path":"/docs"}}'
$pagesPayloadPath = Join-Path $Root ".cache\pages_req.json"
[System.IO.File]::WriteAllText($pagesPayloadPath, $pagesPayload, (New-Object System.Text.UTF8Encoding($false)))
try {
    & gh api -X POST "/repos/$repoFull/pages" --input $pagesPayloadPath >$null 2>$null
} catch {
    try { & gh api -X PUT "/repos/$repoFull/pages" --input $pagesPayloadPath >$null 2>$null } catch {}
}
Remove-Item $pagesPayloadPath -Force -ErrorAction SilentlyContinue

# 保存本地 .env.local 供日后双击本地同步使用
$envContent = @"
MEDIA_RADAR_REPO=$repoFull
MEDIA_RADAR_PASSWORD=$Password
SYNC_GIST_ID=$gistId
"@
[System.IO.File]::WriteAllText((Join-Path $Root ".env.local"), $envContent, (New-Object System.Text.UTF8Encoding($false)))

$siteUrl = "https://$owner.github.io/$RepoName/"
Write-Host "`n==============================================" -ForegroundColor Green
Write-Host "  全部上线完成！等待约 30-60 秒即可打开：" -ForegroundColor Green
Write-Host "  专属网址: $siteUrl" -ForegroundColor Cyan
Write-Host "  访问密码: $Password" -ForegroundColor Yellow
Write-Host "  iPhone 使用：挂梯子用 Safari 打开上面网址 -> 点底部分享 -> 添加到主屏幕" -ForegroundColor White
Write-Host "==============================================" -ForegroundColor Green
