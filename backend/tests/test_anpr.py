"""Number plate reading (app/pipeline/anpr.py, evidence.py) and manual plate entry."""

import numpy as np
import pytest

from app.analysis.analyzer import LineCrossing
from app.pipeline.anpr import PlateReader, normalise_uk, plate_colour, uk_format
from app.pipeline.evidence import VehicleEvidence


@pytest.mark.parametrize("raw,plate,fmt", [
    ("yh19 fvc", "YH19FVC", "current"),
    ("LK681PJ", "LK68IPJ", "current"),    # 1 in a letter position is an I
    ("NA66EUN", "NA66EUN", "current"),
    ("NA6GEUN", "NA66EUN", "current"),     # G in a digit position is a 6
    ("A123BCD", "A123BCD", "prefix"),
    ("ABC123D", "ABC123D", "suffix"),
    ("BXZ 1234", "BXZ1234", "northern_ireland"),
    ("1 ABC", "1ABC", "dateless"),
])
def test_uk_plate_formats_and_lookalike_fixes(raw, plate, fmt):
    assert normalise_uk(raw) == (plate, fmt)
    assert uk_format(plate) == fmt


def test_plate_colour_tells_front_from_rear():
    import cv2

    def solid(bgr):
        img = np.full((30, 120, 3), bgr, np.uint8)
        img[8:22, 10:110:12] = (20, 20, 20)  # black characters
        return img

    # BGR of real UK plates in daylight and shade (measured): yellow rear, white front
    assert plate_colour(solid(cv2.cvtColor(np.uint8([[[24, 134, 200]]]), cv2.COLOR_HSV2BGR)[0, 0])) == "yellow"
    assert plate_colour(solid(cv2.cvtColor(np.uint8([[[26, 45, 120]]]), cv2.COLOR_HSV2BGR)[0, 0])) == "yellow"
    assert plate_colour(solid((215, 212, 210))) == "white"


def _reader_with(readings_per_view):
    """A PlateReader whose OCR returns the given readings for the n-th view it is shown."""
    calls = iter(readings_per_view)
    return PlateReader("on", reader=lambda img: next(calls))


def _observe(reader, tid, n=3):
    img = np.zeros((600, 800, 3), np.uint8)
    for i in range(n):
        reader.observe(tid, i, img, (100, 100, 400 + 10 * i, 300))


def test_views_vote_per_character():
    centre = (140, 150, 190, 170)  # near the middle of a ~300 px wide view
    r = _reader_with([[("FH66OAW", 0.99, centre)], [("FH66OAW", 0.99, centre)], [("FH66DAW", 0.95, centre)]])
    _observe(r, 7)
    result, view = r.read(7)
    assert result.text == "FH66OAW" and result.uk_format == "current"
    assert result.confidence > 0.9  # 2 of 3 views agree on the one doubtful character
    assert view is not None and r.read(7) == (None, None)  # views are freed after reading


def test_plate_nearest_the_vehicle_centre_wins():
    # the view also catches a neighbouring car's plate near its edge
    r = _reader_with([[("RJ17NVL", 0.999, (280, 20, 330, 35)), ("YH19FVC", 0.999, (130, 150, 180, 165))]] * 3)
    _observe(r, 8)
    assert r.read(8)[0].text == "YH19FVC"


def test_hashed_mode_keeps_no_registration():
    r = PlateReader("hashed", salt="site-salt", reader=lambda img: [("YH19FVC", 0.99, (140, 150, 190, 170))])
    _observe(r, 1)
    res = r.read(1)[0]
    assert res.text.startswith("#") and "YH19" not in res.text
    r2 = PlateReader("hashed", salt="site-salt", reader=lambda img: [("YH19FVC", 0.98, (140, 150, 190, 170))])
    _observe(r2, 2)
    assert r2.read(2)[0].text == res.text  # same vehicle, same code: journeys still match


def test_unread_plates_get_a_high_quality_picture_for_manual_reading(tmp_path):
    reader = PlateReader("on", reader=lambda img: [])  # nothing readable
    ev = VehicleEvidence(str(tmp_path), reader)
    img = np.random.default_rng(0).integers(0, 255, (1080, 1920, 3), np.uint8)
    ev.observe(1, img, [(5, (500.0, 400.0, 1300.0, 900.0))])
    rec = LineCrossing("g", "Gate", 5, "car", "In", 1, 0.04, facing=None)
    ev.attach([rec])
    assert rec.plate is None and rec.plate_status == "manual"
    hq = tmp_path / "5_hq.jpg"
    assert hq.exists() and (tmp_path / "5.jpg").exists()
    import cv2

    assert cv2.imread(str(hq)).shape[1] > 800  # full resolution, not the 320 px report photo


def test_clear_plate_is_read_and_sets_front_or_rear(tmp_path):
    import cv2

    yellow = cv2.cvtColor(np.uint8([[[24, 134, 200]]]), cv2.COLOR_HSV2BGR)[0, 0]
    img = np.zeros((1080, 1920, 3), np.uint8)
    img[700:740, 860:1040] = yellow
    # the vehicle view is cropped with 5 % padding: the plate sits at x 372-552, y 315-354 in it
    reader = PlateReader("on", reader=lambda crop: [("YH19FVC", 0.99, (372, 315, 552, 354))])
    ev = VehicleEvidence(str(tmp_path), reader)
    for i in range(3):
        ev.observe(i, img, [(9, (530.0, 410.0, 1370.0, 900.0))])
    rec = LineCrossing("g", "Gate", 9, "car", "Out", 3, 0.1, facing=None)
    ev.attach([rec])
    assert (rec.plate, rec.plate_status, rec.plate_colour, rec.facing) == ("YH19FVC", "read", "yellow", "rear")
    assert not (tmp_path / "9_hq.jpg").exists()


def test_manual_plate_entry_api(app_env, monkeypatch, video_file):
    from fastapi.testclient import TestClient

    from app.db import get_sessionmaker
    from app.main import create_app
    from app.workers import worker
    from tests.conftest import FakeDetector

    monkeypatch.setattr(worker, "detector_factory", lambda *a, **k: FakeDetector())
    with TestClient(create_app()) as c:
        with open(video_file, "rb") as f:
            vid = c.post("/api/videos", files={"file": ("v.mp4", f, "video/mp4")}).json()["id"]
        aid = c.post(f"/api/videos/{vid}/analyses", json={"tracker": "iou", "count_rule": "present"}).json()["id"]
        with get_sessionmaker()() as db:
            worker.claim_next(db)
        worker.process(aid)
        items = c.get(f"/api/analyses/{aid}/vehicles").json()["items"]
        assert items and all(i["photo_url"] for i in items)  # every counted vehicle has a photo
        assert c.get(items[0]["photo_url"]).headers["content-type"] == "image/jpeg"
        t = items[0]["track_id"]
        r = c.put(f"/api/analyses/{aid}/vehicles/{t}/plate", json={"plate": "lk68 1pj"})
        assert r.status_code == 200 and r.json()["plate"] == "LK68IPJ"
        rec = [i for i in c.get(f"/api/analyses/{aid}/vehicles").json()["items"] if i["track_id"] == t][0]
        assert (rec["plate"], rec["plate_status"]) == ("LK68IPJ", "corrected")
        assert c.put(f"/api/analyses/{aid}/vehicles/99999/plate", json={"plate": "AB12CDE"}).status_code == 404
        bad = c.get(f"/api/analyses/{aid}/vehicles/..%2Fsecret.jpg")
        assert bad.status_code == 404
