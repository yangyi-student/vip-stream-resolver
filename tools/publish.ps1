# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
Publish this repository to GitHub with exactly one push.

.DESCRIPTION
The script is deliberately single-shot to avoid duplicate pushes and repeated
API calls that can trip account risk controls:

  1. local pre-flight (clean tree, main branch, at least one commit)
  2. one GET /user when -Owner is omitted
  3. one GET /repos/{owner}/{repo}; a 200 aborts with no push at all
  4. one POST /user/repos to create the repository
  5. one `git push` - there is no retry loop anywhere in this script
  6. the token is passed through GIT_CONFIG_* environment variables, so it never
     lands in .git/config, git's argv, or shell history

A failing push stops immediately. Re-run the script only after reading the
error; re-running is safe because step 3 refuses to touch an existing repo.

.EXAMPLE
$env:GITHUB_TOKEN = 'github_pat_...'
.\tools\publish.ps1

.EXAMPLE
.\tools\publish.ps1 -DryRun
#>
[CmdletBinding()]
param(
    [string]$Owner,
    [string]$Repo = 'vip-stream-resolver',
    [string]$Description = 'Windows desktop video-link resolver with a loopback HLS player, offline-tested security boundaries and bilingual documentation.',
    [string[]]$Topics = @('hls', 'video', 'desktop-app', 'python', 'tkinter', 'security'),
    [switch]$Private,
    [switch]$SkipCreate,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Write-Step([string]$Text) { Write-Host "== $Text" -ForegroundColor Cyan }

# ---------------------------------------------------------------- pre-flight
Write-Step 'local pre-flight'
if (-not (Test-Path -LiteralPath (Join-Path $root '.git'))) { throw 'not a git repository' }
$branch = (git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne 'main') { throw "current branch is '$branch', expected 'main'" }
if (-not (git rev-parse --verify --quiet HEAD)) { throw 'repository has no commits' }
if ((git status --porcelain).Count -ne 0) { throw 'working tree is not clean; commit or stash first' }
$commit = (git rev-parse --short HEAD).Trim()
Write-Host "   commit $commit on $branch, tree clean"

$target = if ($Owner) { "$Owner/$Repo" } else { "<token owner>/$Repo" }
if ($DryRun) {
    Write-Host '   DRY RUN: no network call, no push' -ForegroundColor Yellow
    Write-Host "   would create: https://github.com/$target ($(if ($Private) {'private'} else {'public'}))"
    Write-Host "   would push  : main -> origin/main (exactly one push)"
    return
}

# ---------------------------------------------------------------- token
$token = $env:GITHUB_TOKEN
if (-not $token) {
    $secure = Read-Host -AsSecureString 'GitHub token (repo scope, input hidden)'
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
}
$token = $token.Trim()
if (-not $token) { throw 'no token supplied' }

$headers = @{
    Authorization          = "Bearer $token"
    Accept                 = 'application/vnd.github+json'
    'X-GitHub-Api-Version' = '2022-11-28'
    'User-Agent'           = 'vip-stream-resolver-publisher'
}

function Invoke-GitHub {
    param([string]$Uri, [string]$Method = 'Get', $Body)
    if ($Body) {
        return Invoke-RestMethod -Uri $Uri -Method $Method -Headers $headers `
            -Body ($Body | ConvertTo-Json -Depth 5) -ContentType 'application/json'
    }
    return Invoke-RestMethod -Uri $Uri -Method $Method -Headers $headers
}

# ---------------------------------------------------------------- identity
if (-not $Owner) {
    Write-Step 'resolve account (single GET /user)'
    $me = Invoke-GitHub 'https://api.github.com/user'
    $Owner = $me.login
    Write-Host "   account: $Owner"
}

# ---------------------------------------------------------------- duplicate guard
if ($SkipCreate) {
    Write-Step 'SkipCreate: assuming the repository already exists'
    Write-Host "   target: https://github.com/$Owner/$Repo"
} else {
Write-Step "check whether $Owner/$Repo already exists (single GET)"
$exists = $false
try {
    $null = Invoke-GitHub "https://api.github.com/repos/$Owner/$Repo"
    $exists = $true
} catch {
    $status = $_.Exception.Response.StatusCode.value__
    if ($status -ne 404) { throw "unexpected API status $status while checking the repository" }
}
if ($exists) {
    throw "https://github.com/$Owner/$Repo already exists - refusing to create or push again"
}
Write-Host '   not present, safe to create'

# ---------------------------------------------------------------- create
Write-Step 'create repository (single POST /user/repos)'
$payload = @{
    name        = $Repo
    description = $Description
    private     = [bool]$Private
    has_issues  = $true
    has_wiki    = $false
    auto_init   = $false
}
$created = Invoke-GitHub 'https://api.github.com/user/repos' 'Post' $payload
Write-Host "   create# $($created.html_url)"
}

# ---------------------------------------------------------------- remote
Write-Step 'configure origin'
$cleanUrl = "https://github.com/$Owner/$Repo.git"
$existingOrigin = (git remote) -contains 'origin'
if ($existingOrigin) {
    git remote set-url origin $cleanUrl
} else {
    git remote add origin $cleanUrl
}
Write-Host "   origin -> $cleanUrl"

# ---------------------------------------------------------------- topics
Write-Step 'set topics (single PUT, non-fatal)'
try {
    $null = Invoke-GitHub "https://api.github.com/repos/$Owner/$Repo/topics" 'Put' @{ names = $Topics }
    Write-Host "   topics: $($Topics -join ', ')"
} catch {
    Write-Host "   topics not set: $($_.Exception.Message)" -ForegroundColor Yellow
}

# ---------------------------------------------------------------- the only push
Write-Step 'push (once, no retry)'
$basic = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("x-access-token:$token"))
$env:GIT_CONFIG_COUNT = '1'
$env:GIT_CONFIG_KEY_0 = 'http.https://github.com/.extraheader'
$env:GIT_CONFIG_VALUE_0 = "AUTHORIZATION: basic $basic"
try {
    git push -u origin main
    $pushCode = $LASTEXITCODE
} finally {
    Remove-Item Env:\GIT_CONFIG_COUNT, Env:\GIT_CONFIG_KEY_0, Env:\GIT_CONFIG_VALUE_0 -ErrorAction SilentlyContinue
}
if ($pushCode -ne 0) {
    throw "git push failed with exit code $pushCode; do not retry blindly - read the output above first"
}

Write-Host ''
Write-Host "published: https://github.com/$Owner/$Repo" -ForegroundColor Green
Write-Host 'next: enable branch protection, then create a release with the built EXE and SHA256SUMS.txt'
