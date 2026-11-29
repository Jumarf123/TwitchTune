param([switch]$ReuseEngine)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if (-not $ReuseEngine) {
    & .\build_web_exe.ps1 -EngineOnly -Clean
    if ($LASTEXITCODE -ne 0) { throw 'Desktop engine build failed.' }
}
npm --prefix web ci
if ($LASTEXITCODE -ne 0) { throw 'React dependency installation failed.' }
npm --prefix web run build
if ($LASTEXITCODE -ne 0) { throw 'React build failed.' }
npm --prefix desktop ci
if ($LASTEXITCODE -ne 0) { throw 'Electron dependency installation failed.' }
node desktop/package-win.cjs
if ($LASTEXITCODE -ne 0) { throw 'Electron packaging failed.' }
