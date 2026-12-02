#Requires -Version 5.1
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [ValidateSet('inspect', 'prepare', 'generate', 'export', 'content', 'publish')][string]$Action = 'content',
    [string]$TransactionId,
    [string]$Owner,
    [string]$PythonExecutable = 'python',
    [string]$BuildReleaseSkillPath,
    [string]$ProjectPath
)
$ErrorActionPreference = 'Stop'
if (!$ProjectPath) { $ProjectPath = Join-Path $PSScriptRoot '../Project' }
if (!$BuildReleaseSkillPath) {
    $scanRoot = if ($env:CODEX_HOME) { Join-Path $env:CODEX_HOME 'skills' } else { Join-Path $env:USERPROFILE '.codex/skills' }
    $BuildReleaseSkillPath = Join-Path $scanRoot 'scripted-game-build-release'
}
$entry = Join-Path $BuildReleaseSkillPath 'scripts/project/Invoke-GameBuild.ps1'
if (!(Test-Path -LiteralPath $entry)) { throw 'Install/link scripted-game-build-release or provide -BuildReleaseSkillPath. No request was submitted.' }
$mapped = if ($Action -eq 'publish') { 'publish-local' } else { $Action }
& $entry -ProjectPath $ProjectPath -Action $mapped -TransactionId $TransactionId -Owner $Owner -PythonExecutable $PythonExecutable -WhatIf:$WhatIfPreference
