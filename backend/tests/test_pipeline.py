import io
from pathlib import Path
import json
import zipfile

import pytest
from openpyxl import load_workbook

from app.analysis.analyzer import WHOLE_FRAME_ZONE_ID
from app.pipeline.engine import PipelineConfig, RegionDef, run_pipeline
from app.pipeline.tracker import IoUTracker, create_tracker
from app.reporting import exporters
from app.reporting.aggregate import summarize
from tests.conftest import FPS, FakeDetector

LEFT_HALF = RegionDef("left", "Left half", "polygon", [[0, 0], [0.5, 0], [0.5, 1], [0, 1]])
GATE = RegionDef("gate", "Centre gate", "line", [[0.5, 0], [0.5, 1]], "westbound", "eastbound")


def _run(video, tracker, **kw):
    cfg = PipelineConfig(vehicle_types=["car", "bus"], regions=[LEFT_HALF, GATE], **kw)
    return run_pipeline(str(video), cfg, FakeDetector(), tracker)


@pytest.mark.parametrize("tracker_kind", ["iou", "bytetrack", "botsort"])
def test_pipeline_counts(video_file, tracker_kind):
    progress, breakdowns = [], []
    cfg = PipelineConfig(vehicle_types=["car", "bus"], regions=[LEFT_HALF, GATE])
    result = run_pipeline(
        str(video_file), cfg, FakeDetector(), create_tracker(tracker_kind, FPS, 0.3),
        on_progress=lambda p, f, c: (progress.append(p), breakdowns.append(c)), progress_interval=0,
    )
    zones = {(c["zone_id"], c["vehicle_type"]): c for c in result.zone_counts}
    assert set(zones) == {(WHOLE_FRAME_ZONE_ID, "car"), (WHOLE_FRAME_ZONE_ID, "bus"), ("left", "car")}
    assert zones[(WHOLE_FRAME_ZONE_ID, "car")]["direction"] == "E"
    assert zones[(WHOLE_FRAME_ZONE_ID, "bus")]["direction"] == "S"
    assert [(c["line_id"], c["vehicle_type"], c["direction"]) for c in result.line_crossings] == [
        ("gate", "car", "eastbound")
    ]
    assert progress[-1] == 1.0
    assert breakdowns[-1]["gate"] == {"total": 1, "by_type": {"car": 1}, "by_direction": {"eastbound": 1},
                                      "by_direction_type": {"eastbound": {"car": 1}}}
    assert breakdowns[-1]["left"]["by_type"] == {"car": 1}
    assert result.frames_processed == 60


def test_vehicle_type_selection_and_stride(video_file):
    cfg = PipelineConfig(vehicle_types=["bus"], frame_stride=2)
    result = run_pipeline(str(video_file), cfg, FakeDetector(), IoUTracker())
    assert [(c["zone_id"], c["vehicle_type"]) for c in result.zone_counts] == [(WHOLE_FRAME_ZONE_ID, "bus")]
    assert result.frames_processed == 30


def test_whole_frame_forced_without_polygons(video_file):
    cfg = PipelineConfig(vehicle_types=["car"], include_whole_frame=False, regions=[GATE])
    result = run_pipeline(str(video_file), cfg, FakeDetector(), IoUTracker())
    assert {c["zone_id"] for c in result.zone_counts} == {WHOLE_FRAME_ZONE_ID}


def test_annotated_video(video_file, tmp_path):
    out = tmp_path / "annotated.mp4"
    _run(video_file, IoUTracker(), annotated_video_path=str(out))
    import cv2

    cap = cv2.VideoCapture(str(out))
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 60
    cap.release()


def test_summary_and_exports(video_file):
    result = _run(video_file, IoUTracker())
    summary = summarize(result.zone_counts, result.line_crossings, time_bin_seconds=1)
    areas = {a["id"]: a for a in summary["areas"]}
    assert areas[WHOLE_FRAME_ZONE_ID]["total"] == 2
    assert areas["left"]["by_type"] == {"car": 1}
    assert summary["lines"][0]["by_direction"] == {"eastbound": 1}
    assert summary["lines"][0]["by_direction_type"] == {"eastbound": {"car": 1}}
    assert sum(r["total"] for r in summary["by_time"] if r["source"] == "area") == 3

    meta = {"analysis_id": "x"}
    data = json.loads(exporters.to_json(meta, summary, result.zone_counts, result.line_crossings))
    assert len(data["zone_counts"]) == 3

    csv_text = exporters.to_csv(result.zone_counts).decode()
    assert csv_text.splitlines()[0].startswith("zone_id,zone_name,track_id")
    assert len(csv_text.strip().splitlines()) == 4

    zf = zipfile.ZipFile(io.BytesIO(exporters.to_csv_zip(meta, summary, result.zone_counts, result.line_crossings)))
    assert "summary_by_area.csv" in zf.namelist()

    wb = load_workbook(io.BytesIO(exporters.to_xlsx(meta, summary, result.zone_counts, result.line_crossings)))
    assert "Summary by area" in wb.sheetnames
    assert wb["Vehicle counts"].max_row == 4


def test_export_sheet_gives_in_out_and_front_rear_for_each_line_crossing():
    """An automatic In/Out line: a vehicle seen from the front is In, from the rear Out.
    Both the per-direction totals and every crossing event reach the Excel report."""
    from dataclasses import asdict

    from app.analysis.analyzer import LineCrossing

    crossings = [asdict(c) for c in (
        LineCrossing("g", "Gate", 1, "car", "In", 10, 0.4, facing="front"),
        LineCrossing("g", "Gate", 2, "lgv1", "Out", 20, 0.8, facing="rear"),
        LineCrossing("g", "Gate", 3, "car", "In", 30, 1.2, facing="front"),
    )]
    summary = summarize([], crossings, time_bin_seconds=1)
    assert summary["lines"][0]["by_direction"] == {"In": 2, "Out": 1}
    wb = load_workbook(io.BytesIO(exporters.to_xlsx({"analysis_id": "x"}, summary, [], crossings)))
    sheet = list(wb["Line crossings by direction"].iter_rows(values_only=True))
    head = sheet[0]
    assert head[:3] == ("line", "direction", "count") and "car" in head and "lgv1" in head
    totals = {(r[0], r[1]): (r[2], r[head.index("car")], r[head.index("lgv1")]) for r in sheet[1:]}
    assert totals == {("Gate", "In"): (2, 2, 0), ("Gate", "Out"): (1, 0, 1)}  # each direction split by type
    events = list(wb["Line crossing events"].iter_rows(values_only=True))
    head = events[0]
    got = [(e[head.index("track_id")], e[head.index("direction")], e[head.index("facing")]) for e in events[1:]]
    assert got == [(1, "In", "front"), (2, "Out", "rear"), (3, "In", "front")]


def test_area_directions_sheet_is_split_by_vehicle_type():
    zones = [
        {"zone_id": "r", "zone_name": "Road", "track_id": i, "vehicle_type": t, "direction": d,
         "first_time": i, "last_time": i + 1, "first_frame": i, "last_frame": i + 1}
        for i, (t, d) in enumerate([("car", "N"), ("car", "N"), ("motorcycle", "N"), ("bicycle", "S")])
    ]
    summary = summarize(zones, [], time_bin_seconds=60)
    wb = load_workbook(io.BytesIO(exporters.to_xlsx({"analysis_id": "x"}, summary, zones, [])))
    sheet = list(wb["By area & direction"].iter_rows(values_only=True))
    head = sheet[0]
    rows = {r[1]: (r[2], r[head.index("car")], r[head.index("motorcycle")], r[head.index("bicycle")]) for r in sheet[1:]}
    assert rows == {"N": (3, 2, 1, 0), "S": (1, 0, 0, 1)}


def test_count_text_names_every_vehicle_type():
    from app.vehicles import direction_types_text, types_text

    assert types_text({"motorcycle": 2, "car": 3, "bicycle": 1, "lgv1": 0}) == "Car 3, MCL 2, PCL 1"
    assert direction_types_text({"Out": {"car": 1}, "In": {"car": 1, "lgv1": 1}}) == "In 2 (Car 1, LGV1 1), Out 1 (Car 1)"
    assert direction_types_text(None, {"In": 2}) == "In 2"  # older analyses without the split


def test_command_line_table_shows_types_for_lines_too(capsys):
    from types import SimpleNamespace

    from app.tools.analyze import print_report

    line = RegionDef("l0", "Slip road", "line", [[0.8, 0.2], [0.8, 0.5]], "In", "Out", direction_mode="auto")
    result = SimpleNamespace(zone_counts=[], line_crossings=[
        {"line_name": "Slip road", "vehicle_type": "car", "direction": "In"},
        {"line_name": "Slip road", "vehicle_type": "motorcycle", "direction": "In"},
        {"line_name": "Slip road", "vehicle_type": "car", "direction": "Out"},
    ])
    print_report(result, [line], whole_frame=False)
    row = next(r for r in capsys.readouterr().out.splitlines() if r.startswith("Slip road (line)"))
    assert "Car 2, MCL 1" in row and "In 2 (Car 1, MCL 1), Out 1 (Car 1)" in row


def test_video_overlay_lists_types_for_each_line_direction(monkeypatch):
    import numpy as np

    import app.pipeline.annotate as ann
    from app.analysis.analyzer import LineSpec, TrafficAnalyzer
    from tests.test_analyzer import obj

    line = LineSpec("gate", "Gate", (50, 0), (50, 100), "Out", "In")
    analyzer = TrafficAnalyzer((100, 100), [], [line])
    for f in range(8):  # an LGV1 crosses the gate
        analyzer.update(f, f, [obj(1, 20 + f * 8, 50, "lgv1")])
    texts = []
    real = ann.cv2.putText
    monkeypatch.setattr(ann.cv2, "putText", lambda img, text, *a, **k: (texts.append(text), real(img, text, *a, **k))[1])
    ann.StageRenderer([], [line])._counts_panel(np.zeros((100, 400, 3), np.uint8), analyzer)
    assert any(t.startswith("Gate: 1") and "LGV1 1" in t for t in texts), texts


def test_stage_previews_and_pipeline_video(video_file, tmp_path):
    import cv2

    from app.pipeline.annotate import STAGES

    snapshots = []
    out = tmp_path / "pipeline.mp4"
    cfg = PipelineConfig(vehicle_types=["car", "bus"], regions=[LEFT_HALF, GATE], annotated_video_path=str(out),
                         annotated_video_layout="pipeline")
    run_pipeline(str(video_file), cfg, FakeDetector(), IoUTracker(),
                 on_stages=lambda st, i, t: snapshots.append((st, i)), stage_interval=0)
    assert len(snapshots) == 60
    stages, _ = snapshots[30]
    assert list(stages) == [k for k, _ in STAGES] + ["live"]
    assert all(img.shape == (360, 640, 3) for img in stages.values())
    # The detection panel differs from the raw frame (boxes drawn).
    assert (stages["detection"] != stages["frame"]).any()

    cap = cv2.VideoCapture(str(out))
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 60
    assert (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))) == (960, 412)
    cap.release()


def test_time_range_seeks_to_exact_frame():
    import numpy as np

    from app.pipeline.frames import iter_frames

    video = Path(__file__).parent / "data" / "videos" / "dual_carriageway.mp4"  # real H.264 with keyframe gaps
    sequential = {f.index: f.image for f in iter_frames(str(video)) if 140 <= f.index < 150}
    ranged = list(iter_frames(str(video), start_frame=140, end_frame=150))
    assert [f.index for f in ranged] == list(range(140, 150))
    for f in ranged:
        assert np.array_equal(f.image, sequential[f.index])
    assert [f.index for f in iter_frames(str(video), stride=3, start_frame=10, end_frame=20)] == [10, 13, 16, 19]


def test_time_range_limits_counting(video_file):
    # Car (left->right) and bus (top->bottom) are both visible for the whole 3 s clip;
    # analysing only 1.0-2.0 s processes 20 frames and stamps times on the video clock.
    progress = []
    cfg = PipelineConfig(vehicle_types=["car", "bus"], regions=[GATE], start_seconds=1.0, end_seconds=2.0)
    result = run_pipeline(str(video_file), cfg, FakeDetector(), IoUTracker(),
                          on_progress=lambda p, f, c: progress.append(p), progress_interval=0)
    assert result.frames_processed == 20
    assert all(1.0 <= c["first_time"] < 2.0 for c in result.zone_counts)
    assert progress[-1] == 1.0 and max(progress[:-1]) <= 0.99
    # The car crosses the centre gate at ~1.5 s, inside the window -> still counted.
    assert [lc["direction"] for lc in result.line_crossings] == ["eastbound"]
    late = run_pipeline(str(video_file), PipelineConfig(vehicle_types=["car"], regions=[GATE], start_seconds=2.0),
                        FakeDetector(), IoUTracker())
    assert late.line_crossings == []  # crossing happened before the window


def test_millisecond_timebase_reports_real_fps(video_file, monkeypatch):
    """Wikimedia Commons WebM clips make OpenCV report 1000 "fps" and a frame count
    in milliseconds; probe() must recover the real values from frame timestamps."""
    import cv2

    from app.pipeline import frames

    real_capture = cv2.VideoCapture

    class MillisecondTimebase:
        """Wraps a real capture but reports the bogus fps / count such files produce."""

        def __init__(self, *args):
            self._cap = real_capture(*args)

        def get(self, prop):
            if prop == cv2.CAP_PROP_FPS:
                return 1000.0
            if prop == cv2.CAP_PROP_FRAME_COUNT:
                return 3000.0  # 3.0 s expressed in ms, as OpenCV reports for such files
            return self._cap.get(prop)

        def __getattr__(self, name):
            return getattr(self._cap, name)

    monkeypatch.setattr(frames.cv2, "VideoCapture", MillisecondTimebase)
    info = frames.probe(str(video_file))
    assert info.fps == pytest.approx(FPS, rel=0.01)
    assert info.frame_count == 60
    assert info.duration == pytest.approx(3.0, rel=0.01)


def test_sliced_detection_merges_tiles_without_duplicates():
    """Tiles overlap, so one vehicle seen by the full frame and by two tiles must stay one box."""
    import numpy as np

    from app.pipeline.detector import YoloDetector

    det = YoloDetector.__new__(YoloDetector)  # no model: fake the per-image predictions
    det.tiles, det.tile_overlap = 2, 0.2
    det._class_map = {0: "car"}
    img = np.zeros((400, 800, 3), np.uint8)
    regions = [(0, 0, 800, 400)] + det._tiles(400, 800)
    car = (390.0, 180.0, 450.0, 220.0)  # in the overlap of all tiles

    def fake_predict(crops):
        out = []
        for (ox, oy, *_), _crop in zip(regions, crops, strict=True):
            b = np.array([[car[0] - ox, car[1] - oy, car[2] - ox, car[3] - oy]])
            out.append((b, np.array([0.8]), np.array([0])))
        return out

    det._predict = fake_predict
    found = det.detect(img)
    assert len(found) == 1
    assert (found[0].x1, found[0].y1, found[0].x2, found[0].y2) == pytest.approx(car)
    assert len(regions) == 5 and all(x2 - x1 > 400 for x1, _, x2, _ in regions[1:])  # 2x2 overlapping tiles


def test_low_light_enhancer():
    import numpy as np

    from app.pipeline.enhance import LowLightEnhancer

    rng = np.random.default_rng(0)
    dark = rng.integers(5, 40, (180, 320, 3), dtype=np.uint8)  # dim, low-contrast night texture
    bright = np.full((90, 160, 3), 150, np.uint8)
    auto = LowLightEnhancer("auto")
    assert auto(bright) is bright                       # daylight: untouched
    assert LowLightEnhancer("auto")(dark) is not dark   # night: enhanced
    out = LowLightEnhancer("on")(dark)
    assert out.std() > 1.5 * dark.std()                 # contrast clearly stretched
    assert LowLightEnhancer("off")(dark) is dark
