param(
    [string]$SourceRepo = (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'weekly-screen-ui')
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$uiRoot = (Resolve-Path -LiteralPath $SourceRepo).Path
$source = Join-Path $uiRoot 'page.template.html'
$destination = Join-Path $repoRoot 'pipeline\templates\weekly_lan.html'

if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
    throw "UI template not found: $source"
}

$content = [System.IO.File]::ReadAllText($source, [System.Text.Encoding]::UTF8)
foreach ($token in @('__WEEKLY_INPUT_DATA__', '__SCREEN_PUBLICATION__')) {
    $count = [regex]::Matches($content, [regex]::Escape($token)).Count
    if ($count -ne 1) {
        throw "Expected exactly one $token token in the UI template; found $count."
    }
}

[System.IO.File]::WriteAllText($destination, $content, [System.Text.UTF8Encoding]::new($false))
Write-Output 'Imported the reviewed weekly screen template.'
Write-Output 'Review the result with: git diff -- pipeline/templates/weekly_lan.html'
