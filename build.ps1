param(
  [string]$Python = 'python',
  [string]$Target = (Join-Path $PSScriptRoot 'dist')
)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $work = Join-Path $Target '_build'
    $dest = Join-Path $Target 'VersionPulse'
    New-Item -ItemType Directory -Force -Path $work,$dest | Out-Null
    & $Python -B -m PyInstaller --noconfirm --clean --onefile --console --noupx --name VersionPulse --distpath $dest --workpath $work --specpath $work --add-data "$PSScriptRoot/index.html:." --add-data "$PSScriptRoot/ui.js:." --add-data "$PSScriptRoot/ui.css:." --add-data "$PSScriptRoot/example.csv:." "$PSScriptRoot/app.py"
    if ($LASTEXITCODE) {throw 'Failed to build executable.'}
    Copy-Item -LiteralPath 'example.csv','README.md' -Destination $dest
    Copy-Item -LiteralPath 'licenses','docs' -Destination $dest -Recurse -Force
    $pythonHome = & $Python -c 'import sys;print(sys.base_prefix)'
    Copy-Item -LiteralPath "$pythonHome/LICENSE.txt" -Destination "$dest/licenses/python.txt" -Force
    Compress-Archive -Path $dest -DestinationPath "$Target/VersionPulse-win-x64.zip" -Force
} finally {
    Pop-Location
}
