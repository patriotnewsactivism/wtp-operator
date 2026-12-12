"""Opt-in, local Windows speech recognition for a few fixed studio cues."""
from __future__ import annotations

import base64
from collections import deque
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
import wave

CUES = (
    "what is on program",
    "preview hank solo",
    "preview marcus",
    "restore previous preview",
)
DESKTOP_WAKE = re.compile(r"^(?:(?:hey|ok|okay) )?(?:atlas(?: desk)?|wtp operator|w t p operator)(?: |$)")
SLEEP_CUES = {"sleep", "go to sleep", "sleep now"}


class DesktopVoiceSession:
    """Accept requests only after a name cue and while the voice turn is open."""

    def __init__(self) -> None:
        self.until = 0.0

    def active(self, now: float) -> bool:
        return now < self.until

    def accept(self, transcript: str, now: float) -> str | None:
        from wtp_operator.browser.desktop import news_query

        words = " ".join(re.findall(r"\w+", transcript.casefold()))
        wake = DESKTOP_WAKE.match(words)
        if wake:
            words = words[wake.end():].strip()
        elif not self.active(now):
            return None

        if words in SLEEP_CUES:
            self.until = 0.0
            return None
        if wake or news_query(words):
            self.until = now + 30
            return words or None
        return None

    def reply_finished(self, now: float) -> None:
        if self.until:
            self.until = now + 30


def speak_feedback(text: str) -> None:
    """Speak fixed desktop feedback through the installed Windows voice."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        win32com.client.Dispatch("SAPI.SpVoice").Speak(text, 16)
    finally:
        pythoncom.CoUninitialize()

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


def listen_once(*, desktop: bool = False) -> str:
    """Listen once when requested, using the dedicated mic if configured."""
    name = os.environ.get("WTP_OPERATOR_MIC", "").strip()
    seconds = 12 if desktop else 4.5
    if desktop and name:
        wav = _capture_desktop_speech(name, seconds)
        return _recognize(wav, desktop=True) if wav else ""
    return _recognize(_capture_wave(name, seconds) if name else None, desktop=desktop)


def _capture_desktop_speech(name: str, seconds: float) -> bytes:
    """Wait for speech, then use a pause to end the capture window."""
    import sounddevice as sd

    index, device = selected_microphone(name)
    rate = int(device["default_samplerate"])
    chunk_size = rate // 10
    pre_roll: deque[bytes] = deque(maxlen=4)
    spoken: list[bytes] = []
    quiet = 0
    try:
        with sd.RawInputStream(device=index, samplerate=rate, channels=1, dtype="int16") as stream:
            for _ in range(int(seconds * 10)):
                block, overflow = stream.read(chunk_size)
                if overflow:
                    raise RuntimeError("The microphone dropped samples. Try again.")
                audio = bytes(block)
                samples = memoryview(audio).cast("h")
                level = sum(abs(sample) for sample in samples) / len(samples)
                if not spoken:
                    pre_roll.append(audio)
                    if level >= 180:
                        spoken.extend(pre_roll)
                else:
                    spoken.append(audio)
                    quiet = quiet + 1 if level < 180 else 0
                    if quiet == 9:
                        break
    except sd.PortAudioError as exc:
        raise RuntimeError(f"WTP Operator could not open {name}.") from exc
    if not spoken:
        return b""
    buffer = BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(b"".join(spoken))
    return buffer.getvalue()


def _recognize(wav: bytes | None, *, desktop: bool = False) -> str:
    """Recognize one allowlisted cue locally without retaining the audio."""
    if sys.platform != "win32":
        raise RuntimeError("Local voice input is available only on Windows.")
    cues = CUES
    if desktop:
        from wtp_operator.browser.desktop import NEWS_CUE
        cues = (
            NEWS_CUE, "atlas", "hey atlas", "atlas desk", "wtp operator", *SLEEP_CUES,
            f"atlas {NEWS_CUE}", f"hey atlas {NEWS_CUE}", f"wtp operator {NEWS_CUE}",
        )
    phrases = ", ".join(f"'{cue}'" for cue in cues)
    script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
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
    if (DESKTOP_MODE) {
        try { $r.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new()) } catch [InvalidOperationException] {}
        $r.EndSilenceTimeout = [TimeSpan]::FromSeconds(1)
        $r.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromSeconds(1.4)
    }
    $r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(4)
    $r.BabbleTimeout = if (DESKTOP_MODE) { [TimeSpan]::Zero } else { [TimeSpan]::FromSeconds(2) }
    if (USE_WAVE) {
        $audio = [Convert]::FromBase64String([Console]::In.ReadToEnd())
        $waveStream = [IO.MemoryStream]::new($audio)
        $r.SetInputToWaveStream($waveStream)
    } else {
        $r.SetInputToDefaultAudioDevice()
    }
    $result = $r.Recognize([TimeSpan]::FromSeconds(RECOGNITION_SECONDS))
    if ($result -and $result.Confidence -ge 0.65) {
        [Console]::WriteLine($result.Text)
    }
} finally {
    $r.Dispose()
    if ($waveStream) { $waveStream.Dispose() }
}
""".replace("PHRASES", phrases).replace("USE_WAVE", "$true" if wav is not None else "$false")
    script = script.replace("DESKTOP_MODE", "$true" if desktop else "$false")
    script = script.replace("RECOGNITION_SECONDS", "12" if desktop else "5")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    input_data = base64.b64encode(wav).decode("ascii") if wav is not None else ""
    proc = subprocess.run(
        [str(powershell), "-NoProfile", "-NoLogo", "-NonInteractive", "-EncodedCommand", encoded],
        input=input_data, capture_output=True, encoding="utf-8", timeout=24 if desktop else 14,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode:
        raise RuntimeError("Windows Speech Recognition could not process the audio.")
    transcript = proc.stdout.strip()
    if desktop:
        return transcript
    cue = transcript.lower()
    return cue if cue in cues else ""
