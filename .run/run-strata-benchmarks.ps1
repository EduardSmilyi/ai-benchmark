# run-strata-benchmarks.ps1: for each Strata preset, start it, run the benchmarks, stop it.
#
#   .\.run\run-strata-benchmarks.ps1
#   .\.run\run-strata-benchmarks.ps1 -Presets "UD-Q8_K_XL-256K" -SkipAcp
#   .\.run\run-strata-benchmarks.ps1 -Quick        # quick plans, for a smoke test
#
# If scripts are blocked: pwsh -ExecutionPolicy Bypass -File .\.run\run-strata-benchmarks.ps1
#
# Close any model started from the Strata app first: `strata launch --stop` only stops
# what `strata launch` started. The PC is kept awake while the script runs.
param(
    [string[]]$Presets = @(
        "Ultra-256K",
        "UkisAI-GSQ-RCO-IQ3_S-256K",
        "GSQ-RCO-IQ3_S-256K",
        "UD-Q8_K_XL-256K",
        "Gyro-M-200K"
    ),
    [string]$Repo = (Split-Path -Parent $PSScriptRoot),
    [switch]$SkipMcp,
    [switch]$SkipAcp,
    [switch]$Quick
)

$ErrorActionPreference = "Stop"
Set-Location $Repo
$py = Join-Path $Repo ".venv\Scripts\python.exe"
$plan = if ($Quick) { "quick" } else { "default" }
$mcpArgs = @("src", "mcp", "-c", "benchmarks\connections\mcp_strata_openai.jsonc", "-p", "benchmarks\plans\mcp_$plan.json")
$acpArgs = @("src", "acp", "-c", "benchmarks\connections\acp_opencode.jsonc", "-p", "benchmarks\plans\acp_$plan.json")

function Invoke-Step([string]$Name, [scriptblock]$Command) {
    Write-Host "--- $Name  $(Get-Date -Format 'HH:mm:ss')" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed (exit $LASTEXITCODE)" }
}

# --- preflight: fail now, not after the first model has loaded
foreach ($tool in "strata", "claude", "opencode") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "'$tool' is not on PATH" }
}
if (-not (Test-Path $py)) { throw "No venv interpreter at $py" }
$up = $false
try { Invoke-WebRequest http://127.0.0.1:8080/health -TimeoutSec 3 -UseBasicParsing | Out-Null; $up = $true } catch {}
if ($up) { throw "A model is already running on :8080. Close it in the Strata app (or run 'strata launch --stop') first." }
# validates connection + plan files and the judge without calling the model
if (-not $SkipMcp) { Invoke-Step "check mcp files" { & $py @mcpArgs -l preflight --judge claude --dry-run | Out-Null } }
if (-not $SkipAcp) { Invoke-Step "check acp files" { & $py @acpArgs -l preflight --judge claude --dry-run | Out-Null } }

# keep the PC awake (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) until this process exits
Add-Type -Namespace Win32 -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);'
[Win32.Power]::SetThreadExecutionState([uint32]"0x80000001") | Out-Null

$log = Join-Path $Repo "results\strata-benchmarks_$(Get-Date -Format 'yyyy-MM-dd_HH-mm-ss').log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
Start-Transcript -Path $log | Out-Null

$failed = @()
$times = [ordered]@{}
try {
    foreach ($preset in $Presets) {
        Write-Host "`n=== $preset  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ForegroundColor Green
        $label = $preset.ToLower()
        $clock = [Diagnostics.Stopwatch]::StartNew()
        try {
            # returns only after the model is loaded
            Invoke-Step "start $preset" { strata launch --preset $preset --no-tui --restart --tune skip --yes }
            if (-not $SkipMcp) { Invoke-Step "mcp $preset" { & $py @mcpArgs -l $label --judge claude } }
            if (-not $SkipAcp) { Invoke-Step "acp $preset" { & $py @acpArgs -l "$label-opencode" --judge claude } }
        } catch {
            Write-Warning $_
            $failed += $preset
        } finally {
            strata launch --stop   # stops whatever strata launch started, even after a failure or Ctrl+C
            $times[$preset] = $clock.Elapsed.ToString("hh\:mm\:ss")
        }
    }
} finally {
    Write-Host "`nTime per preset:"
    $times.GetEnumerator() | ForEach-Object { Write-Host ("  {0,-28} {1}" -f $_.Key, $_.Value) }
    Stop-Transcript | Out-Null
    [Win32.Power]::SetThreadExecutionState([uint32]"0x80000000") | Out-Null
}

if ($failed) { Write-Warning "Failed: $($failed -join ', ')  (log: $log)"; exit 1 }
Write-Host "`nAll presets done. Log: $log" -ForegroundColor Green
