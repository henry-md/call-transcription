"""Best-effort grouping of Whisper segments from a mixed phone recording."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


UNKNOWN = "Unknown speaker"


def label(mp3: Path, segments: list[dict]) -> list[str]:
    """Use Whisper's NumPy installation even when the bridge Python lacks it."""
    if not segments:
        return []
    try:
        python = Path(sys.executable)
        whisper = shutil.which("whisper")
        if whisper:
            with open(whisper, "rb") as script:
                first = script.readline(512).strip()
            if first.startswith(b"#!/"):
                interpreter = Path(os.fsdecode(first[2:]))
                if interpreter.name.startswith("python"):
                    python = interpreter
        spans = [(s["start"], s["end"]) for s in segments]
        result = subprocess.run(
            [python, "-IB", __file__, mp3], input=json.dumps(spans).encode(),
            env={"PATH": os.environ.get("PATH", os.defpath)},
            capture_output=True, check=True, timeout=600,
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        # Speaker guesses are optional. Keep the transcript on any analysis failure.
        return [UNKNOWN] * len(segments)


def _voice(audio):
    """Estimate median pitch and relative energy in 16 telephone bands."""
    import numpy as np

    if len(audio) < 320:
        return None
    # 40 ms frames at 8 kHz, with a 20 ms hop. Ignore quiet frames.
    frames = np.lib.stride_tricks.sliding_window_view(audio, 320)[::160].astype(float)
    frames -= frames.mean(axis=1, keepdims=True)
    power = abs(np.fft.rfft(frames, n=640)) ** 2
    corr = np.fft.irfft(power)
    strong = corr[:, 0] > max(320 * 10**2, corr[:, 0].max() * 0.01)
    bands = power[strong, 20:276].reshape(-1, 16, 16).sum(axis=2)
    # Ringback and join tones can also have stable pitches. Require a
    # few frames with energy spread over more than two frequency bands.
    spread = (bands > 0.05 * bands.max(axis=1, keepdims=True)).sum(axis=1)
    if (spread > 2).sum() < 6:
        return None
    # A strong autocorrelation peak at lags of 23 to 107 samples
    # suggests voiced speech with a fundamental of about 75 to 350 Hz.
    peaks = corr[strong, 23:108] / corr[strong, :1]
    voiced = peaks[peaks.max(axis=1) > 0.4]
    if len(voiced) < 6:
        return None
    pitch = 8000 / np.median(voiced.argmax(axis=1) + 23)
    profile = np.log(bands + 1).mean(axis=0)
    return np.r_[3 * np.log2(pitch), (profile - profile.mean()) / 4]


def _clusters(features):
    """Try two groups. Keep one if the voices sound too similar."""
    import numpy as np

    x = np.array(features)
    # Seed two-means along the direction where the features vary most.
    centered = x - x.mean(axis=0)
    axis = np.linalg.svd(centered, full_matrices=False)[2][0]
    groups = (centered @ axis) > 0
    for _ in range(12):
        if groups.all() or not groups.any():
            return [1] * len(x)
        centers = np.array([x[~groups].mean(axis=0), x[groups].mean(axis=0)])
        distances = np.linalg.norm(x[:, None] - centers, axis=2)
        updated = distances[:, 1] < distances[:, 0]
        if np.array_equal(groups, updated):
            break
        groups = updated
    # Reject weak or isolated splits. A short reply can sound quite
    # different from a longer statement by the same person.
    separation = np.linalg.norm(centers[1] - centers[0])
    if (separation < max(1.35, 2 * distances.min(axis=1).mean())
            or (len(x) >= 4 and min(groups.sum(), (~groups).sum()) < 2)):
        return [1] * len(x)
    return [1 if g == groups[0] else 2 for g in groups]


def _analyze(mp3, spans):
    import numpy as np

    pcm = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", mp3, "-ac", "1",
         "-ar", "8000", "-f", "s16le", "-"], timeout=300,
    )
    audio = np.frombuffer(pcm, dtype="<i2")
    voices = {}
    for i, (start, end) in enumerate(spans):
        feature = _voice(audio[round(start * 8000):round(end * 8000)])
        if feature is not None:
            voices[i] = feature
    result = [UNKNOWN] * len(spans)
    if voices:
        for i, number in zip(voices, _clusters(list(voices.values()))):
            result[i] = f"Speaker {number}"
    return result


if __name__ == "__main__":
    print(json.dumps(_analyze(sys.argv[1], json.load(sys.stdin))))
