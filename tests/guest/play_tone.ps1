# Writes a 3 s, 880 Hz sine WAV (16-bit mono 44.1 kHz, amplitude 0.25) and plays it.
$path = Join-Path $env:TEMP 'wsb-tone.wav'
$rate = 44100; $secs = 3; $n = $rate * $secs
$ms = New-Object IO.MemoryStream; $bw = New-Object IO.BinaryWriter($ms)
$bw.Write([Text.Encoding]::ASCII.GetBytes('RIFF')); $bw.Write([int](36 + $n * 2))
$bw.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt ')); $bw.Write([int]16); $bw.Write([int16]1); $bw.Write([int16]1)
$bw.Write([int]$rate); $bw.Write([int]($rate * 2)); $bw.Write([int16]2); $bw.Write([int16]16)
$bw.Write([Text.Encoding]::ASCII.GetBytes('data')); $bw.Write([int]($n * 2))
for ($i = 0; $i -lt $n; $i++) { $bw.Write([int16](8000 * [math]::Sin(2 * [math]::PI * 880 * $i / $rate))) }
$bw.Flush(); [IO.File]::WriteAllBytes($path, $ms.ToArray())
$p = New-Object Media.SoundPlayer $path; $p.PlaySync()
"played $path"
