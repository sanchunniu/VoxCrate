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
$Rate = [Math]::Max(-10, [Math]::Min(10, $Rate))
$Volume = [Math]::Max(0, [Math]::Min(100, $Volume))
if (Test-Path -LiteralPath $Output) { Remove-Item -LiteralPath $Output -Force }
$errors = @()

# Method 1: the managed System.Speech wrapper.  It is in-process, fast and
# does not depend on COM activation, which can fail in some packaged apps.
try {
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        if ($Voice) {
            $installed = @($synth.GetInstalledVoices() | Where-Object { $_.Enabled } |
                ForEach-Object { $_.VoiceInfo.Name })
            $match = $installed | Where-Object {
                $_ -eq $Voice -or $_.StartsWith($Voice + " - ") -or $_.StartsWith($Voice + " (")
            } | Select-Object -First 1
            if ($match) { $synth.SelectVoice([string]$match) }
        }
        $synth.Rate = $Rate
        $synth.Volume = $Volume
        $synth.SetOutputToWaveFile($Output)
        $synth.Speak($text)
        $synth.SetOutputToNull()
    }
    finally {
        $synth.Dispose()
    }
    if ((Test-Path -LiteralPath $Output) -and ((Get-Item -LiteralPath $Output).Length -gt 44)) {
        exit 0
    }
    throw "System.Speech did not produce an audio file."
}
catch {
    $errors += ("System.Speech: " + $_.Exception.Message)
    if (Test-Path -LiteralPath $Output) { Remove-Item -LiteralPath $Output -Force }
}

# Method 2: native SAPI COM.  Select the token by its stable key or friendly
# description; this avoids System.Speech.SelectVoice() in unusual setups.
try {
    $synth = New-Object -ComObject SAPI.SpVoice
    if ($Voice) {
        $selected = $null
        $available = @()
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
    $synth.Rate = $Rate
    $synth.Volume = $Volume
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
    if ((Test-Path -LiteralPath $Output) -and ((Get-Item -LiteralPath $Output).Length -gt 44)) {
        exit 0
    }
    throw "SAPI COM did not produce an audio file."
}
catch {
    $errors += ("SAPI COM: " + $_.Exception.Message)
    throw ($errors -join " | ")
}
