<#
.SYNOPSIS
Independent Week 4 release verification runner producing the 12-row PASS/FAIL/NOT VERIFIED table and running 3 consecutive pytest runs.
#>
[CmdletBinding()]
param(
    [switch]$IncludeCleanClone = $true,
    [switch]$IncludeDemo = $true
)

$ErrorActionPreference = "Continue"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir

$Gates = @()
function Add-Gate([int]$Num, [string]$Verification, [string]$Result, [string]$Detail) {
    $script:Gates += [PSCustomObject]@{ "#" = $Num; Verification = $Verification; Result = $Result; Detail = $Detail }
}

Push-Location $ProjectDir
try {
    & python -c "import pytest_timeout" 2>$null
    $HasPytestTimeout = ($LASTEXITCODE -eq 0)
    $TimeoutArgs = if ($HasPytestTimeout) { @("--timeout=10", "--timeout-method=thread") } else { @() }

    # 1. Concurrency and session isolation
    $out1 = & python -m pytest tests/test_concurrency_week4.py -q @TimeoutArgs 2>&1
    $g1Ok = ($LASTEXITCODE -eq 0)
    Add-Gate 1 "Concurrency and session isolation" ($(if ($g1Ok) { "PASS" } else { "FAIL" })) (($out1 | Select-Object -Last 2) -join " | ")

    # 2. Malformed-request handling
    $out2 = & python -m pytest tests/test_malformed_week4.py -q @TimeoutArgs 2>&1
    $g2Ok = ($LASTEXITCODE -eq 0)
    Add-Gate 2 "Malformed-request handling" ($(if ($g2Ok) { "PASS" } else { "FAIL" })) (($out2 | Select-Object -Last 2) -join " | ")

    # 3. SSE reconnect and replay
    $out3 = & python -m pytest tests/test_reconnect_week4.py -q @TimeoutArgs 2>&1
    $g3Ok = ($LASTEXITCODE -eq 0)
    Add-Gate 3 "SSE reconnect and replay" ($(if ($g3Ok) { "PASS" } else { "FAIL" })) (($out3 | Select-Object -Last 2) -join " | ")

    # 4. Log hygiene
    $out4 = & python -m pytest tests/test_log_hygiene_week4.py -q @TimeoutArgs 2>&1
    $g4Ok = ($LASTEXITCODE -eq 0)
    Add-Gate 4 "Log hygiene" ($(if ($g4Ok) { "PASS" } else { "FAIL" })) (($out4 | Select-Object -Last 2) -join " | ")

    # 5. OpenAPI examples on every applicable operation
    $out5 = & python -m pytest tests/test_openapi_examples_week4.py -q @TimeoutArgs 2>&1
    $g5Ok = ($LASTEXITCODE -eq 0)
    Add-Gate 5 "OpenAPI examples on every applicable operation" ($(if ($g5Ok) { "PASS" } else { "FAIL" })) (($out5 | Select-Object -Last 2) -join " | ")

    # 6. Runbook completeness (check required operational sections & commands)
    $rbOk = $false
    $rbDetail = "docs/RUNBOOK.md missing"
    if (Test-Path "docs\RUNBOOK.md") {
        $rbText = Get-Content "docs\RUNBOOK.md" -Raw
        $reqSections = @("Prerequisites", "Installation", "Virtual-Environment", "Configuration", "MOCK_MODE", "Startup", "Shutdown", "/api/v1/health", "/api/v1/ready", "Correlation-ID", "pytest", "SSE", "Troubleshooting", "Known Limitations", "Credentials")
        $missing = @($reqSections | Where-Object { $rbText -notmatch [regex]::Escape($_) })
        $rbOk = ($missing.Count -eq 0)
        $rbDetail = if ($rbOk) { "All $($reqSections.Count) sections verified" } else { "Missing: $($missing -join ', ')" }
    }
    Add-Gate 6 "Runbook completeness" ($(if ($rbOk) { "PASS" } else { "FAIL" })) $rbDetail

    # 7. Clean-clone verification
    if ($IncludeCleanClone) {
        $ccOut = & powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\clean_clone_check.ps1" -IncludeWorkingTree 2>&1
        $ccOk = ($LASTEXITCODE -eq 0)
        Add-Gate 7 "Clean-clone verification" ($(if ($ccOk) { "PASS" } else { "FAIL" })) (($ccOut | Select-Object -Last 2) -join " | ")
    } else {
        Add-Gate 7 "Clean-clone verification" "NOT VERIFIED" "Skipped via parameter"
    }

    # 8. Pytest timeouts and bounded streams (plus 3 consecutive full runs)
    $timeoutReq = (Get-Content "requirements.txt" -Raw) -match "pytest-timeout"
    $conftestOk = (Get-Content "tests\conftest.py" -Raw) -match "STREAM_TIMEOUT_SECONDS"
    $threeRunsOk = $true
    $runSummaries = @()
    for ($i = 1; $i -le 3; $i++) {
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $rOut = & python -m pytest tests -q @TimeoutArgs 2>&1
        $sw.Stop()
        if ($LASTEXITCODE -ne 0) { $threeRunsOk = $false }
        $runSummaries += "Run#$i(rc=$LASTEXITCODE,$([math]::Round($sw.Elapsed.TotalSeconds,1))s): $((($rOut | Select-Object -Last 1)))"
    }
    $g8Ok = ($HasPytestTimeout -and $timeoutReq -and $conftestOk -and $threeRunsOk)
    Add-Gate 8 "Pytest timeouts and bounded streams" ($(if ($g8Ok) { "PASS" } else { "FAIL" })) ("pytest_timeout=$HasPytestTimeout ; " + ($runSummaries -join " ; "))

    # 9. CI workflow validation (structure, matrix, requirements.txt, --timeout=10, no skips)
    $rootCiPath = "..\..\.github\workflows\week4-ci.yml"
    $localCiPath = ".github\workflows\week4-ci.yml"
    $ciPath = if (Test-Path $rootCiPath) { $rootCiPath } elseif (Test-Path $localCiPath) { $localCiPath } else { "" }
    $ciText = if ($ciPath) { Get-Content $ciPath -Raw } else { "" }
    $ciOk = (
        $ciText -match "(?m)^name:" -and
        $ciText -match "(?m)^on:" -and
        $ciText -match "(?m)^jobs:" -and
        $ciText -match "working-directory:\s*projects/sde-3-voicebot" -and
        $ciText -match "requirements\.txt" -and
        $ciText -match "MOCK_MODE" -and
        $ciText -match "pytest.*--timeout=10" -and
        $ciText -notmatch "--skip|-k\s+['""]not"
    )
    Add-Gate 9 "CI workflow validation" ($(if ($ciOk) { "PASS" } else { "FAIL" })) $(if ($ciPath) { $ciPath } else { ".github/workflows/week4-ci.yml missing" })

    # 10. README and known limitations
    $rmText = if (Test-Path "README.md") { Get-Content "README.md" -Raw } else { "" }
    $klText = if (Test-Path "docs\KNOWN_LIMITATIONS.md") { Get-Content "docs\KNOWN_LIMITATIONS.md" -Raw } else { "" }
    $docsOk = (
        $rmText -match "run_mock\.py" -and
        $rmText -match "pytest" -and
        $rmText -match "docs/RUNBOOK\.md" -and
        $rmText -match "docs/DEMO\.md" -and
        $klText -match "(?i)in-memory|single-process"
    )
    Add-Gate 10 "README and known limitations" ($(if ($docsOk) { "PASS" } else { "FAIL" })) "README.md + KNOWN_LIMITATIONS.md"

    # 11. Dashboard test runner and three live demo actions + demo script execution
    $dashText = if (Test-Path "web\output_dashboard.html") { Get-Content "web\output_dashboard.html" -Raw } else { "" }
    $rText = if (Test-Path "src\routes\reasoning.py") { Get-Content "src\routes\reasoning.py" -Raw } else { "" }
    $uiOk = (
        $dashText -match "Failure Scenario" -and
        $dashText -match "Reconnect / Replay" -and
        $dashText -match "Concurrent Sessions" -and
        $dashText -match "/api/run-tests" -and
        $dashText -notmatch "578/578|100% VERIFIED" -and
        $rText -match "_test_runner_lock" -and
        $rText -notmatch "shell\s*=\s*True"
    )
    $demoOut = if ($IncludeDemo) { & powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\demo.ps1" 2>&1 } else { "Skipped via parameter" }
    $demoOk = ($IncludeDemo -and $LASTEXITCODE -eq 0)
    $liveUiTestOut = & python -m pytest tests/test_week4_comprehensive_coverage.py -k "web_dashboards" -q @TimeoutArgs 2>&1
    $liveUiOk = ($LASTEXITCODE -eq 0)
    Add-Gate 11 "Dashboard test runner and three demo actions" ($(if ($uiOk -and $demoOk -and $liveUiOk) { "PASS" } else { "FAIL" })) "ui=$uiOk, demo=$demoOk, dashboardTest=$liveUiOk"

    # 12. Test integrity, schema uniqueness and Git state
    $skips = Select-String -Path "tests\*.py" -Pattern "@pytest\.mark\.(skip|xfail)|pytest\.(skip|xfail)\("
    $schemaDefs = Select-String -Path "src\models\*.py","src\gateways\schemas.py","src\routes\*.py" -Pattern "^class (\w+)\(BaseModel\):" |
        ForEach-Object { $_.Matches[0].Groups[1].Value }
    $dupSchemas = ($schemaDefs | Group-Object | Where-Object { $_.Count -gt 1 }).Count
    $branch = (git branch --show-current).Trim()
    $reqScripts = (Test-Path "scripts\clean_clone_check.ps1") -and (Test-Path "scripts\clean_clone_check.sh") -and (Test-Path "scripts\demo.ps1") -and (Test-Path "scripts\demo.sh") -and (Test-Path "scripts\verify_week4.ps1") -and (Test-Path "scripts\verify_week4.sh")
    $g12Ok = ($skips.Count -eq 0 -and $dupSchemas -eq 0 -and ($branch -in @("feature/w5-backend", "feature/week4-backend-clean")) -and $reqScripts)
    Add-Gate 12 "Test integrity, schema uniqueness and Git state" ($(if ($g12Ok) { "PASS" } else { "FAIL" })) "skips=$($skips.Count), dupSchemas=$dupSchemas, branch=$branch, scripts=$reqScripts"
} finally {
    Pop-Location
}

$Gates | Format-Table -AutoSize -Wrap
$failedCount = @($Gates | Where-Object { $_.Result -ne "PASS" }).Count
if ($failedCount -gt 0) {
    Write-Error "$failedCount verification gate(s) did not pass."
    exit 1
}
Write-Host "ALL 12 VERIFICATION GATES PASSED"
exit 0
