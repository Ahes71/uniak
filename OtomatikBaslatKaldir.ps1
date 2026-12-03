param()
$ErrorActionPreference = 'Stop'
$startupFolder = [Environment]::GetFolderPath('Startup')
$target = Join-Path $startupFolder 'UniAK-panel.vbs'
if (Test-Path -LiteralPath $target) {
  Remove-Item -LiteralPath $target
  Write-Host 'UniAK automatic startup has been removed.'
} else {
  Write-Host 'Automatic startup is not installed.'
}
