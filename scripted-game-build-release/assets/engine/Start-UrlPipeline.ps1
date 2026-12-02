param(
    [Parameter(Mandatory=$true)][string]$ClientUrl,
    [Parameter(Mandatory=$true)][string]$ConfigUrl,
    [ValidatePattern('^[0-9]+$')][string]$ClientRevision,
    [ValidatePattern('^[0-9]+$')][string]$ConfigRevision,
    [string]$Resume,
    [string]$ApproveBase,
    [switch]$AllowUnprovenContent,
    [string]$UserConfirmedBaseFailure,
    [switch]$NewBase
)
$ErrorActionPreference='Stop'
if([bool]$ClientRevision -ne [bool]$ConfigRevision){throw 'Provide both ClientRevision and ConfigRevision, or neither'}
$machine=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'machine.json') -Raw | ConvertFrom-Json
$pipelineArgs=@((Join-Path $PSScriptRoot 'v2/pipeline.py'),'--client-url',$ClientUrl,'--config-url',$ConfigUrl)
if($ClientRevision){$pipelineArgs+=@('--client-revision',$ClientRevision,'--config-revision',$ConfigRevision)}
if($Resume){$pipelineArgs+=@('--resume',$Resume)}
if($ApproveBase){if(-not $Resume){throw 'ApproveBase requires Resume'};$pipelineArgs+=@('--approve-base',$ApproveBase)}
if($NewBase){$pipelineArgs+='--new-base'}
if($AllowUnprovenContent){$pipelineArgs+='--allow-unproven-content'}
if($UserConfirmedBaseFailure){$pipelineArgs+=@('--user-confirmed-base-failure',$UserConfirmedBaseFailure)}
& $machine.python @pipelineArgs
exit $LASTEXITCODE
