#requires -Version 5.1

[CmdletBinding()]
param(
    [ValidateSet("Auto", "Firefox", "Chrome")]
    [string]$Browser = "Auto",

    [switch]$ForceInstall,

    [switch]$SetupOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = $PSScriptRoot
$venvPath = Join-Path $projectRoot ".venv"
$venvPython = Join-Path $venvPath "Scripts\python.exe"
$activateScript = Join-Path $venvPath "Scripts\Activate.ps1"
$requirementsPath = Join-Path $projectRoot "requirements.txt"
$requirementsStamp = Join-Path $venvPath ".requirements.sha256"
$serviceScript = Join-Path $projectRoot "h6199_service.py"

function New-ProjectVirtualEnvironment {
    Write-Host "Creating .venv..." -ForegroundColor Yellow

    $launcher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($launcher) {
        & $launcher.Source -3.12 -m venv $venvPath
        if ($LASTEXITCODE -eq 0) {
            return
        }
        Write-Warning "Python 3.12 was not available through the py launcher; trying python.exe."
    }

    $python = Get-Command "python.exe" -ErrorAction SilentlyContinue
    if ($python) {
        & $python.Source -m venv $venvPath
        if ($LASTEXITCODE -eq 0) {
            return
        }
    }

    throw "Python could not create the virtual environment. Install Python 3.12 from python.org, then run this launcher again."
}

function Get-RunningServiceUrl {
    foreach ($port in 8765..8770) {
        $candidate = "http://127.0.0.1:$port"
        try {
            $health = Invoke-RestMethod -Uri "$candidate/api/health" -TimeoutSec 1
            if ($health.app -eq "H6199 Studio") {
                return $candidate
            }
        }
        catch {
            # The port is unused or belongs to another service.
        }
    }
    return $null
}

function Find-BrowserExecutable {
    param(
        [Parameter(Mandatory)]
        [ValidateSet("Firefox", "Chrome")]
        [string]$Name
    )

    if ($Name -eq "Firefox") {
        $commandName = "firefox.exe"
        $relativePath = "Mozilla Firefox\firefox.exe"
    }
    else {
        $commandName = "chrome.exe"
        $relativePath = "Google\Chrome\Application\chrome.exe"
    }

    $command = Get-Command $commandName -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) {
        return $command.Source
    }

    $candidates = [System.Collections.Generic.List[string]]::new()
    if ($env:ProgramFiles) {
        $candidates.Add((Join-Path $env:ProgramFiles $relativePath))
    }
    if (${env:ProgramFiles(x86)}) {
        $candidates.Add((Join-Path ${env:ProgramFiles(x86)} $relativePath))
    }
    if ($env:LOCALAPPDATA) {
        $candidates.Add((Join-Path $env:LOCALAPPDATA $relativePath))
    }

    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return $null
}

if (-not (Test-Path -LiteralPath $requirementsPath -PathType Leaf)) {
    throw "requirements.txt was not found beside this launcher."
}
if (-not (Test-Path -LiteralPath $serviceScript -PathType Leaf)) {
    throw "h6199_service.py was not found beside this launcher."
}
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    New-ProjectVirtualEnvironment
}
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    throw "The virtual environment was created without a usable Python executable."
}

& $venvPython -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "H6199 Studio requires Python 3.10 or newer. Delete .venv and install Python 3.12 before retrying."
}

# Activation is scoped to this launcher process; the service also uses the
# virtual environment's Python explicitly so it remains correct after launch.
. $activateScript

$requirementsHash = (Get-FileHash -LiteralPath $requirementsPath -Algorithm SHA256).Hash
$installedHash = if (Test-Path -LiteralPath $requirementsStamp -PathType Leaf) {
    (Get-Content -LiteralPath $requirementsStamp -Raw).Trim()
}
else {
    ""
}

if ($ForceInstall -or $requirementsHash -ne $installedHash) {
    Write-Host "Installing project requirements..." -ForegroundColor Yellow
    & $venvPython -m pip install --disable-pip-version-check -r $requirementsPath
    if ($LASTEXITCODE -ne 0) {
        throw "Dependency installation failed."
    }
    Set-Content -LiteralPath $requirementsStamp -Value $requirementsHash -Encoding Ascii -NoNewline
}
else {
    Write-Host "Requirements are already current." -ForegroundColor DarkGray
}

if ($SetupOnly) {
    Write-Host "H6199 Studio environment is ready." -ForegroundColor Green
    return
}

$serviceUrl = Get-RunningServiceUrl
if (-not $serviceUrl) {
    Write-Host "Starting H6199 Studio service..." -ForegroundColor Yellow
    $serviceProcess = Start-Process `
        -FilePath $venvPython `
        -ArgumentList @("h6199_service.py", "--no-browser") `
        -WorkingDirectory $projectRoot `
        -WindowStyle Hidden `
        -PassThru

    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 250
        $serviceUrl = Get-RunningServiceUrl
        if ($serviceUrl) {
            break
        }
        if ($serviceProcess.HasExited) {
            throw "The H6199 Studio service exited before it became ready (exit code $($serviceProcess.ExitCode))."
        }
    }
    if (-not $serviceUrl) {
        throw "The service did not become ready within 20 seconds."
    }
}
else {
    Write-Host "Using the H6199 Studio service already running at $serviceUrl." -ForegroundColor DarkGray
}

$browserOrder = if ($Browser -eq "Auto") {
    @("Firefox", "Chrome")
}
else {
    @($Browser)
}

$browserExecutable = $null
$resolvedBrowser = $null
foreach ($browserName in $browserOrder) {
    $browserExecutable = Find-BrowserExecutable -Name $browserName
    if ($browserExecutable) {
        $resolvedBrowser = $browserName
        break
    }
}

if (-not $browserExecutable) {
    throw "Could not find $($browserOrder -join ' or '). Install one of those browsers or provide its standard Windows installation. The service remains available at $serviceUrl."
}

Start-Process -FilePath $browserExecutable -ArgumentList @($serviceUrl)
Write-Host "Opened H6199 Studio in $resolvedBrowser at $serviceUrl" -ForegroundColor Green
Write-Host "Closing the browser does not stop screen sync; use Stop service in the app footer." -ForegroundColor DarkGray
