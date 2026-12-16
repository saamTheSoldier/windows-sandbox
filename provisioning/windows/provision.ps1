<#
  windows-sandbox guest provisioning. Runs as SYSTEM through the QEMU guest agent.
  Idempotent: every step checks its own state first. ASCII only (PowerShell 5.1).

  Stages:
    drivers   VirtIO driver check, Defender sample-submission off, BitLocker prevention
    apps      essential applications from the offline software ISO
    harden    policies: no Microsoft accounts, no consumer features, browser sync off, perf tweaks
    automation  users, OpenSSH server, Python packages, GUI worker, sandbox folder
#>
param(
  [Parameter(Mandatory = $true)][ValidateSet('drivers', 'apps', 'harden', 'automation')][string]$Stage,
  [string]$GatewayIp = '192.168.249.1',
  [string]$User = 'wsbuser',
  [string]$SshPublicKey = ''
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$LogDir = 'C:\ProgramData\WinSandbox\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir "provision-$Stage.log"
function Log([string]$m) { $l = (Get-Date -Format s) + ' ' + $m; Add-Content -Path $Log -Value $l; Write-Host $l }

$media = (Get-Volume | Where-Object { $_.FileSystemLabel -eq 'WSB_SOFTWARE' } | Select-Object -First 1).DriveLetter
if (-not $media) { throw 'software ISO (label WSB_SOFTWARE) is not attached' }
$Sw = "${media}:\software"
$Manifest = Get-Content -Raw "$Sw\manifest.json" | ConvertFrom-Json

function Assert-Installer([string]$name, [string]$publisherRegex) {
  # Every installer must match the SHA-256 recorded (and vendor-verified) on the host.
  $path = Join-Path $Sw $name
  $want = $Manifest.$name.sha256_actual
  $have = (Get-FileHash -Algorithm SHA256 -Path $path).Hash.ToLowerInvariant()
  if ($want -ne $have) { throw "$name hash mismatch: $have != $want" }
  if ($publisherRegex) {
    $sig = Get-AuthenticodeSignature -FilePath $path
    if ($sig.Status -ne 'Valid') { throw "$name signature status $($sig.Status)" }
    if ($sig.SignerCertificate.Subject -notmatch $publisherRegex) { throw "$name unexpected signer $($sig.SignerCertificate.Subject)" }
    Log "verified $name sha256=$have signer=$($sig.SignerCertificate.Subject)"
  } else {
    Log "verified $name sha256=$have (vendor ships it unsigned; hash pinned from vendor digest)"
  }
  return $path
}

function Run([string]$file, [string[]]$argList, [int[]]$ok = @(0, 3010, 1641)) {
  $p = Start-Process -FilePath $file -ArgumentList $argList -Wait -PassThru -NoNewWindow
  if ($ok -notcontains $p.ExitCode) { throw "$file exited with $($p.ExitCode)" }
  Log "ran $(Split-Path -Leaf $file) exit=$($p.ExitCode)"
}

function Msi([string]$path, [string[]]$props = @()) {
  $l = Join-Path $LogDir ((Split-Path -Leaf $path) + '.log')
  Run 'msiexec.exe' (@('/i', "`"$path`"", '/qn', '/norestart', '/l*v', "`"$l`"") + $props)
}

function Set-Reg([string]$key, [string]$name, $value, [string]$type = 'DWord') {
  if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
  New-ItemProperty -Path $key -Name $name -Value $value -PropertyType $type -Force | Out-Null
}

function Set-RegSoft([string]$key, [string]$name, $value, [string]$type = 'DWord') {
  # Cosmetic per-user defaults: some Default-profile keys carry restrictive ACLs on 24H2.
  try { Set-Reg $key $name $value $type } catch { Log "skipped $key\$name : $($_.Exception.Message)" }
}

function Add-MachinePath([string]$dir) {
  $p = [Environment]::GetEnvironmentVariable('Path', 'Machine')
  if (($p -split ';') -notcontains $dir) { [Environment]::SetEnvironmentVariable('Path', "$p;$dir", 'Machine'); Log "PATH += $dir" }
}

function Test-Installed([string]$displayNameRegex) {
  $keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
  return [bool](Get-ItemProperty $keys -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match $displayNameRegex })
}

Log "stage $Stage start (media $media)"

switch ($Stage) {
  'drivers' {
    Set-Reg 'HKLM:\SYSTEM\CurrentControlSet\Control\BitLocker' 'PreventDeviceEncryption' 1
    # Never upload samples to Microsoft automatically: unverified software is analysed here.
    Set-MpPreference -SubmitSamplesConsent 2
    $drv = Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DriverProviderName -match 'Red Hat' }
    foreach ($d in $drv) { Log ("driver '{0}' {1} signed={2} by {3}" -f $d.DeviceName, $d.DriverVersion, $d.IsSigned, $d.Signer) }
    foreach ($w in 'SCSI', 'Ethernet', 'Balloon', 'Serial', 'GPU', 'Input') {
      if (-not ($drv | Where-Object { $_.DeviceName -match $w -and $_.IsSigned })) { throw "VirtIO $w driver missing or unsigned" }
    }
    Get-Service QEMU-GA, BalloonService -ErrorAction SilentlyContinue | ForEach-Object { Log "service $($_.Name) $($_.Status) $($_.StartType)" }
  }

  'apps' {
    if (-not (Test-Installed 'Microsoft Visual C\+\+ 20\d\d.*x64')) {
      Run (Assert-Installer 'vc_redist.x64.exe' 'O=Microsoft Corporation') @('/install', '/quiet', '/norestart')
    } else { Log 'VC++ redistributable present' }

    $wv = Get-ItemProperty 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}' -ErrorAction SilentlyContinue
    if (-not $wv.pv -or $wv.pv -eq '0.0.0.0') {
      Run (Assert-Installer 'webview2-x64.exe' 'O=Microsoft Corporation') @('/silent', '/install')
    } else { Log "WebView2 runtime present ($($wv.pv))" }

    if (-not (Test-Path 'C:\Program Files\7-Zip\7z.exe')) { Msi (Assert-Installer '7zip.msi' $null) } else { Log '7-Zip present' }
    if (-not (Test-Path 'C:\Program Files\Notepad++\notepad++.exe')) { Run (Assert-Installer 'notepadpp.exe' '.') @('/S') } else { Log 'Notepad++ present' }
    if (-not (Test-Path 'C:\Program Files\Google\Chrome\Application\chrome.exe')) { Msi (Assert-Installer 'chrome.msi' 'O=Google LLC') } else { Log 'Chrome present' }
    if (-not (Test-Path 'C:\Program Files\Mozilla Firefox\firefox.exe')) {
      Msi (Assert-Installer 'firefox.msi' 'O=Mozilla Corporation') @('INSTALL_MAINTENANCE_SERVICE=false', 'DESKTOP_SHORTCUT=false', 'TASKBAR_SHORTCUT=false')
    } else { Log 'Firefox present' }
    if (-not (Test-Path 'C:\Program Files\Microsoft VS Code\Code.exe')) {
      Run (Assert-Installer 'vscode.exe' 'O=Microsoft Corporation') @('/VERYSILENT', '/NORESTART', '/SUPPRESSMSGBOXES', '/MERGETASKS=!runcode,addtopath')
    } else { Log 'VS Code present' }
    if (-not (Test-Path 'C:\Program Files\Git\cmd\git.exe')) {
      Run (Assert-Installer 'git.exe' 'CN=Johannes Schindelin') @('/VERYSILENT', '/NORESTART', '/NOCANCEL', '/SP-', '/SUPPRESSMSGBOXES', '/COMPONENTS=gitlfs,assoc,assoc_sh')
    } else { Log 'Git present' }
    $py = Get-ChildItem 'C:\Program Files\Python3*\python.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $py) {
      Run (Assert-Installer 'python.exe' 'O=Python Software Foundation') @('/quiet', 'InstallAllUsers=1', 'PrependPath=1', 'Include_test=0', 'Include_launcher=1', 'Shortcuts=0')
    } else { Log "Python present ($($py.FullName))" }

    $pwshDir = 'C:\Program Files\PowerShell\7'
    if (-not (Test-Path "$pwshDir\pwsh.exe")) {
      $zip = Assert-Installer 'pwsh.zip' $null
      Expand-Archive -Path $zip -DestinationPath $pwshDir -Force
      $s = Get-AuthenticodeSignature "$pwshDir\pwsh.exe"
      if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') { Remove-Item -Recurse -Force $pwshDir; throw 'pwsh.exe signature check failed' }
      Log "PowerShell 7 extracted, signer $($s.SignerCertificate.Subject)"
    } else { Log 'PowerShell 7 present' }
    Add-MachinePath $pwshDir

    $si = 'C:\Tools\Sysinternals'
    if (-not (Test-Path "$si\procexp64.exe")) {
      $zip = Assert-Installer 'SysinternalsSuite.zip' $null
      Expand-Archive -Path $zip -DestinationPath $si -Force
      foreach ($t in 'procexp64.exe', 'Procmon64.exe', 'tcpview64.exe', 'Autoruns64.exe', 'sigcheck64.exe') {
        $s = Get-AuthenticodeSignature "$si\$t"
        if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') { throw "$t signature check failed" }
      }
      Log 'Sysinternals Suite extracted; key tools Microsoft-signed'
    } else { Log 'Sysinternals present' }
    Add-MachinePath $si

    $nb = 'C:\Tools\nekobox'
    if ((Test-Path "$Sw\nekobox.zip") -and -not (Test-Path "$nb\nekobox.exe")) {
      $zip = Assert-Installer 'nekobox.zip' $null
      Expand-Archive -Path $zip -DestinationPath 'C:\Tools' -Force
      Log "NekoBox extracted to $nb (unsigned upstream build; SHA-256 pinned to the GitHub release digest)"
    } else { Log 'NekoBox present or not in media' }

    if (-not (Get-AppxPackage -AllUsers -Name Microsoft.WindowsTerminal -ErrorAction SilentlyContinue)) {
      try {
        $kit = Assert-Installer 'terminal-preinstallkit.zip' $null
        $tmp = 'C:\Windows\Temp\wt-kit'
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
        Expand-Archive -Path $kit -DestinationPath $tmp -Force
        $bundle = Get-ChildItem $tmp -Filter *.msixbundle | Select-Object -First 1
        $lic = Get-ChildItem $tmp -Filter *License*.xml | Select-Object -First 1
        $deps = Get-ChildItem $tmp -Recurse -Include *x64*.appx, *x64*.msix | Select-Object -ExpandProperty FullName
        Add-AppxProvisionedPackage -Online -PackagePath $bundle.FullName -DependencyPackagePath $deps -LicensePath $lic.FullName | Out-Null
        Log 'Windows Terminal provisioned for all users'
      } catch { Log "Windows Terminal install failed (non-fatal): $_" }
    } else { Log 'Windows Terminal present' }
  }

  'harden' {
    # No Microsoft or work accounts: users cannot add or sign in with Microsoft accounts.
    Set-Reg 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' 'NoConnectedUser' 3
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\OneDrive' 'DisableFileSyncNGSC' 1
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\System' 'BlockUserFromShowingAccountDetailsOnSignin' 1
    # Consumer features, suggestions, widgets, web search.
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent' 'DisableWindowsConsumerFeatures' 1
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent' 'DisableConsumerAccountStateContent' 1
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent' 'DisableSoftLanding' 1
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent' 'DisableCloudOptimizedContent' 1
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Dsh' 'AllowNewsAndInterests' 0
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Search' 'AllowCortana' 0
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Search' 'DisableWebSearch' 1
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Search' 'ConnectedSearchUseWeb' 0
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Explorer' 'DisableSearchBoxSuggestions' 1
    # Telemetry at the lowest level Enterprise honours; no feedback prompts; no P2P update sharing.
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection' 'AllowTelemetry' 0
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection' 'DoNotShowFeedbackNotifications' 1
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization' 'DODownloadMode' 0
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\AdvertisingInfo' 'DisabledByGroupPolicy' 1
    # Background apps (Store apps) denied by policy.
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\AppPrivacy' 'LetAppsRunInBackground' 2
    # No Remote Assistance.
    Set-Reg 'HKLM:\SYSTEM\CurrentControlSet\Control\Remote Assistance' 'fAllowToGetHelp' 0
    # Logon screen asks for user name and password (deterministic host-driven sign-in).
    Set-Reg 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' 'DontDisplayLastUserName' 1

    # Edge: no sign-in, sync, startup boost or background mode.
    $e = 'HKLM:\SOFTWARE\Policies\Microsoft\Edge'
    foreach ($kv in @{ BrowserSignin = 0; SyncDisabled = 1; StartupBoostEnabled = 0; BackgroundModeEnabled = 0; HideFirstRunExperience = 1;
        PersonalizationReportingEnabled = 0; ShowRecommendationsEnabled = 0; EdgeShoppingAssistantEnabled = 0; DiagnosticData = 0 }.GetEnumerator()) { Set-Reg $e $kv.Key $kv.Value }
    # Chrome.
    $c = 'HKLM:\SOFTWARE\Policies\Google\Chrome'
    foreach ($kv in @{ BrowserSignin = 0; SyncDisabled = 1; BackgroundModeEnabled = 0; MetricsReportingEnabled = 0; PromotionalTabsEnabled = 0;
        DefaultBrowserSettingEnabled = 0; PasswordManagerEnabled = 0 }.GetEnumerator()) { Set-Reg $c $kv.Key $kv.Value }
    # Firefox.
    $f = 'HKLM:\SOFTWARE\Policies\Mozilla\Firefox'
    foreach ($kv in @{ DisableFirefoxAccounts = 1; DisableTelemetry = 1; DisableFirefoxStudies = 1; DisablePocket = 1; DontCheckDefaultBrowser = 1;
        BackgroundAppUpdate = 0; PasswordManagerEnabled = 0 }.GetEnumerator()) { Set-Reg $f $kv.Key $kv.Value }
    # VS Code machine policies.
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\VSCode' 'TelemetryLevel' 'off' 'String'
    Set-Reg 'HKLM:\SOFTWARE\Policies\Microsoft\VSCode' 'UpdateMode' 'manual' 'String'

    # Performance for a small VM (Microsoft VDI optimisation guidance).
    powercfg.exe /hibernate off | Out-Null
    powercfg.exe /setactive SCHEME_MIN | Out-Null   # High performance: no core parking in a VM
    powercfg.exe /change monitor-timeout-ac 0 | Out-Null
    powercfg.exe /change standby-timeout-ac 0 | Out-Null
    Set-Service -Name SysMain -StartupType Disabled; Stop-Service SysMain -Force -ErrorAction SilentlyContinue
    Set-Service -Name WSearch -StartupType Manual; Stop-Service WSearch -Force -ErrorAction SilentlyContinue
    Log 'SysMain disabled, WSearch manual (indexer starts on demand)'

    # Default user profile: best-performance visual effects, no transparency, no animations, no suggestions.
    $hive = 'HKLM\WSB_DEFAULT'
    reg.exe load $hive 'C:\Users\Default\NTUSER.DAT' | Out-Null
    try {
      $r = 'Registry::HKEY_LOCAL_MACHINE\WSB_DEFAULT'
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects" 'VisualFXSetting' 2
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize" 'EnableTransparency' 0
      Set-RegSoft "$r\Control Panel\Desktop\WindowMetrics" 'MinAnimate' '0' 'String'
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced" 'TaskbarAnimations' 0
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced" 'TaskbarDa' 0
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced" 'ShowTaskViewButton' 0
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced" 'HideFileExt' 0
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\Search" 'SearchboxTaskbarMode' 1
      foreach ($n in 'SilentInstalledAppsEnabled', 'SystemPaneSuggestionsEnabled', 'SubscribedContent-338388Enabled', 'SubscribedContent-338389Enabled', 'SubscribedContent-353694Enabled', 'SoftLandingEnabled') {
        Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager" $n 0
      }
      Set-RegSoft "$r\Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications" 'GlobalUserDisabled' 1
      foreach ($t in 'Process Explorer', 'Process Monitor', 'TCPView', 'Autoruns', 'sigcheck') { Set-RegSoft "$r\Software\Sysinternals\$t" 'EulaAccepted' 1 }
    } finally {
      [gc]::Collect(); Start-Sleep -Milliseconds 500
      reg.exe unload $hive | Out-Null
    }
    Log 'default user profile tuned'
  }

  'automation' {
    # Restricted local user: desktop session, SSH and GUI automation. Password set by the host through QGA.
    if (-not (Get-LocalUser -Name $User -ErrorAction SilentlyContinue)) {
      New-LocalUser -Name $User -NoPassword -FullName 'Sandbox User' -Description 'windows-sandbox automation user' | Out-Null
      Add-LocalGroupMember -Group 'Users' -Member $User
      Log "created standard user $User"
    }
    Set-LocalUser -Name $User -PasswordNeverExpires $true -UserMayChangePassword $false

    # Sandbox exchange folder.
    $sb = 'C:\Sandbox'
    New-Item -ItemType Directory -Force -Path $sb | Out-Null
    icacls.exe $sb /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' "${User}:(OI)(CI)M" | Out-Null

    # Python packages from the offline wheelhouse.
    $py = (Get-ChildItem 'C:\Program Files\Python3*\python.exe' | Select-Object -First 1).FullName
    & $py -m pip install --no-index --find-links "$Sw\wheelhouse" --disable-pip-version-check pywinauto pyautogui pillow psutil 2>&1 | Out-File -Append $Log
    if ($LASTEXITCODE -ne 0) { throw "pip install failed ($LASTEXITCODE)" }
    Log 'python packages installed'

    # GUI worker: inbox writable only by SYSTEM/Administrators, outbox writable by the user.
    $wd = 'C:\ProgramData\WinSandbox'
    foreach ($d in "$wd\gui\inbox", "$wd\gui\outbox") { New-Item -ItemType Directory -Force -Path $d | Out-Null }
    Copy-Item "${media}:\scripts\gui_worker.py" "$wd\gui_worker.py" -Force
    icacls.exe "$wd\gui" /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' "${User}:(OI)(CI)RX" | Out-Null
    icacls.exe "$wd\gui\outbox" /grant:r "${User}:(OI)(CI)M" | Out-Null
    icacls.exe "$wd\gui_worker.py" /inheritance:r /grant:r 'SYSTEM:F' 'Administrators:F' "${User}:RX" | Out-Null
    $pyw = Join-Path (Split-Path $py) 'pythonw.exe'
    $action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$wd\gui_worker.py`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName 'WinSandbox GUI Worker' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Log 'GUI worker task registered'

    # OpenSSH server: inbox capability when reachable, otherwise Microsoft's signed MSI.
    $sshd = Get-Service sshd -ErrorAction SilentlyContinue
    if (-not $sshd) {
      $cap = $null
      try { $cap = Get-WindowsCapability -Online -Name 'OpenSSH.Server*' -ErrorAction Stop } catch { }
      $installed = $false
      if ($cap -and $cap.State -eq 'Installed') { $installed = $true }
      if (-not $installed) {
        Msi (Assert-Installer 'openssh.msi' 'O=Microsoft Corporation') @('ADDLOCAL=Server')
        Log 'OpenSSH server installed from Microsoft Win32-OpenSSH MSI'
      }
    }
    $sshdir = 'C:\ProgramData\ssh'
    New-Item -ItemType Directory -Force -Path "$sshdir\wsb_keys" | Out-Null
    if ($SshPublicKey) {
      $kf = "$sshdir\wsb_keys\$User"
      Set-Content -Path $kf -Value $SshPublicKey -Encoding ascii
      icacls.exe $kf /inheritance:r /grant:r 'SYSTEM:F' 'Administrators:F' | Out-Null
    }
    $cfg = @"
# windows-sandbox: key-only SSH for one restricted user, no forwarding of any kind.
Port 22
ListenAddress 0.0.0.0
AddressFamily inet
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
AuthenticationMethods publickey
AllowUsers $User
AuthorizedKeysFile __PROGRAMDATA__/ssh/wsb_keys/%u
AllowTcpForwarding no
AllowStreamLocalForwarding no
AllowAgentForwarding no
GatewayPorts no
PermitTunnel no
X11Forwarding no
PermitUserEnvironment no
MaxAuthTries 3
LoginGraceTime 30
LogLevel VERBOSE
SyslogFacility LOCAL0
Subsystem sftp sftp-server.exe
"@
    Set-Content -Path "$sshdir\sshd_config" -Value $cfg -Encoding ascii
    Set-Reg 'HKLM:\SOFTWARE\OpenSSH' 'DefaultShell' 'C:\Program Files\PowerShell\7\pwsh.exe' 'String'
    Set-Reg 'HKLM:\SOFTWARE\OpenSSH' 'DefaultShellCommandOption' '-c' 'String'
    Set-Service sshd -StartupType Automatic
    Restart-Service sshd
    # Firewall: SSH from the host gateway only, on every profile.
    Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match 'OpenSSH' -or $_.Name -match 'OpenSSH|sshd' } | Remove-NetFirewallRule
    New-NetFirewallRule -Name 'WSB-SSH-From-Host' -DisplayName 'windows-sandbox SSH from host only' -Direction Inbound -Protocol TCP -LocalPort 22 -RemoteAddress $GatewayIp -Action Allow -Profile Any | Out-Null
    Log 'sshd configured (key-only, host-only firewall rule)'
  }
}
Log "stage $Stage done"
