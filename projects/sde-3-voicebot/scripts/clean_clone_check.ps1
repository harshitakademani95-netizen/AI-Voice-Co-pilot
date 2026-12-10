<#
.SYNOPSIS
Clean-environment verification script for AI Voice Co-Pilot (projects/sde-3-voicebot).
Uses git archive HEAD by default to verify the latest committed tree in a fresh temporary venv.
#>
[CmdletBinding()]
param(
    [switch]$IncludeWorkingTree,
    [int]$StartupTimeoutSeconds = 15,
    [int]$TestTimeoutSeconds = 10
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$RepoRoot = Split-Path -Parent (Split-Path -Parent $ProjectDir)

$TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("voicebot_clean_" + [System.Guid]::NewGuid().ToString("N").Substring(0, 8))
$ServerProc = $null

function Get-FreeLoopbackPort {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    return $port
}

try {
    Write-Host "=== AI Voice Co-Pilot Clean-Environment Check (PowerShell) ==="
    New-Item -ItemType Directory -Path $TempRoot -Force | Out-Null

    $CleanProjectDir = Join-Path $TempRoot "projects\sde-3-voicebot"
    Push-Location $RepoRoot
    try {
        if ($IncludeWorkingTree) {
            $files = git ls-files --cached --others --exclude-standard "projects/sde-3-voicebot"
            if ($LASTEXITCODE -ne 0 -or -not $files) {
                throw "Failed to enumerate working-tree files with git ls-files."
            }
            foreach ($rel in $files) {
                if ($rel -match '(\.venv|__pycache__|\.pytest_cache|node_modules)') { continue }
                $srcFile = Join-Path $RepoRoot $rel
                if (Test-Path $srcFile -PathType Leaf) {
                    $dstFile = Join-Path $TempRoot $rel
                    New-Item -ItemType Directory -Path (Split-Path -Parent $dstFile) -Force | Out-Null
                    Copy-Item -Path $srcFile -Destination $dstFile -Force
                }
            }
        } else {
            $ArchiveZip = Join-Path $TempRoot "committed_tree.zip"
            & git archive --format=zip -o $ArchiveZip HEAD -- "projects/sde-3-voicebot"
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path $ArchiveZip)) {
                throw "Failed to export committed tree via git archive HEAD."
            }
            Expand-Archive -Path $ArchiveZip -DestinationPath $TempRoot -Force
            Remove-Item -Path $ArchiveZip -Force -ErrorAction SilentlyContinue
        }
    } finally {
        Pop-Location
    }
    if (-not (Test-Path $CleanProjectDir)) {
        throw "Clean project directory was not staged at $CleanProjectDir"
    }
    Write-Host "[1/6] Staged clean project tree at: $CleanProjectDir"

    $VenvDir = Join-Path $TempRoot ".venv"
    & python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }

    $VenvPython = Join-Path $VenvDir "Scripts\python.exe"
    & $VenvPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip." }
    & $VenvPython -m pip install -r (Join-Path $CleanProjectDir "requirements.txt")
    if ($LASTEXITCODE -ne 0) { throw "Failed to install declared dependencies." }
    Write-Host "[2/6] Installed requirements.txt inside fresh .venv"

    $env:MOCK_MODE = "true"
    $env:STT_PROVIDER = "mock"
    $env:ENVIRONMENT = "development"
    $env:PYTHONPATH = "$(Join-Path $CleanProjectDir 'src');$CleanProjectDir"

    Push-Location $CleanProjectDir
    try {
        & $VenvPython -m pytest tests -q --timeout=$TestTimeoutSeconds --timeout-method=thread
        if ($LASTEXITCODE -ne 0) { throw "Pytest suite failed with exit code $LASTEXITCODE." }
        Write-Host "[3/6] Full pytest regression suite passed"

        $Port = Get-FreeLoopbackPort
        $StdoutLog = Join-Path $TempRoot "uvicorn_stdout.log"
        $StderrLog = Join-Path $TempRoot "uvicorn_stderr.log"

        $ServerProc = Start-Process -FilePath $VenvPython `
            -ArgumentList @("-m", "uvicorn", "src.app:app", "--host", "127.0.0.1", "--port", "$Port") `
            -WorkingDirectory $CleanProjectDir `
            -RedirectStandardOutput $StdoutLog `
            -RedirectStandardError $StderrLog `
            -PassThru `
            -NoNewWindow

        $BaseUrl = "http://127.0.0.1:$Port"
        $Deadline = (Get-Date).AddSeconds($StartupTimeoutSeconds)
        $Healthy = $false
        while ((Get-Date) -lt $Deadline) {
            if ($ServerProc.HasExited) {
                $ErrText = if (Test-Path $StderrLog) { Get-Content $StderrLog -Raw } else { "" }
                throw "Uvicorn exited prematurely: $ErrText"
            }
            try {
                $health = Invoke-RestMethod -Uri "$BaseUrl/api/v1/health" -Method Get -TimeoutSec 2
                if ($health.status -eq "healthy") {
                    $Healthy = $true
                    break
                }
            } catch {
                Start-Sleep -Milliseconds 250
            }
        }
        if (-not $Healthy) {
            throw "Timed out waiting for $BaseUrl/api/v1/health within $StartupTimeoutSeconds seconds."
        }
        Write-Host "[4/6] Server healthy at $BaseUrl/api/v1/health"

        $ready = Invoke-RestMethod -Uri "$BaseUrl/api/v1/ready" -Method Get -TimeoutSec 5
        if ($ready.status -ne "ready") {
            throw "Readiness check returned unexpected status: $($ready | ConvertTo-Json -Compress)"
        }
        Write-Host "[5/6] Readiness check passed"

        $created = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions" -Method Post -ContentType "application/json" -Body '{"metadata":{"smoke":"ps1"}}'
        $sid = $created.session_id
        Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/transition" -Method Post -ContentType "application/json" -Body '{"to_state":"active"}' | Out-Null
        Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/events" -Method Post -ContentType "application/json" -Body '{"event_type":"smoke_event","payload":{"ok":true}}' | Out-Null
        $stopped = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/stop" -Method Post -ContentType "application/json" -Body '{"reason":"smoke_done"}'
        if ($stopped.state -ne "stopped") {
            throw "Smoke session did not transition to stopped."
        }
        Write-Host "[6/6] Live smoke workflow passed (session_id=$sid)"
    } finally {
        Pop-Location
    }
    Write-Host "CLEAN CLONE CHECK PASSED"
    exit 0
} catch {
    Write-Error "CLEAN CLONE CHECK FAILED: $_"
    exit 1
} finally {
    if ($ServerProc -and -not $ServerProc.HasExited) {
        Stop-Process -Id $ServerProc.Id -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path $TempRoot) {
        Remove-Item -Path $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
