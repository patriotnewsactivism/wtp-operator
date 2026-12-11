"""Opt-in, local Windows speech recognition for a few fixed studio cues."""
from __future__ import annotations

import base64
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import wave

CUES = (
    "what is on program",
    "preview hank solo",
    "preview marcus",
    "restore previous preview",
)

def selected_microphone(name: str):
    """Resolve one named Windows WASAPI input, never silently fall back."""
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError("WTP Operator needs sounddevice for a dedicated microphone.") from exc
    matches = [
        (i, d) for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"] > 0
        and sd.query_hostapis(d["hostapi"])["name"] == "Windows WASAPI"
        and d["name"].casefold() == name.casefold()
    ]
    if len(matches) != 1:
        raise RuntimeError(f"WTP Operator cannot find this microphone: {name}")
    return matches[0]


def _capture_wave(name: str, seconds: float = 4.5) -> bytes:
    import sounddevice as sd
    index, device = selected_microphone(name)
    rate = int(device["default_samplerate"])
    try:
        with sd.RawInputStream(device=index, samplerate=rate, channels=1, dtype="int16") as stream:
            audio, overflow = stream.read(int(rate * seconds))
    except sd.PortAudioError as exc:
        raise RuntimeError(f"WTP Operator could not open {name}.") from exc
    if overflow:
        raise RuntimeError("The microphone dropped samples. Try again.")
    buffer = BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(audio)
    return buffer.getvalue()


def listen_once() -> str:
    """Listen once when requested, using the dedicated mic if configured."""
    name = os.environ.get("WTP_OPERATOR_MIC", "").strip()
    return _recognize(_capture_wave(name) if name else None)


def _recognize(wav: bytes | None) -> str:
    """Recognize one allowlisted cue locally without retaining the audio."""
    if sys.platform != "win32":
        raise RuntimeError("Local voice input is available only on Windows.")
    phrases = ", ".join(f"'{cue}'" for cue in CUES)
    script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$recognizers = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
$voice = $recognizers | Where-Object {$_.Culture.Name -eq 'en-US'} | Select-Object -First 1
if (!$voice) { throw 'No English (US) Windows speech recognizer is installed.' }
$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine($voice)
try {
    $choices = New-Object System.Speech.Recognition.Choices
    $choices.Add([string[]]@(PHRASES))
    $builder = New-Object System.Speech.Recognition.GrammarBuilder
    $builder.Culture = $voice.Culture
    $builder.Append($choices)
    $r.LoadGrammar((New-Object System.Speech.Recognition.Grammar($builder)))
    $r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(4)
    $r.BabbleTimeout = [TimeSpan]::FromSeconds(2)
    if (USE_WAVE) {
        $audio = [Convert]::FromBase64String([Console]::In.ReadToEnd())
        $waveStream = [IO.MemoryStream]::new($audio)
        $r.SetInputToWaveStream($waveStream)
    } else {
        $r.SetInputToDefaultAudioDevice()
    }
    $result = $r.Recognize([TimeSpan]::FromSeconds(5))
    if ($result -and $result.Confidence -ge 0.65) {
        [Console]::WriteLine($result.Text)
    }
} finally {
    $r.Dispose()
    if ($waveStream) { $waveStream.Dispose() }
}
""".replace("PHRASES", phrases).replace("USE_WAVE", "$true" if wav is not None else "$false")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    input_data = base64.b64encode(wav).decode("ascii") if wav is not None else ""
    proc = subprocess.run(
        [str(powershell), "-NoProfile", "-NoLogo", "-NonInteractive", "-EncodedCommand", encoded],
        input=input_data, capture_output=True, text=True, timeout=14, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode:
        raise RuntimeError("Windows couldn't open the default microphone.")
    cue = proc.stdout.strip().lower()
    return cue if cue in CUES else ""
