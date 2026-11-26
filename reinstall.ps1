param(
    [string]$Profile = "default",
    [string]$QgisPython = "",
    [switch]$SkipTests,
    [switch]$Push
)

$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PluginName = "geol_route_mapper"
$PluginDest = Join-Path $env:APPDATA "QGIS\QGIS3\profiles\$Profile\python\plugins\$PluginName"
$DistDir = Join-Path $RepoDir "dist"
$ZipPath = Join-Path $DistDir "$PluginName.zip"

function Resolve-QgisPython {
    param([string]$ExplicitPath)
    if ($ExplicitPath) {
        if (Test-Path $ExplicitPath) { return $ExplicitPath }
        throw "Specified QgisPython not found: $ExplicitPath"
    }

    $candidates = @()
    $qgisRoots = Get-ChildItem "C:\Program Files\QGIS*" -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending
    foreach ($root in $qgisRoots) {
        $candidates += (Join-Path $root.FullName "bin\python-qgis-ltr.bat")
        $candidates += (Join-Path $root.FullName "bin\python-qgis.bat")
    }
    $candidates += "C:\OSGeo4W\bin\python-qgis-ltr.bat"
    $candidates += "C:\OSGeo4W\bin\python-qgis.bat"
    $candidates += "C:\OSGeo4W64\bin\python-qgis.bat"

    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    return "python"
}

$PythonExe = Resolve-QgisPython -ExplicitPath $QgisPython

if (-not $SkipTests) {
    Write-Host "[1/3] Running unit tests ($PythonExe)..."
    & $PythonExe -m unittest discover -s (Join-Path $RepoDir "tests") -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "[1/3] Skipping unit tests."
}

Write-Host "[2/3] Deploying to QGIS plugin folder: $PluginDest"
if (Test-Path $PluginDest) {
    Remove-Item -LiteralPath $PluginDest -Recurse -Force
}
New-Item -ItemType Directory -Path $PluginDest -Force | Out-Null

$ZipScript = @"
import zipfile
from pathlib import Path

src = Path(r'$RepoDir')
dest = Path(r'$PluginDest')
out_zip = Path(r'$ZipPath')
out_zip.parent.mkdir(parents=True, exist_ok=True)
plugin_name = '$PluginName'

with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(src.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        if any(part in ('.git', '__pycache__', '.pytest_cache', 'tests', 'dist') for part in rel.parts) or rel.name in ('.gitignore', 'reinstall.ps1', 'reinstall.bat', 'REVIEW_BUNDLE.md', 'TODO.md') or p.suffix in ('.pyc', '.pyo'):
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(p.read_bytes())
        zf.write(p, Path(plugin_name) / rel)

print('Deployed and packaged:', out_zip)
"@
& $PythonExe -c $ZipScript
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($Push) {
    if (Test-Path (Join-Path $RepoDir ".git")) {
        Write-Host "[3/3] Pushing to GitHub..."
        git -C $RepoDir add -A
        git -C $RepoDir commit -m "chore: update $PluginName" 2>$null
        git -C $RepoDir push
    } else {
        Write-Host "[3/3] Git repository not found in $RepoDir; skipping push."
    }
} else {
    Write-Host "[3/3] Done! Restart QGIS or press Ctrl+F5 (Plugin Reloader) to reload $PluginName."
}
