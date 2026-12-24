# AI Research OS database backup script
# Usage: powershell -ExecutionPolicy Bypass -File backend\tools\backup_db.ps1
# Schedule daily via Windows Task Scheduler (see USAGE.md).
#
# pg_dump inside the airesearch-postgres container, gzip-compressed, into
# <repo>\backups\, keeping the most recent 4 files.
#
# Restore (see USAGE.md):
#   docker cp backups\airesearch_YYYYMMDD_HHMMSS.sql.gz airesearch-postgres:/tmp/restore.sql.gz
#   docker exec airesearch-postgres sh -c "gunzip -c /tmp/restore.sql.gz | psql -U airesearch -d airesearch"
#   docker exec airesearch-postgres rm /tmp/restore.sql.gz

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$BackupDir = Join-Path $RepoRoot "backups"
$Keep = 4

if (-not (Test-Path $BackupDir)) { New-Item -ItemType Directory -Path $BackupDir | Out-Null }

docker inspect airesearch-postgres --format "{{.State.Status}}" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "airesearch-postgres container is not running" }

$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$File = Join-Path $BackupDir "airesearch_$Stamp.sql.gz"

# Dump + gzip inside the container, then docker cp out. (PowerShell's >
# redirect re-encodes binary streams and corrupts gzip.)
# A retry covers an intermittent docker cp race on Docker Desktop.
$Ctmp = "/tmp/airesearch_backup.sql.gz"
$DumpCmd = "pg_dump -U airesearch --clean --if-exists | gzip > $Ctmp && test -s $Ctmp"
$Copied = $false
for ($i = 1; $i -le 2; $i++) {
    docker exec airesearch-postgres sh -c $DumpCmd
    if ($LASTEXITCODE -ne 0) { throw "pg_dump failed" }
    docker cp "airesearch-postgres:$Ctmp" $File
    if ($LASTEXITCODE -eq 0) { $Copied = $true; break }
    Write-Warning "docker cp attempt $i failed, retrying..."
    Start-Sleep -Seconds 2
}
if (-not $Copied) { throw "docker cp failed twice, aborting" }
docker exec airesearch-postgres rm $Ctmp

$SizeMB = [math]::Round((Get-Item $File).Length / 1MB, 1)
Write-Host "Backup done: $File ($SizeMB MB)"

# Rotation: keep only the newest $Keep files
Get-ChildItem $BackupDir -Filter "airesearch_*.sql.gz" |
    Sort-Object LastWriteTime -Descending |
    Select-Object -Skip $Keep |
    ForEach-Object { Write-Host "Rotating out: $($_.Name)"; Remove-Item $_.FullName }
