param(
    [string]$LocalDeploymentFile = "",
    [string[]]$Targets = @()
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$SkillsSrc = Join-Path $RepoRoot "skills"
$SkillNames = @("local-llm-ops", "local-llm-benchmarking", "cuda-inference-engineering")

if ($Targets.Count -eq 0) {
    $candidates = @(
        (Join-Path $HOME ".gemini\config\skills"),
        (Join-Path $HOME ".codex\skills"),
        (Join-Path $HOME "AppData\Local\hermes\skills")
    )
    foreach ($dir in $candidates) {
        $parent = Split-Path -Parent $dir
        if (Test-Path $parent) {
            $Targets += $dir
        }
    }
}

if ($Targets.Count -eq 0) {
    Write-Error "No target skill directories found. Pass -Targets explicitly."
    exit 1
}

foreach ($target in $Targets) {
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    foreach ($name in $SkillNames) {
        $src = Join-Path $SkillsSrc $name
        $dst = Join-Path $target $name
        if (Test-Path $dst) {
            Remove-Item -Recurse -Force $dst
        }
        Copy-Item -Recurse -Force $src $dst
        Write-Host "[sync] $name -> $dst"
    }
    if ($LocalDeploymentFile -and (Test-Path $LocalDeploymentFile)) {
        $overlayDst = Join-Path $target "local-llm-ops\references\local-deployment.md"
        Copy-Item -Force $LocalDeploymentFile $overlayDst
        Write-Host "[overlay] local-deployment.md -> $overlayDst"
    }
}
Write-Host "Done."
