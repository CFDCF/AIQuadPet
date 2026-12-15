# Synthesize SSML/text to WAV with Windows OneCore voices (offline, WinRT).
# Usage: powershell -File tts.ps1 -List
#        powershell -File tts.ps1 -SsmlFile in.xml -Out out.wav
param([switch]$List, [string]$SsmlFile, [string]$Out)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
if ($List) {
    [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | ForEach-Object { "$($_.DisplayName) | $($_.Language) | $($_.Gender)" }
    exit 0
}
$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
$ssml = [IO.File]::ReadAllText($SsmlFile, [Text.Encoding]::UTF8)
$stream = Await ($synth.SynthesizeSsmlToStreamAsync($ssml)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
$src = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
$dst = [IO.File]::Create($Out)
$src.CopyTo($dst); $dst.Close(); $src.Close()
