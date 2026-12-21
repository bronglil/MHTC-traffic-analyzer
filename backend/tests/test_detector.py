"""Detector post-processing and the automatic detector settings."""

from app.pipeline.detector import _drop_same_vehicle_boxes
from app.pipeline.speed import auto_image_size, auto_sliced, plan


def test_two_boxes_for_one_vehicle_are_merged():
    # Real case (dual carriageway, frame 211): the car, and a taller "hgv" box that takes
    # in the lamp post behind it. Same ground line, car wholly inside: one vehicle.
    boxes = [[884, 122, 918, 146], [871, 87, 918, 148]]
    assert _drop_same_vehicle_boxes(boxes, [0.48, 0.17], [0, 1]) == [0]


def test_motorcycle_in_front_of_a_bus_is_kept():
    # Nearer the camera, so its bottom edge is well below the bus's.
    bus, motorcycle = [100, 100, 400, 300], [200, 220, 260, 360]
    assert _drop_same_vehicle_boxes([bus, motorcycle], [0.9, 0.5], [0, 1]) == [0, 1]
    # Even when the motorcycle box lies inside the bus box, its ground line differs.
    assert _drop_same_vehicle_boxes([bus, [200, 150, 260, 260]], [0.9, 0.5], [0, 1]) == [0, 1]


def test_vehicles_side_by_side_are_kept():
    car, lorry = [100, 200, 180, 260], [175, 150, 400, 262]  # same ground line, only touching
    assert _drop_same_vehicle_boxes([car, lorry], [0.6, 0.8], [0, 1]) == [0, 1]


def test_automatic_settings_scan_tiles_at_960_px_below_4k():
    for width in (320, 400, 960, 1080, 1366, 1920):
        assert (auto_image_size(width), auto_sliced(width)) == (960, True)
    assert auto_image_size(3840) == 1280
    # Fast and Fastest still trade the tile scan for speed.
    assert plan("fast", 25, image_size=960, sliced=True).sliced is False
    assert plan("fastest", 25, image_size=960, sliced=True).image_size == 640
