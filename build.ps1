# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
# Build VIP Stream Resolver 3.2.0 with Python 3.11+ on 64-bit Windows.
[CmdletBinding()]
param([string]$Python = "python")
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
Set-Location $here

$runtimeFiles = @(
    "vip_stream_resolver.py", "bilibili_api.py", "net_security.py", "player.html", "hls.min.js",
    "parsers.json", "parsers.schema.json", "app.ico", "app.png", "README.md", "LICENSE",
    "THIRD_PARTY_NOTICES.md", "licenses\hls.js.LICENSE", "licenses\Apache-2.0.txt",
    "docs\USER_GUIDE.zh-CN.md", "docs\BILIBILI.md", "docs\OPEN_SOURCE_AUDIT.md"
)
foreach ($relative in $runtimeFiles) {
    $path = Join-Path $here $relative
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing required file: $relative" }
}
if (-not (Test-Path -LiteralPath "licenses\hls.js.LICENSE")) { throw "Missing hls.js license" }

# Native commands such as unittest write progress to stderr. Under
# $ErrorActionPreference = "Stop" PowerShell 5.1 turns that into a terminating
# error, so capture output with a relaxed preference and judge the exit code.
function Invoke-Native {
    param([Parameter(Mandatory)][string]$Label, [Parameter(Mandatory)][scriptblock]$Command)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $Command 2>&1
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    foreach ($line in $output) { Write-Host $line }
    if ($code -ne 0) { throw "$Label failed (exit code $code)" }
}

Write-Host "== 1/7 Offline tests ==" -ForegroundColor Cyan
Invoke-Native "Syntax check" { & $Python -c "import ast, pathlib; [ast.parse(p.read_text(encoding='utf-8')) for p in pathlib.Path('.').glob('*.py')]; print('Syntax OK')" }
Invoke-Native "Offline tests" { & $Python -m unittest discover -s tests -v }
Invoke-Native "Python package check" { & $Python -m pip check }
Invoke-Native "PyInstaller check" { & $Python -c "import PyInstaller; print('PyInstaller', PyInstaller.__version__)" }

Write-Host "== 2/7 Staged build metadata ==" -ForegroundColor Cyan
$stage = Join-Path ([IO.Path]::GetTempPath()) ("vip-stream-build-" + [Guid]::NewGuid().ToString("N"))
$dist = Join-Path $here "dist"
$release = Join-Path $here "release"
$package = Join-Path $release "vip-stream-resolver"
try {
    New-Item -ItemType Directory -Path $stage, $dist, $release, $package -Force | Out-Null
    $versionFile = Join-Path $stage "version_info.txt"
    $metadata = @'
VSVersionInfo(
  ffi=FixedFileInfo(filevers=(3, 1, 0, 0), prodvers=(3, 1, 0, 0), mask=0x3f,
    flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('080404b0', [
    StringStruct('CompanyName', 'yangyi-student'),
    StringStruct('FileDescription', 'VIP Stream Resolver'),
    StringStruct('FileVersion', '3.2.0'),
    StringStruct('InternalName', 'vip-stream-resolver'),
    StringStruct('LegalCopyright', 'Copyright (c) 2026 yangyi-student'),
    StringStruct('OriginalFilename', 'vip-stream-resolver.exe'),
    StringStruct('ProductName', 'VIP Stream Resolver'),
    StringStruct('ProductVersion', '3.2.0')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)
'@
    Set-Content -LiteralPath $versionFile -Value $metadata -Encoding UTF8

    Write-Host "== 3/7 PyInstaller ==" -ForegroundColor Cyan
    Invoke-Native "PyInstaller" {
        & $Python -m PyInstaller --noconfirm --clean --onefile --windowed `
            --name "vip-stream-resolver" --icon (Join-Path $here "app.ico") `
            --version-file $versionFile `
            --add-data ((Join-Path $here "player.html") + ";.") `
            --add-data ((Join-Path $here "hls.min.js") + ";.") `
            --add-data ((Join-Path $here "parsers.json") + ";.") `
            --add-data ((Join-Path $here "app.png") + ";.") `
            --distpath $dist --workpath (Join-Path $stage "work") --specpath $stage `
            (Join-Path $here "vip_stream_resolver.py")
    }
    if (-not (Test-Path -LiteralPath (Join-Path $dist "vip-stream-resolver.exe"))) { throw "PyInstaller produced no executable" }

    Write-Host "== 4/7 Release archive contents ==" -ForegroundColor Cyan
    $copyFiles = @(
        "parsers.json", "parsers.schema.json", "README.md", "LICENSE",
        "THIRD_PARTY_NOTICES.md", "player.html", "hls.min.js", "app.ico", "app.png"
    )
    foreach ($relative in $copyFiles) { Copy-Item -LiteralPath (Join-Path $here $relative) -Destination $package -ErrorAction Stop }
    Copy-Item -LiteralPath (Join-Path $dist "vip-stream-resolver.exe") -Destination $package -ErrorAction Stop
    foreach ($relative in @("docs\USER_GUIDE.zh-CN.md", "docs\BILIBILI.md", "docs\OPEN_SOURCE_AUDIT.md", "licenses\hls.js.LICENSE", "licenses\Apache-2.0.txt")) {
        $destination = Join-Path $package $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $here $relative) -Destination $destination -ErrorAction Stop
    }

    Write-Host "== 5/7 ZIP ==" -ForegroundColor Cyan
    $zip = Join-Path $release "vip-stream-resolver-v3.2.0-windows-x64.zip"
    Compress-Archive -Path (Join-Path $package "*") -DestinationPath $zip -CompressionLevel Optimal -Force

    Write-Host "== 6/7 SHA-256 ==" -ForegroundColor Cyan
    $hashLines = @((Join-Path $dist "vip-stream-resolver.exe"), $zip) | ForEach-Object {
        $item = Get-Item -LiteralPath $_
        $hash = Get-FileHash -LiteralPath $_ -Algorithm SHA256
        "$($hash.Hash)  $($item.Name)"
    }
    Set-Content -LiteralPath (Join-Path $release "SHA256SUMS.txt") -Value $hashLines -Encoding ASCII

    Write-Host "== 7/7 Output ==" -ForegroundColor Cyan
    Get-Content -LiteralPath (Join-Path $release "SHA256SUMS.txt")
    Write-Host "EXE: $dist\vip-stream-resolver.exe" -ForegroundColor Green
    Write-Host "ZIP: $zip" -ForegroundColor Green
}
finally {
    if (Test-Path -LiteralPath $stage) {
        if (-not $stage.StartsWith([IO.Path]::GetTempPath(), [StringComparison]::OrdinalIgnoreCase)) { throw "Unexpected temporary path" }
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction Stop
    }
}
