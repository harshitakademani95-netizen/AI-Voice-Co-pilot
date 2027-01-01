<#
.SYNOPSIS
Runs AI Voice Co-Pilot Week 4 Normal, Failure, and Reconnect HTTP scenarios end-to-end.
#>
[CmdletBinding()]
param(
    [string]$BaseUrl = ""
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$ServerProc = $null

function Get-FreeLoopbackPort {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    return $port
}

try {
    if (-not $BaseUrl) {
        $Port = Get-FreeLoopbackPort
        $BaseUrl = "http://127.0.0.1:$Port"
        $env:MOCK_MODE = "true"
        $env:STT_PROVIDER = "mock"
        $env:ENVIRONMENT = "development"
        $env:PYTHONPATH = "$(Join-Path $ProjectDir 'src');$ProjectDir"

        $ServerProc = Start-Process -FilePath "python" `
            -ArgumentList @("-m", "uvicorn", "src.app:app", "--host", "127.0.0.1", "--port", "$Port") `
            -WorkingDirectory $ProjectDir `
            -PassThru `
            -NoNewWindow

        $Deadline = (Get-Date).AddSeconds(15)
        $Ready = $false
        while ((Get-Date) -lt $Deadline) {
            try {
                $h = Invoke-RestMethod -Uri "$BaseUrl/api/v1/health" -Method Get -TimeoutSec 2
                if ($h.status -eq "healthy") { $Ready = $true; break }
            } catch { Start-Sleep -Milliseconds 250 }
        }
        if (-not $Ready) { throw "Timed out waiting for Uvicorn startup at $BaseUrl." }
    }

    Write-Host "=== 1. NORMAL SCENARIO ==="
    $s = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions" -Method Post -ContentType "application/json" -Body '{"metadata":{"demo":"ps1"}}'
    $sid = $s.session_id
    Write-Host "Created session: $sid ($($s.state))"
    Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/transition" -Method Post -ContentType "application/json" -Body '{"to_state":"active"}' | Out-Null
    $e1 = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/events" -Method Post -ContentType "application/json" -Body '{"event_type":"demo_msg","payload":{"n":1}}'
    Write-Host "Recorded event #1: $($e1.event_id)"

    Write-Host "`n=== 2. RECONNECT SCENARIO ==="
    $initialSse = (Invoke-WebRequest -Uri "$BaseUrl/api/v1/sessions/$sid/events/stream?replay_only=true" -UseBasicParsing).Content
    Write-Host "Disconnected after last event ID: $($e1.event_id)"
    $e2 = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/events" -Method Post -ContentType "application/json" -Body '{"event_type":"demo_msg","payload":{"n":2}}'
    $e3 = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/events" -Method Post -ContentType "application/json" -Body '{"event_type":"demo_msg","payload":{"n":3}}'
    $replayedSse = (Invoke-WebRequest -Uri "$BaseUrl/api/v1/sessions/$sid/events/stream?replay_only=true" -Headers @{ "Last-Event-ID" = $e1.event_id } -UseBasicParsing).Content
    Write-Host "Replayed SSE after Last-Event-ID=$($e1.event_id):`n$replayedSse"

    $paused = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/pause" -Method Post -ContentType "application/json" -Body '{"reason":"demo_pause"}'
    $resumed = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/resume" -Method Post -ContentType "application/json" -Body '{"reason":"demo_resume"}'
    $stopped = Invoke-RestMethod -Uri "$BaseUrl/api/v1/sessions/$sid/stop" -Method Post -ContentType "application/json" -Body '{"reason":"demo_stop"}'
    Write-Host "Lifecycle transitions: pause=$($paused.state), resume=$($resumed.state), stop=$($stopped.state)"

    Write-Host "`n=== 3. LIVE PIPELINE SCENARIO ==="
    $pipeSid = "sess-demo-pipe-" + ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds())
    $pipeBody = @{
        session_id = $pipeSid
        audio_base64 = "UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA="
        user_query = "Why did the server fail to bind port 8000?"
        format = "linear16"
        sample_rate = 16000
    } | ConvertTo-Json -Compress
    $pipeRes = Invoke-RestMethod -Uri "$BaseUrl/api/v1/pipeline/process" -Method Post -ContentType "application/json" -Body $pipeBody
    Write-Host "Pipeline status=$($pipeRes.status), session_id=$($pipeRes.session_id)"

    Write-Host "`n=== 4. CONCURRENT SESSIONS SCENARIO (10 ISOLATED SESSIONS) ==="
    $jobs = @()
    foreach ($idx in 0..9) {
        $jobs += Start-Job -ScriptBlock {
            param($Url, $WorkerIdx)
            $cs = Invoke-RestMethod -Uri "$Url/api/v1/sessions" -Method Post -ContentType "application/json" -Body "{`"metadata`":{`"worker`":$WorkerIdx}}"
            $csid = $cs.session_id
            Invoke-RestMethod -Uri "$Url/api/v1/sessions/$csid/transition" -Method Post -ContentType "application/json" -Body '{"to_state":"active"}' | Out-Null
            $cev = Invoke-RestMethod -Uri "$Url/api/v1/sessions/$csid/events" -Method Post -ContentType "application/json" -Body "{`"event_type`":`"sentinel`",`"payload`":{`"marker`":`"SENTINEL-$csid-$WorkerIdx`"}}"
            $hist = Invoke-RestMethod -Uri "$Url/api/v1/sessions/$csid/events" -Method Get
            Invoke-RestMethod -Uri "$Url/api/v1/sessions/$csid/stop" -Method Post -ContentType "application/json" -Body '{"reason":"concurrent_demo_done"}' | Out-Null
            [PSCustomObject]@{ sid = $csid; event_id = $cev.event_id; count = $hist.events_count }
        } -ArgumentList $BaseUrl, $idx
    }
    $concResults = $jobs | Wait-Job | Receive-Job
    $jobs | Remove-Job -Force
    Write-Host ("Concurrent isolated sessions: " + ($concResults | ConvertTo-Json -Compress))

    Write-Host "`n=== 5. FAILURE SCENARIO ==="
    try {
        Invoke-WebRequest -Uri "$BaseUrl/api/v1/sessions/$sid/events" -Method Post -ContentType "application/json" -Headers @{ "X-Correlation-ID" = "corr-demo-ps1-fail" } -Body '{malformed-json' -UseBasicParsing | Out-Null
        throw "Expected malformed JSON to fail with 400"
    } catch {
        $resp = $_.Exception.Response
        if (-not $resp) { throw }
        $reader = New-Object System.IO.StreamReader($resp.GetResponseStream())
        $errBody = $reader.ReadToEnd()
        Write-Host "HTTP Status: $([int]$resp.StatusCode)"
        Write-Host "Typed Error Envelope: $errBody"
        if ($errBody -match "Traceback") { throw "Stack trace leaked in error response!" }
    }

    Write-Host "`nDEMO PASSED"
    exit 0
} finally {
    if ($ServerProc -and -not $ServerProc.HasExited) {
        Stop-Process -Id $ServerProc.Id -Force -ErrorAction SilentlyContinue
    }
}

