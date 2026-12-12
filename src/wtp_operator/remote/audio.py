"""Stream the studio computer's own sound to the phone.

Windows only. The paired agent opens the default speakers as a PortAudio
loopback input (sounddevice 0.5.5+ ships a PortAudio build that exposes WASAPI
loopback devices), downmixes it to 16 kHz mono and hands small PCM chunks to the
live session. Nothing is written to disk.
"""
from __future__ import annotations

import array
import asyncio
import contextlib
import sys

from wtp_operator.remote.live_protocol import AUDIO_RATE

BLOCK = 1024  # frames per PortAudio callback


class SystemAudio:
    """A small queue of 16 kHz mono PCM, filled from the speaker loopback."""

    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=32)
        self.stream = None
        self.rate = AUDIO_RATE
        self.channels = 1
        self.step = 1

    def start(self) -> None:
        if self.stream is not None:
            return
        if sys.platform != "win32":
            raise RuntimeError("Studio audio needs the Windows agent.")
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError("Install sounddevice on this computer for studio audio.") from exc
        device, settings = _loopback_device(sd)
        rate = int(device["default_samplerate"] or 48000)
        available = (
            device["max_input_channels"] if settings is None
            else device["max_output_channels"]
        )
        self.channels = min(2, max(1, int(available)))
        self.step = max(1, round(rate / AUDIO_RATE))
        self.stream = sd.RawInputStream(
            samplerate=rate,
            channels=self.channels,
            dtype="int16",
            blocksize=BLOCK,
            device=device["index"],
            extra_settings=settings,
            callback=self._callback,
        )
        self.stream.start()

    def _callback(self, indata, frames, time_info, status) -> None:
        pcm = _mono(bytes(indata), self.channels, self.step)
        if not pcm:
            return
        try:
            self.loop.call_soon_threadsafe(self._push, pcm)
        except RuntimeError:  # the session closed while the stream was stopping
            pass

    def _push(self, pcm: bytes) -> None:
        if self.queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.queue.get_nowait()
        self.queue.put_nowait(pcm)

    async def read(self) -> bytes:
        return await self.queue.get()

    def stop(self) -> None:
        if self.stream is None:
            return
        with contextlib.suppress(Exception):
            self.stream.stop()
        with contextlib.suppress(Exception):
            self.stream.close()
        self.stream = None


def _mono(data: bytes, channels: int, step: int) -> bytes:
    """Mix any channel layout down to one channel and drop to ~16 kHz."""
    samples = array.array("h")
    samples.frombytes(data)
    if channels > 1:
        count = len(samples) // channels
        samples = array.array("h", (
            sum(samples[index * channels:(index + 1) * channels]) // channels
            for index in range(count)
        ))
    if step > 1:
        count = len(samples) // step
        samples = array.array("h", (
            sum(samples[index * step:(index + 1) * step]) // step
            for index in range(count)
        ))
    return samples.tobytes()


def _loopback_device(sd) -> tuple[dict, object | None]:
    """The default speakers as a recordable input, and any settings it needs.

    PortAudio usually lists a matching "[Loopback]" input device; a few builds
    only expose loopback through WasapiSettings, so that is the fallback.
    """
    devices = [dict(device) for device in sd.query_devices()]
    loopback = [
        device for device in devices
        if device["max_input_channels"] > 0 and "loopback" in device["name"].lower()
    ]
    try:
        speakers = devices[int(sd.default.device[1])]
    except (TypeError, ValueError, IndexError):
        speakers = None
    if loopback:
        name = speakers["name"].lower() if speakers else ""
        for device in loopback:
            if name and name in device["name"].lower():
                return device, None
        return loopback[0], None
    try:
        settings = sd.WasapiSettings(loopback=True)
    except (AttributeError, TypeError) as exc:
        raise RuntimeError(
            "Windows exposes no loopback input. Use Windows 10 2004 or newer "
            "with sounddevice 0.5.5 or newer."
        ) from exc
    if speakers is None:
        raise RuntimeError("Windows did not report a default speaker to record.")
    return speakers, settings
