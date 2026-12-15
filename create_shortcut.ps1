$ErrorActionPreference = 'Stop'
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$exePath = Join-Path $base 'AIQuadPet.exe'
$desktop = [Environment]::GetFolderPath('Desktop')
$lnkPath = Join-Path $desktop 'AI 四模额度桌宠.lnk'
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnkPath)
if (Test-Path $exePath) {
  $sc.TargetPath = $exePath
  $sc.Arguments = ''
} else {
  $pyw = (Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\pythonw.exe')
  if (-not (Test-Path $pyw)) { $pyw = 'pythonw.exe' }
  $sc.TargetPath = $pyw
  $sc.Arguments = '"' + (Join-Path $base 'ai_quad_pet.py') + '"'
}
$sc.WorkingDirectory = $base
$ico = Join-Path $base 'assets\pet.ico'
if (Test-Path $ico) { $sc.IconLocation = "$ico,0" }
$sc.Save()
Write-Output "Created shortcut: $lnkPath -> $($sc.TargetPath)"
