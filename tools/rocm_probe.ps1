# PowerShell 7 with the built-in System.Speech desktop synthesizer.
param([Parameter(Mandatory)][string]$Destination, [Parameter(Mandatory)][string]$Phrase)
$ErrorActionPreference = "Stop"
if (Test-Path -LiteralPath $Destination) { throw "Probe already exists" }
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voice.SelectVoice("Microsoft Huihui Desktop")
    $format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,16,1)
    $voice.SetOutputToWaveFile($Destination, $format)
    $voice.Speak($Phrase)
    $voice.SetOutputToNull()
} finally {
    $voice.Dispose()
}
