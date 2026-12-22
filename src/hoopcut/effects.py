"""Overlay a glowing ball trail, make captions, a running score, and a stats card onto a video."""

import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .editing import encode, ffmpeg_path

CARD_SECONDS = 2.5
CAPTION_SECONDS = 0.9
TRAIL_SECONDS = 0.8
TRAIL_GAP = 5
Progress = Callable[[int, int], None]
BallTrack = list[tuple[int, int, int]]


@dataclass(frozen=True)
class EffectOptions:
    make_caption: bool = True
    running_score: bool = True
    stats_card: bool = True
    glowing_trail: bool = True
    language: str = "en"

    def __post_init__(self) -> None:
        if not (self.make_caption or self.running_score or self.stats_card or self.glowing_trail):
            raise ValueError("请至少选择一种特效")
        if self.language not in {"en", "zh-CN"}:
            raise ValueError("特效语言无效")


def reel_make_times(segments: list[dict]) -> list[float]:
    times = []
    for segment in segments:
        start = float(segment["source_start"])
        shot = float(segment["shot_time"])
        reel = float(segment["reel_start"])
        times.append(round(reel + (shot - start), 3))
    return times


def makes_so_far(make_times: list[float], timestamp: float) -> int:
    return sum(timestamp + 1e-6 >= mark for mark in make_times)


def caption_visible(make_times: list[float], timestamp: float) -> bool:
    return any(mark <= timestamp < mark + CAPTION_SECONDS for mark in make_times)


def find_makes(source: Path, model: Path, device: str | None = None, on_frame: Progress | None = None) -> tuple[list[float], int, int]:
    times, attempts, makes, _track = scan_video(source, model, device, on_frame)
    return times, attempts, makes


def scan_video(
    source: Path,
    model: Path,
    device: str | None = None,
    on_frame: Progress | None = None,
) -> tuple[list[float], int, int, BallTrack]:
    from .detection.video import BasketballShotDetector

    track: BallTrack = []
    detection = BasketballShotDetector(model, device).analyze(Path(source), on_frame=on_frame, ball_track=track)
    times = [shot.timestamp for shot in detection.shots if shot.made]
    return times, len(detection.shots), len(times), track


def apply_effects(
    source: Path,
    output: Path,
    make_times: list[float],
    attempts: int,
    makes: int,
    options: EffectOptions = EffectOptions(),
    on_frame: Progress | None = None,
    ball_track: BallTrack | None = None,
) -> Path:
    source, output = Path(source).resolve(), Path(output).resolve()
    if source == output or output.suffix.lower() != ".mp4":
        raise ValueError("请选择与输入不同的 MP4 输出路径")
    if not source.is_file():
        raise ValueError(f"找不到输入文件：{source}")
    if attempts < 0 or makes < 0 or makes > attempts:
        raise ValueError("投篮数和进球数无效")
    ffmpeg_path()

    capture = cv2.VideoCapture(str(source))
    try:
        fps = _source_fps(source, capture.get(cv2.CAP_PROP_FPS))
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if not capture.isOpened() or not isfinite(fps) or fps <= 0 or width <= 0 or height <= 0:
            raise ValueError("无法读取视频或获取帧率，请检查文件是否可正常播放")
        width += width % 2
        height += height % 2
        frame_total = max(int(capture.get(cv2.CAP_PROP_FRAME_COUNT)), 0)
        card_frames = round(CARD_SECONDS * fps) if options.stats_card else 0
        render_total = frame_total + card_frames * 2

        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".hoopcut-fx-", dir=output.parent) as folder:
            silent = Path(folder) / "effects.mp4"
            writer = cv2.VideoWriter(str(silent), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
            if not writer.isOpened():
                raise RuntimeError("无法写入特效视频")
            try:
                written = 0
                card = _stats_card(width, height, attempts, makes, options.language) if options.stats_card else None
                if card is not None:
                    for _ in range(card_frames):
                        writer.write(card)
                        written += 1
                        _report(on_frame, written, render_total)

                badges = {}
                caption = _caption(width, height, options.language) if options.make_caption else None
                track = {frame: (x, y) for frame, x, y in ball_track or []}
                trail: list[tuple[int, tuple[int, int]]] = []
                trail_frames = max(2, round(TRAIL_SECONDS * fps))
                index = 0
                while True:
                    readable, frame = capture.read()
                    if not readable:
                        break
                    if frame.shape[1] != width or frame.shape[0] != height:
                        frame = cv2.copyMakeBorder(
                            frame, 0, height - frame.shape[0], 0, width - frame.shape[1], cv2.BORDER_REPLICATE
                        )
                    timestamp = index / fps
                    point = track.get(index)
                    if point is not None:
                        if trail and index - trail[-1][0] > TRAIL_GAP:
                            trail.clear()
                        trail.append((index, point))
                    trail = [item for item in trail if index - item[0] <= trail_frames]
                    if options.glowing_trail and trail:
                        draw_glow_trail(frame, [item[1] for item in trail])
                    if options.running_score:
                        count = makes_so_far(make_times, timestamp)
                        badge = badges.get(count)
                        if badge is None:
                            badge = _score_badge(count, height, options.language)
                            badges[count] = badge
                        _paste(frame, badge, (width - badge.shape[1] - _margin(height), _margin(height)))
                    if caption is not None and caption_visible(make_times, timestamp):
                        _paste(
                            frame,
                            caption,
                            ((width - caption.shape[1]) // 2, (height - caption.shape[0]) // 2),
                        )
                    writer.write(frame)
                    index += 1
                    written += 1
                    _report(on_frame, written, render_total)

                if card is not None:
                    for _ in range(card_frames):
                        writer.write(card)
                        written += 1
                        _report(on_frame, written, render_total)
            finally:
                writer.release()

            if index == 0:
                raise ValueError("视频中没有可解码的画面")
            _mux(silent, source, output, card_frames / fps if fps else 0, fps)
    finally:
        capture.release()
    return output


def _report(on_frame: Progress | None, current: int, total: int) -> None:
    if on_frame and (current == 1 or current == total or current % 15 == 0):
        on_frame(current, total)


def _margin(height: int) -> int:
    return max(12, round(height * 0.035))


def _font(size: int, language: str) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = []
    if language == "zh-CN":
        candidates += [
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "C:/Windows/Fonts/msyhbd.ttc",
        ]
    candidates += [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ]
    for path in candidates:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _text_image(text: str, font: ImageFont.ImageFont, fill: tuple[int, int, int, int]) -> Image.Image:
    dummy = Image.new("RGBA", (1, 1))
    box = ImageDraw.Draw(dummy).textbbox((0, 0), text, font=font)
    image = Image.new("RGBA", (box[2] - box[0] + 2, box[3] - box[1] + 2))
    ImageDraw.Draw(image).text((1 - box[0], 1 - box[1]), text, font=font, fill=fill)
    return image


def _score_badge(count: int, height: int, language: str) -> np.ndarray:
    label = f"进球  {count}" if language == "zh-CN" else f"MAKES  {count}"
    font = _font(max(18, round(height * 0.042)), language)
    text = _text_image(label, font, (255, 244, 232, 255))
    pad_x, pad_y = max(10, round(height * 0.016)), max(6, round(height * 0.012))
    badge = Image.new("RGBA", (text.width + pad_x * 2, text.height + pad_y * 2), (18, 20, 24, 210))
    badge.alpha_composite(text, (pad_x, pad_y))
    return cv2.cvtColor(np.array(badge), cv2.COLOR_RGBA2BGRA)


def _caption(width: int, height: int, language: str) -> np.ndarray:
    label = "进球" if language == "zh-CN" else "MAKE"
    font = _font(max(36, round(height * 0.12)), language)
    text = _text_image(label, font, (255, 159, 97, 255))
    pad_x, pad_y = max(18, round(width * 0.02)), max(10, round(height * 0.02))
    card = Image.new("RGBA", (text.width + pad_x * 2, text.height + pad_y * 2), (18, 20, 24, 200))
    card.alpha_composite(text, (pad_x, pad_y))
    return cv2.cvtColor(np.array(card), cv2.COLOR_RGBA2BGRA)


def _stats_card(width: int, height: int, attempts: int, makes: int, language: str) -> np.ndarray:
    accuracy = f"{makes * 100 / attempts:.1f}%" if attempts else "—"
    if language == "zh-CN":
        title, rows = "本场数据", [("出手", str(attempts)), ("进球", str(makes)), ("命中率", accuracy)]
    else:
        title, rows = "GAME STATS", [("SHOTS", str(attempts)), ("MAKES", str(makes)), ("FG", accuracy)]
    image = Image.new("RGB", (width, height), (18, 20, 24))
    draw = ImageDraw.Draw(image)
    title_font = _font(max(22, round(height * 0.055)), language)
    value_font = _font(max(28, round(height * 0.09)), language)
    label_font = _font(max(14, round(height * 0.032)), language)
    title_box = draw.textbbox((0, 0), title, font=title_font)
    draw.text(((width - (title_box[2] - title_box[0])) / 2, height * 0.18), title, font=title_font, fill=(255, 159, 97))
    column = width / 3
    for index, (label, value) in enumerate(rows):
        center = column * index + column / 2
        value_box = draw.textbbox((0, 0), value, font=value_font)
        label_box = draw.textbbox((0, 0), label, font=label_font)
        draw.text((center - (value_box[2] - value_box[0]) / 2, height * 0.42), value, font=value_font, fill=(241, 239, 236))
        draw.text((center - (label_box[2] - label_box[0]) / 2, height * 0.58), label, font=label_font, fill=(168, 172, 180))
    return cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)


def draw_glow_trail(frame: np.ndarray, points: list[tuple[int, int]]) -> None:
    if not points:
        return
    height, width = frame.shape[:2]
    pad = max(22, round(height * 0.07))
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    x1, y1 = max(0, min(xs) - pad), max(0, min(ys) - pad)
    x2, y2 = min(width, max(xs) + pad + 1), min(height, max(ys) + pad + 1)
    if x2 <= x1 or y2 <= y1:
        return
    glow = np.zeros((y2 - y1, x2 - x1, 3), dtype=np.uint8)
    local = [(x - x1, y - y1) for x, y in points]
    last = len(local) - 1
    for index, point in enumerate(local):
        strength = (index + 1) / len(local)
        radius = max(3, round(height * (0.01 + 0.02 * strength)))
        color = (round(50 + 80 * strength), round(140 + 90 * strength), round(220 + 35 * strength))
        cv2.circle(glow, point, radius, color, -1, cv2.LINE_AA)
        if index:
            thickness = max(2, round(height * (0.008 + 0.016 * strength)))
            cv2.line(glow, local[index - 1], point, color, thickness, cv2.LINE_AA)
    sigma = max(3.0, height * 0.018)
    glow = cv2.GaussianBlur(glow, (0, 0), sigmaX=sigma)
    region = frame[y1:y2, x1:x2]
    region[:] = cv2.add(region, glow)
    region[:] = cv2.add(region, glow // 2)
    if last >= 0:
        cv2.circle(frame, points[-1], max(3, round(height * 0.012)), (210, 240, 255), -1, cv2.LINE_AA)


def _paste(frame: np.ndarray, overlay: np.ndarray, origin: tuple[int, int]) -> None:
    x, y = origin
    height, width = overlay.shape[:2]
    x = min(max(x, 0), frame.shape[1] - width)
    y = min(max(y, 0), frame.shape[0] - height)
    region = frame[y:y + height, x:x + width]
    alpha = overlay[:, :, 3:4] / 255
    region[:] = (overlay[:, :, :3] * alpha + region * (1 - alpha)).astype(np.uint8)


def _source_fps(source: Path, fallback: float) -> float:
    probe = shutil.which("ffprobe")
    if probe is None:
        return fallback
    result = subprocess.run(
        [probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", str(source)],
        capture_output=True, text=True, errors="replace",
    )
    rate = result.stdout.strip()
    if result.returncode != 0 or "/" not in rate:
        return fallback
    numerator, denominator = rate.split("/", 1)
    try:
        fps = float(numerator) / float(denominator)
    except ValueError:
        return fallback
    return fps if isfinite(fps) and fps > 0 else fallback


def _has_audio(source: Path) -> bool:
    probe = shutil.which("ffprobe")
    if probe is None:
        return True
    result = subprocess.run(
        [probe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(source)],
        capture_output=True, text=True, errors="replace",
    )
    return result.returncode == 0 and bool(result.stdout.strip())


def _mux(silent: Path, source: Path, output: Path, delay: float, fps: float) -> None:
    command = ["-i", str(silent)]
    maps = ["-map", "0:v:0"]
    if _has_audio(source):
        command += ["-i", str(source)]
        delay_ms = max(0, round(delay * 1000))
        command += ["-filter_complex", f"[1:a]adelay={delay_ms}|{delay_ms},apad[a]", "-map", "[a]", "-c:a", "aac", "-shortest"]
    encode(
        [
            *command, *maps, "-r", f"{fps:.6f}", "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(output),
        ],
        output.parent,
    )
