# run-benchmarks.ps1: for each Strata preset, start it, run the benchmarks, stop it.
#
#   .\.run\run-benchmarks.ps1
#   .\.run\run-benchmarks.ps1 -Presets "UD-Q8_K_XL-256K" -SkipAcp
#
# Close any model started from the Strata app first: `strata launch --stop` only stops
# what `strata launch` started.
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
    [switch]$SkipAcp
)

$ErrorActionPreference = "Stop"
Set-Location $Repo
$py = Join-Path $Repo ".venv\Scripts\python.exe"

function Invoke-Step([string]$Name, [scriptblock]$Command) {
    Write-Host "--- $Name" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed (exit $LASTEXITCODE)" }
}

$failed = @()
foreach ($preset in $Presets) {
    Write-Host "`n=== $preset  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ForegroundColor Green
    $label = $preset.ToLower()
    try {
        # returns only after the model is loaded
        Invoke-Step "start $preset" { strata launch --preset $preset --no-tui --restart --tune skip --yes }

        if (-not $SkipMcp) {
            Invoke-Step "mcp $preset" {
                & $py src mcp -c benchmarks\connections\mcp_strata_openai.jsonc `
                    -p benchmarks\plans\mcp_default.json -l $label --judge claude
            }
        }
        if (-not $SkipAcp) {
            Invoke-Step "acp $preset" {
                & $py src acp -c benchmarks\connections\acp_opencode.jsonc `
                    -p benchmarks\plans\acp_default.json -l "$label-opencode" --judge claude
            }
        }
    } catch {
        Write-Warning $_
        $failed += $preset
    } finally {
        strata launch --stop   # stops whatever strata launch started, even after a failure
    }
}

if ($failed) { Write-Warning "Failed: $($failed -join ', ')"; exit 1 }
Write-Host "`nAll presets done." -ForegroundColor Green
