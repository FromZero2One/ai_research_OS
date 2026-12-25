<#
.SYNOPSIS
    AI Research OS — 本地质量闸门（Windows PowerShell）

.DESCRIPTION
    收口前运行的本地验证闸门（无 CI，本脚本即唯一质量入口）：
      1. 对改动文件运行 ruff check + ruff format --check（不动全仓历史债）；
      2. 运行后端 pytest（fast = 纯函数测试；full = 单进程顺序全量）；
      3. 前端有改动且未指定 -SkipFrontend 时运行 npm run build（vue-tsc -b + vite build）。

    禁止在另一个 pytest 运行期间并发执行本脚本（共享 airesearch_test 库会互踩）。

.EXAMPLE
    # 日常开发快速回归（改动文件 ruff + 纯函数测试）
    powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode fast

    # 收口/大改后全量验证（约 10-15 分钟）
    powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode full

    # 指定 diff 基线并跳过前端构建
    powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode full -BaseRef origin/main -SkipFrontend
#>

[CmdletBinding()]
param(
    [ValidateSet("fast", "full")]
    [string]$Mode = "fast",

    [string]$BaseRef = "HEAD",

    [switch]$SkipFrontend
)

$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"

$BackendDir = Split-Path -Parent $PSScriptRoot
$RepoRoot = Split-Path -Parent $BackendDir
$FrontendDir = Join-Path $RepoRoot "frontend"
$Python = Join-Path $BackendDir ".venv\Scripts\python.exe"

$script:Failed = @()

function Write-SectionResult {
    param([string]$Name, [bool]$Ok)
    if ($Ok) {
        Write-Host "[PASS] $Name" -ForegroundColor Green
    }
    else {
        Write-Host "[FAIL] $Name" -ForegroundColor Red
        $script:Failed += $Name
    }
}

function Get-ChangedFiles {
    param([string]$BaseRef)
    $tracked = & git -C $RepoRoot -c core.quotepath=false diff --name-only $BaseRef 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "git diff --name-only $BaseRef 失败（BaseRef 是否合法？）"
    }
    $untracked = & git -C $RepoRoot -c core.quotepath=false ls-files --others --exclude-standard
    $all = @($tracked) + @($untracked)
    $out = @()
    foreach ($rel in $all) {
        if (-not $rel) { continue }
        $rel = $rel.Trim()
        if (-not $rel) { continue }
        $full = Join-Path $RepoRoot $rel
        if (Test-Path -LiteralPath $full -PathType Leaf) {
            $out += $rel.Replace("\", "/")
        }
    }
    return @($out | Sort-Object -Unique)
}

if (-not (Test-Path -LiteralPath $Python)) {
    Write-Host "未找到后端虚拟环境 Python：$Python" -ForegroundColor Red
    exit 1
}

try {
    $changedFiles = Get-ChangedFiles -BaseRef $BaseRef
    Write-Host "改动文件（相对 $BaseRef）：$($changedFiles.Count) 个" -ForegroundColor Cyan

    $backendPy = @()
    foreach ($f in $changedFiles) {
        if ($f.StartsWith("backend/") -and $f.EndsWith(".py")) {
            $backendPy += $f.Substring("backend/".Length)
        }
    }
    $frontendChanged = @($changedFiles | Where-Object { $_.StartsWith("frontend/") }).Count -gt 0

    # ── 1. ruff（仅改动文件）─────────────────────────────────────────
    if ($backendPy.Count -gt 0) {
        Push-Location $BackendDir
        try {
            & $Python -m ruff check @backendPy
            $checkOk = ($LASTEXITCODE -eq 0)
            & $Python -m ruff format --check @backendPy
            $formatOk = ($LASTEXITCODE -eq 0)
        }
        finally {
            Pop-Location
        }
        Write-SectionResult -Name "ruff check（$($backendPy.Count) 个文件）" -Ok $checkOk
        Write-SectionResult -Name "ruff format --check（$($backendPy.Count) 个文件）" -Ok $formatOk
    }
    else {
        Write-SectionResult -Name "ruff（无改动的后端 .py 文件，跳过）" -Ok $true
    }

    # ── 2. pytest ────────────────────────────────────────────────────
    Push-Location $BackendDir
    try {
        if ($Mode -eq "fast") {
            & $Python -m pytest -q -m fast
        }
        else {
            & $Python -m pytest -q
        }
        $pytestOk = ($LASTEXITCODE -eq 0)
    }
    finally {
        Pop-Location
    }
    Write-SectionResult -Name "pytest -Mode $Mode" -Ok $pytestOk

    # ── 3. 前端构建 ──────────────────────────────────────────────────
    if ($frontendChanged -and -not $SkipFrontend) {
        Push-Location $FrontendDir
        try {
            & npm run build
            $buildOk = ($LASTEXITCODE -eq 0)
        }
        finally {
            Pop-Location
        }
        Write-SectionResult -Name "frontend npm run build" -Ok $buildOk
    }
    else {
        $skipNote = if ($SkipFrontend) { "-SkipFrontend" } else { "无前端改动" }
        Write-SectionResult -Name "frontend build（$skipNote，跳过）" -Ok $true
    }
}
catch {
    Write-Host "错误：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

if ($script:Failed.Count -gt 0) {
    Write-Host "质量闸门未通过：$($script:Failed -join '、')" -ForegroundColor Red
    exit 1
}

Write-Host "质量闸门通过（Mode=$Mode，BaseRef=$BaseRef）" -ForegroundColor Green
exit 0
