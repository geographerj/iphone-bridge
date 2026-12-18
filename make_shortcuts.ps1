# Creates iPhone Bridge shortcuts in the Start menu and on the Desktop.
# -Startup also adds one that starts the app quietly when you sign in.
# -Folder writes the shortcuts to a folder of your choice instead (used for testing).
param([switch]$Startup, [string]$Folder)

$app = Join-Path $PSScriptRoot 'app'
$py = (Get-Command python -ErrorAction Stop).Source
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { throw "pythonw.exe was not found next to $py" }
$icon = Join-Path $app 'static\icon.ico'
if (-not (Test-Path $icon)) { $icon = Join-Path $app 'static\icon-default.ico' }

function New-BridgeShortcut($path, $arguments, $hotkey) {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
    $s.TargetPath = $pyw
    $s.Arguments = $arguments
    $s.WorkingDirectory = $app
    $s.IconLocation = "$icon,0"
    $s.Description = 'Text and call from this PC through your iPhone'
    if ($hotkey) { $s.Hotkey = $hotkey }
    $s.Save()
    Write-Output "Created $path"
}

$launch = '"' + (Join-Path $app 'launch.pyw') + '"'
if ($Folder) {
    New-BridgeShortcut (Join-Path $Folder 'iPhone Bridge.lnk') $launch 'CTRL+ALT+M'
} else {
    New-BridgeShortcut (Join-Path ([Environment]::GetFolderPath('Programs')) 'iPhone Bridge.lnk') $launch 'CTRL+ALT+M'
    New-BridgeShortcut (Join-Path ([Environment]::GetFolderPath('Desktop')) 'iPhone Bridge.lnk') $launch $null
    if ($Startup) {
        New-BridgeShortcut (Join-Path ([Environment]::GetFolderPath('Startup')) 'iPhone Bridge.lnk') "$launch --background" $null
    }
}
