"""HTTP adapter for the optional HoopCut workbench."""

from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from flask_socketio import SocketIO

from ..editing import ffmpeg_path
from ..effects import EffectOptions, reel_make_times
from ..pipeline import DEFAULT_MODEL, ClipOptions
from .jobs import Jobs
from .uploads import MAX_CHUNKS, MAX_UPLOAD, Uploads, valid_id


def create_app(data: Path, model: Path = DEFAULT_MODEL, device: str | None = None) -> tuple[Flask, SocketIO]:
    data = data.resolve()
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD + 1024 * 1024
    socket = SocketIO(app, async_mode="threading")
    uploads = Uploads(data)
    jobs = Jobs(data, model, device, lambda task_id, state: socket.emit(
        "task_progress", {"taskId": task_id, "data": state}
    ))

    def payload() -> dict:
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            raise ValueError("请求须包含 JSON 对象")
        return value

    def upload_id(value: object) -> str:
        if not valid_id(value):
            raise ValueError("文件 ID 无效")
        return value

    def flag(body: dict, key: str, default: bool = True) -> bool:
        value = body.get(key, default)
        if type(value) is not bool:
            raise ValueError("特效选项须为布尔值")
        return value

    def count(value: object) -> int | None:
        if value is None or value == "":
            return None
        if type(value) is not int or value < 0:
            raise ValueError("投篮数和进球数须为非负整数")
        return value

    @app.errorhandler(ValueError)
    def invalid(error):
        return jsonify(success=False, error=str(error)), 400

    @app.errorhandler(FileNotFoundError)
    def not_found(error):
        return jsonify(success=False, error=str(error)), 404

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(success=False, error="视频文件超过 20 GB"), 413

    @app.post("/api/upload")
    def upload():
        file = request.files.get("video") or request.files.get("file")
        if file is None:
            raise ValueError("请选择视频文件")
        file_id, filename, size = uploads.save(file)
        return jsonify(success=True, fileId=file_id, filename=filename, fileSize=size)

    @app.post("/api/upload/init")
    def init_upload():
        return jsonify(success=True, fileId=uploads.open(payload().get("filename")))

    @app.post("/api/upload/chunk")
    def upload_chunk():
        file_id = upload_id(request.form.get("fileId"))
        index = request.form.get("chunkIndex", type=int)
        file = request.files.get("chunk")
        if file is None or index is None or not 0 <= index < MAX_CHUNKS:
            raise ValueError("视频分块无效")
        uploads.save_part(file_id, index, file)
        return jsonify(success=True)

    @app.post("/api/upload/complete")
    def complete_upload():
        body = payload()
        file_id = upload_id(body.get("fileId"))
        total = body.get("totalChunks")
        if type(total) is not int or not 1 <= total <= MAX_CHUNKS:
            raise ValueError("视频分块数量无效")
        filename, size = uploads.complete(file_id, body.get("filename"), total)
        return jsonify(success=True, fileId=file_id, filename=filename, fileSize=size)

    @app.post("/api/process")
    def process():
        body = payload()
        file_id = upload_id(body.get("fileId"))
        options = ClipOptions(
            body.get("beforeSeconds", 3), body.get("afterSeconds", 1), body.get("annotate", True)
        )
        source = uploads.find(file_id)
        if source is None:
            raise FileNotFoundError("找不到已上传的视频")
        return jsonify(success=True, taskId=jobs.start(file_id, source, options))

    @app.get("/api/highlights")
    def list_highlights():
        return jsonify(success=True, highlights=jobs.highlights())

    @app.get("/api/active")
    def list_active():
        return jsonify(success=True, jobs=jobs.active())

    @app.post("/api/effects")
    def effects():
        body = payload()
        language = body.get("language", "en")
        options = EffectOptions(
            flag(body, "makeCaption"), flag(body, "runningScore"), flag(body, "statsCard"),
            flag(body, "glowTrail"), language if isinstance(language, str) else "",
        )
        task_id = body.get("taskId")
        if task_id:
            source_job = jobs.read(upload_id(task_id))
            result = source_job.get("result") if source_job else None
            video = result.get("highlightVideo") if isinstance(result, dict) else None
            segments = result.get("segments") if isinstance(result, dict) else None
            if not source_job or source_job.get("status") != "completed" or not video or not isinstance(segments, list):
                raise FileNotFoundError("找不到已生成的集锦")
            source = jobs.outputs / video
            return jsonify(success=True, taskId=jobs.start_effects(
                source, source_job.get("filename") or video, options,
                make_times=reel_make_times(segments),
                attempts=int(result.get("totalShots", 0)),
                makes=int(result.get("madeShots", 0)),
            ))
        file_id = upload_id(body.get("fileId"))
        source = uploads.find(file_id)
        if source is None:
            raise FileNotFoundError("找不到已上传的视频")
        return jsonify(success=True, taskId=jobs.start_effects(
            source, source.name.removeprefix(f"{file_id}_"), options, file_id=file_id,
            attempts=count(body.get("attempts")), makes=count(body.get("makes")),
        ))

    @app.post("/api/vertical")
    def vertical():
        body = payload()
        task_id = body.get("taskId")
        if task_id:
            source_job = jobs.read(upload_id(task_id))
            result = source_job.get("result") if source_job else None
            video = result.get("highlightVideo") if isinstance(result, dict) else None
            if not source_job or source_job.get("status") != "completed" or not video:
                raise FileNotFoundError("找不到已生成的集锦")
            source = jobs.outputs / video
            return jsonify(success=True, taskId=jobs.start_vertical(source, source_job.get("filename") or video))
        file_id = upload_id(body.get("fileId"))
        source = uploads.find(file_id)
        if source is None:
            raise FileNotFoundError("找不到已上传的视频")
        return jsonify(success=True, taskId=jobs.start_vertical(
            source, source.name.removeprefix(f"{file_id}_"), file_id
        ))

    @app.get("/api/progress/<task_id>")
    @app.get("/api/status/<task_id>")
    def progress(task_id):
        job = jobs.read(task_id) if valid_id(task_id) else None
        if job is None:
            raise FileNotFoundError("任务不存在")
        return jsonify(job)

    @app.get("/api/download/<filename>")
    def download(filename):
        return send_from_directory(jobs.outputs, filename, as_attachment=True, download_name="HoopCut-" + filename)

    @app.get("/api/stream/<filename>")
    def stream(filename):
        return send_from_directory(jobs.outputs, filename, mimetype="video/mp4", conditional=True)

    @app.get("/api/health")
    def health():
        try:
            ffmpeg_path()
            ffmpeg = True
        except RuntimeError:
            ffmpeg = False
        components = {"model_file": model.is_file(), "ffmpeg": ffmpeg}
        return jsonify(status="healthy" if all(components.values()) else "degraded", components=components)

    return app, socket


def run(port: int, data: Path, model: Path, device: str | None) -> None:
    app, socket = create_app(data, model, device)
    socket.run(app, host="127.0.0.1", port=port, debug=False, allow_unsafe_werkzeug=True)
