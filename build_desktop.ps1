$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$assets = Join-Path $root 'examples'
$catalog = Join-Path $root 'data'
$entry = Join-Path $root 'desktop_launcher.py'
$build = Join-Path $root 'build'
$dist = Join-Path $root 'dist'
python -B -m PyInstaller --noconfirm --onefile --windowed --name MHRSB_Skill_Simulator_UI `
    --paths $root --distpath $dist --workpath $build --specpath $build `
    --add-data "$assets;examples" --add-data "$catalog;data" --collect-binaries ortools `
    --exclude-module scipy --exclude-module IPython --exclude-module matplotlib `
    --exclude-module pyarrow --exclude-module pytest --exclude-module jinja2 $entry
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
