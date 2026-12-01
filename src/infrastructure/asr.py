# src/infrastructure/asr.py
"""Ограниченная CPU-расшифровка; модель должна быть заранее проверена и размещена оператором."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from domain.common import BusinessError


class LocalASR:
    """Загружает faster-whisper только внутри проектного ASR worker, без доступа к GPU."""

    def __init__(self, settings, storage):
        """Получает лимиты и private storage; веса не скачиваются в HTTP-запросах."""
        self.settings, self.storage = settings, storage

    def check(self) -> dict:
        """Читает результат реальной контрольной CPU-расшифровки, выполненной при подготовке весов."""
        manifest = Path(self.settings.asr_model) / "quality.json"
        if not self.settings.asr_enabled or not manifest.is_file():
            raise BusinessError(
                "asr_not_configured", "Подготовьте локальную CPU-модель командой запуска.", 503
            )
        result = json.loads(manifest.read_text(encoding="utf-8"))
        if not result.get("verified"):
            raise BusinessError(
                "asr_quality_required", "Контрольная запись не прошла проверку.", 503
            )
        return result

    def transcribe(self, document: dict) -> str:
        """Проверяет длительность ffprobe, извлекает mono audio и возвращает русский транскрипт."""
        config = self.settings
        if not config.asr_enabled or not config.asr_model:
            raise BusinessError(
                "asr_not_configured",
                "ASR требует локальную проверенную модель и ASR_ENABLED=true.",
                503,
            )
        from faster_whisper import WhisperModel

        root = Path(".tmp/temp")
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=root) as temporary:
            with self.storage.open(document["path"]) as source:
                input_path = Path(temporary) / ("input" + Path(document["path"]).suffix)
                input_path.write_bytes(source.read())
            probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(input_path),
                ],
                capture_output=True,
                timeout=30,
                check=True,
            )
            if float(probe.stdout) > config.asr_max_seconds:
                raise BusinessError("asr_duration", "Запись превышает допустимую длительность.")
            audio_path = Path(temporary) / "audio.wav"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-i",
                    str(input_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    str(audio_path),
                ],
                capture_output=True,
                timeout=300,
                check=True,
            )
            model = WhisperModel(
                config.asr_model,
                device="cpu",
                compute_type=config.asr_compute_type,
                cpu_threads=config.asr_cpu_threads,
                local_files_only=True,
            )
            segments, _ = model.transcribe(str(audio_path), language="ru", vad_filter=True)
            return "\n".join(segment.text.strip() for segment in segments)[
                : config.ai_max_text_chars
            ]
