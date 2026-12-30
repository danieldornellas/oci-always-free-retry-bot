<#
.SYNOPSIS
    Optional Windows Task Scheduler backup trigger for the OCI Always Free VPS GitHub Actions workflow.

.DESCRIPTION
    GitHub Actions free-tier `schedule:` crons can occasionally be delayed or skipped on newly created
    private repositories. This script uses GitHub CLI (`gh`) to trigger `workflow_dispatch` ONLY when:
      1. The workflow is still `active` (if the VPS was already created and the workflow auto-disabled,
         this script automatically disables the local Windows Scheduled Task and exits).
      2. No workflow run is currently in progress and the last run was more than `$MinMinutesBetweenRuns`
         minutes ago (prevents duplicate runs when GitHub's native cron is working normally).

.EXAMPLE
    powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass `
      -File "C:\path\to\oci-always-free-retry-bot\scripts\windows_backup_trigger.ps1" `
      -Repo "YOUR_GITHUB_USER/YOUR_PRIVATE_REPO"
#>

param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")]
    [string]$Repo,

    [ValidatePattern("^[A-Za-z0-9_.-]+\.ya?ml$")]
    [string]$WorkflowFile = "oci-vps-retry.yml",

    [ValidatePattern("^[A-Za-z0-9_.-]+$")]
    [string]$TaskName = "OCI-VPS-Bot-GitHub-Backup",

    [ValidateRange(5, 1440)]
    [int]$MinMinutesBetweenRuns = 22
)

$ErrorActionPreference = "Stop"

try {
    $wfJson = gh api "repos/$Repo/actions/workflows/$WorkflowFile" | ConvertFrom-Json
    if ($wfJson.state -ne "active") {
        # VPS already created and workflow auto-disabled -> disable this local Windows task too
        try {
            Disable-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Out-Null
        } catch {}
        exit 0
    }

    $runsJson = gh run list --repo $Repo --workflow $WorkflowFile --limit 1 --json createdAt,status | ConvertFrom-Json
    if ($runsJson -and $runsJson.Count -gt 0) {
        $latest = $runsJson[0]
        if ($latest.status -in @("queued", "in_progress", "waiting")) {
            exit 0
        }
        $lastTime = [DateTimeOffset]::Parse($latest.createdAt)
        $minutesAgo = ([DateTimeOffset]::UtcNow - $lastTime).TotalMinutes
        if ($minutesAgo -lt $MinMinutesBetweenRuns) {
            exit 0
        }
    }

    gh workflow run $WorkflowFile --repo $Repo | Out-Null
} catch {
    # Fail quietly in background scheduler runs so Task Scheduler doesn't pop up errors
    exit 0
}
