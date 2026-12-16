# Installs SkyClaude for your Windows user: .venv in this folder, speech
# recognition, two small models and the icon. It needs no administrator rights
# and asks for no password or key.
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
function Step($text) { Write-Host "`n==> $text" }
function Run { $exe, $rest = $args; & $exe @rest; if ($LASTEXITCODE) { throw "$exe stopped with code $LASTEXITCODE" } }

$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv is missing. Run: winget install astral-sh.uv   then open a new terminal." }
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) { Write-Host "note: Claude Code is missing. Install it and log in: https://code.claude.com/docs" }

Step "Python packages (.venv)"
$python = "$root\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Run uv venv --quiet --python 3.13 .venv }
Run uv pip install --quiet --python $python -e ".[eyes]"

Step "Speech recognition (runs on this computer)"
$tool = "$env:APPDATA\uv\tools\whisper-ctranslate2"
$whisper = "$tool\Scripts\python.exe"
if (-not (Test-Path $whisper)) { Run uv tool install --quiet --python 3.13 whisper-ctranslate2 }
# A new Windows has no Visual C++ runtime, and the speech library needs it.
$library = "$tool\Lib\site-packages\ctranslate2"
if (-not (Test-Path "$env:SystemRoot\System32\msvcp140.dll") -and -not (Test-Path "$library\msvcp140.dll")) {
    Run uv pip install --quiet --python $whisper msvc-runtime
    Copy-Item "$tool\Scripts\*140*.dll" $library
}
$config = "$env:USERPROFILE\.config\skyclaude\config.toml"
$model = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    $model = "small"
    Write-Host "    no NVIDIA graphics card: the small speech model (about 480 MB)"
    if (-not (Test-Path $config)) {
        New-Item -ItemType Directory -Force (Split-Path $config) | Out-Null
        Set-Content -Encoding ascii $config 'stt = "whisper:small"'
    }
}
& $whisper -I -c "from faster_whisper.utils import download_model as d; d('$model')"
$speech = $LASTEXITCODE
if ($model -ne "small") {  # it answers when the graphics card is busy or full
    & $whisper -I -c "from faster_whisper.utils import download_model as d; d('small')"
}
if ($speech) { Write-Host "    the speech model is not complete; run this script again for the microphone" }

Step "Model for quick first steps (about 130 MB)"
& $python -m skyclaude.guess
if ($LASTEXITCODE) { Write-Host "    not complete (SkyClaude works without it)" }

Step "Icon"
Run "$root\.venv\Scripts\skyclaude.exe" app --install

Step "Ready. Click the SkyClaude icon on the desktop, or run: .venv\Scripts\skyclaude.exe app"
