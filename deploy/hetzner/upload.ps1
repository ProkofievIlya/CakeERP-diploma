# Копіює код CakeERP з GitHub на власний сервер і перезапускає його (PowerShell на ПК з ключем SSH «cakeerp»).
# Запуск з клону репозиторію: powershell -File deploy\hetzner\upload.ps1 [-Branch main]
param([string]$Branch = "main")
$ErrorActionPreference = "Stop"
git fetch origin $Branch
# core.autocrlf=false: скрипти потрапляють на Linux із закінченнями рядків LF; git archive віддає лише файли репозиторію: .env, бекапи й томи на сервері не зачіпаються
git -c core.autocrlf=false archive --format=tar "origin/$Branch" -o "$env:TEMP\cakeerp.tar"
scp "$env:TEMP\cakeerp.tar" cakeerp:/tmp/cakeerp.tar
ssh cakeerp "mkdir -p /srv/apps/cakeerp && tar -xf /tmp/cakeerp.tar -C /srv/apps/cakeerp && rm /tmp/cakeerp.tar && sh /srv/apps/cakeerp/deploy/hetzner/update.sh"
Remove-Item "$env:TEMP\cakeerp.tar"
