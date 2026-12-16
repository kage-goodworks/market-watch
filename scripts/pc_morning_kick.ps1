# 主のPCで毎朝 07:30 (Windows タスク MarketWatch-MorningKick) に動く。
# GitHub の時刻指定の実行は数時間遅れるため、kick/morning.txt を書き換えて push し、
# fetch-prices を push 起動させる。07:52 の相場日報の前に価格をそろえるのが目的。
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$log = Join-Path $repo 'kick\kick.log'
function Write-Log($m) { Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding utf8 }
try {
    Set-Location $repo
    git pull -q --ff-only origin main
    New-Item -ItemType Directory -Force kick | Out-Null
    Set-Content -Path 'kick\morning.txt' -Value (Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz') -Encoding utf8
    git add kick/morning.txt
    git commit -q -m ("auto: kick price fetch " + (Get-Date -Format 'yyyy-MM-dd'))
    for ($i = 1; $i -le 3; $i++) {
        git push -q origin main
        if ($LASTEXITCODE -eq 0) { Write-Log 'pushed'; exit 0 }
        git pull -q --rebase=false --no-edit origin main
        Start-Sleep -Seconds 5
    }
    Write-Log 'push failed three times'; exit 1
} catch {
    Write-Log ("error: " + $_.Exception.Message); exit 1
}
