$ErrorActionPreference = 'Stop'
$projectDir = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectDir '.venv\Scripts\python.exe'
$studioData = if ($env:POV_STUDIO_DATA) { $env:POV_STUDIO_DATA } else { Join-Path $projectDir '.studio-data' }
$depthDir = Join-Path $studioData 'models\depth-anything-v2-small'
& $pythonExe (Join-Path $PSScriptRoot 'setup_depth.py') --data-dir $studioData --check
if ($LASTEXITCODE -ne 0) {
    throw 'Run .venv\Scripts\python.exe scripts\setup_depth.py before packaging.'
}
& $pythonExe -c "import onnxruntime; assert 'CPUExecutionProvider' in onnxruntime.get_available_providers()"
if ($LASTEXITCODE -ne 0) { throw 'Install the CPU dependencies from requirements-web.txt before packaging.' }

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
    $modelAssetDir = 'studio/assets/depth-anything-v2-small'
    $pyinstallerArgs = @(
        '--onefile', '--console', '--noupx', '--name', 'POV-Shift-Studio',
        '--paths', '.', '--specpath', 'build', '--workpath', 'build', '--distpath', 'build/windows',
        '--add-data', "$projectDir/frontend/dist;frontend/dist",
        '--add-data', "$projectDir/studio/assets/shoulder.png;studio/assets",
        '--add-data', "$depthDir/model.onnx;$modelAssetDir",
        '--add-data', "$depthDir/model_quantized.onnx_data;$modelAssetDir",
        '--collect-submodules', 'uvicorn', '--collect-data', 'certifi',
        '--collect-binaries', 'onnxruntime',
        '--exclude-module', 'torch', '--exclude-module', 'transformers', '--exclude-module', 'cv2',
        'studio/__main__.py'
    )
    & $pythonExe -m PyInstaller @pyinstallerArgs
    if ($LASTEXITCODE -ne 0) { throw 'Studio packaging failed.' }
    New-Item -ItemType Directory -Force -Path 'dist' | Out-Null
    $targetExe = Join-Path $projectDir 'dist\POV-Shift-Studio.exe'
    $pendingExe = Join-Path $projectDir 'dist\POV-Shift-Studio.next.exe'
    Copy-Item -LiteralPath 'build/windows/POV-Shift-Studio.exe' -Destination $pendingExe -Force
    try {
        Move-Item -LiteralPath $pendingExe -Destination $targetExe -Force -ErrorAction Stop
        Write-Output $targetExe
    } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
        Write-Output "Update ready at $pendingExe. Close the running studio and launch Start-Studio.cmd --exe."
    }
} finally { Pop-Location }
