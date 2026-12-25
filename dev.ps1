#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Load .env and run manage.py with the project's virtual environment.
.EXAMPLE
    .\dev.ps1
    .\dev.ps1 migrate
    .\dev.ps1 test mainapp
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ManageArgs
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = $ScriptDir
Set-Location -LiteralPath $ProjectRoot

# Resolve the virtual environment. VENV_PATH overrides the default .venv.
$VenvRoot = if ($env:VENV_PATH) { $env:VENV_PATH } else { Join-Path $ProjectRoot ".venv" }
$Candidates = @(
    (Join-Path $VenvRoot "Scripts\python.exe"),
    (Join-Path $VenvRoot "bin\python")
)
$VenvPython = $Candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1

if (-not $VenvPython) {
    Write-Host "[dev] No project virtual environment found at '$VenvRoot'." -ForegroundColor Red
    Write-Host "[dev] Create it with 'uv sync' (recommended), then re-run this script."
    Write-Host "[dev] Or create a venv and install the dependencies from pyproject.toml."
    exit 1
}

# Load .env without requiring python-dotenv. Quotes around values are stripped.
$EnvFile = Join-Path $ProjectRoot ".env"
if (Test-Path -LiteralPath $EnvFile) {
    $loaded = 0
    foreach ($rawLine in Get-Content -LiteralPath $EnvFile) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#")) { continue }
        if ($line -match '^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $name = $Matches[1]
            $value = $Matches[2].Trim()
            if ($value.Length -ge 2 -and (
                ($value.StartsWith('"') -and $value.EndsWith('"')) -or
                ($value.StartsWith("'") -and $value.EndsWith("'"))
            )) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            Set-Item -Path "Env:$name" -Value $value
            $loaded++
        }
    }
    Write-Host "[dev] Loaded $loaded environment variable(s) from $EnvFile"
} else {
    Write-Warning "[dev] No .env file found. Copy .env.example to .env. Continuing with process environment/defaults."
}

if (-not $ManageArgs -or $ManageArgs.Count -eq 0) {
    $ManageArgs = @("runserver")
}

Write-Host "[dev] Python: $VenvPython"
Write-Host "[dev] Command: manage.py $($ManageArgs -join ' ')"
& $VenvPython "manage.py" @ManageArgs
exit $LASTEXITCODE
