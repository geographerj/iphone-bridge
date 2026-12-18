# iPhone Bridge installer for Windows 11.
# Downloads the code from github.com/geographerj/iphone-bridge, installs Python 3.13 if it is missing,
# installs the packages and creates the Start menu and Desktop shortcuts.
# Run it again at any time to update. Your contacts and messages (the app\data folder) are never touched.
#   -Dir      where to install (default: iPhoneBridge in your user folder)
#   -NoSetup  download only, skip the package install and shortcuts (used for testing)
param([string]$Dir = (Join-Path $env:USERPROFILE 'iPhoneBridge'), [switch]$NoSetup)

$ErrorActionPreference = 'Stop'
$zipUrl = 'https://github.com/geographerj/iphone-bridge/archive/refs/heads/main.zip'

function Find-Python {
    foreach ($c in @('python', "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe")) {
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        $v = & $cmd.Source --version 2>&1
        if ("$v" -match '^Python 3\.(\d+)' -and [int]$Matches[1] -ge 13) { return $cmd.Source }
    }
    return $null
}

Write-Output 'iPhone Bridge installer'
Write-Output "Installing to $Dir"

if (-not $NoSetup) {
    if (-not (Find-Python)) {
        Write-Output 'Python 3.13 was not found. Installing it with winget (this can take a few minutes).'
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            throw 'winget is not available. Install Python 3.13 from python.org (tick "Add python.exe to PATH"), then run this again.'
        }
        winget install --id Python.Python.3.13 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine')
        $py = Find-Python
        if (-not $py) { throw 'Python was installed but cannot be found yet. Close this window, open a new one and run the installer again.' }
        $env:Path = (Split-Path $py) + ';' + $env:Path
    }
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ('iphone-bridge-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    Write-Output 'Downloading the latest code from GitHub.'
    $zip = Join-Path $tmp 'code.zip'
    Invoke-WebRequest -Uri $zipUrl -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $tmp
    $src = Get-ChildItem $tmp -Directory | Where-Object { Test-Path (Join-Path $_.FullName 'setup.bat') } | Select-Object -First 1
    if (-not $src) { throw 'The download did not contain the expected files.' }
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    Copy-Item -Path (Join-Path $src.FullName '*') -Destination $Dir -Recurse -Force
} finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
Write-Output 'Files are in place.'

if ($NoSetup) { Write-Output 'Skipped package install and shortcuts (-NoSetup).'; return }

& cmd.exe /c "`"$(Join-Path $Dir 'setup.bat')`""
if ($LASTEXITCODE -ne 0) { throw 'Setup did not finish. Read the message above.' }

Write-Output ''
Write-Output 'Two things remain, and only you can do them:'
Write-Output '  1. Pair your iPhone with this PC in Windows Settings, Bluetooth & devices. On the iPhone, under Settings,'
Write-Output '     Bluetooth, tap the (i) next to this PC and turn on sharing for notifications and syncing contacts.'
Write-Output '  2. Close Phone Link and stop it from starting at sign-in. The two cannot run together.'
Write-Output 'Then open iPhone Bridge from the Start menu.'
