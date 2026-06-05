from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import tomllib


@dataclass(frozen=True)
class SilenceConfig:
    threshold_db: float = -35.0
    min_duration_ms: int = 500
    padding_before_ms: int = 120
    padding_after_ms: int = 160
    keep_start_ms: int = 0
    keep_end_ms: int = 0


@dataclass(frozen=True)
class SubtitleStyle:
    font: str = "Arial"
    font_size: int = 36
    primary_color: str = "&H00FFFFFF"
    outline_color: str = "&H00000000"
    outline: int = 3
    alignment: int = 2
    margin_v: int = 260
    max_chars_per_line: int = 28
    max_lines: int = 2


@dataclass(frozen=True)
class TranscriptionConfig:
    provider: str = "google"
    model: str = "base"
    language: str = "ja-JP"
    sample_rate_hertz: int = 16000
    audio_channel_count: int = 1


@dataclass(frozen=True)
class TranslationConfig:
    provider: str = "manual"
    model: str = "gpt-4o-mini"


@dataclass(frozen=True)
class AppConfig:
    outputs_dir: Path = Path("outputs")
    silence: SilenceConfig = field(default_factory=SilenceConfig)
    subtitle_style: SubtitleStyle = field(default_factory=SubtitleStyle)
    transcription: TranscriptionConfig = field(default_factory=TranscriptionConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)


def load_config(path: Path | None) -> AppConfig:
    if path is None:
        return AppConfig()
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return _app_config_from_dict(data)


def _app_config_from_dict(data: dict[str, Any]) -> AppConfig:
    outputs_dir = Path(data.get("outputs_dir", "outputs"))
    return AppConfig(
        outputs_dir=outputs_dir,
        silence=_dataclass_from_section(SilenceConfig, data.get("silence", {})),
        subtitle_style=_dataclass_from_section(SubtitleStyle, data.get("subtitle_style", {})),
        transcription=_dataclass_from_section(TranscriptionConfig, data.get("transcription", {})),
        translation=_dataclass_from_section(TranslationConfig, data.get("translation", {})),
    )


def _dataclass_from_section(cls: type[Any], section: dict[str, Any]) -> Any:
    allowed = cls.__dataclass_fields__.keys()
    values = {key: value for key, value in section.items() if key in allowed}
    return cls(**values)
