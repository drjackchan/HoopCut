"""Crop a video to 9:16 and pan the frame so it follows the ball."""

from collections.abc import Callable
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from .editing import ffmpeg_path
from .effects import BallTrack, _mux, _source_fps, scan_video

Progress = Callable[[int, int], None]
FOLLOW = 0.42
CATCH_UP = 0.88
MAX_PAN_PER_SECOND = 1.6
MAX_CATCH_UP_PER_SECOND = 4.0
EDGE_MARGIN = 0.24
CUT_DIFF = 4.0
MOTION_THRESHOLD = 18
MIN_MOTION = 80


def crop_size(width: int, height: int) -> tuple[int, int]:
    width -= width % 2
    height -= height % 2
    crop_width = min(width, max(2, round(height * 9 / 16)))
    crop_width -= crop_width % 2
    if width < 2 or height < 2 or crop_width < 2:
        raise ValueError("视频尺寸太小，无法裁成竖屏")
    return crop_width, height


def ball_centers(track: BallTrack, frames: int, width: int) -> list[float]:
    centers: list[float | None] = [None] * frames
    for frame, x, _y in track:
        if 0 <= frame < frames:
            centers[frame] = float(min(max(x, 0), width - 1))
    known = [index for index, value in enumerate(centers) if value is not None]
    if not known:
        return [width / 2] * frames
    first, last = known[0], known[-1]
    for index in range(first):
        centers[index] = width / 2
    for index in range(last + 1, frames):
        centers[index] = centers[last]
    for start, end in zip(known, known[1:]):
        span = end - start
        if span > 12:
            for index in range(start + 1, end):
                centers[index] = centers[start]
            continue
        for index in range(start + 1, end):
            weight = (index - start) / span
            centers[index] = centers[start] + (centers[end] - centers[start]) * weight
    return [float(value) for value in centers]


def follow_centers(
    track: BallTrack,
    motion: list[float | None],
    cuts: set[int],
    frames: int,
    width: int,
) -> list[float]:
    balls: list[float | None] = [None] * frames
    for frame, x, _y in track:
        if 0 <= frame < frames:
            balls[frame] = float(min(max(x, 0), width - 1))
    motion = (motion + [None] * frames)[:frames]
    centers: list[float] = []
    last = width / 2
    for index in range(frames):
        if index in cuts:
            last = motion[index] if motion[index] is not None else width / 2
        if balls[index] is not None:
            last = balls[index]
        else:
            previous = _nearest_ball(balls, cuts, index, -1)
            following = _nearest_ball(balls, cuts, index, 1)
            if previous is not None and following is not None and following[0] - previous[0] <= 12:
                weight = (index - previous[0]) / (following[0] - previous[0])
                last = previous[1] + (following[1] - previous[1]) * weight
            elif motion[index] is not None:
                last = motion[index]
        centers.append(float(last))
    return centers


def _nearest_ball(
    balls: list[float | None],
    cuts: set[int],
    index: int,
    step: int,
) -> tuple[int, float] | None:
    cursor = index + step
    while 0 <= cursor < len(balls):
        if cursor in cuts or (step < 0 and cursor + 1 in cuts):
            return None
        if balls[cursor] is not None:
            return cursor, float(balls[cursor])
        cursor += step
    return None


def scene_motion(source: Path, width: int) -> tuple[list[float | None], set[int]]:
    capture = cv2.VideoCapture(str(source))
    motion: list[float | None] = []
    cuts: set[int] = set()
    previous = None
    index = 0
    try:
        while True:
            readable, frame = capture.read()
            if not readable:
                break
            gray = cv2.cvtColor(frame[:, :width], cv2.COLOR_BGR2GRAY)
            gray = cv2.GaussianBlur(gray, (5, 5), 0)
            if previous is None:
                motion.append(None)
            else:
                diff = cv2.absdiff(gray, previous)
                if float(diff.mean()) >= CUT_DIFF:
                    cuts.add(index)
                mask = cv2.threshold(diff, MOTION_THRESHOLD, 255, cv2.THRESH_BINARY)[1]
                _ys, xs = np.where(mask > 0)
                motion.append(float(np.median(xs)) if len(xs) >= MIN_MOTION else None)
            previous = gray
            index += 1
    finally:
        capture.release()
    return motion, cuts


def camera_lefts(
    centers: list[float],
    width: int,
    crop_width: int,
    fps: float,
    cuts: set[int] | None = None,
) -> list[int]:
    max_left = max(0, width - crop_width)
    camera = centers[0] if centers else width / 2
    margin = crop_width * EDGE_MARGIN
    cuts = cuts or set()
    lefts = []
    for index, target in enumerate(centers):
        left_edge = camera - crop_width / 2
        right_edge = camera + crop_width / 2
        outside = target < left_edge or target > right_edge
        if target < left_edge + margin:
            desired = target + crop_width / 2 - margin
        elif target > right_edge - margin:
            desired = target - crop_width / 2 + margin
        else:
            desired = camera + (target - camera) * 0.12
        if index in cuts:
            camera = desired
        else:
            follow = CATCH_UP if outside else FOLLOW
            limit = MAX_CATCH_UP_PER_SECOND if outside else MAX_PAN_PER_SECOND
            max_step = max(1.0, width * limit / max(fps, 1))
            step = (desired - camera) * follow
            camera += min(max(step, -max_step), max_step)
        camera = min(max(camera, crop_width / 2), width - crop_width / 2)
        left = int(round(camera - crop_width / 2))
        left = min(max(left, 0), max_left)
        left -= left % 2
        lefts.append(left)
    return lefts


def export_vertical(
    source: Path,
    output: Path,
    model: Path,
    device: str | None = None,
    on_detect: Progress | None = None,
    on_frame: Progress | None = None,
) -> tuple[Path, int, int]:
    _times, attempts, makes, track = scan_video(source, model, device, on_detect)
    return render_vertical(source, output, track, on_frame), attempts, makes


def render_vertical(
    source: Path,
    output: Path,
    track: BallTrack,
    on_frame: Progress | None = None,
) -> Path:
    source, output = Path(source).resolve(), Path(output).resolve()
    if source == output or output.suffix.lower() != ".mp4":
        raise ValueError("请选择与输入不同的 MP4 输出路径")
    if not source.is_file():
        raise ValueError(f"找不到输入文件：{source}")
    ffmpeg_path()

    capture = cv2.VideoCapture(str(source))
    try:
        fps = _source_fps(source, capture.get(cv2.CAP_PROP_FPS))
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if not capture.isOpened() or not isfinite(fps) or fps <= 0 or width <= 0 or height <= 0:
            raise ValueError("无法读取视频或获取帧率，请检查文件是否可正常播放")
        width -= width % 2
        crop_width, crop_height = crop_size(width, height)
        frame_total = max(int(capture.get(cv2.CAP_PROP_FRAME_COUNT)), 0)
        motion, cuts = scene_motion(source, width)
        centers = follow_centers(track, motion, cuts, max(frame_total, len(motion), 1), width)
        lefts = camera_lefts(centers, width, crop_width, fps, cuts)

        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".hoopcut-vert-", dir=output.parent) as folder:
            silent = Path(folder) / "vertical.mp4"
            writer = cv2.VideoWriter(str(silent), cv2.VideoWriter_fourcc(*"mp4v"), fps, (crop_width, crop_height))
            if not writer.isOpened():
                raise RuntimeError("无法写入竖屏视频")
            index = 0
            try:
                while True:
                    readable, frame = capture.read()
                    if not readable:
                        break
                    if frame.shape[1] < width or frame.shape[0] < crop_height:
                        frame = cv2.copyMakeBorder(
                            frame,
                            0, max(0, crop_height - frame.shape[0]),
                            0, max(0, width - frame.shape[1]),
                            cv2.BORDER_REPLICATE,
                        )
                    if index >= len(lefts):
                        motion, cuts = scene_motion(source, width)
                        centers = follow_centers(track, motion, cuts, index + 1, width)
                        lefts = camera_lefts(centers, width, crop_width, fps, cuts)
                    left = lefts[index]
                    writer.write(frame[:crop_height, left:left + crop_width])
                    index += 1
                    if on_frame and (index == 1 or index == frame_total or index % 15 == 0):
                        on_frame(index, max(frame_total, index))
            finally:
                writer.release()
            if index == 0:
                raise ValueError("视频中没有可解码的画面")
            _mux(silent, source, output, 0, fps)
    finally:
        capture.release()
    return output
