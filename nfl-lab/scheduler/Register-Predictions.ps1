[CmdletBinding()]
param(
    [string]$TaskPrefix = 'NFL Lab',
    [PSCredential]$Credential,
    [switch]$OddsOnly,
    [switch]$WakeToRun,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Install NFL Lab into its .venv before registering the prediction tasks.'
}
if (-not $Credential) {
    $Credential = Get-Credential -Message 'Enter the Windows account that will run NFL Lab when signed out.'
}
if (-not $Credential) {
    throw 'Unattended tasks require a Windows account credential.'
}

$Settings = New-ScheduledTaskSettingsSet -WakeToRun:$WakeToRun -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 20)

$Jobs = @(
    @{ Name = "$TaskPrefix Predictions"; Arguments = '-m nfl_lab.cli run-job predictions'; Minutes = 5; Offset = 1 },
    @{ Name = "$TaskPrefix Odds"; Arguments = '-m nfl_lab.cli run-job odds'; Minutes = 1; Offset = 1 },
    @{ Name = "$TaskPrefix Settlement"; Arguments = '-m nfl_lab.cli run-job settlement'; Minutes = 30; Offset = 3 }
)

foreach ($Job in $Jobs) {
    if ($OddsOnly -and $Job.Name -ne "$TaskPrefix Odds") { continue }
    $Action = New-ScheduledTaskAction -Execute $Python -WorkingDirectory $ProjectRoot -Argument $Job.Arguments
    $Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes($Job.Offset) `
        -RepetitionInterval (New-TimeSpan -Minutes $Job.Minutes) -RepetitionDuration (New-TimeSpan -Days 3650)
    Register-ScheduledTask -TaskName $Job.Name -Action $Action -Trigger $Trigger -Settings $Settings `
        -User $Credential.UserName -Password $Credential.GetNetworkCredential().Password -RunLevel Limited -Force:$Force
}
