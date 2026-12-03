param()
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$startupFolder = [Environment]::GetFolderPath('Startup')
if (-not (Test-Path -LiteralPath $startupFolder)) { throw 'Windows başlangıç klasörü bulunamadı.' }
$pythonPath = $null
try { $pythonPath = (& py -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1).Trim() } catch {}
if (-not $pythonPath -or -not (Test-Path -LiteralPath $pythonPath)) {
  try { $pythonPath = (& python -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1).Trim() } catch {}
}
if (-not $pythonPath -or -not (Test-Path -LiteralPath $pythonPath)) { throw 'Python 3 bulunamadı. Önce Python 3 kurup tekrar deneyin.' }
$pythonwPath = Join-Path (Split-Path -Parent $pythonPath) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonwPath)) { throw 'Python kurulumunda pythonw.exe bulunamadı.' }
$serverPath = Join-Path $projectRoot 'server.py'
if (-not (Test-Path -LiteralPath $serverPath)) { throw 'server.py bulunamadı.' }
$escape = { param([string]$value) $value.Replace('"','""') }
$rootVbs = & $escape $projectRoot
$pythonVbs = & $escape $pythonwPath
$serverVbs = & $escape $serverPath
$vbs = @"
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = "$rootVbs"
shell.Environment("PROCESS")("UNIAK_NO_BROWSER") = "1"
shell.Environment("PROCESS")("UNIAK_BACKGROUND") = "1"
shell.Run """$pythonVbs"" ""$serverVbs""", 0, False
"@
$target = Join-Path $startupFolder 'UniAK-panel.vbs'
Set-Content -LiteralPath $target -Value $vbs -Encoding Unicode
Write-Host 'ÜniAK, Windows hesabınız açıldığında arka planda başlatılacak.'
Write-Host 'Panel adresi: http://127.0.0.1:8765'
$tcp = New-Object System.Net.Sockets.TcpClient
$alreadyRunning = $false
try { $tcp.Connect('127.0.0.1',8765); $alreadyRunning = $true } catch {} finally { $tcp.Close() }
if (-not $alreadyRunning) {
  $wscriptPath = Join-Path $env:WINDIR 'System32\wscript.exe'
  Start-Process -FilePath $wscriptPath -ArgumentList ('"{0}"' -f $target) -WindowStyle Hidden
  Write-Host 'Sunucu simdi arka planda baslatiliyor.'
} else {
  Write-Host 'Sunucu zaten calisiyor. Yeniden baslatmak icin once eski pencereyi kapatin.'
}
