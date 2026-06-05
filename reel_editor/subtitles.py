from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import json
import os
import re
import textwrap
import urllib.request

from .config import SubtitleStyle, TranslationConfig
from .errors import ReelEditorError
from .silence import TimeRange
from .transcribe import SpeechSegment, WordTiming


@dataclass(frozen=True)
class SubtitleCue:
    index: int
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class SubtitlePlanItem:
    index: int
    start: float
    end: float
    en_text: str
    ja_text: str
    source_segment_indexes: list[int]


@dataclass(frozen=True)
class SubtitlePlan:
    cues: list[SubtitleCue]
    items: list[SubtitlePlanItem]

    def to_json_dict(self) -> dict[str, object]:
        return {
            "cues": [asdict(cue) for cue in self.cues],
            "items": [asdict(item) for item in self.items],
        }


@dataclass(frozen=True)
class SubtitleTimingProfile:
    min_duration: float
    hold_after_speech: float
    max_duration: float
    min_gap: float
    align_words_to_line_lengths: bool = False


@dataclass(frozen=True)
class SubtitleValidationIssue:
    severity: str
    cue_index: int | None
    message: str


ENGLISH_TIMING = SubtitleTimingProfile(
    min_duration=1.8,
    hold_after_speech=0.8,
    max_duration=4.0,
    min_gap=0.12,
)

JAPANESE_TIMING = SubtitleTimingProfile(
    min_duration=0.45,
    hold_after_speech=0.08,
    max_duration=2.2,
    min_gap=0.05,
    align_words_to_line_lengths=True,
)


def generate_english_lines(transcript_ja: str, config: TranslationConfig) -> list[str]:
    provider = config.provider
    if provider in {"manual", "codex"}:
        return []
    if provider == "auto":
        provider = "openai" if os.environ.get("OPENAI_API_KEY") else "offline"
    if provider == "openai":
        return _generate_with_openai(transcript_ja, config)
    if provider == "offline":
        return _offline_placeholder_lines(transcript_ja)
    raise ReelEditorError(f"Unknown translation provider: {config.provider}")


def build_cues(lines: list[str], keeps: list[TimeRange]) -> list[SubtitleCue]:
    if not lines or not keeps:
        return []
    total_duration = sum(item.duration for item in keeps)
    cue_duration = min(3.0, max(1.5, total_duration / max(len(lines), 1)))
    cues: list[SubtitleCue] = []
    keep_index = 0
    cursor = keeps[0].start
    for line in lines:
        while keep_index < len(keeps) and cursor >= keeps[keep_index].end:
            keep_index += 1
            if keep_index < len(keeps):
                cursor = keeps[keep_index].start
        if keep_index >= len(keeps):
            break
        end = min(cursor + cue_duration, keeps[keep_index].end)
        if end - cursor < 0.4:
            cursor = keeps[keep_index].end
            continue
        cues.append(SubtitleCue(len(cues) + 1, cursor, end, line))
        cursor = end
    return cues


def build_subtitle_plan(
    lines: list[str],
    speech_segments: list[SpeechSegment],
    fallback_ranges: list[TimeRange],
    timing: SubtitleTimingProfile = ENGLISH_TIMING,
) -> SubtitlePlan:
    if not lines:
        return SubtitlePlan(cues=[], items=[])
    if not speech_segments:
        cues = build_cues(lines, fallback_ranges)
        items = [
            SubtitlePlanItem(
                index=cue.index,
                start=cue.start,
                end=cue.end,
                en_text=cue.text,
                ja_text="",
                source_segment_indexes=[],
            )
            for cue in cues
        ]
        return SubtitlePlan(cues=cues, items=items)

    groups = _group_speech_segments(speech_segments, len(lines))
    cues: list[SubtitleCue] = []
    items: list[SubtitlePlanItem] = []
    for index, line in enumerate(lines, start=1):
        if index - 1 >= len(groups):
            break
        group = groups[index - 1]
        start = group[0][1].start
        speech_end = group[-1][1].end
        next_start = groups[index][0][1].start if index < len(groups) else None
        end = _readable_subtitle_end(start=start, speech_end=speech_end, next_start=next_start, timing=timing)
        cue = SubtitleCue(index=index, start=start, end=end, text=line)
        cues.append(cue)
        items.append(
            SubtitlePlanItem(
                index=index,
                start=start,
                end=end,
                en_text=line,
                ja_text="".join(segment.text for _, segment in group),
                source_segment_indexes=[segment_index for segment_index, _ in group],
            )
        )
    return SubtitlePlan(cues=cues, items=items)


def build_subtitle_plan_from_timings(
    lines: list[str],
    speech_segments: list[SpeechSegment],
    words: list[WordTiming],
    fallback_ranges: list[TimeRange],
    timing: SubtitleTimingProfile = ENGLISH_TIMING,
) -> SubtitlePlan:
    if words and len(speech_segments) < len(lines):
        return _build_subtitle_plan_from_words(lines, words, timing)
    return build_subtitle_plan(lines, speech_segments, fallback_ranges, timing)


def build_japanese_draft_plan_from_words(
    words: list[WordTiming],
    *,
    max_chars: int = 10,
    max_duration: float = 1.8,
    max_gap: float = 0.45,
    timing: SubtitleTimingProfile = JAPANESE_TIMING,
) -> SubtitlePlan:
    groups = _group_words_for_japanese_draft(
        words,
        max_chars=max_chars,
        max_duration=max_duration,
        max_gap=max_gap,
    )
    cues: list[SubtitleCue] = []
    items: list[SubtitlePlanItem] = []
    for index, group in enumerate(groups, start=1):
        start = group[0][1].start
        speech_end = group[-1][1].end
        next_start = groups[index][0][1].start if index < len(groups) else None
        end = _readable_subtitle_end(start=start, speech_end=speech_end, next_start=next_start, timing=timing)
        text = "".join(word.word for _, word in group)
        cues.append(SubtitleCue(index=index, start=start, end=end, text=text))
        items.append(
            SubtitlePlanItem(
                index=index,
                start=start,
                end=end,
                en_text="",
                ja_text=text,
                source_segment_indexes=[word_index for word_index, _ in group],
            )
        )
    return SubtitlePlan(cues=cues, items=items)


def load_speech_segments(path: Path | None) -> list[SpeechSegment]:
    if path is None or not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    segments = data.get("speech_segments", [])
    if not isinstance(segments, list):
        return []
    result: list[SpeechSegment] = []
    for item in segments:
        if not isinstance(item, dict):
            continue
        result.append(
            SpeechSegment(
                start=float(item.get("start", 0.0)),
                end=float(item.get("end", 0.0)),
                text=str(item.get("text", "")),
            )
        )
    return result


def load_word_timings(path: Path | None) -> list[WordTiming]:
    if path is None or not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    words = data.get("words", [])
    if not isinstance(words, list):
        return []
    result: list[WordTiming] = []
    for item in words:
        if not isinstance(item, dict):
            continue
        result.append(
            WordTiming(
                word=str(item.get("word", "")),
                start=float(item.get("start", 0.0)),
                end=float(item.get("end", 0.0)),
            )
        )
    return result


def write_subtitle_plan(path: Path, plan: SubtitlePlan) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan.to_json_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def write_srt(path: Path, cues: list[SubtitleCue], style: SubtitleStyle) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    chunks: list[str] = []
    for cue in cues:
        wrapped = _wrap_subtitle(cue.text, style)
        chunks.append(
            f"{cue.index}\n{_srt_time(cue.start)} --> {_srt_time(cue.end)}\n{wrapped}\n"
        )
    path.write_text("\n".join(chunks), encoding="utf-8")


def read_srt(path: Path) -> list[SubtitleCue]:
    text = path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip())
    cues: list[SubtitleCue] = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        time_line_index = 1 if re.fullmatch(r"\d+", lines[0]) else 0
        if time_line_index >= len(lines) or "-->" not in lines[time_line_index]:
            continue
        start_text, end_text = [part.strip().split()[0] for part in lines[time_line_index].split("-->", 1)]
        cue_text = "\n".join(lines[time_line_index + 1 :]).strip()
        cues.append(
            SubtitleCue(
                index=len(cues) + 1,
                start=_parse_srt_time(start_text),
                end=_parse_srt_time(end_text),
                text=cue_text,
            )
        )
    return cues


def build_plan_from_existing_cues(cues: list[SubtitleCue]) -> SubtitlePlan:
    normalized_cues = [
        SubtitleCue(index=index, start=cue.start, end=cue.end, text=cue.text)
        for index, cue in enumerate(cues, start=1)
    ]
    items = [
        SubtitlePlanItem(
            index=cue.index,
            start=cue.start,
            end=cue.end,
            en_text="",
            ja_text=cue.text,
            source_segment_indexes=[],
        )
        for cue in normalized_cues
    ]
    return SubtitlePlan(cues=normalized_cues, items=items)


def build_plan_from_srt_times_and_text(timed_cues: list[SubtitleCue], lines: list[str]) -> SubtitlePlan:
    cues: list[SubtitleCue] = []
    items: list[SubtitlePlanItem] = []
    for index, cue in enumerate(timed_cues, start=1):
        text = lines[index - 1] if index - 1 < len(lines) else cue.text
        cues.append(SubtitleCue(index=index, start=cue.start, end=cue.end, text=text))
        items.append(
            SubtitlePlanItem(
                index=index,
                start=cue.start,
                end=cue.end,
                en_text="",
                ja_text=text,
                source_segment_indexes=[],
            )
        )
    return SubtitlePlan(cues=cues, items=items)


def validate_srt_cues(
    cues: list[SubtitleCue],
    style: SubtitleStyle,
    *,
    min_duration: float = 1.2,
    max_duration: float = 5.5,
) -> list[SubtitleValidationIssue]:
    issues: list[SubtitleValidationIssue] = []
    if not cues:
        return [SubtitleValidationIssue("error", None, "SRT has no cues.")]

    for previous, current in zip(cues, cues[1:]):
        if previous.end > current.start:
            issues.append(
                SubtitleValidationIssue(
                    "error",
                    current.index,
                    f"Cue overlaps previous cue by {previous.end - current.start:.3f}s.",
                )
            )

    for cue in cues:
        duration = cue.end - cue.start
        if cue.end <= cue.start:
            issues.append(SubtitleValidationIssue("error", cue.index, "Cue end is not after start."))
        elif duration < min_duration:
            issues.append(
                SubtitleValidationIssue("warning", cue.index, f"Cue is short for English reading: {duration:.2f}s.")
            )
        elif duration > max_duration:
            issues.append(
                SubtitleValidationIssue("warning", cue.index, f"Cue stays on screen a long time: {duration:.2f}s.")
            )

        lines = cue.text.splitlines() or [cue.text]
        if len(lines) > style.max_lines:
            issues.append(
                SubtitleValidationIssue(
                    "warning",
                    cue.index,
                    f"Cue has {len(lines)} lines; configured maximum is {style.max_lines}.",
                )
            )
        for line in lines:
            if len(line) > style.max_chars_per_line:
                issues.append(
                    SubtitleValidationIssue(
                        "warning",
                        cue.index,
                        f"Line has {len(line)} chars; configured maximum is {style.max_chars_per_line}: {line}",
                    )
                )
    return issues


def read_subtitle_text(path: Path) -> list[str]:
    lines: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    return lines


def prepare_subtitle_lines(lines: list[str], *, profile: str) -> list[str]:
    if profile != "ja":
        return lines
    prepared: list[str] = []
    for line in lines:
        prepared.extend(_split_japanese_line(line))
    return prepared


def write_subtitle_text(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def write_review_markdown(path: Path, *, transcript_ja: str, english_lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    english = "\n".join(f"{index}. {line}" for index, line in enumerate(english_lines, start=1))
    content = f"""# Subtitle Review

## Japanese Transcript

{transcript_ja or "(empty)"}

## English Subtitle Lines

{english or "(empty)"}
"""
    path.write_text(content, encoding="utf-8")


def _generate_with_openai(transcript_ja: str, config: TranslationConfig) -> list[str]:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise ReelEditorError("OPENAI_API_KEY is required for OpenAI subtitle generation.")
    prompt = (
        "Create short, casual English subtitles for an Instagram reel from this Japanese transcript. "
        "Return only a JSON object with a 'lines' array of strings. Each string should be 3 to 8 English words, natural, "
        "and not a literal long translation.\n\n"
        f"Japanese transcript:\n{transcript_ja}"
    )
    payload = {
        "model": config.model,
        "input": prompt,
        "text": {"format": {"type": "json_object"}},
    }
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))
    except OSError as exc:
        raise ReelEditorError(f"OpenAI subtitle generation failed: {exc}") from exc
    text = _extract_response_text(data)
    parsed = json.loads(text)
    if isinstance(parsed, dict):
        parsed = parsed.get("lines", [])
    if not isinstance(parsed, list):
        raise ReelEditorError("OpenAI response did not contain a subtitle line array.")
    return [str(item).strip() for item in parsed if str(item).strip()]


def _extract_response_text(data: dict[str, object]) -> str:
    direct = data.get("output_text")
    if isinstance(direct, str):
        return direct
    for output in data.get("output", []):  # type: ignore[union-attr]
        if not isinstance(output, dict):
            continue
        for content in output.get("content", []):
            if isinstance(content, dict) and isinstance(content.get("text"), str):
                return content["text"]
    raise ReelEditorError("OpenAI response did not include output text.")


def _offline_placeholder_lines(transcript_ja: str) -> list[str]:
    compact = " ".join(transcript_ja.split())
    if not compact:
        return []
    chunks = textwrap.wrap(compact, width=26)
    return [f"TODO translate: {chunk}" for chunk in chunks[:12]]


def _group_speech_segments(
    speech_segments: list[SpeechSegment],
    target_count: int,
) -> list[list[tuple[int, SpeechSegment]]]:
    indexed = list(enumerate(speech_segments))
    if target_count <= 0:
        return []
    if target_count >= len(indexed):
        return [[item] for item in indexed]

    total_duration = sum(max(0.01, segment.end - segment.start) for _, segment in indexed)
    target_duration = total_duration / target_count
    groups: list[list[tuple[int, SpeechSegment]]] = []
    current: list[tuple[int, SpeechSegment]] = []
    current_duration = 0.0
    remaining_groups = target_count
    for item in indexed:
        _, segment = item
        remaining_segments = len(indexed) - item[0]
        if current and current_duration >= target_duration and remaining_segments >= remaining_groups:
            groups.append(current)
            current = []
            current_duration = 0.0
            remaining_groups -= 1
        current.append(item)
        current_duration += max(0.01, segment.end - segment.start)
    if current:
        groups.append(current)

    while len(groups) > target_count:
        groups[-2].extend(groups[-1])
        groups.pop()
    return groups


def _build_subtitle_plan_from_words(
    lines: list[str],
    words: list[WordTiming],
    timing: SubtitleTimingProfile,
) -> SubtitlePlan:
    if timing.align_words_to_line_lengths:
        groups = _group_words_by_line_lengths(words, lines)
    else:
        groups = _group_words(words, len(lines))
    cues: list[SubtitleCue] = []
    items: list[SubtitlePlanItem] = []
    for index, line in enumerate(lines, start=1):
        if index - 1 >= len(groups):
            break
        group = groups[index - 1]
        start = group[0][1].start
        speech_end = group[-1][1].end
        next_start = groups[index][0][1].start if index < len(groups) else None
        end = _readable_subtitle_end(start=start, speech_end=speech_end, next_start=next_start, timing=timing)
        cue = SubtitleCue(index=index, start=start, end=end, text=line)
        cues.append(cue)
        items.append(
            SubtitlePlanItem(
                index=index,
                start=start,
                end=end,
                en_text=line,
                ja_text="".join(word.word for _, word in group),
                source_segment_indexes=[word_index for word_index, _ in group],
            )
        )
    return SubtitlePlan(cues=cues, items=items)


def _group_words(words: list[WordTiming], target_count: int) -> list[list[tuple[int, WordTiming]]]:
    indexed = list(enumerate(words))
    if target_count <= 0:
        return []
    if target_count >= len(indexed):
        return [[item] for item in indexed]

    total_chars = sum(max(1, len(word.word)) for _, word in indexed)
    target_chars = total_chars / target_count
    groups: list[list[tuple[int, WordTiming]]] = []
    current: list[tuple[int, WordTiming]] = []
    current_chars = 0
    remaining_groups = target_count
    for position, item in enumerate(indexed):
        _, word = item
        remaining_words = len(indexed) - position
        if current and current_chars >= target_chars and remaining_words >= remaining_groups:
            groups.append(current)
            current = []
            current_chars = 0
            remaining_groups -= 1
        current.append(item)
        current_chars += max(1, len(word.word))
    if current:
        groups.append(current)

    while len(groups) > target_count:
        groups[-2].extend(groups[-1])
        groups.pop()
    return groups


def _group_words_for_japanese_draft(
    words: list[WordTiming],
    *,
    max_chars: int,
    max_duration: float,
    max_gap: float,
) -> list[list[tuple[int, WordTiming]]]:
    indexed = list(enumerate(words))
    if not indexed:
        return []

    groups: list[list[tuple[int, WordTiming]]] = []
    current: list[tuple[int, WordTiming]] = []
    current_chars = 0
    for item in indexed:
        _, word = item
        if current:
            previous = current[-1][1]
            elapsed = word.end - current[0][1].start
            if (
                word.start - previous.end > max_gap
                or elapsed > max_duration
                or current_chars >= max_chars * 0.8
            ):
                groups.append(current)
                current = []
                current_chars = 0

        current.append(item)
        current_chars += max(1, len(word.word))
        if current_chars >= max_chars or _looks_like_sentence_end(word.word):
            groups.append(current)
            current = []
            current_chars = 0

    if current:
        groups.append(current)
    return groups


def _group_words_by_line_lengths(
    words: list[WordTiming],
    lines: list[str],
) -> list[list[tuple[int, WordTiming]]]:
    indexed = list(enumerate(words))
    if not lines:
        return []
    if len(lines) >= len(indexed):
        return [[item] for item in indexed]

    groups: list[list[tuple[int, WordTiming]]] = []
    word_position = 0

    for line_index, line in enumerate(lines):
        target_chars = max(1, _subtitle_line_weight(line))
        remaining_groups = len(lines) - line_index - 1
        group: list[tuple[int, WordTiming]] = []
        group_chars = 0

        while word_position < len(indexed):
            remaining_words = len(indexed) - word_position
            if remaining_words <= remaining_groups:
                break

            item = indexed[word_position]
            word_chars = max(1, len(item[1].word))
            if group and group_chars < target_chars:
                before_gap = target_chars - group_chars
                after_gap = abs(target_chars - (group_chars + word_chars))
                if before_gap <= after_gap and remaining_words > remaining_groups + 1:
                    break

            group.append(item)
            group_chars += word_chars
            word_position += 1

            if group_chars >= target_chars:
                break

        if group:
            groups.append(group)

    if word_position < len(indexed):
        groups[-1].extend(indexed[word_position:])

    while len(groups) > len(lines):
        groups[-2].extend(groups[-1])
        groups.pop()
    return groups


def _readable_subtitle_end(
    *,
    start: float,
    speech_end: float,
    next_start: float | None,
    timing: SubtitleTimingProfile,
) -> float:
    desired_end = max(speech_end + timing.hold_after_speech, start + timing.min_duration)
    if speech_end - start <= timing.max_duration:
        desired_end = min(desired_end, start + timing.max_duration)
    if next_start is not None and desired_end > next_start - timing.min_gap:
        desired_end = next_start - timing.min_gap
    hard_min_duration = 0.12 if timing.align_words_to_line_lengths else 0.4
    return round(max(start + hard_min_duration, desired_end), 3)


def _subtitle_line_weight(line: str) -> int:
    ignored = set(" 、。！？!?.,，．")
    return sum(1 for char in line if char not in ignored)


def _split_japanese_line(line: str, *, max_chars: int = 16) -> list[str]:
    if len(line) <= max_chars:
        return [line]

    chunks: list[str] = []
    current = ""
    for char in line:
        current += char
        if char in "、。！？!?" or len(current) >= max_chars:
            chunks.append(current.strip())
            current = ""
    if current.strip():
        chunks.append(current.strip())

    result: list[str] = []
    for chunk in chunks:
        if len(chunk) <= max_chars:
            result.append(chunk)
            continue
        result.extend(textwrap.wrap(chunk, width=max_chars))
    return [chunk for chunk in result if chunk]


def _wrap_subtitle(text: str, style: SubtitleStyle) -> str:
    explicit_lines = [line.strip() for line in text.splitlines() if line.strip()]
    if explicit_lines and len(explicit_lines) <= style.max_lines and all(
        len(line) <= style.max_chars_per_line for line in explicit_lines
    ):
        return "\n".join(explicit_lines)

    wrapped = textwrap.wrap(" ".join(text.split()), width=style.max_chars_per_line)
    if len(wrapped) <= style.max_lines:
        return "\n".join(wrapped)
    return "\n".join(_rebalance_wrapped_lines(" ".join(text.split()), style.max_lines))


def _rebalance_wrapped_lines(text: str, max_lines: int) -> list[str]:
    words = text.split()
    if max_lines <= 1 or len(words) <= 1:
        return [text]

    total_chars = sum(len(word) for word in words) + max(0, len(words) - 1)
    target_chars = max(1, total_chars // max_lines)
    lines: list[str] = []
    current: list[str] = []
    current_chars = 0

    for word in words:
        remaining_lines = max_lines - len(lines) - 1
        remaining_words = len(words) - (sum(len(line.split()) for line in lines) + len(current))
        next_chars = len(word) if not current else current_chars + 1 + len(word)
        if current and next_chars > target_chars and remaining_lines > 0 and remaining_words > remaining_lines:
            lines.append(" ".join(current))
            current = [word]
            current_chars = len(word)
        else:
            current.append(word)
            current_chars = next_chars

    if current:
        lines.append(" ".join(current))
    if len(lines) <= max_lines:
        return lines

    return lines[: max_lines - 1] + [" ".join(lines[max_lines - 1 :])]


def _srt_time(seconds: float) -> str:
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def _parse_srt_time(value: str) -> float:
    match = re.fullmatch(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})", value)
    if not match:
        raise ReelEditorError(f"Invalid SRT time: {value}")
    hours, minutes, seconds, millis = [int(part) for part in match.groups()]
    return round(hours * 3600 + minutes * 60 + seconds + millis / 1000, 3)


def _looks_like_sentence_end(text: str) -> bool:
    return bool(text) and text[-1] in "\u3001\u3002\uff01\uff1f!?"
