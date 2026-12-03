$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectDir '.venv\Scripts\python.exe'
Push-Location -LiteralPath (Join-Path $projectDir 'frontend')
try {
    if (-not (Test-Path -LiteralPath 'node_modules/.bin/vite.cmd')) {
        & npm.cmd ci
        if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
    }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
} finally { Pop-Location }
Push-Location -LiteralPath $projectDir
try {
    New-Item -ItemType Directory -Force -Path 'build' | Out-Null
    & $pythonExe -m PyInstaller --onefile --console --noupx --name POV-Shift-Studio --paths . --specpath build --workpath build --distpath build/windows --add-data "$projectDir/frontend/dist;frontend/dist" --collect-submodules uvicorn --collect-data certifi --exclude-module torch --exclude-module transformers --exclude-module cv2 studio/__main__.py
    if ($LASTEXITCODE -ne 0) { throw 'Studio packaging failed.' }
    New-Item -ItemType Directory -Force -Path 'dist' | Out-Null
    $targetExe = Join-Path $projectDir 'dist\POV-Shift-Studio.exe'
    $pendingExe = Join-Path $projectDir 'dist\POV-Shift-Studio.next.exe'
    Copy-Item -LiteralPath 'build/windows/POV-Shift-Studio.exe' -Destination $pendingExe -Force
    try {
        Move-Item -LiteralPath $pendingExe -Destination $targetExe -Force -ErrorAction Stop
        Write-Output $targetExe
    } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
        Write-Output "Update ready at $pendingExe. Close the running studio and launch Start-Studio.cmd."
    }
} finally { Pop-Location }
