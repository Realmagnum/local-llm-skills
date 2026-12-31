<#
.SYNOPSIS
    Kill-fast Nsight Systems (nsys) kernel triage wrapper for CUDA inference engines.
.DESCRIPTION
    Runs a short single-workload capture via `nsys profile --stats=true --trace=cuda,nvtx`,
    exports `cuda_gpu_kern_sum.csv`, and prints top CUDA kernels by GPU time share so you
    never waste time optimizing kernels below 2-3% of total GPU runtime.
.EXAMPLE
    .\nsys_triage.ps1 -Tag "qwen4-decode" -Exe ".\build\strata.exe" -Args "--model model.gguf -p Hello -n 64" -OutRoot ".\nsys-out"
#>
param(
    [Parameter(Mandatory)][string]$Tag,
    [Parameter(Mandatory)][string]$Exe,
    [Parameter(Mandatory)][string]$Args,
    [string]$OutRoot = (Join-Path $env:TEMP "nsys-triage"),
    [int]$TopN = 12
)

$ErrorActionPreference = "Stop"

function Find-Nsys {
    $cmd = Get-Command nsys -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $roots = @(
        "C:\Program Files\NVIDIA Corporation",
        "C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"
    )
    foreach ($r in $roots) {
        if (Test-Path $r) {
            $hit = Get-ChildItem $r -Recurse -Filter "nsys.exe" -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending | Select-Object -First 1
            if ($hit) { return $hit.FullName }
        }
    }
    return $null
}

$nsys = Find-Nsys
if (-not $nsys) {
    Write-Error "nsys.exe not found in PATH or standard NVIDIA install directories. Install Nsight Systems CLI."
    exit 2
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$outDir = Join-Path $OutRoot "$stamp-$Tag"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$repPrefix = Join-Path $outDir "capture"

Write-Host "Using nsys: $nsys"
Write-Host "Output dir: $outDir"

$argList = @(
    "profile",
    "--trace=cuda,nvtx",
    "--stats=true",
    "--force-overwrite=true",
    "--output=$repPrefix",
    $Exe
) + ($Args -split "\s+" | Where-Object { $_ -ne "" })

& $nsys @argList
if ($LASTEXITCODE -ne 0) {
    throw "nsys profile exited with code $LASTEXITCODE"
}

$repFile = "$repPrefix.nsys-rep"
if (Test-Path $repFile) {
    $csvPrefix = Join-Path $outDir "stats"
    & $nsys stats --report cuda_gpu_kern_sum --format csv --output $csvPrefix $repFile | Out-Null
    $csvFile = "${csvPrefix}_cuda_gpu_kern_sum.csv"
    if (Test-Path $csvFile) {
        Write-Host "`n=== Top $TopN CUDA Kernels by GPU Time (%) ==="
        $rows = Import-Csv $csvFile | Select-Object -First $TopN
        $rows | Format-Table "Time (%)", "Total Time (ns)", "Instances", "Avg (ns)", "Name" -AutoSize
        Write-Host "Kill-fast rule: do NOT spend optimization effort on kernels below 2-3% total GPU time."
        Write-Host "Full report: $repFile"
        Write-Host "CSV summary: $csvFile"
    }
}
