# Remote Desktop for the sandbox user, as the fast display path from the host.
# Run as SYSTEM (winvm / guest agent). Idempotent. Parameters: -User, -HostIp, -Mic on|off.
# Security: NLA + TLS, only the sandbox user may sign in over RDP, the firewall only
# accepts the host, TCP only, and every device redirection except sound output is
# disabled by machine policy on the Windows side (clipboard, drives, USB/PnP, ports,
# printers, smart cards, camera, location, WebAuthn). Microphone redirection follows -Mic.
param([Parameter(Mandatory)][string]$User, [Parameter(Mandatory)][string]$HostIp, [ValidateSet('on','off')][string]$Mic = 'off')
$ErrorActionPreference = 'Stop'
function Set-Dw($path, $name, $value) {
  if (-not (Test-Path $path)) { New-Item -Path $path -Force | Out-Null }
  New-ItemProperty -Path $path -Name $name -Value $value -PropertyType DWord -Force | Out-Null
}
$ts  = 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$tcp = "$ts\WinStations\RDP-Tcp"
$pol = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services'
Set-Dw $ts  'fDenyTSConnections' 0
Set-Dw $tcp 'UserAuthentication' 1          # NLA
Set-Dw $tcp 'SecurityLayer' 2               # TLS
Set-Dw $tcp 'MinEncryptionLevel' 3
# Device redirection: all off except sound playback.
foreach ($n in 'fDisableClip','fDisableCdm','fDisableCcm','fDisableLPT','fDisableCpm','fDisablePNPRedir',
               'fDisableCameraRedir','fDisableLocationRedir','fDisableWebAuthn') { Set-Dw $pol $n 1 }
Set-Dw $pol 'fEnableSmartCard' 0
Set-Dw $pol 'fEnableTimeZoneRedirection' 0
Set-Dw $pol 'fDisableCam' 0                 # audio/video playback to the client: allowed
Set-Dw $pol 'fDisableAudioCapture' ([int]($Mic -ne 'on'))
Set-Dw $pol 'fPromptForPassword' 0
Set-Dw $pol 'fSingleSessionPerUser' 1
Set-Dw $pol 'SelectTransport' 1             # TCP only
# Graphics: H.264/AVC 4:4:4 (sharp text) in software; the VM has no GPU.
Set-Dw $pol 'AVC444ModePreferred' 1
Set-Dw $pol 'AVCHardwareEncodePreferred' 0
# Who may sign in over RDP: only the Remote Desktop Users group, which holds only $User.
$rdu = Get-LocalGroup -SID 'S-1-5-32-555'
Get-LocalGroupMember $rdu | Where-Object { $_.Name -notlike "*\$User" } | ForEach-Object { Remove-LocalGroupMember $rdu -Member $_.Name }
if (-not (Get-LocalGroupMember $rdu | Where-Object { $_.Name -like "*\$User" })) { Add-LocalGroupMember $rdu -Member $User }
$inf = Join-Path $env:TEMP 'wsb-rdp-rights.inf'; $db = Join-Path $env:TEMP 'wsb-rdp-rights.sdb'
@"
[Unicode]
Unicode=yes
[Version]
signature="`$CHICAGO`$"
Revision=1
[Privilege Rights]
SeRemoteInteractiveLogonRight = *S-1-5-32-555
"@ | Set-Content -Encoding Unicode $inf
secedit.exe /configure /db $db /cfg $inf /areas USER_RIGHTS /quiet | Out-Null
Remove-Item $inf, $db -Force -ErrorAction SilentlyContinue
# Firewall: built-in rules stay off; one rule for the host only.
Get-NetFirewallRule -Group '@FirewallAPI.dll,-28752' -ErrorAction SilentlyContinue | Disable-NetFirewallRule
Remove-NetFirewallRule -Name 'WSB-RDP-From-Host' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'WSB-RDP-From-Host' -DisplayName 'WSB RDP from host only' -Direction Inbound -Protocol TCP `
  -LocalPort 3389 -RemoteAddress $HostIp -Action Allow -Profile Any | Out-Null
Set-Service TermService -StartupType Manual
Restart-Service TermService -Force -ErrorAction SilentlyContinue
if ((Get-Service TermService).Status -ne 'Running') { Start-Service TermService }
Start-Sleep 2
# Fingerprint of the RDP certificate, for the host to pin.
$c = Get-ChildItem 'Cert:\LocalMachine\Remote Desktop' | Sort-Object NotAfter -Descending | Select-Object -First 1
$fp = -join ([Security.Cryptography.SHA256]::Create().ComputeHash($c.RawData) | ForEach-Object { $_.ToString('x2') })
[pscustomobject]@{ sha256 = $fp; subject = $c.Subject; not_after = $c.NotAfter.ToString('s')
  listening = [bool](Get-NetTCPConnection -LocalPort 3389 -State Listen -ErrorAction SilentlyContinue)
  rdp_users = @(Get-LocalGroupMember $rdu | ForEach-Object Name) } | ConvertTo-Json -Compress
