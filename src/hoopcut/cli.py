import argparse
import json
import logging
import os
import sys
from dataclasses import asdict
from pathlib import Path

from .effects import EffectOptions, apply_effects, scan_video
from .pipeline import DEFAULT_MODEL, ClipOptions, create_highlight


def main() -> int:
    parser = argparse.ArgumentParser(prog="hoopcut", description="AI 篮球视频自动剪辑系统")
    commands = parser.add_subparsers(dest="command", required=True)
    clip = commands.add_parser("clip", help="检测进球并导出 MP4 集锦")
    clip.add_argument("source", type=Path, help="比赛或训练录像")
    clip.add_argument("-o", "--output", type=Path, help="输出路径，默认在输入旁生成 *_highlights.mp4")
    clip.add_argument("--before", type=float, default=3, help="进球前保留秒数，默认 3")
    clip.add_argument("--after", type=float, default=1, help="进球后保留秒数，默认 1")
    clip.add_argument("--clean", action="store_true", help="保留原画面，关闭轨迹标注")
    clip.add_argument("--model", type=Path, default=DEFAULT_MODEL, help="替换 YOLOv8 权重")
    clip.add_argument("--device", help="推理设备，默认自动选择")
    studio = commands.add_parser("studio", help="启动本地工作台的处理服务")
    studio.add_argument("--port", type=int, default=5000)
    studio.add_argument("--data-dir", type=Path, default=Path(os.getenv("HOOPCUT_DATA_DIR", ".hoopcut")))
    studio.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    studio.add_argument("--device")
    effects = commands.add_parser("effects", help="给已剪好的视频添加进球字幕、比分和数据卡")
    effects.add_argument("source", type=Path, help="已剪辑的视频")
    effects.add_argument("-o", "--output", type=Path, help="输出路径，默认在输入旁生成 *_effects.mp4")
    effects.add_argument("--no-caption", action="store_true", help="不显示进球字幕")
    effects.add_argument("--no-score", action="store_true", help="不显示累计进球")
    effects.add_argument("--no-stats", action="store_true", help="不添加片头片尾数据卡")
    effects.add_argument("--no-trail", action="store_true", help="不绘制篮球发光轨迹")
    effects.add_argument("--attempts", type=int, help="数据卡上的投篮数，默认重新检测")
    effects.add_argument("--makes", type=int, help="数据卡上的进球数，默认重新检测")
    effects.add_argument("--make-times", help="进球时间，单位秒，逗号分隔；省略时重新检测")
    effects.add_argument("--language", choices=("en", "zh-CN"), default="en", help="画面文字语言")
    effects.add_argument("--model", type=Path, default=DEFAULT_MODEL, help="替换 YOLOv8 权重")
    effects.add_argument("--device", help="推理设备，默认自动选择")
    vertical = commands.add_parser("vertical", help="把视频裁成竖屏，并让画面跟随篮球左右移动")
    vertical.add_argument("source", type=Path, help="比赛录像或已剪辑的视频")
    vertical.add_argument("-o", "--output", type=Path, help="输出路径，默认在输入旁生成 *_vertical.mp4")
    vertical.add_argument("--model", type=Path, default=DEFAULT_MODEL, help="替换 YOLOv8 权重")
    vertical.add_argument("--device", help="推理设备，默认自动选择")

    args = parser.parse_args()
    try:
        if args.command == "studio":
            from .studio import run

            logging.basicConfig(level=logging.INFO)
            run(args.port, args.data_dir, args.model, args.device)
        elif args.command == "effects":
            output = args.output or args.source.with_name(f"{args.source.stem}_effects.mp4")
            options = EffectOptions(
                not args.no_caption, not args.no_score, not args.no_stats, not args.no_trail, args.language
            )
            ball_track = None
            if args.make_times and args.no_trail:
                make_times = [float(item) for item in args.make_times.split(",") if item.strip()]
                attempts = args.attempts if args.attempts is not None else (args.makes if args.makes is not None else len(make_times))
                makes = args.makes if args.makes is not None else len(make_times)
            else:
                detected_times, detected_attempts, detected_makes, ball_track = scan_video(
                    args.source, args.model, args.device,
                    lambda current, total: print(f"检测 {current}/{total}", file=sys.stderr),
                )
                if args.make_times:
                    make_times = [float(item) for item in args.make_times.split(",") if item.strip()]
                else:
                    make_times = detected_times
                attempts = args.attempts if args.attempts is not None else detected_attempts
                makes = args.makes if args.makes is not None else (len(make_times) if args.make_times else detected_makes)
                if args.no_trail:
                    ball_track = None
            apply_effects(
                args.source, output, make_times, attempts, makes, options,
                lambda current, total: print(f"渲染 {current}/{total}", file=sys.stderr),
                ball_track,
            )
            print(json.dumps({"output": str(output), "attempts": attempts, "makes": makes, "makeTimes": make_times}, ensure_ascii=False))
        elif args.command == "vertical":
            from .vertical import export_vertical

            output = args.output or args.source.with_name(f"{args.source.stem}_vertical.mp4")
            rendered, attempts, makes = export_vertical(
                args.source, output, args.model, args.device,
                lambda current, total: print(f"检测 {current}/{total}", file=sys.stderr),
                lambda current, total: print(f"渲染 {current}/{total}", file=sys.stderr),
            )
            print(json.dumps({"output": str(rendered), "attempts": attempts, "makes": makes}, ensure_ascii=False))
        else:
            output = args.output or args.source.with_name(f"{args.source.stem}_highlights.mp4")
            reel = create_highlight(
                args.source,
                output,
                ClipOptions(args.before, args.after, not args.clean),
                model_path=args.model,
                device=args.device,
                report=lambda _status, percent, message: print(f"{percent:>3}%  {message}", file=sys.stderr),
            )
            print(json.dumps(asdict(reel), ensure_ascii=False, indent=2, default=str))
    except (OSError, ValueError, RuntimeError) as error:
        print(f"HoopCut：{error}", file=sys.stderr)
        return 1
    return 0
