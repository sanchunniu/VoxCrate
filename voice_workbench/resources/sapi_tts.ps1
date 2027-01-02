param(
    [Parameter(Mandatory = $true)][string]$TextFile,
    [Parameter(Mandatory = $true)][string]$Output,
    [string]$Voice = "",
    [int]$Rate = 0,
    [int]$Volume = 100
)
$ErrorActionPreference = "Stop"
$text = [IO.File]::ReadAllText($TextFile, [Text.Encoding]::UTF8)
if ([string]::IsNullOrWhiteSpace($text)) { throw "Text is empty." }

# Use the native SAPI COM object instead of System.Speech.SelectVoice().
# SelectVoice throws a misleading "no voices installed" error on some Windows
# machines even though the voice tokens are present.  With COM we can pick the
# token by its stable key or by its friendly description, which is far more
# reliable in packaged desktop applications.
$synth = New-Object -ComObject SAPI.SpVoice
$selected = $null
$available = @()
if ($Voice) {
    foreach ($token in $synth.GetVoices()) {
        $description = [string]$token.GetDescription(0)
        $available += $description
        if ($description -eq $Voice -or
            $description.StartsWith($Voice + " - ") -or
            $description.StartsWith($Voice + " (") -or
            [string]$token.Id -eq $Voice) {
            $selected = $token
            break
        }
    }
    if ($null -eq $selected) {
        throw ("Voice not found: {0}. Available: {1}" -f $Voice, ($available -join "; "))
    }
    $synth.Voice = $selected
}

$synth.Rate = [Math]::Max(-10, [Math]::Min(10, $Rate))
$synth.Volume = [Math]::Max(0, [Math]::Min(100, $Volume))
$stream = $null
try {
    $stream = New-Object -ComObject SAPI.SpFileStream
    $format = New-Object -ComObject SAPI.SpAudioFormat
    $format.Type = 22  # SAFT22kHz16BitMono
    $stream.Format = $format
    $stream.Open($Output, 3, $false)  # SSFMCreateForWrite
    $synth.AudioOutputStream = $stream
    $null = $synth.Speak($text)
}
finally {
    if ($null -ne $stream) {
        try { $stream.Close() } catch { }
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($stream)
    }
    try { $synth.AudioOutputStream = $null } catch { }
    [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($synth)
}
