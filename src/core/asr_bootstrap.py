# src/core/asr_bootstrap.py
"""Подготовка собственных CPU-весов и измеряемый синтетический русский smoke-тест ASR."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from core.config import Settings

CONTROL_TEXT = "Здравствуйте. Расскажите о вашем опыте работы. Какие задачи вы выполняли на предыдущем месте работы? Как вы проверяете качество результата? Какие инструменты используете каждый день? Назовите пример сложной задачи и объясните ваше решение. Когда вы готовы приступить к работе? Спасибо за ответы."


def word_error_rate(expected: str, actual: str) -> float:
    """Вычисляет расстояние Левенштейна по нормализованным словам контрольного текста."""
    reference, hypothesis = (
        re.findall(r"[а-яё]+", value.casefold().replace("ё", "е")) for value in (expected, actual)
    )
    previous = list(range(len(hypothesis) + 1))
    for index, word in enumerate(reference, 1):
        current = [index]
        for column, other in enumerate(hypothesis, 1):
            current.append(
                min(current[-1] + 1, previous[column] + 1, previous[column - 1] + (word != other))
            )
        previous = current
    return previous[-1] / max(len(reference), 1)


def main() -> None:
    """Скачивает только зафиксированную публичную версию в project volume и проверяет CPU int8."""
    from faster_whisper import WhisperModel
    from huggingface_hub import snapshot_download

    config = Settings()
    root = Path(config.asr_model).resolve()
    if not root.is_relative_to(Path("/models")) or not re.fullmatch(
        r"[a-f0-9]{40}", config.asr_source_revision
    ):
        raise RuntimeError("Нужны каталог внутри /models и точная SHA-версия источника ASR")
    root.mkdir(parents=True, exist_ok=True)
    marker = root / "quality.json"
    if marker.exists():
        old = json.loads(marker.read_text(encoding="utf-8"))
        if (
            old.get("revision") == config.asr_source_revision
            and old.get("verified")
            and all(
                (root / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")
            )
        ):
            print("ASR: сохранённая CPU-проверка соответствует версии весов")
            return
    downloaded = Path(
        snapshot_download(
            repo_id=config.asr_source_repository,
            revision=config.asr_source_revision,
            cache_dir=".tmp/hf-cache",
            allow_patterns=[
                "model.bin",
                "config.json",
                "tokenizer.json",
                "vocabulary.*",
                "preprocessor_config.json",
            ],
            max_workers=2,
        )
    )
    for path in downloaded.iterdir():
        if path.is_file():
            shutil.copyfile(path, root / path.name)
    temporary = Path(".tmp/temp")
    temporary.mkdir(parents=True, exist_ok=True)
    audio = temporary / "asr-control.wav"
    subprocess.run(
        ["espeak-ng", "-v", "ru", "-s", "145", "-w", str(audio), CONTROL_TEXT],
        check=True,
        capture_output=True,
        timeout=30,
    )
    started = time.perf_counter()
    model = WhisperModel(
        str(root),
        device="cpu",
        compute_type=config.asr_compute_type,
        cpu_threads=config.asr_cpu_threads,
        local_files_only=True,
    )
    segments, info = model.transcribe(str(audio), language="ru", beam_size=5, vad_filter=True)
    transcript = " ".join(segment.text.strip() for segment in segments)
    elapsed = time.perf_counter() - started
    error_rate = word_error_rate(CONTROL_TEXT, transcript)
    result = {
        "verified": error_rate <= 0.50 and bool(transcript),
        "revision": config.asr_source_revision,
        "source": config.asr_source_repository,
        "device": "cpu",
        "compute_type": config.asr_compute_type,
        "cpu_threads": config.asr_cpu_threads,
        "audio_seconds": round(info.duration, 3),
        "elapsed_seconds": round(elapsed, 3),
        "wer": round(error_rate, 4),
        "transcript": transcript,
        "reference": CONTROL_TEXT,
        "checked_at": datetime.now(UTC).isoformat(),
        "limitation": "Синтетическая речь eSpeak: smoke-тест, не оценка качества реальных интервью.",
    }
    marker.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    audio.unlink(missing_ok=True)
    print(
        json.dumps(
            {
                key: result[key]
                for key in ("verified", "audio_seconds", "elapsed_seconds", "wer", "device")
            },
            ensure_ascii=False,
        )
    )
    if not result["verified"]:
        raise RuntimeError("Контрольная русская запись не прошла порог smoke-теста")


if __name__ == "__main__":
    main()
