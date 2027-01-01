"""Audio container helpers.  All output is written atomically."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import wave
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .models import ProviderError
from .subprocess_utils import run_hidden


@contextmanager
def atomic_target(path: Path) -> Iterator[Path]:
    """Yield a sibling temporary path and atomically replace *path* on success."""
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=path.suffix + ".part", dir=path.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        yield temp
        if not temp.exists() or temp.stat().st_size == 0:
            raise ProviderError("服务没有返回音频数据。", "请稍后重试，或在设置中核对音色权限与剩余额度。")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def pcm_to_wav(pcm: bytes, sample_rate: int, channels: int, target: Path) -> None:
    if not pcm:
        raise ProviderError("服务没有返回 PCM 音频。")
    with atomic_target(target) as temp:
        with wave.open(str(temp), "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(2)
            out.setframerate(sample_rate)
            out.writeframes(pcm)


def write_wav_bytes(target: Path, frames: bytes, params: wave._wave_params) -> None:
    with atomic_target(target) as temp:
        with wave.open(str(temp), "wb") as out:
            out.setnchannels(params.nchannels)
            out.setsampwidth(params.sampwidth)
            out.setframerate(params.framerate)
            out.writeframes(frames)


def merge_wavs(paths: list[Path], target: Path) -> None:
    if not paths:
        raise ProviderError("没有可合并的音频分段。")
    if len(paths) == 1:
        shutil.copyfile(paths[0], target)
        return
    params = None
    frames: list[bytes] = []
    for path in paths:
        try:
            with wave.open(str(path), "rb") as source:
                current = source.getparams()
                signature = (current.nchannels, current.sampwidth, current.framerate, current.comptype)
                if params is None:
                    params = current
                elif signature != (params.nchannels, params.sampwidth, params.framerate, params.comptype):
                    raise ProviderError("各音频分段的采样格式不一致，无法无损合并。")
                frames.append(source.readframes(current.nframes))
        except wave.Error as exc:
            raise ProviderError("音频分段不是有效的 WAV 文件，无法合并。", str(exc)) from exc
    assert params is not None
    write_wav_bytes(target, b"".join(frames), params)


def merge_audio(paths: list[Path], target: Path, fmt: str) -> None:
    """Merge homogeneous segments.  MP3 uses FFmpeg when available (stream copy)."""
    if not paths:
        raise ProviderError("没有可合并的音频分段。")
    if fmt == "wav":
        merge_wavs(paths, target)
        return
    if len(paths) == 1:
        atomic_copy(paths[0], target)
        return
    if fmt == "pcm":
        with atomic_target(target) as temp:
            with temp.open("wb") as out:
                for path in paths:
                    out.write(path.read_bytes())
        return
    if fmt == "mp3":
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise ProviderError("合并多段 MP3 需要 FFmpeg。", "请选择 WAV 输出，或安装 FFmpeg 后重试。")
        with tempfile.TemporaryDirectory(prefix="voice_workbench_mp3_") as tmp:
            listing = Path(tmp) / "segments.txt"
            lines = []
            for path in paths:
                escaped = str(path.resolve()).replace("'", "'\\''")
                lines.append(f"file '{escaped}'")
            listing.write_text("\n".join(lines), encoding="utf-8")
            part = Path(tmp) / "merged.mp3"
            proc = run_hidden(
                [ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                 "-c", "copy", str(part)], capture_output=True, text=True, timeout=180, check=False,
            )
            if proc.returncode != 0 or not part.exists() or part.stat().st_size == 0:
                raise ProviderError("合并 MP3 分段失败。", proc.stderr[-300:] or "请改用 WAV 输出。")
            atomic_copy(part, target)
        return
    raise ProviderError(f"暂不支持自动合并 {fmt.upper()} 分段。", "请选择 WAV 输出。")


def atomic_copy(source: Path, target: Path) -> None:
    with atomic_target(target) as temp:
        shutil.copyfile(source, temp)


def wav_info(path: Path) -> tuple[int, int, float]:
    try:
        with wave.open(str(path), "rb") as source:
            rate = source.getframerate()
            return rate, source.getnchannels(), source.getnframes() / max(1, rate)
    except (wave.Error, EOFError, OSError) as exc:
        raise ProviderError("返回的 WAV 音频损坏或为空。", str(exc)) from exc


def audio_duration(path: Path) -> float:
    suffix = path.suffix.lower()
    if suffix == ".wav":
        return wav_info(path)[2]
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            proc = run_hidden(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                capture_output=True, text=True, timeout=10, check=False,
            )
            return max(0.0, float(proc.stdout.strip() or 0))
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return 0.0


def playable_wav(path: Path, sample_rate: int, channels: int = 1) -> Path:
    """Return a WAV path playable by Qt; raw PCM is wrapped in a temporary WAV."""
    if path.suffix.lower() != ".pcm":
        return path
    target = Path(tempfile.gettempdir()) / f"voice_workbench_preview_{path.stem}_{sample_rate}.wav"
    if not target.exists() or target.stat().st_size <= 44:
        pcm_to_wav(path.read_bytes(), sample_rate, channels, target)
    return target


def transcode(src: Path, dst: Path, codec_args: list[str]) -> bool:
    """Optional FFmpeg helper.  Returns False when FFmpeg is not installed."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    proc = run_hidden([ffmpeg, "-y", "-v", "error", "-i", str(src), *codec_args, str(dst)],
                      capture_output=True, timeout=120, check=False)
    return proc.returncode == 0 and dst.exists()
