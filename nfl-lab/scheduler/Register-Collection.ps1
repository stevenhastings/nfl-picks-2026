[CmdletBinding()]
param(
    [string]$TaskName = 'NFL Lab Collection',
    [datetime]$At = '06:00',
    [PSCredential]$Credential,
    [switch]$WakeToRun,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Install the project into its .venv before registering the task."
}
if (-not $Credential) {
    $Credential = Get-Credential -Message 'Enter the Windows account that will run NFL Lab when signed out.'
}
if (-not $Credential) {
    throw 'A Windows account credential is required for unattended runs with network access.'
}

$Action = New-ScheduledTaskAction -Execute $Python -WorkingDirectory $ProjectRoot `
    -Argument '-m nfl_lab.cli run-job collection'
$Trigger = New-ScheduledTaskTrigger -Daily -At $At
$Settings = New-ScheduledTaskSettingsSet -WakeToRun:$WakeToRun -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
    -User $Credential.UserName -Password $Credential.GetNetworkCredential().Password `
    -RunLevel Limited -Force:$Force -Description 'Collect and preserve the latest NFL Lab observations.'
