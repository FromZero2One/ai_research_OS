<#
.SYNOPSIS
    AI Research OS — PostgreSQL 整库备份/恢复（Windows PowerShell）

.DESCRIPTION
    跑策略核心数据（行情/财务/行业/质押/选股记录/前瞻收益）全在 PG，
    迁移到新机器时只需备份恢复 PG，无需从 akshare 重新拉取。

    前提：Docker 依赖栈已启动（airesearch-postgres 容器运行中）。
    PG 连接（与 docker/docker-compose.yml 一致）：airesearch / airesearch_dev / airesearch

.EXAMPLE
    # 备份（生成 backups/airesearch_YYYYMMDD_HHMMSS.sql.gz）
    .\backend\tools\backup_pg.ps1 -Action Backup

    # 备份到指定目录
    .\backend\tools\backup_pg.ps1 -Action Backup -BackupDir D:\AIBackups

    # 恢复（目录下只有一个 .sql.gz 时自动识别）
    .\backend\tools\backup_pg.ps1 -Action Restore -BackupDir D:\AIBackups\airesearch_20261211_143000
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Backup", "Restore")]
    [string]$Action,

    [string]$BackupDir = "",

    [string]$ContainerName = "airesearch-postgres",
    [string]$PGUser = "airesearch",
    [string]$PGPassword = "airesearch_dev",
    [string]$PGDatabase = "airesearch"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $BackupDir) { $BackupDir = Join-Path $RepoRoot "backups" }
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"

function Test-DockerContainer {
    param([string]$Name)
    $status = & docker ps --filter "name=$Name" --format "{{.Names}}" 2>$null
    return $status -eq $Name
}

try {
    if (-not (Test-DockerContainer $ContainerName)) {
        throw "Docker 容器 $ContainerName 未运行。先启动：docker compose -f docker/docker-compose.yml up -d"
    }

    if ($Action -eq "Backup") {
        if (-not (Test-Path $BackupDir)) {
            New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
        }
        $gzFile = Join-Path $BackupDir "airesearch_$timestamp.sql.gz"

        Write-Host "[$timestamp] 备份 PG 整库 → $gzFile" -ForegroundColor Cyan
        # 容器内 pg_dump | gzip，再 docker cp 拉到宿主机（避免 PS 管道编码问题）
        & docker exec -e "PGPASSWORD=$PGPassword" $ContainerName sh -c "pg_dump -U $PGUser -d $PGDatabase | gzip > /tmp/airesearch_$timestamp.sql.gz"
        if ($LASTEXITCODE -ne 0) { throw "pg_dump 失败（检查容器与密码）" }

        & docker cp "${ContainerName}:/tmp/airesearch_$timestamp.sql.gz" $gzFile
        & docker exec $ContainerName rm "/tmp/airesearch_$timestamp.sql.gz"

        $sizeMB = [math]::Round((Get-Item $gzFile).Length / 1MB, 1)
        Write-Host "备份完成：$gzFile（$sizeMB MB）" -ForegroundColor Green
    }
    else {
        # Restore：BackupDir 必须是包含 .sql.gz 的目录（或直接传文件路径）
        $gzFile = $BackupDir
        if (Test-Path $BackupDir -PathType Container) {
            $gzFiles = @(Get-ChildItem -Path $BackupDir -Filter "*.sql.gz")
            if ($gzFiles.Count -eq 1) {
                $gzFile = $gzFiles[0].FullName
            } elseif ($gzFiles.Count -gt 1) {
                Write-Host "目录下有多个备份，请选择：" -ForegroundColor Yellow
                for ($i = 0; $i -lt $gzFiles.Count; $i++) {
                    Write-Host "  [$i] $($gzFiles[$i].Name)  ($([math]::Round($gzFiles[$i].Length / 1MB, 1))) MB"
                }
                $idx = Read-Host "输入编号"
                $gzFile = $gzFiles[[int]$idx].FullName
            } else {
                throw "目录中未找到 .sql.gz：$BackupDir"
            }
        } elseif (-not (Test-Path $gzFile)) {
            throw "备份文件不存在：$gzFile"
        }

        Write-Host "[$timestamp] 恢复 PG ← $gzFile" -ForegroundColor Cyan
        Write-Host "数据量大时需几分钟，请耐心等待..." -ForegroundColor Cyan

        $remoteGz = "/tmp/airesearch_restore.sql.gz"
        & docker cp $gzFile "${ContainerName}:$remoteGz"
        # 备份含 --clean --if-exists 时可直接覆盖导入；此处用 psql 流式导入
        & docker exec -e "PGPASSWORD=$PGPassword" -i $ContainerName sh -c "gunzip -c $remoteGz | psql -U $PGUser -d $PGDatabase"
        if ($LASTEXITCODE -ne 0) { throw "psql 导入失败（检查目标库与备份文件）" }
        & docker exec $ContainerName rm $remoteGz

        Write-Host "恢复完成。后续：" -ForegroundColor Green
        Write-Host "  cd backend && PYTHONPATH=. alembic upgrade head   # 校准迁移"
        Write-Host "  检查 backend/.env 机器路径（AKSHARE_MCP_DIR 等）后启动后端"
    }
}
catch {
    Write-Host "错误：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
