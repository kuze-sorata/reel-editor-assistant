from __future__ import annotations

from pathlib import Path

from .silence import CutPlan
from .subtitles import SubtitleCue


def write_report(
    path: Path,
    *,
    source: Path,
    cut_output: Path,
    subtitled_output: Path,
    transcript: str,
    cues: list[SubtitleCue],
    plan: CutPlan,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    shortened = sum(cut.duration for cut in plan.cuts)
    preview = transcript[:220] + ("..." if len(transcript) > 220 else "")
    content = f"""# Processing Report

- Source: `{source}`
- Cut video: `{cut_output}`
- English subtitled video: `{subtitled_output}`
- Original duration: {plan.duration:.2f}s
- Processed duration: {plan.output_duration:.2f}s
- Shortened duration: {shortened:.2f}s
- Cut ranges: {len(plan.cuts)}
- English subtitle cues: {len(cues)}
- Speech-to-Text billable audio estimate: {plan.output_duration:.2f}s

## Japanese Transcript Preview

{preview or "(empty)"}
"""
    path.write_text(content, encoding="utf-8")
