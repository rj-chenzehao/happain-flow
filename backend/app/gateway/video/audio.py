import asyncio
import hashlib
import json
import math
import os
import shutil
from pathlib import Path

RATE = 22050
HOP = 256
MAX_BYTES = 50 * 1024 * 1024
EXTENSIONS = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}


async def command(*args, timeout=120, cwd=None, merge_stderr=False):
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT if merge_stderr else asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(timeout):
            stdout, stderr = await process.communicate()
    except BaseException:
        if process.returncode is None:
            process.kill()
            await process.communicate()
        raise
    if process.returncode:
        raise RuntimeError((stderr or stdout)[-4000:].decode(errors="replace"))
    return stdout


def binary(name):
    return os.getenv(f"HAPPAIN_VIDEO_{name.upper()}") or shutil.which(name) or name


def analyze_pcm(raw):
    import numpy as np

    samples = np.frombuffer(raw, dtype="<f4")
    if len(samples) < RATE or not np.isfinite(samples).all():
        raise ValueError("video_audio_invalid")
    size = 1024
    frames = np.lib.stride_tricks.sliding_window_view(samples, size)[::HOP]
    spectrum = np.abs(np.fft.rfft(frames * np.hanning(size), axis=1))
    flux = np.maximum(0, np.diff(np.log1p(spectrum), axis=0, prepend=0)).mean(axis=1)
    low = np.maximum(0, np.diff(np.log1p(spectrum[:, :12]), axis=0, prepend=0)).mean(axis=1)
    ac = np.fft.irfft(abs(np.fft.rfft(flux - flux.mean(), n=2 * len(flux))) ** 2)[: len(flux)]
    start, stop = round(60 * RATE / HOP / 180), round(60 * RATE / HOP / 65)
    period = int(np.argmax(ac[start : stop + 1])) + start
    confidence = float(np.clip(ac[period] / max(float(ac[0]), 1e-10), 0, 1))
    if float(np.max(flux)) < 1e-7:
        return {
            "duration": len(samples) / RATE,
            "bpm": None,
            "beats": [],
            "accents": [],
            "confidence": 0,
        }
    phase = max(range(period), key=lambda offset: float(flux[offset::period].sum()))
    grid = list(range(phase, len(flux), period))
    strength = flux + low
    times = []
    levels = []
    for center in grid:
        radius = max(1, period // 6)
        left, right = max(0, center - radius), min(len(flux), center + radius + 1)
        peak = left + int(np.argmax(strength[left:right]))
        times.append(round((peak * HOP + size // 2) / RATE, 4))
        levels.append(float(strength[peak]))
    accent_threshold = float(np.percentile(levels, 75))
    return {
        "duration": len(samples) / RATE,
        "bpm": round(60 * RATE / HOP / period, 2),
        "beats": times,
        "accents": [time for time, level in zip(times, levels, strict=True) if level >= accent_threshold],
        "confidence": round(confidence, 3),
    }


async def analyze(source):
    metadata = await command(
        binary("ffprobe"),
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(source),
    )
    duration = float(json.loads(metadata)["format"]["duration"])
    if not math.isfinite(duration) or not 1 <= duration <= 600:
        raise ValueError("video_audio_duration_invalid")
    pcm = await command(
        binary("ffmpeg"),
        "-v",
        "error",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(RATE),
        "-f",
        "f32le",
        "pipe:1",
    )
    return await asyncio.to_thread(analyze_pcm, pcm)


def timeline(analysis, seconds):
    duration = analysis["duration"]
    beats = analysis["beats"]
    usable = [beat for beat in beats if 0 <= beat <= duration - 0.05]
    start, end = (usable[0], usable[-1]) if duration < seconds and len(usable) > 2 and analysis["confidence"] >= 0.25 else (0, duration)
    loop = end - start
    if loop < 0.5:
        start, end, loop = 0, duration, duration
    repeats = math.ceil(seconds / loop)
    return {
        **analysis,
        "start": start,
        "segment_seconds": loop,
        "repeats": repeats,
        **{key: [round(time - start + i * loop, 4) for i in range(repeats) for time in analysis[key] if start <= time < end and time - start + i * loop < seconds] for key in ("beats", "accents")},
    }


async def prepare_audio(source: Path, output: Path, timing, seconds):
    segment = output.with_name("segment.wav")
    await command(
        binary("ffmpeg"),
        "-v",
        "error",
        "-y",
        "-ss",
        str(timing["start"]),
        "-i",
        str(source),
        "-vn",
        "-t",
        str(timing["segment_seconds"]),
        "-ar",
        "48000",
        "-ac",
        "2",
        str(segment),
    )
    try:
        await command(
            binary("ffmpeg"),
            "-v",
            "error",
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            str(segment),
            "-t",
            str(seconds),
            "-af",
            f"afade=t=out:st={seconds - 1}:d=1",
            str(output),
        )
    finally:
        await asyncio.to_thread(segment.unlink, missing_ok=True)


def digest(data):
    return hashlib.sha256(data).hexdigest()
