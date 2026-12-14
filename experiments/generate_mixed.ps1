# PowerShell on Windows with System.Speech. Create a fresh, local reference set.
param([Parameter(Mandatory)][string]$OutputDir)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$target = New-Item -ItemType Directory -Path $OutputDir
$lines = Get-Content -LiteralPath "$PSScriptRoot\mixed.txt" -Encoding UTF8
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voice.SelectVoice("Microsoft Huihui Desktop")
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,16,1)
    $i = 0
    foreach ($line in $lines) {
        $i++
        $voice.SetOutputToWaveFile((Join-Path $target.FullName "$i.wav"), $format)
        $voice.Speak($line)
        $voice.SetOutputToNull()
    }
} finally {
    $voice.Dispose()
}
