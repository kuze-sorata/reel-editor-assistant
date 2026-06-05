from __future__ import annotations

from pathlib import Path
import subprocess

from .config import SubtitleStyle
from .errors import ExternalToolError
from .media import require_tool
from .silence import CutPlan


def render_cut_video(source: Path, output: Path, plan: CutPlan) -> None:
    ffmpeg = require_tool("ffmpeg")
    output.parent.mkdir(parents=True, exist_ok=True)
    if len(plan.keeps) == 1 and abs(plan.keeps[0].start) < 0.001 and abs(plan.keeps[0].end - plan.duration) < 0.001:
        args = _base_encode_args(ffmpeg, source, output)
    else:
        args = _trim_concat_args(ffmpeg, source, output, plan)
    _run_ffmpeg(args)


def burn_subtitles(source: Path, srt_path: Path, output: Path, style: SubtitleStyle) -> None:
    ffmpeg = require_tool("ffmpeg")
    source = source.resolve()
    srt_path = srt_path.resolve()
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    force_style = ",".join(
        [
            f"FontName={style.font}",
            f"FontSize={style.font_size}",
            f"PrimaryColour={style.primary_color}",
            f"OutlineColour={style.outline_color}",
            f"Outline={style.outline}",
            f"Alignment={style.alignment}",
            f"MarginV={style.margin_v}",
        ]
    )
    subtitle_filter = f"subtitles=filename='{_ffmpeg_filter_value(srt_path.name)}':force_style='{force_style}'"
    args = [
        ffmpeg,
        "-y",
        "-i",
        str(source),
        "-vf",
        subtitle_filter,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(output),
    ]
    _run_ffmpeg(args, cwd=srt_path.parent)


def copy_subtitle_track(source: Path, srt_path: Path, output: Path) -> None:
    ffmpeg = require_tool("ffmpeg")
    source = source.resolve()
    srt_path = srt_path.resolve()
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    args = [
        ffmpeg,
        "-y",
        "-i",
        str(source),
        "-i",
        str(srt_path),
        "-map",
        "0",
        "-map",
        "1",
        "-c",
        "copy",
        "-c:s",
        "mov_text",
        "-movflags",
        "+faststart",
        str(output),
    ]
    _run_ffmpeg(args)


def _base_encode_args(ffmpeg: str, source: Path, output: Path) -> list[str]:
    return [
        ffmpeg,
        "-y",
        "-i",
        str(source),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(output),
    ]


def _trim_concat_args(ffmpeg: str, source: Path, output: Path, plan: CutPlan) -> list[str]:
    parts: list[str] = []
    for index, keep in enumerate(plan.keeps):
        parts.append(
            f"[0:v]trim=start={keep.start:.3f}:end={keep.end:.3f},setpts=PTS-STARTPTS[v{index}]"
        )
        parts.append(
            f"[0:a]atrim=start={keep.start:.3f}:end={keep.end:.3f},asetpts=PTS-STARTPTS[a{index}]"
        )
    inputs = "".join(f"[v{i}][a{i}]" for i in range(len(plan.keeps)))
    parts.append(f"{inputs}concat=n={len(plan.keeps)}:v=1:a=1[v][a]")
    return [
        ffmpeg,
        "-y",
        "-i",
        str(source),
        "-filter_complex",
        ";".join(parts),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(output),
    ]


def _run_ffmpeg(args: list[str], *, cwd: Path | None = None) -> None:
    completed = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd)
    if completed.returncode != 0:
        raise ExternalToolError(completed.stderr or "ffmpeg failed")


def _ffmpeg_filter_value(value: str) -> str:
    return value.replace("\\", "/").replace("'", "\\'")
