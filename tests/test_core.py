import math
import unittest

import json
import tempfile
from pathlib import Path

import numpy as np

from hoopcut.effects import EffectOptions, caption_visible, draw_glow_trail, makes_so_far, reel_make_times
from hoopcut.studio.jobs import Jobs
from hoopcut.vertical import ball_centers, camera_lefts, crop_size, follow_centers
from hoopcut.detection.trajectory import (
    Observation,
    clean_ball_pos,
    clean_hoop_pos,
    continuous_path,
    crosses_rim,
    made_shot,
    near_hoop_below,
    under_hoop,
)
from hoopcut.detection.video import select_ball
from hoopcut.pipeline import ClipOptions


class TrajectoryTest(unittest.TestCase):
    def setUp(self):
        self.hoop: Observation = ((100, 100), 10, 20, 20)

    def test_vertical_shot_crosses_rim(self):
        positions = [((100, 80), 10, 8, 8), ((100, 110), 11, 8, 8)]
        self.assertTrue(crosses_rim(positions, self.hoop))

    def test_distance_and_direction_matter(self):
        outside = [((135, 80), 10, 8, 8), ((135, 110), 11, 8, 8)]
        rising = [((100, 110), 10, 8, 8), ((100, 80), 11, 8, 8)]
        self.assertFalse(crosses_rim(outside, self.hoop))
        self.assertFalse(crosses_rim(rising, self.hoop))

    def test_bad_hoop_box_is_discarded_once(self):
        positions = [self.hoop, ((200, 200), 11, 30, 5)]
        clean_hoop_pos(positions)
        self.assertEqual(positions, [self.hoop])

    def test_ball_under_the_net_counts_as_a_make(self):
        positions = [((100, 96), 16, 8, 8), ((104, 140), 18, 10, 22)]
        self.assertTrue(made_shot(positions, self.hoop))

    def test_ball_beside_the_hoop_is_not_a_make(self):
        positions = [((150, 70), 10, 8, 8), ((160, 150), 18, 10, 12)]
        self.assertFalse(made_shot(positions, self.hoop))

    def test_drop_beside_the_rim_is_not_a_make(self):
        positions = [((118, 78), 10, 8, 8), ((118, 100), 12, 8, 8), ((119, 128), 15, 8, 8)]
        self.assertTrue(under_hoop((119, 128), self.hoop))
        self.assertFalse(made_shot(positions, self.hoop))

    def test_side_miss_that_falls_under_the_hoop_is_not_a_make(self):
        positions = [((64, 72), 10, 8, 8), ((70, 86), 12, 8, 8), ((90, 116), 15, 8, 8), ((98, 112), 16, 8, 8), ((102, 142), 18, 8, 8)]
        self.assertTrue(under_hoop((102, 142), self.hoop))
        self.assertFalse(crosses_rim(positions, self.hoop))
        self.assertFalse(made_shot(positions, self.hoop))

    def test_gapped_left_side_make_still_counts(self):
        positions = [((84, 74), 10, 8, 8), ((88, 112), 20, 8, 8), ((86, 138), 22, 8, 8)]
        self.assertFalse(crosses_rim(positions, self.hoop))
        self.assertTrue(made_shot(positions, self.hoop))

    def test_floor_detection_under_the_backboard_is_not_a_make(self):
        positions = [((104, 180), 18, 10, 12)]
        self.assertFalse(made_shot(positions, self.hoop))

    def test_distant_drop_does_not_finish_a_shot(self):
        self.assertFalse(near_hoop_below((180, 150), self.hoop))
        self.assertTrue(near_hoop_below((110, 150), self.hoop))

    def test_net_column_keeps_a_stretched_ball(self):
        positions = [((100, 70), 10, 8, 8), ((102, 140), 12, 10, 24)]
        clean_ball_pos(positions, 12, self.hoop)
        self.assertEqual(len(positions), 2)

    def test_gap_in_the_track_is_not_a_rim_crossing(self):
        positions = [((100, 70), 10, 8, 8), ((40, 180), 24, 8, 8), ((100, 140), 25, 8, 8)]
        self.assertEqual([point[1] for point in continuous_path(positions)], [24, 25])
        self.assertFalse(crosses_rim(positions, self.hoop))
        self.assertTrue(made_shot(positions, self.hoop))

    def test_reacquires_the_ball_at_the_rim_instead_of_a_floor_false_positive(self):
        previous = [((104, 180), 11, 10, 12)]
        rim_ball = (((92, 70), 12, 8, 8), 0.8, (88, 66, 96, 74))
        floor_blob = (((104, 180), 12, 10, 22), 0.4, (99, 169, 109, 191))
        chosen = select_ball([floor_blob, rim_ball], previous, 12, self.hoop)
        self.assertEqual(chosen, rim_ball)

    def test_player_sized_box_does_not_replace_the_ball(self):
        previous = [((100, 80), 11, 10, 10)]
        ball = (((102, 96), 12, 10, 11), 0.7, (97, 90, 107, 101))
        player = (((140, 150), 12, 28, 32), 0.9, (126, 134, 154, 166))
        chosen = select_ball([player, ball], previous, 12, self.hoop)
        self.assertEqual(chosen, ball)


class EffectsTest(unittest.TestCase):
    def test_reel_make_times_follow_the_highlight_clock(self):
        segments = [
            {"source_start": 11.68, "source_end": 15.68, "reel_start": 0.0, "shot_time": 14.68},
            {"source_start": 29.4, "source_end": 33.4, "reel_start": 4.0, "shot_time": 32.4},
        ]
        self.assertEqual(reel_make_times(segments), [3.0, 7.0])

    def test_score_and_caption_follow_make_times(self):
        times = [3.0, 7.0]
        self.assertEqual(makes_so_far(times, 2.9), 0)
        self.assertEqual(makes_so_far(times, 3.0), 1)
        self.assertTrue(caption_visible(times, 3.2))
        self.assertFalse(caption_visible(times, 4.0))

    def test_at_least_one_effect_is_required(self):
        with self.assertRaises(ValueError):
            EffectOptions(False, False, False, False)
        EffectOptions(False, False, False, True)

    def test_glow_trail_brightens_the_recent_path(self):
        frame = np.zeros((80, 120, 3), dtype=np.uint8)
        draw_glow_trail(frame, [(20, 40), (40, 36), (60, 30), (80, 28)])
        self.assertGreater(int(frame[28, 80].sum()), int(frame[40, 20].sum()))
        self.assertGreater(int(frame[32, 60].sum()), 0)

    def test_active_effects_job_is_listed_ahead_of_a_queued_one(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            jobs = Jobs(data, Path("model.pt"), None, lambda *_args: None)
            running = "11111111-1111-1111-1111-111111111111"
            queued = "22222222-2222-2222-2222-222222222222"
            (data / "jobs" / f"{running}.json").write_text(json.dumps({
                "kind": "effects", "status": "detecting", "progress": 26, "completed": False, "filename": "reel.mp4",
            }), encoding="utf-8")
            (data / "jobs" / f"{queued}.json").write_text(json.dumps({
                "kind": "effects", "status": "starting", "progress": 0, "completed": False, "filename": "reel.mp4",
            }), encoding="utf-8")
            try:
                active = jobs.active()
                self.assertEqual([item["taskId"] for item in active], [running, queued])
                self.assertEqual(jobs.incomplete_effects(), running)
            finally:
                jobs.executor.shutdown(wait=False)


class VerticalTest(unittest.TestCase):
    def test_crop_is_nine_by_sixteen(self):
        self.assertEqual(crop_size(1920, 1080), (608, 1080))
        self.assertEqual(crop_size(480, 256), (144, 256))

    def test_camera_follows_the_ball_without_leaving_the_frame(self):
        self.assertEqual(ball_centers([], 3, 1920), [960, 960, 960])
        centers = ball_centers([(0, 200, 40), (10, 900, 40)], 11, 1920)
        lefts = camera_lefts(centers, 1920, 608, 30)
        self.assertEqual(len(lefts), 11)
        self.assertTrue(all(0 <= left <= 1920 - 608 and left % 2 == 0 for left in lefts))
        self.assertGreater(lefts[-1], lefts[0])
        self.assertLess(lefts[1] - lefts[0], 608)

    def test_lost_ball_follows_the_play_after_a_cut(self):
        track = [(0, 290, 40), (20, 180, 40)]
        motion = [None] * 21
        motion[8] = 40
        motion[9] = 48
        centers = follow_centers(track, motion, {8}, 21, 480)
        self.assertEqual(centers[7], 290)
        self.assertEqual(centers[8], 40)
        self.assertEqual(centers[9], 48)
        lefts = camera_lefts(centers, 480, 144, 30, {8})
        self.assertLessEqual(lefts[8], 40)
        self.assertGreaterEqual(lefts[8] + 144, 40)


class ClipOptionsTest(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(ClipOptions(30, 10, False).before, 30)
        for before, after in [(0, 1), (31, 1), (1, 11), (1, math.nan), (True, 1)]:
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                ClipOptions(before, after)
