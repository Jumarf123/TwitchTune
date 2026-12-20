param([string]$Python = "$PSScriptRoot\.venv\Scripts\python.exe", [switch]$EngineOnly, [switch]$Clean)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment creation failed.' }
}
& $Python -m pip install -r requirements.txt 'pyinstaller>=6,<7'
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
$distPath = if ($EngineOnly) { 'build/desktop-engine' } else { 'dist' }
if (-not $EngineOnly) {
    npm --prefix web ci
    if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
    npm --prefix web run build
    if ($LASTEXITCODE -ne 0) { throw 'React build failed.' }
}

$ffmpeg = (Get-Command ffmpeg.exe -ErrorAction Stop).Source
$ffprobe = (Get-Command ffprobe.exe -ErrorAction Stop).Source
$ffmpegLicense = Join-Path (Get-Item -LiteralPath $ffmpeg).Directory.Parent.FullName 'LICENSE'
$arguments = @(
    '--noconfirm', '--windowed', '--onedir',
    '--name', 'TwitchTuneWeb', '--contents-directory', '_internal',
    '--additional-hooks-dir', 'hooks', '--icon', 'assets/twitchtune.ico',
    '--add-data', 'assets;assets',
    '--add-data', 'apply_binary_update.ps1;.',
    '--distpath', $distPath,
    '--add-binary', "$ffmpeg;ffmpeg",
    '--add-binary', "$ffprobe;ffmpeg",
    '--collect-all', 'yt_dlp',
    '--collect-submodules', 'yt_dlp_plugins',
    '--copy-metadata', 'yt-dlp-yandex-music',
    '--collect-submodules', 'keyring.backends',
    '--hidden-import', 'websocket',
    '--hidden-import', 'socks'
)
if (-not $EngineOnly) { $arguments += @('--add-data', 'web/dist;web/dist') }
if ($Clean) { $arguments += '--clean' }
if (Test-Path -LiteralPath $ffmpegLicense -PathType Leaf) {
    $arguments += @('--add-data', "$ffmpegLicense;ffmpeg")
}
$arguments += 'web_app.py'
& $Python -m PyInstaller @arguments
if ($LASTEXITCODE -ne 0) { throw 'TwitchTune Web packaging failed.' }
$engineFolder = Join-Path $distPath 'TwitchTuneWeb'
Copy-Item -LiteralPath (Join-Path $engineFolder 'TwitchTuneWeb.exe') -Destination (Join-Path $engineFolder 'twitchtune_EU.exe') -Force
& $Python -m PyInstaller --noconfirm --windowed --onefile --name twitchtune_RU --distpath $distPath network_worker_entry.py
if ($LASTEXITCODE -ne 0) { throw 'TwitchTune RU network engine packaging failed.' }
Copy-Item -LiteralPath "$distPath/twitchtune_RU.exe" -Destination (Join-Path $engineFolder 'twitchtune_RU.exe') -Force
& $Python -m PyInstaller --noconfirm --name TwitchTuneBridge --console --onefile --distpath $distPath browser_native_host.py
if ($LASTEXITCODE -ne 0) { throw 'Browser bridge packaging failed.' }
Copy-Item -LiteralPath "$distPath/TwitchTuneBridge.exe" -Destination "$distPath/TwitchTuneWeb/TwitchTuneBridge.exe" -Force
Write-Host "Ready: $distPath/TwitchTuneWeb/TwitchTuneWeb.exe"
