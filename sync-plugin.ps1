param(
    [switch]$BuildUi,
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"

$WorkspaceDir = "d:\anti_work_home"
$SourceDir = Join-Path $WorkspaceDir "session-bridge"
$PluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\session-bridge"
$ZipPath = Join-Path $WorkspaceDir "session-bridge-plugin.zip"

if (-not (Test-Path $SourceDir)) {
    throw "Source directory not found: $SourceDir"
}

if ($BuildUi) {
    $UiDir = Join-Path $SourceDir "ui"
    if (-not (Test-Path (Join-Path $UiDir "node_modules"))) {
        Write-Host "[1/3] Installing UI dependencies..." -ForegroundColor Cyan
        Push-Location $UiDir
        try {
            npm install
            if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
        } finally {
            Pop-Location
        }
    }
    Write-Host "[1/3] Building UI bundle..." -ForegroundColor Cyan
    Push-Location $UiDir
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build failed" }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "[1/3] Skipping UI build (use -BuildUi to rebuild ui/dist/app.html)." -ForegroundColor DarkGray
}

Write-Host "[2/3] Syncing to plugin directory: $PluginDir" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $PluginDir | Out-Null

# Mirror source files into PluginDir while preserving existing node_modules/__pycache__
$ExcludeDirs = @("node_modules", "__pycache__", ".git")
$SourceResolved = (Resolve-Path $SourceDir).Path

$FilesToCopy = Get-ChildItem -Path $SourceDir -Recurse -File | Where-Object {
    $rel = $_.FullName.Substring($SourceResolved.Length).TrimStart('\', '/')
    $parts = $rel -split '[\\/]'
    $excluded = $false
    foreach ($p in $parts) {
        if ($ExcludeDirs -contains $p) { $excluded = $true; break }
    }
    (-not $excluded) -and ($_.Extension -ne ".pyc")
}

$CopiedCount = 0
foreach ($file in $FilesToCopy) {
    $rel = $file.FullName.Substring($SourceResolved.Length).TrimStart('\', '/')
    $dest = Join-Path $PluginDir $rel
    $destParent = Split-Path $dest -Parent
    if (-not (Test-Path $destParent)) {
        New-Item -ItemType Directory -Force -Path $destParent | Out-Null
    }
    Copy-Item -Path $file.FullName -Destination $dest -Force
    $CopiedCount++
}
Write-Host "  Synced $CopiedCount files." -ForegroundColor Green

if (-not $SkipZip) {
    Write-Host "[3/3] Rebuilding ZIP: $ZipPath" -ForegroundColor Cyan
    $PyScript = @"
import os, zipfile
src_root = r"$SourceDir"
out_zip = r"$ZipPath"
exclude_dirs = {"node_modules", "__pycache__", ".git"}
count = 0
with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk(src_root):
        dirs[:] = [d for d in dirs if d not in exclude_dirs]
        for fname in sorted(files):
            if fname.endswith(".pyc"):
                continue
            full_path = os.path.join(root, fname)
            rel_path = os.path.relpath(full_path, src_root).replace("\\", "/")
            zf.write(full_path, f"session-bridge/{rel_path}")
            count += 1
print(f"  ZIP created: {out_zip} ({os.path.getsize(out_zip)} bytes, {count} files)")
"@
    $PyScript | python -
    if ($LASTEXITCODE -ne 0) { throw "ZIP creation failed" }
} else {
    Write-Host "[3/3] Skipping ZIP build (-SkipZip)." -ForegroundColor DarkGray
}

Write-Host "`nDone! If server.py or scanner.py changed, refresh 'session-bridge_sessions' MCP in Antigravity." -ForegroundColor Yellow
