"""Optional offline transcription of a downloaded conference MP3."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory


def transcribe(mp3: Path) -> None:
    mp3 = mp3.absolute()
    target = mp3.with_suffix(".txt")
    try:
        if target.exists() or target.is_symlink():
            print(f"Kept existing transcript at {target}")
            return
        whisper = shutil.which("whisper")
        ffmpeg = shutil.which("ffmpeg")
        model = Path.home() / ".cache" / "whisper" / "base.pt"
        if not (whisper and ffmpeg and model.is_file()):
            print("Skipped transcription. Local Whisper, ffmpeg or base.pt is missing.")
            return

        # A checkpoint path keeps Whisper out of its model downloader.
        with TemporaryDirectory(dir=mp3.parent) as work:
            env = {
                "PATH": os.pathsep.join([os.path.dirname(ffmpeg), os.path.dirname(whisper), os.defpath]),
                "HOME": work,
                "TMPDIR": work,
                "LANG": "en_US.UTF-8",
                "HF_HUB_OFFLINE": "1",
            }
            subprocess.run(
                [whisper, str(mp3), "--model", str(model), "--output_format", "txt",
                 "--output_dir", work, "--verbose", "False", "--fp16", "False"],
                cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, check=True, timeout=7200,
            )
            draft = Path(work) / target.name
            if not draft.stat().st_size:
                print("Whisper returned an empty transcript. The MP3 is still available.")
                return
            draft.chmod(0o600)
            # Publish only a complete transcript and never replace a concurrent write.
            os.link(draft, target)
        print(f"Saved transcript to {target}")
    except FileExistsError:
        print(f"Kept existing transcript at {target}")
    except (OSError, subprocess.SubprocessError):
        print("Local transcription failed. The MP3 is still available.")
