# CPU benchmark: one pwsh process vs four in parallel, same integer loop. Prints JSON seconds.
$loop = '$x=0; for ($i=0; $i -lt 20000000; $i++) { $x = ($x + $i * 7) % 1000003 }'
$pw = 'C:\Program Files\PowerShell\7\pwsh.exe'
$s = Measure-Command { & $pw -NoLogo -NoProfile -Command $loop }
$m = Measure-Command { $p = 1..4 | ForEach-Object { Start-Process $pw -ArgumentList '-NoLogo','-NoProfile','-Command',$loop -PassThru -NoNewWindow }; $p | Wait-Process }
@{ single_s = [math]::Round($s.TotalSeconds, 2); quad_s = [math]::Round($m.TotalSeconds, 2) } | ConvertTo-Json -Compress
