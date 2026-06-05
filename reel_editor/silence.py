from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import re

from .config import SilenceConfig
from .media import require_tool
from .errors import ExternalToolError
import subprocess


@dataclass(frozen=True)
class TimeRange:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass(frozen=True)
class CutPlan:
    source: Path
    duration: float
    detected_silences: list[TimeRange]
    cuts: list[TimeRange]
    keeps: list[TimeRange]
    config: SilenceConfig

    @property
    def output_duration(self) -> float:
        return sum(item.duration for item in self.keeps)

    def to_json_dict(self, output_file: Path) -> dict[str, object]:
        return {
            "source": str(self.source),
            "duration": self.duration,
            "output_duration": self.output_duration,
            "detected_silences": [_range_dict(r) for r in self.detected_silences],
            "cuts": [_range_dict(r) for r in self.cuts],
            "keeps": [_range_dict(r) for r in self.keeps],
            "config": asdict(self.config),
            "output_file": str(output_file),
        }


def detect_silences(video_path: Path, config: SilenceConfig) -> list[TimeRange]:
    ffmpeg = require_tool("ffmpeg")
    duration_seconds = config.min_duration_ms / 1000
    args = [
        ffmpeg,
        "-hide_banner",
        "-i",
        str(video_path),
        "-af",
        f"silencedetect=n={config.threshold_db}dB:d={duration_seconds}",
        "-f",
        "null",
        "-",
    ]
    completed = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if completed.returncode not in (0, 1):
        raise ExternalToolError(completed.stderr or "ffmpeg silencedetect failed")
    return _parse_silencedetect(completed.stderr)


def build_cut_plan(
    video_path: Path,
    *,
    duration: float,
    detected_silences: list[TimeRange],
    config: SilenceConfig,
) -> CutPlan:
    min_duration = config.min_duration_ms / 1000
    pad_before = config.padding_before_ms / 1000
    pad_after = config.padding_after_ms / 1000
    keep_start = config.keep_start_ms / 1000
    keep_end_boundary = max(0.0, duration - config.keep_end_ms / 1000)

    cuts: list[TimeRange] = []
    for silence in detected_silences:
        if silence.duration < min_duration:
            continue
        start = max(keep_start, silence.start + pad_before)
        end = min(keep_end_boundary, silence.end - pad_after)
        if end > start:
            cuts.append(TimeRange(start=start, end=end))

    keeps = invert_ranges(cuts, duration)
    return CutPlan(
        source=video_path,
        duration=duration,
        detected_silences=detected_silences,
        cuts=cuts,
        keeps=keeps,
        config=config,
    )


def invert_ranges(cuts: list[TimeRange], duration: float) -> list[TimeRange]:
    if not cuts:
        return [TimeRange(0.0, duration)]
    merged = merge_ranges(cuts)
    keeps: list[TimeRange] = []
    cursor = 0.0
    for cut in merged:
        if cut.start > cursor:
            keeps.append(TimeRange(cursor, cut.start))
        cursor = max(cursor, cut.end)
    if cursor < duration:
        keeps.append(TimeRange(cursor, duration))
    return [item for item in keeps if item.duration > 0.01]


def output_timeline(plan: CutPlan) -> list[TimeRange]:
    if plan.output_duration <= 0:
        return []
    return [TimeRange(0.0, plan.output_duration)]


def merge_ranges(ranges: list[TimeRange]) -> list[TimeRange]:
    if not ranges:
        return []
    ordered = sorted(ranges, key=lambda item: item.start)
    merged = [ordered[0]]
    for item in ordered[1:]:
        last = merged[-1]
        if item.start <= last.end:
            merged[-1] = TimeRange(last.start, max(last.end, item.end))
        else:
            merged.append(item)
    return merged


def _parse_silencedetect(stderr: str) -> list[TimeRange]:
    starts: list[float] = []
    ranges: list[TimeRange] = []
    start_pattern = re.compile(r"silence_start:\s*([0-9.]+)")
    end_pattern = re.compile(r"silence_end:\s*([0-9.]+)")
    for line in stderr.splitlines():
        start_match = start_pattern.search(line)
        if start_match:
            starts.append(float(start_match.group(1)))
            continue
        end_match = end_pattern.search(line)
        if end_match and starts:
            ranges.append(TimeRange(start=starts.pop(0), end=float(end_match.group(1))))
    return ranges


def _range_dict(value: TimeRange) -> dict[str, float]:
    return {"start": round(value.start, 3), "end": round(value.end, 3), "duration": round(value.duration, 3)}
