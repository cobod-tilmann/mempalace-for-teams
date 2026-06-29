<#
.SYNOPSIS
    Generate a static-auth token table for MemPalace for Teams (no Python needed).

.DESCRIPTION
    Static auth maps an opaque bearer token to a verified identity
    ({sub, tenant, groups}). This writes that table as JSON — the file the server
    reads via MEMPALACE_TEAMS_STATIC_TOKENS_FILE (mounted into the container by
    docker-compose at /secrets/static_tokens.json).

    The table is a SECRET. It is written under deploy/secrets/ (gitignored) and is
    never baked into the image. Group ids follow the scope-ladder convention
    (team:<id> / div:<id> / org:<id>).

    This is the PowerShell twin of deploy/gen_static_tokens.py — same output.

.EXAMPLE
    ./deploy/gen_static_tokens.ps1 -Tenant acme -Groups team:eng alice bob

.EXAMPLE
    # per-user groups override the shared -Groups:
    ./deploy/gen_static_tokens.ps1 -Tenant acme alice "carol=team:eng,div:retail"

.EXAMPLE
    # add a user without regenerating everyone else's token:
    ./deploy/gen_static_tokens.ps1 -Tenant acme -Groups team:eng -Merge dave
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Tenant,
    [string]$Groups = "",
    [string]$Out,
    [switch]$Merge,
    [int]$TokenBytes = 24,
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)][string[]]$Users
)

$ErrorActionPreference = 'Stop'

if (-not $Users -or $Users.Count -eq 0) {
    throw "Provide at least one user, e.g. 'alice bob' or 'carol=team:eng,div:retail'."
}
if ([string]::IsNullOrEmpty($Out)) {
    $Out = Join-Path $PSScriptRoot "secrets/static_tokens.json"
}

function New-Token([int]$Bytes) {
    $buf = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buf) } finally { $rng.Dispose() }
    # URL-safe base64, no padding — matches Python's secrets.token_urlsafe.
    $b64 = [Convert]::ToBase64String($buf).Replace('+', '-').Replace('/', '_').TrimEnd('=')
    return "tok-$b64"
}

function ConvertTo-JsonString([string]$s) {
    if ($null -eq $s) { return '""' }
    return '"' + $s.Replace('\', '\\').Replace('"', '\"') + '"'
}

$defaultGroups = @($Groups -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })

# Existing table (token -> @{sub;tenant;groups}); normalize groups to arrays.
$table = [ordered]@{}
if ($Merge -and (Test-Path $Out)) {
    $existing = Get-Content -Raw -Path $Out | ConvertFrom-Json
    foreach ($p in $existing.PSObject.Properties) {
        $table[$p.Name] = @{ sub = [string]$p.Value.sub; tenant = [string]$p.Value.tenant; groups = @($p.Value.groups) }
    }
}

# Resolve all users first, so a bad spec fails before we touch the file.
$resolved = foreach ($spec in $Users) {
    if ($spec -match '=') {
        $parts = $spec -split '=', 2
        $sub = $parts[0].Trim()
        $grps = @($parts[1] -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    }
    else {
        $sub = $spec.Trim()
        $grps = $defaultGroups
    }
    if (-not $sub) { throw "Empty username in spec '$spec'." }
    [pscustomobject]@{ Sub = $sub; Groups = $grps }
}

$created = @()
foreach ($u in $resolved) {
    # On merge, drop any existing token(s) for this sub so they get one entry.
    $dups = @($table.Keys | Where-Object { $table[$_].sub -eq $u.Sub })
    foreach ($d in $dups) { $table.Remove($d) }
    $token = New-Token $TokenBytes
    $table[$token] = @{ sub = $u.Sub; tenant = $Tenant; groups = @($u.Groups) }
    $created += [pscustomobject]@{ Sub = $u.Sub; Token = $token; Groups = $u.Groups }
}

# Build JSON by hand so single-element groups stay arrays (ConvertTo-Json in
# Windows PowerShell 5.1 would collapse a one-item array to a scalar).
$entries = foreach ($tok in $table.Keys) {
    $v = $table[$tok]
    $grpJson = (@($v.groups) | ForEach-Object { ConvertTo-JsonString $_ }) -join ', '
    "  {0}: {{ `"sub`": {1}, `"tenant`": {2}, `"groups`": [{3}] }}" -f `
    (ConvertTo-JsonString $tok), (ConvertTo-JsonString $v.sub), (ConvertTo-JsonString $v.tenant), $grpJson
}
$json = "{`n" + ($entries -join ",`n") + "`n}`n"

$dir = Split-Path -Parent $Out
if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
# UTF-8 without BOM (the server reads it as utf-8).
[System.IO.File]::WriteAllText($Out, $json, (New-Object System.Text.UTF8Encoding $false))

$plural = if ($table.Count -eq 1) { 'entry' } else { 'entries' }
Write-Host ""
Write-Host "Wrote $($table.Count) $plural to $Out"
Write-Host ""
Write-Host "Distribute these tokens to each user (Authorization: Bearer <token>):"
Write-Host ""
$w = ($created | ForEach-Object { $_.Sub.Length } | Measure-Object -Maximum).Maximum
foreach ($c in $created) {
    $g = if ($c.Groups) { ($c.Groups -join ',') } else { '(none)' }
    Write-Host ("  {0}  {1}   tenant={2} groups={3}" -f $c.Sub.PadRight($w), $c.Token, $Tenant, $g)
}
Write-Host ""
Write-Host "This file is a SECRET - it is gitignored; do not commit or share it."
