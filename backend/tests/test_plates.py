"""Number plate recognition: text clean-up, front/rear, voting, snapshots and the review API."""

from __future__ import annotations

import io
import json
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.pipeline.plates import PlateHit, PlateRecognizer, format_plate, normalise_plate, plate_summary, plate_view
from app.pipeline.types import TrackedObject
from tests.conftest import FakeDetector

YELLOW = (0, 210, 250)  # BGR
WHITE = (245, 245, 245)


def plate_image(bg: tuple[int, int, int]) -> np.ndarray:
    img = np.full((40, 160, 3), bg, np.uint8)
    img[12:28, 20:140:12] = 0  # black "characters"
    return img


# ------------------------------------------------------------------ text
@pytest.mark.parametrize("raw, expected", [
    ("ab12 cde", ("AB12CDE", True)),
    ("AB12-CDE", ("AB12CDE", True)),
    ("A812C0E", ("AB12COE", True)),  # 8->B in a letter slot, 0->O in a letter slot
    ("ABI2CDE", ("AB12CDE", True)),  # I->1 in a digit slot
    ("A123BCD", ("A123BCD", True)),  # prefix
    ("ABC123D", ("ABC123D", True)),  # suffix
    ("1234AB", ("1234AB", True)),  # dateless
    ("HELLOWORLD", ("HELLOWORLD", False)),
    ("x", None),
    ("ABCDEFGHIJKL", None),
])
def test_normalise_uk(raw, expected):
    assert normalise_plate(raw, "uk") == expected


def test_normalise_any_format_keeps_text():
    assert normalise_plate("b-mw 1234", "any") == ("BMW1234", True)
    assert format_plate("AB12CDE") == "AB12 CDE" and format_plate("A123BCD") == "A123BCD"


def test_plate_colour_tells_front_from_rear():
    assert plate_view(plate_image(YELLOW)) == "rear"
    assert plate_view(plate_image(WHITE)) == "front"
    assert plate_view(np.zeros((40, 160, 3), np.uint8)) is None  # too dark to tell


# ----------------------------------------------------------------- stage
class ScriptedReader:
    """Answers from a repeating script; plate pixels are drawn into the crop's lower half."""

    def __init__(self, answers, colour=WHITE):
        self.answers = list(answers)
        self.colour = colour
        self.calls = 0

    def read(self, image):
        self.calls += 1
        h, w = image.shape[:2]
        image[h // 2:, :] = self.colour  # the "plate" the reader found
        ans = self.answers[(self.calls - 1) % len(self.answers)]
        return [PlateHit(t, c, (0, h // 2, w, h)) for t, c in ans]


def run_track(reader, boxes, tmp_path, track_id=1, **kw) -> PlateRecognizer:
    rec = PlateRecognizer(reader, tmp_path, (640, 480), sample_every=1, **kw)
    for i, (x1, y1, x2, y2) in enumerate(boxes):
        img = np.full((480, 640, 3), 90, np.uint8)
        rec.observe(i / 10, [TrackedObject(track_id, x1, y1, x2, y2, 0.9, "car")], img)
    return rec


def counted(tid=1):
    return [{"track_id": tid, "vehicle_type": "car", "first_time": 0.0, "last_time": 1.0, "zone_name": "Site"}]


def approaching(n=8):  # box grows and moves down the picture: coming towards the camera
    return [(200 - 5 * i, 100 + 20 * i, 300 + 5 * i, 160 + 30 * i) for i in range(n)]


def test_consistent_reads_are_read_and_front_plate_means_forwards(tmp_path):
    reader = ScriptedReader([[("AB12CDE", 0.9)], [("AB12CDE", 0.85)], [("A812CDE", 0.4)]], colour=WHITE)
    rec = run_track(reader, approaching(), tmp_path)
    [row] = rec.finalize(counted())
    assert row["plate"] == "AB12CDE" and row["status"] == "read"
    assert row["view"] == "front" and row["view_source"] == "plate colour"
    assert row["movement"] == "towards" and not row["reversing"]
    assert row["site_direction"] == "in"
    assert row["has_snapshot"] and row["has_plate_image"]
    assert row["candidates"][0]["plate"] == "AB12CDE"


def test_rear_plate_coming_towards_camera_is_reversing(tmp_path):
    reader = ScriptedReader([[("AB12CDE", 0.9)]], colour=YELLOW)
    rec = run_track(reader, approaching(), tmp_path, towards_camera="out")
    [row] = rec.finalize(counted())
    assert row["view"] == "rear" and row["movement"] == "towards" and row["reversing"]
    assert row["site_direction"] == "out"  # follows the way it actually travelled


def test_rear_plate_going_away_is_forwards(tmp_path):
    reader = ScriptedReader([[("AB12CDE", 0.9)]], colour=YELLOW)
    rec = run_track(reader, list(reversed(approaching())), tmp_path)
    [row] = rec.finalize(counted())
    assert (row["view"], row["movement"], row["reversing"], row["site_direction"]) == ("rear", "away", False, "out")


def test_missed_plate_keeps_snapshot_for_manual_entry(tmp_path):
    rec = run_track(ScriptedReader([[]]), approaching(), tmp_path)
    [row] = rec.finalize(counted())
    assert row["status"] == "missed" and row["plate"] is None
    assert row["has_snapshot"] and not row["has_plate_image"]
    assert (tmp_path / "1.jpg").exists()
    # without a plate the view comes from movement alone (assumed to be driving forwards)
    assert (row["view"], row["view_source"], row["reversing"]) == ("front", "movement", False)


def test_unsure_or_bad_format_needs_review(tmp_path):
    rec = run_track(ScriptedReader([[("AB12CDE", 0.3)]]), approaching(), tmp_path)
    assert rec.finalize(counted())[0]["status"] == "review"
    rec = run_track(ScriptedReader([[("HELLOWORLD", 0.95)]]), approaching(), tmp_path / "b")
    row = rec.finalize(counted())[0]
    assert row["status"] == "review" and not row["valid_format"]


def test_reader_stops_once_settled_and_skips_tiny_vehicles(tmp_path):
    reader = ScriptedReader([[("AB12CDE", 0.95)]])
    run_track(reader, approaching(20), tmp_path, enough_reads=3)
    assert reader.calls == 3
    tiny = ScriptedReader([[("AB12CDE", 0.95)]])
    run_track(tiny, [(10, 10, 70, 60)] * 5, tmp_path / "t")
    assert tiny.calls == 0
    blank = ScriptedReader([[]])  # never finds a plate: gives up after max_attempts
    run_track(blank, approaching(30), tmp_path / "b", max_attempts=5)
    assert blank.calls == 5


def test_uncounted_vehicles_lose_their_images(tmp_path):
    rec = PlateRecognizer(ScriptedReader([[]]), tmp_path, (640, 480), sample_every=1)
    img = np.full((480, 640, 3), 90, np.uint8)
    rec.observe(0.0, [TrackedObject(1, 100, 100, 200, 200, 0.9, "car"),
                      TrackedObject(2, 300, 100, 400, 200, 0.9, "car")], img)
    rows = rec.finalize(counted(2))
    assert [r["track_id"] for r in rows] == [2]
    assert not (tmp_path / "1.jpg").exists() and (tmp_path / "2.jpg").exists()


def test_relinked_track_ids_share_one_record(tmp_path):
    rec = PlateRecognizer(ScriptedReader([[("AB12CDE", 0.9)]]), tmp_path, (640, 480), sample_every=1)
    img = np.full((480, 640, 3), 90, np.uint8)
    alias = {7: 1}
    for tid in (1, 1, 7, 7):
        rec.observe(0.0, [TrackedObject(tid, 100, 100, 200, 200, 0.9, "car")], img, lambda t: alias.get(t, t))
    [row] = rec.finalize(counted(1))
    assert row["reads"] == 4


def test_summary_counts_manual_entries():
    rows = [{"status": "read", "site_direction": "in"}, {"status": "missed", "manual_plate": "AB12CDE"},
            {"status": "review", "site_direction": "out", "reversing": True}]
    s = plate_summary(rows)
    assert s["by_status"] == {"read": 1, "manual": 1, "review": 1}
    assert s["by_site_direction"] == {"in": 1, "unknown": 1, "out": 1} and s["reversing"] == 1


# ------------------------------------------------------------------- API
class ColourReader:
    """Reads a plate on the green test car; the blue test bus has none (missed)."""

    def read(self, image):
        b, g, r = image.reshape(-1, 3).mean(axis=0)
        h, w = image.shape[:2]
        return [PlateHit("AB12 CDE", 0.95, (0, 0, w, h))] if g > b else []


@pytest.fixture
def client(app_env, monkeypatch):
    from app.main import create_app
    from app.workers import worker

    monkeypatch.setattr(worker, "detector_factory", lambda *a, **k: FakeDetector())
    monkeypatch.setattr(worker, "plate_reader_factory", ColourReader)
    monkeypatch.setenv("TV_PLATE_MIN_VEHICLE_PX", "40")  # the synthetic vehicles are small
    from app.config import get_settings

    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c


def test_plate_review_flow(client, video_file):
    from app.db import get_sessionmaker
    from app.workers import worker

    with open(video_file, "rb") as f:
        vid = client.post("/api/videos", files={"file": ("t.mp4", f, "video/mp4")}).json()["id"]
    assert client.post(f"/api/videos/{vid}/analyses", json={"towards_camera": "sideways"}).status_code == 422
    r = client.post(f"/api/videos/{vid}/analyses", json={
        "vehicle_types": ["car", "bus"], "tracker": "iou", "count_rule": "present",
        "plate_recognition": True, "towards_camera": "out"})
    aid = r.json()["id"]
    with get_sessionmaker()() as db:
        worker.claim_next(db)
    worker.process(aid)

    res = client.get(f"/api/analyses/{aid}").json()
    assert res["status"] == "completed", res["message"]
    assert res["summary"]["plates"]["by_status"] == {"read": 1, "missed": 1}
    assert "missed 1" in res["message"]

    data = client.get(f"/api/analyses/{aid}/plates").json()
    assert data["enabled"] and data["total"] == 2
    car = next(p for p in data["items"] if p["vehicle_type"] == "car")
    bus = next(p for p in data["items"] if p["vehicle_type"] == "bus")
    assert car["final_plate"] == "AB12CDE" and car["status"] == "read"
    assert bus["status"] == "missed" and bus["final_plate"] is None
    assert bus["movement"] == "towards" and bus["site_direction"] == "out"  # drives down the picture
    snap = client.get(bus["snapshot_url"])
    assert snap.status_code == 200 and snap.headers["content-type"] == "image/jpeg"
    assert client.get(car["plate_image_url"]).status_code == 200

    # Only the missed bus still needs checking; type its plate in.
    todo = client.get(f"/api/analyses/{aid}/plates?status=needs_check").json()
    assert [p["track_id"] for p in todo["items"]] == [bus["track_id"]]
    assert client.patch(f"/api/analyses/{aid}/plates/{bus['track_id']}",
                        json={"manual_plate": "!!"}).status_code == 422
    assert client.patch(f"/api/analyses/{aid}/plates/9999", json={"manual_plate": "X1"}).status_code == 404
    r = client.patch(f"/api/analyses/{aid}/plates/{bus['track_id']}", json={"manual_plate": "bx51 xyz"})
    assert r.status_code == 200 and r.json()["final_plate"] == "BX51XYZ"
    data = client.get(f"/api/analyses/{aid}/plates?status=needs_check").json()
    assert data["total"] == 0 and data["summary"]["by_status"] == {"read": 1, "manual": 1}

    # Exports carry the plates (typed-in ones included).
    body = json.loads(client.get(f"/api/analyses/{aid}/export?format=json").content)
    assert {p["final_plate"] for p in body["plates"]} == {"AB12CDE", "BX51XYZ"}
    assert {z["plate"] for z in body["zone_counts"]} == {"AB12CDE", "BX51XYZ"}
    csv_text = client.get(f"/api/analyses/{aid}/export?format=csv").text
    assert csv_text.splitlines()[0].endswith("plate,site_direction") and "BX51XYZ" in csv_text
    zf = zipfile.ZipFile(io.BytesIO(client.get(f"/api/analyses/{aid}/export?format=csv_bundle").content))
    assert "BX51XYZ" in zf.read("number_plates.csv").decode()
    wb = load_workbook(io.BytesIO(client.get(f"/api/analyses/{aid}/export?format=xlsx").content))
    assert "Number plates" in wb.sheetnames

    # Clearing the typed plate puts the vehicle back on the to-check list.
    client.patch(f"/api/analyses/{aid}/plates/{bus['track_id']}", json={"manual_plate": ""})
    assert client.get(f"/api/analyses/{aid}/plates?status=needs_check").json()["total"] == 1


def test_plates_off_by_default(client, video_file):
    from app.db import get_sessionmaker
    from app.workers import worker

    with open(video_file, "rb") as f:
        vid = client.post("/api/videos", files={"file": ("t.mp4", f, "video/mp4")}).json()["id"]
    aid = client.post(f"/api/videos/{vid}/analyses", json={"tracker": "iou", "count_rule": "present"}).json()["id"]
    with get_sessionmaker()() as db:
        worker.claim_next(db)
    worker.process(aid)
    res = client.get(f"/api/analyses/{aid}").json()
    assert res["status"] == "completed" and "plates" not in res["summary"]
    data = client.get(f"/api/analyses/{aid}/plates").json()
    assert not data["enabled"] and data["total"] == 0
    assert "plate" not in client.get(f"/api/analyses/{aid}/export?format=csv").text.splitlines()[0]


@pytest.mark.model
def test_real_reader_reads_a_drawn_rear_plate(tmp_path):
    """The bundled fast-alpr models (downloaded on first use) read a drawn yellow UK plate."""
    import cv2

    from app.pipeline.plates import FastAlprReader

    rec = PlateRecognizer(FastAlprReader(), tmp_path, (640, 480), sample_every=1)
    for i in range(4):  # a car driving away: shrinking, moving up the picture
        img = np.full((480, 640, 3), 120, np.uint8)
        x1, y1, x2, y2 = 120 + 10 * i, 120 - 10 * i, 520 - 10 * i, 420 - 20 * i
        cv2.rectangle(img, (x1, y1), (x2, y2), (60, 60, 60), -1)
        px, py = (x1 + x2) // 2 - 100, y2 - 70
        cv2.rectangle(img, (px, py), (px + 200, py + 50), YELLOW, -1)
        cv2.putText(img, "AB12 CDE", (px + 10, py + 40), cv2.FONT_HERSHEY_DUPLEX, 1.2, (0, 0, 0), 3)
        rec.observe(i / 10, [TrackedObject(1, x1, y1, x2, y2, 0.9, "car")], img)
    [row] = rec.finalize(counted())
    assert row["plate"] == "AB12CDE" and row["status"] == "read"
    assert (row["view"], row["movement"], row["reversing"]) == ("rear", "away", False)
