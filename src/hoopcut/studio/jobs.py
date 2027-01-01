from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
import logging
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ..effects import EffectOptions, apply_effects, reel_make_times, scan_video
from ..pipeline import ClipOptions, Progress, create_highlight
from ..vertical import render_vertical

TERMINAL = {"completed", "failed"}
logger = logging.getLogger(__name__)


class Jobs:
    def __init__(self, data: Path, model: Path, device: str | None, publish):
        self.folder = data / "jobs"
        self.outputs = data / "outputs"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.outputs.mkdir(parents=True, exist_ok=True)
        self.model = model
        self.device = device
        self.publish = publish
        self.lock = Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hoopcut")
        self.active_uploads = {}
        for path in self.folder.glob("*.json"):
            job = self.read(path.stem)
            if job and not job["completed"]:
                job.update(status="failed", stage="任务中断", completed=True, error="工作台已重启，请重新发起任务")
                self._save(path.stem, job)

    def read(self, task_id: str) -> dict | None:
        path = self.folder / f"{task_id}.json"
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        return None

    def _save(self, task_id: str, job: dict) -> None:
        destination = self.folder / f"{task_id}.json"
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        temporary.replace(destination)

    def highlights(self) -> list[dict]:
        items = []
        for path in self.folder.glob("*.json"):
            job = self.read(path.stem)
            result = job.get("result") if job else None
            video = result.get("highlightVideo") if isinstance(result, dict) else None
            if not job or job.get("status") != "completed" or not video or not (self.outputs / video).is_file():
                continue
            if job.get("kind") in {"effects", "vertical"}:
                continue
            items.append({
                "taskId": path.stem,
                "filename": job.get("filename"),
                "highlightVideo": video,
                "totalShots": result.get("totalShots", 0),
                "madeShots": result.get("madeShots", 0),
                "accuracy": result.get("accuracy", 0),
            })
        items.sort(key=lambda item: (self.folder / f"{item['taskId']}.json").stat().st_mtime, reverse=True)
        return items[:12]

    def active(self) -> list[dict]:
        items = []
        for path in self.folder.glob("*.json"):
            job = self.read(path.stem)
            if not job or job.get("completed"):
                continue
            items.append({
                "taskId": path.stem,
                "kind": job.get("kind") or "highlight",
                "status": job.get("status"),
                "progress": job.get("progress", 0),
                "filename": job.get("filename"),
                "updated": path.stat().st_mtime,
            })
        items.sort(key=lambda item: (item["status"] == "starting", -item["updated"]))
        return items

    def incomplete_effects(self) -> str | None:
        return self._incomplete("effects")

    def incomplete_vertical(self) -> str | None:
        return self._incomplete("vertical")

    def _incomplete(self, kind: str) -> str | None:
        for item in self.active():
            if item["kind"] == kind:
                return item["taskId"]
        return None

    def start(self, file_id: str, source: Path, options: ClipOptions) -> str:
        with self.lock:
            if file_id in self.active_uploads:
                return self.active_uploads[file_id]
            if not source.is_file():
                raise FileNotFoundError("找不到已上传的视频")
            task_id = str(uuid4())
            job = {
                "status": "starting", "progress": 0, "stage": "已加入处理队列",
                "completed": False, "filename": source.name.removeprefix(f"{file_id}_"),
                "settings": asdict(options),
            }
            self._save(task_id, job)
            self.active_uploads[file_id] = task_id
            self.executor.submit(self._run, task_id, file_id, source, options, job)
            return task_id

    def start_effects(
        self,
        source: Path,
        filename: str,
        options: EffectOptions,
        *,
        file_id: str | None = None,
        make_times: list[float] | None = None,
        attempts: int | None = None,
        makes: int | None = None,
    ) -> str:
        with self.lock:
            existing = self.incomplete_effects()
            if existing:
                return existing
            if file_id and file_id in self.active_uploads:
                return self.active_uploads[file_id]
            if not source.is_file():
                raise FileNotFoundError("找不到要添加特效的视频")
            task_id = str(uuid4())
            job = {
                "kind": "effects",
                "status": "starting", "progress": 0, "stage": "已加入处理队列",
                "completed": False, "filename": filename,
                "settings": {
                    "makeCaption": options.make_caption,
                    "runningScore": options.running_score,
                    "statsCard": options.stats_card,
                    "glowTrail": options.glowing_trail,
                    "language": options.language,
                },
            }
            self._save(task_id, job)
            if file_id:
                self.active_uploads[file_id] = task_id
            self.executor.submit(
                self._run_effects, task_id, file_id, source, options, job, make_times, attempts, makes
            )
            return task_id

    def start_vertical(self, source: Path, filename: str, file_id: str | None = None) -> str:
        with self.lock:
            existing = self.incomplete_vertical()
            if existing:
                return existing
            if file_id and file_id in self.active_uploads:
                return self.active_uploads[file_id]
            if not source.is_file():
                raise FileNotFoundError("找不到要裁成竖屏的视频")
            task_id = str(uuid4())
            job = {
                "kind": "vertical",
                "status": "starting", "progress": 0, "stage": "已加入处理队列",
                "completed": False, "filename": filename,
                "settings": {"aspect": "9:16", "followBall": True},
            }
            self._save(task_id, job)
            if file_id:
                self.active_uploads[file_id] = task_id
            self.executor.submit(self._run_vertical, task_id, file_id, source, job)
            return task_id

    def _run(self, task_id: str, file_id: str, source: Path, options: ClipOptions, job: dict) -> None:
        def update(status: str, progress: int, stage: str, **fields) -> None:
            job.update(status=status, progress=progress, stage=stage, completed=status in TERMINAL, **fields)
            self._save(task_id, job)
            try:
                self.publish(task_id, {**job, "log": stage})
            except Exception:
                logger.exception("Unable to publish job progress")

        def on_progress(event: Progress) -> None:
            update(
                event.status, event.percent, event.message,
                current=event.current, total=event.total,
            )

        try:
            output = self.outputs / f"{task_id}_highlight.mp4"
            reel = create_highlight(source, output, options, self.model, self.device, on_progress=on_progress)
            result = {
                "totalShots": reel.attempts, "madeShots": reel.makes, "accuracy": reel.accuracy,
                "highlightVideo": reel.output.name if reel.output else None,
                "timestamps": [{"frame": s.shot_frame, "timestamp": s.shot_time, "made": True} for s in reel.segments],
                "segments": [asdict(segment) for segment in reel.segments],
                "fileSize": output.stat().st_size if reel.output else 0,
            }
            with self.lock:
                source.unlink(missing_ok=True)
                update("completed", 100, "集锦已生成" if reel.output else "检测完成", result=result)
        except Exception as error:
            logger.exception("Job %s failed", task_id)
            update("failed", job["progress"], "处理失败", error=str(error))
        finally:
            with self.lock:
                self.active_uploads.pop(file_id, None)

    def _run_effects(
        self,
        task_id: str,
        file_id: str | None,
        source: Path,
        options: EffectOptions,
        job: dict,
        make_times: list[float] | None,
        attempts: int | None,
        makes: int | None,
    ) -> None:
        def update(status: str, progress: int, stage: str, **fields) -> None:
            job.update(status=status, progress=progress, stage=stage, completed=status in TERMINAL, **fields)
            self._save(task_id, job)
            try:
                self.publish(task_id, {**job, "log": stage})
            except Exception:
                logger.exception("Unable to publish job progress")

        try:
            ball_track = None
            if make_times is None or options.glowing_trail:
                update("detecting", 5, "正在识别进球时刻" if make_times is None else "正在追踪篮球轨迹")

                def on_detect(current: int, total: int) -> None:
                    progress = 8 + int(52 * min(current / total, 1)) if total > 0 else 8
                    update("detecting", progress, f"已分析 {current:,} / {total:,} 帧" if total else f"已分析 {current:,} 帧",
                           current=current, total=total or None)

                detected_times, detected_attempts, detected_makes, ball_track = scan_video(
                    source, self.model, self.device, on_detect
                )
                if make_times is None:
                    make_times = detected_times
                if attempts is None:
                    attempts = detected_attempts
                if makes is None:
                    makes = detected_makes
                if not options.glowing_trail:
                    ball_track = None
            if attempts is None:
                attempts = makes if makes is not None else len(make_times)
            if makes is None:
                makes = len(make_times)
            if makes > attempts:
                raise ValueError("进球数不能超过投篮数")

            output = self.outputs / f"{task_id}_effects.mp4"
            update("generating", 64, "正在添加特效")

            def on_frame(current: int, total: int) -> None:
                progress = 64 + int(34 * min(current / total, 1)) if total else 64
                update("generating", progress, f"已渲染 {current:,} / {total:,} 帧" if total else f"已渲染 {current:,} 帧",
                       current=current, total=total or None)

            apply_effects(source, output, make_times, attempts, makes, options, on_frame, ball_track)
            result = {
                "totalShots": attempts, "madeShots": makes,
                "accuracy": round(makes * 100 / attempts, 2) if attempts else 0.0,
                "highlightVideo": output.name, "fileSize": output.stat().st_size,
            }
            with self.lock:
                if file_id:
                    source.unlink(missing_ok=True)
                update("completed", 100, "特效已添加", result=result)
        except Exception as error:
            logger.exception("Effects job %s failed", task_id)
            update("failed", job["progress"], "处理失败", error=str(error))
        finally:
            if file_id:
                with self.lock:
                    self.active_uploads.pop(file_id, None)

    def _run_vertical(self, task_id: str, file_id: str | None, source: Path, job: dict) -> None:
        def update(status: str, progress: int, stage: str, **fields) -> None:
            job.update(status=status, progress=progress, stage=stage, completed=status in TERMINAL, **fields)
            self._save(task_id, job)
            try:
                self.publish(task_id, {**job, "log": stage})
            except Exception:
                logger.exception("Unable to publish job progress")

        try:
            update("detecting", 5, "正在追踪篮球")

            def on_detect(current: int, total: int) -> None:
                progress = 8 + int(52 * min(current / total, 1)) if total > 0 else 8
                update("detecting", progress, f"已分析 {current:,} / {total:,} 帧" if total else f"已分析 {current:,} 帧",
                       current=current, total=total or None)

            _times, attempts, makes, track = scan_video(source, self.model, self.device, on_detect)
            output = self.outputs / f"{task_id}_vertical.mp4"
            update("generating", 64, "正在裁成竖屏")

            def on_frame(current: int, total: int) -> None:
                progress = 64 + int(34 * min(current / total, 1)) if total else 64
                update("generating", progress, f"已渲染 {current:,} / {total:,} 帧" if total else f"已渲染 {current:,} 帧",
                       current=current, total=total or None)

            render_vertical(source, output, track, on_frame)
            result = {
                "totalShots": attempts, "madeShots": makes,
                "accuracy": round(makes * 100 / attempts, 2) if attempts else 0.0,
                "highlightVideo": output.name, "fileSize": output.stat().st_size,
            }
            with self.lock:
                if file_id:
                    source.unlink(missing_ok=True)
                update("completed", 100, "竖屏视频已生成", result=result)
        except Exception as error:
            logger.exception("Vertical job %s failed", task_id)
            update("failed", job["progress"], "处理失败", error=str(error))
        finally:
            if file_id:
                with self.lock:
                    self.active_uploads.pop(file_id, None)
