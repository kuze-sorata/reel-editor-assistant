from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .config import load_config
from .errors import ReelEditorError
from .media import probe_media
from .render import burn_subtitles, copy_subtitle_track, render_cut_video
from .report import write_report
from .silence import TimeRange, build_cut_plan, detect_silences, output_timeline
from .subtitles import (
    ENGLISH_TIMING,
    JAPANESE_TIMING,
    build_japanese_draft_plan_from_words,
    build_cues,
    build_plan_from_existing_cues,
    build_plan_from_srt_times_and_text,
    build_subtitle_plan,
    build_subtitle_plan_from_timings,
    generate_english_lines,
    load_speech_segments,
    load_word_timings,
    prepare_subtitle_lines,
    read_srt,
    read_subtitle_text,
    validate_srt_cues,
    write_review_markdown,
    write_subtitle_plan,
    write_srt,
    write_subtitle_text,
)
from .transcribe import transcribe
from .transcribe import TranscriptionResult


VIDEO_EXTENSIONS = {".mov", ".mp4", ".m4v"}
VALIDATION_DURATIONS = {"ja": (0.4, 2.5), "en": (1.2, 5.5)}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "process":
            return process_command(args)
        if args.command == "make-ja-draft-srt":
            return make_ja_draft_srt_command(args)
        if args.command == "make-srt":
            return make_srt_command(args)
        if args.command == "validate-srt":
            return validate_srt_command(args)
        if args.command == "burn-subtitles":
            return burn_subtitles_command(args)
        parser.print_help()
        return 0
    except ReelEditorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reel-editor")
    parser.add_argument("--config", type=Path, help="Path to TOML config file.")
    subparsers = parser.add_subparsers(dest="command")
    process = subparsers.add_parser("process", help="Process one video file or a directory of clips.")
    process.add_argument("input", type=Path, help="Input .mov/.mp4 file or directory.")
    process.add_argument("--output-dir", type=Path, help="Override output directory.")
    process.add_argument("--transcript-file", type=Path, help="Use an existing Japanese transcript text file.")
    process.add_argument("--english-subtitles-file", type=Path, help="Use existing English subtitle lines text.")
    process.add_argument("--no-cut", action="store_true", help="Skip automatic silence cuts and keep the original video timing.")
    process.add_argument("--transcript-only", action="store_true", help="Stop after preparing the working video and Japanese transcript output.")
    process.add_argument("--skip-subtitled-video", action="store_true", help="Only render the cut video and text files.")
    process.add_argument("--dry-run", action="store_true", help="Probe and plan without rendering videos.")
    process.add_argument("--overwrite", action="store_true", help="Allow replacing existing transcript and subtitle files.")
    make_srt = subparsers.add_parser("make-srt", help="Create an SRT file from edited subtitle text.")
    make_srt.add_argument("subtitles_txt", type=Path, help="Subtitle text file, one cue or phrase per line.")
    make_srt.add_argument("--video", type=Path, help="Video whose duration should receive the cues. Required for timing inference.")
    make_srt.add_argument("--transcript-json", type=Path, help="Structured Japanese transcript JSON with speech segments.")
    make_srt.add_argument("--timed-srt", type=Path, help="Reuse timings from an existing SRT and replace only cue text.")
    make_srt.add_argument("--output", type=Path, help="Output .srt path. Defaults beside the txt file.")
    make_srt.add_argument("--plan-output", type=Path, help="Output subtitle plan JSON path.")
    make_srt.add_argument(
        "--timing-profile",
        choices=["auto", "ja", "en"],
        default="auto",
        help="Subtitle timing behavior. auto uses Japanese timing for subtitles_ja.txt and English timing otherwise.",
    )

    validate_srt = subparsers.add_parser("validate-srt", help="Check an SRT file before importing it into CapCut.")
    validate_srt.add_argument("srt", type=Path, help="SRT file to validate.")
    validate_srt.add_argument(
        "--timing-profile",
        choices=["auto", "ja", "en"],
        default="auto",
        help="Duration thresholds. auto uses Japanese thresholds for file names containing _ja.",
    )
    validate_srt.add_argument("--min-duration", type=float, help="Warn when a cue is shorter than this.")
    validate_srt.add_argument("--max-duration", type=float, help="Warn when a cue is longer than this.")

    draft = subparsers.add_parser("make-ja-draft-srt", help="Create a timed Japanese draft SRT directly from Google word timings.")
    draft.add_argument("--transcript-json", required=True, type=Path, help="Structured Japanese transcript JSON with word timings.")
    draft.add_argument("--output", required=True, type=Path, help="Output Japanese draft .srt path.")
    draft.add_argument("--plan-output", type=Path, help="Output subtitle plan JSON path.")

    burn = subparsers.add_parser("burn-subtitles", help="Burn an existing SRT file into a cut video.")
    burn.add_argument("video", type=Path, help="Cut video, usually outputs/*_cut.mp4.")
    burn.add_argument("srt", type=Path, help="Subtitle .srt file.")
    burn.add_argument("--output", type=Path, help="Output video path. Defaults to *_cut_en_sub.mp4.")
    return parser


def process_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    output_dir = args.output_dir or config.outputs_dir
    inputs = discover_inputs(args.input)
    if not inputs:
        raise ReelEditorError(f"No video files found: {args.input}")
    if not args.overwrite and not args.dry_run:
        _ensure_no_existing_outputs(inputs, output_dir, transcript_only=args.transcript_only)
    for video_path in inputs:
        process_one(video_path, output_dir, config, args)
    return 0


def discover_inputs(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if path.is_dir():
        return sorted(item for item in path.iterdir() if item.suffix.lower() in VIDEO_EXTENSIONS)
    raise ReelEditorError(f"Input path does not exist: {path}")


def _ensure_no_existing_outputs(inputs: list[Path], output_dir: Path, *, transcript_only: bool) -> None:
    names = ["transcript_ja.txt", "metadata/transcript_ja.json", "metadata/subtitles_ja_draft.srt"]
    if not transcript_only:
        names += ["subtitles_en.txt", "metadata/subtitles_en.srt"]
    existing = [
        path for video in inputs for name in names if (path := output_dir / video.stem / name).exists()
    ]
    if existing:
        listing = "\n".join(f"  {path}" for path in existing)
        raise ReelEditorError(
            f"Existing outputs would be overwritten:\n{listing}\n"
            "To regenerate SRT from edited text, use make-srt. To replace these files, pass --overwrite."
        )


def process_one(video_path: Path, output_dir: Path, config, args: argparse.Namespace) -> None:
    stem = video_path.stem
    clip_output_dir = output_dir / stem
    metadata_dir = clip_output_dir / "metadata"
    clip_output_dir.mkdir(parents=True, exist_ok=True)
    metadata_dir.mkdir(parents=True, exist_ok=True)
    cut_video = clip_output_dir / "cut.mp4"
    subtitled_video = clip_output_dir / "cut_en_sub.mp4"
    original_subtitled_video = clip_output_dir / "original_en_sub.mp4"
    transcript_path = clip_output_dir / "transcript_ja.txt"
    subtitles_txt_path = clip_output_dir / "subtitles_en.txt"
    transcript_json_path = metadata_dir / "transcript_ja.json"
    ja_draft_srt_path = metadata_dir / "subtitles_ja_draft.srt"
    ja_draft_plan_path = metadata_dir / "subtitle_plan_ja_draft.json"
    srt_path = metadata_dir / "subtitles_en.srt"
    subtitle_plan_path = metadata_dir / "subtitle_plan.json"
    review_path = metadata_dir / "subtitles_review.md"
    cut_log_path = metadata_dir / "cut_log.json"
    report_path = metadata_dir / "report.md"

    media = probe_media(video_path)
    if args.no_cut:
        silences = []
        plan = build_cut_plan(video_path, duration=media.duration, detected_silences=silences, config=config.silence)
        working_video = video_path
        final_subtitled_video = original_subtitled_video
    else:
        silences = detect_silences(video_path, config.silence)
        plan = build_cut_plan(video_path, duration=media.duration, detected_silences=silences, config=config.silence)
        working_video = cut_video
        final_subtitled_video = subtitled_video
    cut_log_path.write_text(json.dumps(plan.to_json_dict(working_video), ensure_ascii=False, indent=2), encoding="utf-8")

    if args.dry_run:
        print(f"[dry-run] {video_path}: {len(plan.cuts)} cut ranges planned")
        return

    if not args.no_cut:
        render_cut_video(video_path, cut_video, plan)

    if args.transcript_file:
        # Only the text is replaced; existing word timings stay, since recovering them needs another API call.
        transcription = TranscriptionResult(
            text=args.transcript_file.read_text(encoding="utf-8").strip(),
            words=load_word_timings(transcript_json_path),
            speech_segments=load_speech_segments(transcript_json_path),
        )
    else:
        transcription = transcribe(working_video, config.transcription)
    transcript = transcription.text
    transcript_path.write_text(transcript + "\n", encoding="utf-8")
    transcript_json_path.write_text(
        json.dumps(transcription.to_json_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if transcription.words:
        ja_draft_plan = build_japanese_draft_plan_from_words(transcription.words)
        write_srt(ja_draft_srt_path, ja_draft_plan.cues, config.subtitle_style)
        write_subtitle_plan(ja_draft_plan_path, ja_draft_plan)

    if args.transcript_only:
        write_report(
            report_path,
            source=video_path,
            cut_output=working_video,
            subtitled_output=final_subtitled_video,
            transcript=transcript,
            cues=[],
            plan=plan,
        )
        print(f"transcribed: {video_path} -> {transcript_path}")
        return

    if args.english_subtitles_file:
        english_lines = read_subtitle_text(args.english_subtitles_file)
    else:
        english_lines = generate_english_lines(transcript, config.translation)
        # Manual translation yields no lines, so keep the edited ones.
        if not english_lines and subtitles_txt_path.exists():
            english_lines = read_subtitle_text(subtitles_txt_path)
    if args.english_subtitles_file or english_lines or not subtitles_txt_path.exists():
        write_subtitle_text(subtitles_txt_path, english_lines)
    write_review_markdown(review_path, transcript_ja=transcript, english_lines=english_lines)
    subtitle_plan = build_subtitle_plan_from_timings(
        english_lines,
        transcription.speech_segments,
        transcription.words,
        output_timeline(plan),
    )
    cues = subtitle_plan.cues
    write_srt(srt_path, cues, config.subtitle_style)
    write_subtitle_plan(subtitle_plan_path, subtitle_plan)

    if not args.skip_subtitled_video and cues:
        burn_subtitles(working_video, srt_path, final_subtitled_video, config.subtitle_style)
        _create_soft_subtitle_fallback_if_needed(working_video, srt_path, final_subtitled_video)

    write_report(
        report_path,
        source=video_path,
        cut_output=working_video,
        subtitled_output=final_subtitled_video,
        transcript=transcript,
        cues=cues,
        plan=plan,
    )
    print(f"processed: {video_path} -> {clip_output_dir}")


def make_srt_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    profile = _resolve_timing_profile(args.subtitles_txt, args.timing_profile)
    if args.subtitles_txt.suffix.lower() == ".srt":
        subtitle_plan = build_plan_from_existing_cues(read_srt(args.subtitles_txt))
    elif args.timed_srt:
        lines = read_subtitle_text(args.subtitles_txt)
        timed_cues = read_srt(args.timed_srt)
        if len(lines) != len(timed_cues):
            effect = (
                "remaining cues keep the text from the timed SRT"
                if len(lines) < len(timed_cues)
                else "extra lines are dropped"
            )
            print(
                f"warning: {len(lines)} text lines for {len(timed_cues)} timed cues; {effect}.",
                file=sys.stderr,
            )
        subtitle_plan = build_plan_from_srt_times_and_text(timed_cues, lines)
    else:
        timing = JAPANESE_TIMING if profile == "ja" else ENGLISH_TIMING
        lines = prepare_subtitle_lines(read_subtitle_text(args.subtitles_txt), profile=profile)
        if args.video is None:
            raise ReelEditorError("--video is required when generating timings without --timed-srt.")
        media = probe_media(args.video)
        transcript_json = args.transcript_json or _default_transcript_json(args.subtitles_txt)
        speech_segments = load_speech_segments(transcript_json)
        words = load_word_timings(transcript_json)
        subtitle_plan = build_subtitle_plan_from_timings(
            lines,
            speech_segments,
            words,
            [TimeRange(0.0, media.duration)],
            timing,
        )
    cues = subtitle_plan.cues
    output = args.output or _default_srt_output(args.subtitles_txt)
    plan_output = args.plan_output or _default_subtitle_plan_output(args.subtitles_txt)
    write_srt(output, cues, config.subtitle_style)
    write_subtitle_plan(plan_output, subtitle_plan)
    print(f"created: {output}")
    print(f"created: {plan_output}")
    return 0


def validate_srt_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    cues = read_srt(args.srt)
    profile = args.timing_profile
    if profile == "auto":
        profile = "ja" if "_ja" in args.srt.stem.lower() else "en"
    min_duration, max_duration = VALIDATION_DURATIONS[profile]
    issues = validate_srt_cues(
        cues,
        config.subtitle_style,
        min_duration=min_duration if args.min_duration is None else args.min_duration,
        max_duration=max_duration if args.max_duration is None else args.max_duration,
    )
    print(f"checked: {args.srt}")
    print(f"cues: {len(cues)}")
    if cues:
        print(f"first: {cues[0].start:.3f}s -> {cues[0].end:.3f}s")
        print(f"last: {cues[-1].start:.3f}s -> {cues[-1].end:.3f}s")
    if not issues:
        print("ok: no issues found")
        return 0
    for issue in issues:
        cue = f"cue {issue.cue_index}: " if issue.cue_index is not None else ""
        print(f"{issue.severity}: {cue}{issue.message}")
    return 1 if any(issue.severity == "error" for issue in issues) else 0


def make_ja_draft_srt_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    words = load_word_timings(args.transcript_json)
    if not words:
        raise ReelEditorError(f"No word timings found in: {args.transcript_json}")
    subtitle_plan = build_japanese_draft_plan_from_words(words)
    write_srt(args.output, subtitle_plan.cues, config.subtitle_style)
    plan_output = args.plan_output or args.output.with_name(f"{args.output.stem}_plan.json")
    write_subtitle_plan(plan_output, subtitle_plan)
    print(f"created: {args.output}")
    print(f"created: {plan_output}")
    return 0


def _resolve_timing_profile(subtitles_txt: Path, requested: str) -> str:
    if requested != "auto":
        return requested
    name = subtitles_txt.name.lower()
    if name == "subtitles_ja.txt" or name.endswith("_subtitles_ja.txt"):
        return "ja"
    return "en"


def burn_subtitles_command(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    output = args.output or _default_burn_output(args.video)
    burn_subtitles(args.video, args.srt, output, config.subtitle_style)
    soft_output = _create_soft_subtitle_fallback_if_needed(args.video, args.srt, output)
    print(f"created: {output}")
    if soft_output:
        print(f"created fallback: {soft_output}")
    return 0


def _create_soft_subtitle_fallback_if_needed(video: Path, srt: Path, hard_output: Path) -> Path | None:
    source_duration = probe_media(video).duration
    output_duration = probe_media(hard_output).duration
    if output_duration >= source_duration - 0.25:
        return None
    soft_output = hard_output.with_name(f"{hard_output.stem}_soft{hard_output.suffix}")
    copy_subtitle_track(video, srt, soft_output)
    print(
        "warning: hard-burned subtitle video is shorter than the source "
        f"({output_duration:.2f}s vs {source_duration:.2f}s). "
        f"Created subtitle-track fallback: {soft_output}",
        file=sys.stderr,
    )
    return soft_output


def _default_burn_output(video: Path) -> Path:
    stem = video.stem
    if stem == "cut":
        return video.with_name("cut_en_sub.mp4")
    if stem.endswith("_cut"):
        stem = f"{stem}_en_sub"
    else:
        stem = f"{stem}_subtitled"
    return video.with_name(f"{stem}.mp4")


def _default_transcript_json(subtitles_txt: Path) -> Path:
    name = subtitles_txt.name
    if name in {"subtitles_en.txt", "subtitles_ja.txt"}:
        return subtitles_txt.parent / "metadata" / "transcript_ja.json"
    if name.endswith("_subtitles_en.txt"):
        return subtitles_txt.with_name(name.replace("_subtitles_en.txt", "_transcript_ja.json"))
    if name.endswith("_subtitles_ja.txt"):
        return subtitles_txt.with_name(name.replace("_subtitles_ja.txt", "_transcript_ja.json"))
    return subtitles_txt.with_name("transcript_ja.json")


def _default_srt_output(subtitles_txt: Path) -> Path:
    if subtitles_txt.name == "subtitles_ja_draft.srt":
        return subtitles_txt.with_name("subtitles_ja.srt")
    if subtitles_txt.name in {"subtitles_en.txt", "subtitles_ja.txt"}:
        return subtitles_txt.parent / "metadata" / f"{subtitles_txt.stem}.srt"
    return subtitles_txt.with_suffix(".srt")


def _default_subtitle_plan_output(subtitles_txt: Path) -> Path:
    if subtitles_txt.name == "subtitles_ja_draft.srt":
        return subtitles_txt.with_name("subtitle_plan_ja.json")
    if subtitles_txt.name == "subtitles_en.txt":
        return subtitles_txt.parent / "metadata" / "subtitle_plan_en.json"
    if subtitles_txt.name == "subtitles_ja.txt":
        return subtitles_txt.parent / "metadata" / "subtitle_plan_ja.json"
    if subtitles_txt.name.endswith("_subtitles_en.txt"):
        return subtitles_txt.with_name(subtitles_txt.name.replace("_subtitles_en.txt", "_subtitle_plan.json"))
    if subtitles_txt.name.endswith("_subtitles_ja.txt"):
        return subtitles_txt.with_name(subtitles_txt.name.replace("_subtitles_ja.txt", "_subtitle_plan.json"))
    return subtitles_txt.with_name("subtitle_plan.json")


if __name__ == "__main__":
    raise SystemExit(main())
