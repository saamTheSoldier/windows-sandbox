# Records 6 s from the default Windows microphone with winmm (MCI) to C:\Sandbox\mic-test.wav.
Add-Type -Namespace W -Name Mci -MemberDefinition '[DllImport("winmm.dll", CharSet=CharSet.Unicode)] public static extern int mciSendString(string cmd, System.Text.StringBuilder ret, int len, System.IntPtr cb);'
function M($c) { $r = [W.Mci]::mciSendString($c, $null, 0, [IntPtr]::Zero); if ($r -ne 0) { throw "MCI error $r on: $c" } }
$out = 'C:\Sandbox\mic-test.wav'
Remove-Item $out -ErrorAction SilentlyContinue
M 'open new type waveaudio alias rec'
# All format fields together, or waveaudio rejects the set (MCI error 282).
try { M 'set rec bitspersample 16 channels 1 samplespersec 44100 bytespersec 88200 alignment 2' } catch { 'using the default format' }
M 'record rec'
Start-Sleep -Seconds 6
M 'stop rec'
M "save rec `"$out`""
M 'close rec'
"saved $out $((Get-Item $out).Length) bytes"
