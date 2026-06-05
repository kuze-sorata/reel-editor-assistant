from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import shutil
import subprocess

from .errors import ExternalToolError


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    width: int | None
    height: int | None


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        path = _find_winget_ffmpeg_tool(name)
    if path is None:
        raise ExternalToolError(
            f"Required command '{name}' was not found on PATH. Install ffmpeg/ffprobe "
            "and retry from the activated .venv shell."
        )
    return path


def run_command(args: list[str], *, capture: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            check=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
        )
    except FileNotFoundError as exc:
        raise ExternalToolError(f"Command not found: {args[0]}") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr or exc.stdout or str(exc)
        raise ExternalToolError(f"Command failed: {' '.join(args)}\n{detail}") from exc


def probe_media(path: Path) -> MediaInfo:
    ffprobe = require_tool("ffprobe")
    completed = run_command(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    data = json.loads(completed.stdout)
    duration = float(data["format"]["duration"])
    video_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    width = int(video_stream["width"]) if "width" in video_stream else None
    height = int(video_stream["height"]) if "height" in video_stream else None
    return MediaInfo(duration=duration, width=width, height=height)


def extract_wav_audio(
    source: Path,
    output: Path,
    *,
    sample_rate_hertz: int,
    channels: int,
    start_seconds: float | None = None,
    duration_seconds: float | None = None,
) -> None:
    ffmpeg = require_tool("ffmpeg")
    output.parent.mkdir(parents=True, exist_ok=True)
    args = [ffmpeg, "-y"]
    if start_seconds is not None:
        args.extend(["-ss", f"{start_seconds:.3f}"])
    args.extend(["-i", str(source)])
    if duration_seconds is not None:
        args.extend(["-t", f"{duration_seconds:.3f}"])
    args.extend(
        [
            "-vn",
            "-ac",
            str(channels),
            "-ar",
            str(sample_rate_hertz),
            "-c:a",
            "pcm_s16le",
            str(output),
        ]
    )
    run_command(args)


def _find_winget_ffmpeg_tool(name: str) -> str | None:
    if name not in {"ffmpeg", "ffprobe"}:
        return None
    root = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    try:
        if not root.exists():
            return None
        matches = sorted(root.glob(f"Gyan.FFmpeg_*/*/bin/{name}.exe"), reverse=True)
    except OSError:
        return None
    return str(matches[0]) if matches else None
