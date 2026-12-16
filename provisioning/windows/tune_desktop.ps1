# Desktop responsiveness for a VM without a GPU, run as the signed-in user
# (winvm exec --desktop). Turns off animations, transparency and shadows and uses
# a plain background, so the CPU renderer and SPICE have less to draw. Keeps
# font smoothing (ClearType) on. Touches only this user's HKCU; no security setting.
$ErrorActionPreference = 'Stop'
function Set-Val($path, $name, $value, $type = 'DWord') {
  if (-not (Test-Path $path)) { New-Item -Path $path -Force | Out-Null }
  New-ItemProperty -Path $path -Name $name -Value $value -PropertyType $type -Force | Out-Null
}
$adv = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced'
Set-Val 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\VisualEffects' 'VisualFXSetting' 3
# "Adjust for best performance" mask, then font smoothing back on.
Set-Val 'HKCU:\Control Panel\Desktop' 'UserPreferencesMask' ([byte[]](0x90,0x12,0x03,0x80,0x10,0x00,0x00,0x00)) 'Binary'
Set-Val 'HKCU:\Control Panel\Desktop' 'FontSmoothing' '2' 'String'
Set-Val 'HKCU:\Control Panel\Desktop' 'DragFullWindows' '0' 'String'
Set-Val 'HKCU:\Control Panel\Desktop' 'MenuShowDelay' '0' 'String'
Set-Val 'HKCU:\Control Panel\Desktop\WindowMetrics' 'MinAnimate' '0' 'String'
Set-Val $adv 'TaskbarAnimations' 0
Set-Val $adv 'ListviewAlphaSelect' 0
Set-Val $adv 'ListviewShadow' 0
Set-Val 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize' 'EnableTransparency' 0
Set-Val 'HKCU:\Software\Microsoft\Windows\DWM' 'EnableAeroPeek' 0
Set-Val 'HKCU:\Software\Microsoft\Windows\DWM' 'AlwaysHibernateThumbnails' 0
# Plain dark background instead of the picture wallpaper.
Set-Val 'HKCU:\Control Panel\Desktop' 'WallPaper' '' 'String'
Set-Val 'HKCU:\Control Panel\Colors' 'Background' '24 32 40' 'String'
Set-Val 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Wallpapers' 'BackgroundType' 1
# Apply what can be applied without signing out.
Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool SystemParametersInfo(uint a, uint b, string c, uint d);'
[W.U]::SystemParametersInfo(0x0014, 0, '', 3) | Out-Null   # SPI_SETDESKWALLPAPER: none
& rundll32.exe user32.dll,UpdatePerUserSystemParameters 1, True
"desktop tuned for $env:USERNAME (full effect after the next sign-in)"
