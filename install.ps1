# mcp-dj - instalación rápida en Windows
#
#   irm https://raw.githubusercontent.com/R0otDrigo/mcp-dj/main/install.ps1 | iex
#
# Hace tres cosas: instala uv (gestor de Python de Astral) si falta, instala mcp-dj con todo
# (análisis y SDK de Claude) usando su propio Python 3.12, y abre el asistente `mcp-dj setup`, que te
# pregunta antes de cada cambio (mapeo de Mixxx, plugin de VirtualDJ, apps de IA con MCP).
param(
    [string]$Repo = "R0otDrigo/mcp-dj",
    [string]$Branch = "main"
)
$ErrorActionPreference = "Stop"
Write-Host "== mcp-dj: instalación ==" -ForegroundColor Cyan

function Have($name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }

if (-not (Have "uv")) {
    Write-Host "Instalando uv..."
    if (Have "winget") {
        winget install --id=astral-sh.uv -e --accept-source-agreements --accept-package-agreements
    } else {
        powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    }
    $env:Path = "$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\Microsoft\WinGet\Links;$env:Path"
}

# Desde una copia local del repo (si ejecutas .\install.ps1 dentro de la carpeta) o desde GitHub
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "pyproject.toml"))) {
    $local = (Resolve-Path $PSScriptRoot).Path
    $src = ([System.Uri]::new($local)).AbsoluteUri   # file:///C:/...
    uv tool install --python 3.12 --force "mcp-dj[all] @ $src"
} else {
    $zip = "https://github.com/$Repo/archive/refs/heads/$Branch.zip"
    uv tool install --python 3.12 --force "mcp-dj[all] @ $zip"
}
uv tool update-shell | Out-Null
$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"

Write-Host ""
mcp-dj setup
Write-Host ""
Write-Host "Listo. Comandos: mcp-dj doctor | mcp-dj web | mcp-dj analyze" -ForegroundColor Green
Write-Host "Si 'mcp-dj' no se reconoce, cierra y abre PowerShell otra vez."
