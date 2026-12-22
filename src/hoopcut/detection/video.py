from collections.abc import Callable
from dataclasses import dataclass
from math import ceil, hypot, isfinite
from pathlib import Path

import cv2
import torch
from ultralytics import YOLO

from .trajectory import (
    Observation,
    above_rim,
    clean_ball_pos,
    clean_hoop_pos,
    in_hoop_column,
    made_shot,
    near_hoop_below,
)


@dataclass(frozen=True)
class Shot:
    frame: int
    timestamp: float
    made: bool


@dataclass(frozen=True)
class Detection:
    shots: list[Shot]
    duration: float
    annotated: Path | None


def preferred_device() -> str:
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


class BasketballShotDetector:
    def __init__(self, model_path: Path, device: str | None = None):
        self.model = YOLO(str(model_path))
        self.device = device or preferred_device()

    def analyze(
        self,
        video: Path,
        annotated: Path | None = None,
        on_frame: Callable[[int, int], None] | None = None,
        on_shot: Callable[[Shot], None] | None = None,
        ball_track: list[tuple[int, int, int]] | None = None,
    ) -> Detection:
        capture = cv2.VideoCapture(str(video))
        writer = None
        shots: list[Shot] = []
        balls: list[Observation] = []
        hoops: list[Observation] = []
        up_frame = down_frame = None
        frame_count = 0
        try:
            fps = capture.get(cv2.CAP_PROP_FPS)
            if not capture.isOpened() or not isfinite(fps) or fps <= 0:
                raise ValueError("无法读取视频或获取帧率，请检查文件是否可正常播放")
            frame_total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
            if annotated is not None:
                size = (int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)), int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)))
                writer = cv2.VideoWriter(str(annotated), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
                if not writer.isOpened():
                    raise RuntimeError("无法写入轨迹标注视频，可关闭轨迹标注后重试")

            while True:
                readable, frame = capture.read()
                if not readable:
                    break

                predictions = self.model(frame, conf=0.15, device=self.device, verbose=False)
                ball_boxes = []
                hoop_candidates: list[tuple[Observation, float]] = []
                ball_candidates: list[tuple[Observation, float, tuple[int, int, int, int]]] = []
                self._collect(predictions, frame_count, hoop_candidates, ball_candidates)

                # A wide frame shrinks the hoop below the default detector scale.
                if not hoop_candidates and not hoops:
                    self._search_hoop(frame, frame_count, hoop_candidates, ball_candidates)

                # The wide camera often loses the ball at the rim, so re-check a crop around the hoop.
                if hoops:
                    self._collect_hoop_crop(frame, hoops[-1], frame_count, hoop_candidates, ball_candidates)

                if hoop_candidates:
                    if hoops:
                        previous = hoops[-1][0]
                        chosen_hoop = min(
                            hoop_candidates,
                            key=lambda item: hypot(item[0][0][0] - previous[0], item[0][0][1] - previous[1]),
                        )
                    else:
                        chosen_hoop = max(hoop_candidates, key=lambda item: item[1])
                    hoops.append(chosen_hoop[0])

                hoop = hoops[-1] if hoops else None
                chosen_ball = select_ball(ball_candidates, balls, frame_count, hoop)
                if chosen_ball is not None:
                    balls.append(chosen_ball[0])
                    ball_boxes.append(chosen_ball[2])

                clean_ball_pos(balls, frame_count, hoop)
                clean_hoop_pos(hoops)
                if ball_track is not None and balls and balls[-1][1] == frame_count:
                    center = balls[-1][0]
                    ball_track.append((frame_count, center[0], center[1]))
                if up_frame is not None and frame_count - up_frame > 45 and down_frame is None:
                    up_frame = None
                if balls and hoops and balls[-1][1] == frame_count:
                    center, observed_frame, _, _ = balls[-1]
                    if up_frame is None and above_rim(center, hoops[-1]):
                        up_frame = observed_frame
                    if up_frame is not None and down_frame is None and observed_frame > up_frame:
                        if near_hoop_below(center, hoops[-1]):
                            down_frame = observed_frame
                    if down_frame is not None:
                        trajectory = [point for point in balls if up_frame <= point[1] <= down_frame]
                        shot = Shot(down_frame, round(down_frame / fps, 2), made_shot(trajectory, hoops[-1]))
                        shots.append(shot)
                        if on_shot:
                            on_shot(shot)
                        up_frame = down_frame = None

                if writer is not None:
                    for point in balls:
                        cv2.circle(frame, point[0], 3, (255, 0, 0), -1)
                    for x1, y1, x2, y2 in ball_boxes:
                        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 0, 255), 2)
                    writer.write(frame)

                frame_count += 1
                if on_frame and (frame_count == 1 or frame_count % 30 == 0):
                    on_frame(frame_count, frame_total)

            if frame_count == 0:
                raise ValueError("视频中没有可解码的画面")
            if down_frame is not None and hoops:
                trajectory = [point for point in balls if up_frame <= point[1] <= down_frame]
                shot = Shot(down_frame, round(down_frame / fps, 2), made_shot(trajectory, hoops[-1]))
                shots.append(shot)
                if on_shot:
                    on_shot(shot)
            return Detection(shots, frame_count / fps, annotated)
        finally:
            capture.release()
            if writer is not None:
                writer.release()

    def _collect(
        self,
        predictions,
        frame_count: int,
        hoop_candidates: list[tuple[Observation, float]],
        ball_candidates: list[tuple[Observation, float, tuple[int, int, int, int]]],
        origin: tuple[int, int] = (0, 0),
    ) -> None:
        offset_x, offset_y = origin
        for result in predictions:
            for x1, y1, x2, y2, confidence, label in result.boxes.data.cpu().tolist():
                x1, y1, x2, y2 = map(int, (x1, y1, x2, y2))
                x1, x2 = x1 + offset_x, x2 + offset_x
                y1, y2 = y1 + offset_y, y2 + offset_y
                width, height = x2 - x1, y2 - y1
                center = ((x1 + x2) // 2, (y1 + y2) // 2)
                observation = (center, frame_count, width, height)
                confidence = ceil(confidence * 100) / 100
                if label == 1 and confidence > 0.3:
                    hoop_candidates.append((observation, confidence))
                if label == 0:
                    ball_candidates.append((observation, confidence, (x1, y1, x2, y2)))

    def _search_hoop(
        self,
        frame,
        frame_count: int,
        hoop_candidates: list[tuple[Observation, float]],
        ball_candidates: list[tuple[Observation, float, tuple[int, int, int, int]]],
    ) -> None:
        predictions = self.model(frame, conf=0.15, imgsz=1280, device=self.device, verbose=False)
        self._collect(predictions, frame_count, hoop_candidates, ball_candidates)

    def _collect_hoop_crop(
        self,
        frame,
        hoop: Observation,
        frame_count: int,
        hoop_candidates: list[tuple[Observation, float]],
        ball_candidates: list[tuple[Observation, float, tuple[int, int, int, int]]],
    ) -> None:
        (cx, cy), _, width, height = hoop
        pad_x = max(4 * width, 180)
        pad_y = max(4 * height, 180)
        frame_h, frame_w = frame.shape[:2]
        x1 = max(0, cx - pad_x)
        y1 = max(0, cy - pad_y)
        x2 = min(frame_w, cx + pad_x)
        y2 = min(frame_h, cy + pad_y)
        if x2 - x1 < 32 or y2 - y1 < 32:
            return
        crop = frame[y1:y2, x1:x2]
        predictions = self.model(crop, conf=0.15, device=self.device, verbose=False)
        self._collect(predictions, frame_count, hoop_candidates, ball_candidates, (x1, y1))


BallCandidate = tuple[Observation, float, tuple[int, int, int, int]]


def select_ball(
    candidates: list[BallCandidate],
    balls: list[Observation],
    frame: int,
    hoop: Observation | None,
) -> BallCandidate | None:
    usable = []
    recent = balls[-1] if balls and frame - balls[-1][1] <= 30 else None
    for candidate in candidates:
        observation, confidence, _ = candidate
        _, _, width, height = observation
        if width <= 0 or height <= 0 or height > 2.4 * width or width > 2.4 * height:
            continue
        # A player is much wider and taller than the ball that was just tracked.
        if recent is not None and width > 2.2 * recent[2] and height > 2.2 * recent[3]:
            continue
        if confidence > 0.25 or (hoop is not None and in_hoop_column(observation[0], hoop)):
            usable.append(candidate)
    if not usable:
        return None

    if balls and frame - balls[-1][1] <= 8:
        previous = balls[-1]
        step = max(90, 6 * hypot(previous[2], previous[3]))
        nearby = [
            candidate
            for candidate in usable
            if hypot(candidate[0][0][0] - previous[0][0], candidate[0][0][1] - previous[0][1]) <= step
        ]
        if nearby:
            closest = min(
                nearby,
                key=lambda candidate: hypot(
                    candidate[0][0][0] - previous[0][0], candidate[0][0][1] - previous[0][1]
                ),
            )
            hoop_ball = _best_hoop_ball(usable, hoop)
            if hoop_ball is not None and not _near_hoop(closest[0][0], hoop) and hoop_ball[1] >= closest[1] + 0.2:
                return hoop_ball
            return closest

    hoop_ball = _best_hoop_ball(usable, hoop)
    if hoop_ball is not None:
        return hoop_ball
    confident = [candidate for candidate in usable if candidate[1] >= 0.4]
    if not confident:
        return None
    return max(confident, key=lambda candidate: candidate[1])


def _near_hoop(center: tuple[int, int], hoop: Observation | None) -> bool:
    if hoop is None:
        return False
    x, y = center
    (cx, cy), _, width, height = hoop
    return abs(x - cx) < 2 * width and cy - 2 * height < y < cy + 2.5 * height


def _best_hoop_ball(candidates: list[BallCandidate], hoop: Observation | None) -> BallCandidate | None:
    if hoop is None:
        return None
    near_hoop = [candidate for candidate in candidates if _near_hoop(candidate[0][0], hoop)]
    if not near_hoop:
        return None
    return max(near_hoop, key=lambda candidate: candidate[1])
