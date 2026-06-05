from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import os
import tempfile

from .config import TranscriptionConfig
from .errors import ReelEditorError
from .media import extract_wav_audio, probe_media


@dataclass(frozen=True)
class WordTiming:
    word: str
    start: float
    end: float


@dataclass(frozen=True)
class SpeechSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    words: list[WordTiming]
    speech_segments: list[SpeechSegment]

    def to_json_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "words": [asdict(word) for word in self.words],
            "speech_segments": [asdict(segment) for segment in self.speech_segments],
        }


def transcribe(video_path: Path, config: TranscriptionConfig) -> TranscriptionResult:
    provider = config.provider.lower()
    if provider == "google":
        return _transcribe_with_google(video_path, config)
    if provider in {"whisper", "local_whisper"}:
        return _transcribe_with_whisper(video_path, config)
    raise ReelEditorError(f"Unknown transcription provider: {config.provider}")


def _transcribe_with_whisper(video_path: Path, config: TranscriptionConfig) -> TranscriptionResult:
    try:
        import whisper  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ReelEditorError(
            "Transcription requires the optional 'openai-whisper' package. "
            "Install it in .venv or pass --transcript-file to reuse an existing transcript."
        ) from exc

    model = whisper.load_model(config.model)
    result = model.transcribe(str(video_path), language=config.language, fp16=False)
    text = str(result.get("text", "")).strip()
    if not text:
        raise ReelEditorError("Transcription completed but produced no text.")
    return TranscriptionResult(text=text, words=[], speech_segments=[])


def _transcribe_with_google(video_path: Path, config: TranscriptionConfig) -> TranscriptionResult:
    _ensure_google_adc_env()
    try:
        from google.cloud import speech  # type: ignore[import-not-found]
        from google.api_core import exceptions as google_exceptions  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ReelEditorError(
            "Google transcription requires 'google-cloud-speech'. "
            "Install it in .venv with: .\\.venv\\Scripts\\python.exe -m pip install -e \".[google]\""
        ) from exc

    client = speech.SpeechClient()
    recognition_config = speech.RecognitionConfig(
        encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
        sample_rate_hertz=config.sample_rate_hertz,
        language_code=config.language,
        audio_channel_count=config.audio_channel_count,
        enable_automatic_punctuation=True,
        enable_word_time_offsets=True,
    )
    parts: list[str] = []
    words: list[WordTiming] = []

    duration = probe_media(video_path).duration
    chunk_seconds = 55.0
    starts = [0.0]
    if duration > chunk_seconds:
        starts = [round(start, 3) for start in _frange(0.0, duration, chunk_seconds)]

    with tempfile.TemporaryDirectory(prefix="reel-editor-audio-") as tmpdir:
        for chunk_index, start in enumerate(starts):
            remaining = max(duration - start, 0.0)
            chunk_duration = min(chunk_seconds, remaining) if duration > chunk_seconds else None
            audio_path = Path(tmpdir) / f"audio_{chunk_index:03d}.wav"
            extract_wav_audio(
                video_path,
                audio_path,
                sample_rate_hertz=config.sample_rate_hertz,
                channels=config.audio_channel_count,
                start_seconds=start if duration > chunk_seconds else None,
                duration_seconds=chunk_duration,
            )
            audio = speech.RecognitionAudio(content=audio_path.read_bytes())
            try:
                response = client.recognize(config=recognition_config, audio=audio)
            except google_exceptions.GoogleAPICallError as exc:
                raise ReelEditorError(f"Google Speech-to-Text request failed: {exc}") from exc
            except google_exceptions.RetryError as exc:
                raise ReelEditorError(f"Google Speech-to-Text retry failed: {exc}") from exc

            for result in response.results:
                for alternative in result.alternatives[:1]:
                    if alternative.transcript.strip():
                        parts.append(alternative.transcript.strip())
                    for word_info in alternative.words:
                        words.append(
                            WordTiming(
                                word=word_info.word,
                                start=round(start + _duration_seconds(word_info.start_time), 3),
                                end=round(start + _duration_seconds(word_info.end_time), 3),
                            )
                    )
    text = "\n".join(parts).strip()
    if not text:
        raise ReelEditorError("Google Speech-to-Text completed but produced no text.")
    return TranscriptionResult(text=text, words=words, speech_segments=build_speech_segments(words))


def _frange(start: float, stop: float, step: float) -> list[float]:
    values: list[float] = []
    value = start
    while value < stop:
        values.append(value)
        value += step
    return values


def _ensure_google_adc_env() -> None:
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        return
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return
    adc_path = Path(appdata) / "gcloud" / "application_default_credentials.json"
    try:
        if adc_path.exists():
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(adc_path)
    except OSError:
        return


def build_speech_segments(words: list[WordTiming], *, max_gap_seconds: float = 0.7) -> list[SpeechSegment]:
    if not words:
        return []
    segments: list[SpeechSegment] = []
    current_words = [words[0].word]
    start = words[0].start
    end = words[0].end
    for word in words[1:]:
        if word.start - end > max_gap_seconds:
            segments.append(SpeechSegment(start=start, end=end, text="".join(current_words)))
            current_words = [word.word]
            start = word.start
        else:
            current_words.append(word.word)
        end = word.end
    segments.append(SpeechSegment(start=start, end=end, text="".join(current_words)))
    return segments


def _duration_seconds(value: object) -> float:
    if hasattr(value, "total_seconds"):
        return round(float(value.total_seconds()), 3)
    seconds = float(getattr(value, "seconds", 0))
    nanos = float(getattr(value, "nanos", 0))
    return round(seconds + nanos / 1_000_000_000, 3)
