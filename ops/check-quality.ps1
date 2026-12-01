# ops/check-quality.ps1
# Единая видимая проверка Windows; все кэши, временные файлы и отчёты находятся в .tmp.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$root = (Get-Location).Path
foreach ($directory in @('.tmp/temp', '.tmp/logs', '.tmp/reports', '.tmp/coverage', '.tmp/browser', '.tmp/pytest_cache')) {
    New-Item -ItemType Directory -Force $directory | Out-Null
}
# Разные Windows-пользователи не разделяют закрытые каталоги, создаваемые pytest.
$testIdentity = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$pytestTemp = ".tmp/temp/pytest-$testIdentity"
$pytestCache = ".tmp/pytest_cache/$testIdentity"
$env:UV_CACHE_DIR = "$root/.tmp/uv-cache"
$env:UV_PYTHON_INSTALL_DIR = "$root/.tmp/python"
$env:UV_PROJECT_ENVIRONMENT = "$root/.tmp/venv"
$env:PYTHONPYCACHEPREFIX = "$root/.tmp/pycache"
$env:PYTHONIOENCODING = 'utf-8'
$env:TEMP = "$root/.tmp/temp"
$env:TMP = $env:TEMP
$env:DJANGO_SETTINGS_MODULE = 'config.testing'
$env:PLAYWRIGHT_BROWSERS_PATH = "$root/.tmp/playwright"
if (-not $env:REPORT_FONT_PATH) { $env:REPORT_FONT_PATH = "$env:WINDIR/Fonts/arial.ttf" }

function Invoke-QualityCommand {
    # Последовательное выполнение с остановкой при первом ненулевом exit code.
    param([string[]]$Arguments)
    & uv @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Проверка завершилась с кодом $LASTEXITCODE" }
}
Invoke-QualityCommand -Arguments @('sync', '--frozen')
Invoke-QualityCommand -Arguments @('run', '--no-sync', 'ruff', 'check', '.')
Invoke-QualityCommand -Arguments @('run', '--no-sync', 'ruff', 'format', '--check', '.')
Invoke-QualityCommand -Arguments @('run', '--no-sync', 'python', 'manage.py', 'check')
Invoke-QualityCommand -Arguments @('run', '--no-sync', 'python', 'manage.py', 'makemigrations', '--check', '--dry-run')
Invoke-QualityCommand -Arguments @('run', '--no-sync', 'pytest', '-q', '-m', 'not postgresql and not e2e', "--basetemp=$pytestTemp", '-o', "cache_dir=$pytestCache", '--junitxml=.tmp/reports/windows-tests.xml')
& git -c "safe.directory=$($root.Replace('\', '/'))" diff --check
if ($LASTEXITCODE -ne 0) { throw 'git diff --check: найдены ошибки пробелов' }
& git -c "safe.directory=$($root.Replace('\', '/'))" diff --cached --check
if ($LASTEXITCODE -ne 0) { throw 'git diff --cached --check: найдены ошибки пробелов' }
Write-Host 'Качество Windows: проверки пройдены. PostgreSQL и браузер: bash scripts/test.sh.'
