<#
Builds the single-file launcher build/dist/SingNova.exe with PyInstaller.

The EXE contains the launcher, the overlay and song tools (../tools), HD textures and Xbox glyphs (../assets)
and the SingNova host for each supported game. It contains no game data: everything game-specific
is built on the user's machine from the user's own dump.

  .\build-launcher.ps1                         # hosts from ../out/no-probes (both games)
  .\build-launcher.ps1 -HostUltimateParty X.exe -HostCelebration Y.exe
#>
param(
    [string]$Python = '',
    [string]$HostUltimateParty = '',
    [string]$HostCelebration = ''
)

$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$port = Split-Path $here -Parent
$build = Join-Path $here 'build'
$stage = Join-Path $build 'stage'
$venv = Join-Path $here '.venv'

function Find-Python {
    if ($Python) { return $Python }
    $local = Join-Path $env:LOCALAPPDATA 'Programs\Python'
    $found = Get-ChildItem -LiteralPath $local -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'python.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if ($found) { return $found }
    $command = Get-Command python -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
    if ($command) { return $command.Source }
    throw 'Python 3.11 or newer is required. Set -Python to python.exe.'
}

# Hosts: one runtime per game. Without arguments both use the current no-probes build.
$defaultHost = Join-Path $port 'out\no-probes\SingStarUltimateParty.exe'
if (-not $HostUltimateParty) { $HostUltimateParty = $defaultHost }
if (-not $HostCelebration) { $HostCelebration = $defaultHost }
foreach ($hostExe in @($HostUltimateParty, $HostCelebration)) {
    if (-not (Test-Path -LiteralPath $hostExe -PathType Leaf)) {
        throw "Host not found: $hostExe. Build it with ..\build.ps1 and python tools\build-performance.py --no-probes."
    }
}

# Build environment
$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    & (Find-Python) -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the build environment.' }
}
& $venvPython -m pip install --disable-pip-version-check -q -r (Join-Path $here 'requirements-build.txt')
if ($LASTEXITCODE -ne 0) { throw 'pip install failed.' }

# Check the same texture names and sizes used by both overlay builders.
& $venvPython -B -c "import sys; sys.path.insert(0, sys.argv[1]); from upscale_overlay import validate_art; validate_art()" (Join-Path $port 'tools')
if ($LASTEXITCODE -ne 0) { throw 'HD texture validation failed.' }

# Stage: hosts, tools, icon
Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
$hosts = @{ 'CUSA00501' = $HostUltimateParty; 'CUSA08824' = $HostCelebration }
foreach ($id in $hosts.Keys) {
    $target = Join-Path $stage "hosts\$id"
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Copy-Item -LiteralPath $hosts[$id] -Destination (Join-Path $target 'SingNovaHost.exe')
    Write-Host "Host $id <- $($hosts[$id]) ($((Get-FileHash -Algorithm SHA256 $hosts[$id]).Hash.Substring(0, 12)))"
}
$tools = @('patch-hud-4k.py', 'patch-hud-4k-celebration.py', 'celebration_player_overlay.py', 'direct_start_overlay.py',
           'font_overlay.py', 'gnf_texture.py', 'note_overlay.py', 'offline_ui_overlay.py', 'psarc.py',
           'scoring_overlay.py', 'songpack.py', 'upscale_overlay.py', 'xbox_glyph_overlay.py')
New-Item -ItemType Directory -Force -Path (Join-Path $stage 'tools') | Out-Null
foreach ($tool in $tools) { Copy-Item -LiteralPath (Join-Path $port "tools\$tool") -Destination (Join-Path $stage 'tools') }
& $venvPython (Join-Path $here 'make_icon.py') (Join-Path $stage 'launcher-assets')
if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed.' }

# The tools are loaded from files at run time, so PyInstaller does not see their imports.
$hidden = & $venvPython (Join-Path $here 'bundle_imports.py') (Join-Path $stage 'tools')
$hiddenArgs = @($hidden | Where-Object { $_ } | ForEach-Object { '--hidden-import'; $_ })

$sep = ';'
# PyInstaller logs to stderr; Windows PowerShell would treat that as an error under 'Stop'.
$ErrorActionPreference = 'Continue'
& $venvPython -m PyInstaller --noconfirm --clean --onefile --windowed --name SingNova `
    --icon (Join-Path $stage 'launcher-assets\icon.ico') `
    --distpath (Join-Path $build 'dist') --workpath (Join-Path $build 'pyinstaller') --specpath $build `
    --add-data "$(Join-Path $stage 'tools')${sep}tools" `
    --add-data "$(Join-Path $port 'assets')${sep}assets" `
    --add-data "$(Join-Path $stage 'hosts')${sep}hosts" `
    --add-data "$(Join-Path $stage 'launcher-assets')${sep}launcher-assets" `
    @hiddenArgs (Join-Path $here 'singnova.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
$ErrorActionPreference = 'Stop'

$exe = Join-Path $build 'dist\SingNova.exe'
Write-Host ("Built {0} ({1:N1} MB)" -f $exe, ((Get-Item $exe).Length / 1MB))
