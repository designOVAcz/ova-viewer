# Copies the desktop app's brush textures (from its settings in the registry) into
# Ova Viewer's own texture library on one Android device: files/brushes inside the app,
# written through run-as (debug build), so they show in the app's texture box.
param([Parameter(Mandatory = $true)][string]$Serial)
$ErrorActionPreference = 'Stop'
$adb = 'I:\Android\sdk\platform-tools\adb.exe'
$pkg = 'com.ovaviewer.app'
$list = (Get-ItemProperty 'HKCU:\Software\OvaViewer\RandomImageViewer').brush_textures | ConvertFrom-Json
& $adb -s $Serial shell "run-as $pkg mkdir -p files/brushes" | Out-Null
$tmp = '/data/local/tmp/ova_tip.png'
$n = 0
$seen = New-Object 'System.Collections.Generic.HashSet[string]'
foreach ($path in $list) {
    if (-not (Test-Path -LiteralPath $path)) { continue }
    # spaces too: the device shell would split the name
    $name = [IO.Path]::GetFileName($path) -replace '[\\/:*?"<>| ]', '_'
    # the same name from two folders (hp_1.png): keep both, the folder's name in front
    if ($seen.Contains($name)) { $name = ((Split-Path (Split-Path $path -Parent) -Leaf) -replace '[^A-Za-z0-9_-]', '_') + '_' + $name }
    [void]$seen.Add($name)
    & $adb -s $Serial push "$path" $tmp | Out-Null
    # the shell reads the file, the app writes it into its own storage
    & $adb -s $Serial shell "cat $tmp | run-as $pkg sh -c 'cat > ""files/brushes/$name""'"
    $n++
}
& $adb -s $Serial shell "rm -f $tmp" | Out-Null
"copied $n textures to $Serial"
& $adb -s $Serial shell "run-as $pkg ls files/brushes" | Measure-Object -Line | ForEach-Object { "in the library now: $($_.Lines)" }
