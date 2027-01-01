param(
    [Parameter(Mandatory = $true)][string]$TextFile,
    [Parameter(Mandatory = $true)][string]$Output,
    [string]$Voice = "",
    [int]$Rate = 0,
    [int]$Volume = 100
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$text = [IO.File]::ReadAllText($TextFile, [Text.Encoding]::UTF8)
if ([string]::IsNullOrWhiteSpace($text)) { throw "Text is empty." }
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    if ($Voice) { $synth.SelectVoice($Voice) }
    $synth.Rate = $Rate
    $synth.Volume = $Volume
    $synth.SetOutputToWaveFile($Output)
    $synth.Speak($text)
}
finally {
    $synth.Dispose()
}
