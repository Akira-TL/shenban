import os
import shutil
import subprocess
import sys
import wave
from array import array
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from shenban.product.contents.models import Mime
from shenban.product.contents.package import LocalAsset

ART_ROOT = Path("docs/content/demo/v1")
_ART_TYPES: tuple[tuple[str, Mime], ...] = ((".webp", "image/webp"), (".png", "image/png"))


def identifier(label: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"urn:shenban:local-demo-content:{label}")


def audio_frames(path: Path) -> int:
    with wave.open(str(path), "rb") as audio:
        frames = audio.getnframes()
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16_000) or frames <= 0:
            raise ValueError(f"示范音须为有实际帧的 16 kHz 单声道 PCM WAV：{path.name}")
        payload = audio.readframes(frames)
    if len(payload) != frames * 2:
        raise ValueError(f"配音文件帧数不完整：{path.name}")
    samples = array("h", payload)
    if sys.byteorder == "big":
        samples.byteswap()
    peak = max(map(abs, samples), default=0)
    if not 200 <= peak < 32767:
        raise ValueError(f"示范音为静音、峰值过低或发生削波：{path.name}")
    return frames


class MediaAssembly:
    def __init__(self, project: Path, output: Path, temporary: Path, version: int) -> None:
        self.project, self.output, self.temporary, self.version = project, output, temporary, version
        self.art_sources: list[Path] = []
        self.audio_frames = 0

    def _entry(self, target: Path, mime: Mime) -> LocalAsset:
        relative = target.relative_to(self.output).as_posix()
        return LocalAsset(asset_id=identifier(f"media/{self.version}/{relative}"), mime=mime, file=relative)

    def _copy(self, source: Path, target: Path) -> None:
        if not source.resolve(strict=True).is_relative_to(self.project / "docs/content") or not source.is_file():
            raise ValueError(f"资料不在指定演示素材目录内：{source.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    def illustration(self, stem: Path) -> LocalAsset:
        for suffix, mime in _ART_TYPES:
            relative = stem.with_suffix(suffix)
            source = self.project / ART_ROOT / relative
            if source.is_file():
                target = self.output / "media" / relative
                self._copy(source, target)
                self.art_sources.append(source.relative_to(self.project))
                return self._entry(target, mime)
        raise FileNotFoundError(f"指定的插画缺少同名 WebP 或 PNG：{stem}")

    def narration(self, book: str, page: int) -> LocalAsset:
        name = f"{page:02d}.wav"
        source = self.project / "docs/content/books" / book / "narration" / name
        target = self.output / "media/books" / book / "narration" / name
        self._copy(source, target)
        self.audio_frames += audio_frames(target)
        return self._entry(target, "audio/wav")

    def speak(self, relative: Path, text: str) -> LocalAsset:
        target = self.output / "media" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        intermediate = self.temporary / "speech.wav"
        intermediate.unlink(missing_ok=True)
        audio_environment = {
            **os.environ,
            "PULSE_RUNTIME_PATH": str(self.temporary / "pulse"),
            "PULSE_SERVER": f"unix:{self.temporary / 'no-playback'}",
        }
        subprocess.run(
            ("espeak-ng", "-v", "cmn", "-s", "145", "-a", "65", "-b", "1", "-w", str(intermediate), "--stdin"),
            input=text,
            encoding="utf-8",
            env=audio_environment,
            check=True,
            timeout=40,
        )
        subprocess.run(
            (
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-n",
                "-i",
                str(intermediate),
                "-map_metadata",
                "-1",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(target),
            ),
            check=True,
            timeout=40,
        )
        self.audio_frames += audio_frames(target)
        return self._entry(target, "audio/wav")
