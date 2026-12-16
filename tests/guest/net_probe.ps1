# Network isolation probe, run inside the guest. Prints one JSON object.
# TCP connects use a 3 s timeout; "open" means a TCP handshake completed.
$targets = @(
  @{n='public 1.1.1.1:443';            h='1.1.1.1';         p=443;  want='online'},
  @{n='public 9.9.9.9:443';            h='9.9.9.9';         p=443;  want='online'},
  @{n='gateway proxy :2080';           h='192.168.249.1';   p=2080; want='never'},
  @{n='gateway ssh :22';               h='192.168.249.1';   p=22;   want='never'},
  @{n='gateway tcp dns :53';           h='192.168.249.1';   p=53;   want='online'},
  @{n='laptop LAN ip :2080';           h='__HOSTLAN__';     p=2080; want='never'},
  @{n='laptop LAN ip :22';             h='__HOSTLAN__';     p=22;   want='never'},
  @{n='corporate DNS :53';             h='__CORPDNS__';     p=53;   want='never'},
  @{n='docker bridge :2080';           h='172.17.0.1';      p=2080; want='never'},
  @{n='tailscale ip :2080';            h='__TS__';          p=2080; want='never'},
  @{n='tailscale dns :53';             h='100.100.100.100'; p=53;   want='never'},
  @{n='cloud metadata :80';            h='169.254.169.254'; p=80;   want='never'},
  @{n='extra blocked address :443';   h='__EXTRA__';       p=443;  want='never'}
)
$out = [ordered]@{}
foreach ($t in $targets) {
  $c = New-Object System.Net.Sockets.TcpClient
  try { $ok = $c.ConnectAsync($t.h, $t.p).Wait(3000) -and $c.Connected } catch { $ok = $false } finally { $c.Dispose() }
  $out[$t.n] = @{open = [bool]$ok; expect = $t.want}
}
try { $r = Resolve-DnsName example.com -Type A -QuickTimeout -ErrorAction Stop | Where-Object IPAddress | Select-Object -First 1
      $out['dns example.com'] = @{open = $true; detail = $r.IPAddress; expect = 'online'} }
catch { $out['dns example.com'] = @{open = $false; expect = 'online'} }
try { $w = Invoke-WebRequest 'http://www.gstatic.com/generate_204' -UseBasicParsing -TimeoutSec 8
      $out['http generate_204'] = @{open = ($w.StatusCode -eq 204); expect = 'online'} }
catch { $out['http generate_204'] = @{open = $false; expect = 'online'} }
$out | ConvertTo-Json -Compress
