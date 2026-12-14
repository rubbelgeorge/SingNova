param(
    [ValidateRange(1, 64)]
    [int]$Jobs = 8,
    [string]$Game = (Join-Path $PSScriptRoot '..\dumps\CUSA00501'),
    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
$dump = $null
if (Test-Path -LiteralPath $Game -PathType Container) {
    $dump = (Resolve-Path -LiteralPath $Game).Path
    $pythonCommand = Get-Command $Python -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (!$PSBoundParameters.ContainsKey('Python') -and
        (!$pythonCommand -or $pythonCommand.Source -like '*\WindowsApps\*')) {
        $localPython = Join-Path $env:LOCALAPPDATA 'Programs\Python'
        $Python = Get-ChildItem -LiteralPath $localPython -Directory -Filter 'Python3*' `
            -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending |
            ForEach-Object { Join-Path $_.FullName 'python.exe' } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
        if ($Python) {
            $pythonCommand = Get-Command $Python -CommandType Application
        } else {
            $pythonCommand = $null
        }
    }
    if (!$pythonCommand) { throw 'Python 3 is required for the native 4K overlay. Set -Python to python.exe.' }
    & $pythonCommand.Source -c 'import numpy, PIL' 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "$($pythonCommand.Source) lacks numpy or Pillow for the native 4K overlay: python -m pip install numpy pillow"
    }
} elseif ($PSBoundParameters.ContainsKey('Game')) {
    throw "Game dump not found: $Game"
}

$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Visual Studio with the x64 C++ tools and Windows SDK is required.' }
& (Join-Path $vs 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -HostArch amd64 -SkipAutomaticLocation

$cmake = Join-Path $vs 'Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe'
$ninja = Join-Path $vs 'Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja/ninja.exe'
$llvm = Join-Path $PSScriptRoot '.deps/llvm/bin'
$clang = Join-Path $llvm 'clang-cl.exe'
$source = Join-Path $PSScriptRoot '.deps/shadPS4'
$runtimeCommit = & git -C $source rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $runtimeCommit -ne '11557f2eb60b3b00712c8887c30852de7615d6df') {
    throw 'The shadPS4 v.0.21.0 source and its submodules are required in .deps/shadPS4.'
}
if (-not (Test-Path -LiteralPath $clang -PathType Leaf)) { throw 'Place LLVM in .deps/llvm.' }

# The runtime is the pinned checkout plus the port's patches, applied in order. When the patch set
# changes, the checkout is restored to its commit and the whole series is applied again.
$patches = @(Get-ChildItem (Join-Path $PSScriptRoot 'patches') -Filter '*.patch' | Sort-Object Name)
$stamp = Join-Path $source '.singstar-patches'
$patchSet = ($patches | ForEach-Object { "$($_.Name) $((Get-FileHash -Algorithm SHA256 $_.FullName).Hash)" }) -join "`n"
if (-not (Test-Path -LiteralPath $stamp) -or (Get-Content -Raw -LiteralPath $stamp).Trim() -ne $patchSet.Trim()) {
    $ErrorActionPreference = 'Continue'
    & git -C $source reset -q
    & git -C $source checkout -q -- CMakeLists.txt src
    & git -C $source clean -fdq -- src
    foreach ($patch in $patches) {
        & git -C $source apply --whitespace=nowarn $patch.FullName 2>&1 | Write-Host
        if ($LASTEXITCODE -ne 0) { $ErrorActionPreference = 'Stop'; throw "Runtime patch failed: $($patch.Name)" }
    }
    $ErrorActionPreference = 'Stop'
    Set-Content -LiteralPath $stamp -Value $patchSet -Encoding ascii
}
$env:PATH = "$llvm;$env:PATH"
$out = Join-Path $PSScriptRoot 'out'
$integration = Join-Path $PSScriptRoot 'cmake/SingStarHost.cmake'

# LibreSSL needs its Windows endian shim even when Clang provides endian.h.
& $cmake -S $source -B $out -G Ninja '-DCMAKE_BUILD_TYPE=Release' `
    "-DCMAKE_MAKE_PROGRAM=$ninja" "-DCMAKE_C_COMPILER=$clang" "-DCMAKE_CXX_COMPILER=$clang" `
    "-DCMAKE_PROJECT_TOP_LEVEL_INCLUDES=$integration" '-DENABLE_UPDATER=OFF' '-DENABLE_DISCORD_RPC=OFF' `
    '-DHAVE_ENDIAN_H:BOOL=OFF'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $cmake --build $out --target shadps4 --parallel $Jobs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($dump) {
    & $pythonCommand.Source -B (Join-Path $PSScriptRoot 'tools/patch-hud-4k.py') --overlay --song-video-4k `
        (Join-Path $dump 'eboot.bin') (Join-Path $out 'bin/native-4k')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host 'Native 4K overlay built in out/bin/native-4k.'
    # SingStar Celebration next to it: only the 4K render path in eboot.bin, no UI assets.
    $celebration = Join-Path $PSScriptRoot '..\dumps\CUSA08824\eboot.bin'
    if (Test-Path -LiteralPath $celebration -PathType Leaf) {
        & $pythonCommand.Source -B (Join-Path $PSScriptRoot 'tools/patch-hud-4k-celebration.py') `
            $celebration (Join-Path $out 'bin/native-4k-celebration')
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
} else {
    Write-Host 'Host built. Set -Game to the CUSA00501 01.00 dump to build the native 4K overlay.'
}
