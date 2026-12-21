"""Processing-speed presets: trade a little accuracy for a lot of speed on long videos.

Almost all of the time goes into the detector, which runs once per analysed
frame (five times with sliced detection). The presets therefore analyse fewer
frames per second of video and, for the fastest ones, use a smaller detector
input and no slicing. Frame rates are targets in *analysed* frames per second
of video, so a 25 fps and a 60 fps video get the same treatment.

Counting stays correct at lower rates because a vehicle that jumps across an
area between two analysed frames still counts as passing through it, and the
trackers are told the effective frame rate. Below about 8 analysed fps the
time-lapse tracker (position + colour matching) replaces ByteTrack, whose
box-overlap matching breaks down when vehicles move far between frames.
"""

from __future__ import annotations

from dataclasses import dataclass

SPEEDS = ("accurate", "balanced", "fast", "fastest")


@dataclass(frozen=True)
class SpeedPreset:
    target_fps: float | None  # analysed frames per second of video; None = every frame
    max_image_size: int | None  # cap on the detector input size; None = as configured
    allow_sliced: bool  # sliced (tiled) detection allowed
    label: str


PRESETS: dict[str, SpeedPreset] = {
    "accurate": SpeedPreset(None, None, True, "every frame, settings as chosen"),
    "balanced": SpeedPreset(15.0, None, True, "about 15 frames per second of video"),
    "fast": SpeedPreset(10.0, 960, False, "about 10 frames per second, no slicing"),
    "fastest": SpeedPreset(6.0, 640, False, "about 6 frames per second at 640 px"),
}

# ByteTrack / BoT-SORT match boxes by overlap; below this analysed rate vehicles
# move too far between frames for that and the time-lapse tracker is used.
MIN_FPS_FOR_IOU_TRACKERS = 8.0
# Buffered-IoU matching (see tracker.UltralyticsTracker): boxes grow by this fraction of
# their size on each side for every 1/30 s between analysed frames beyond the first, so
# fast vehicles still overlap whether frames were skipped or the video was recorded at a
# low frame rate (e.g. 10 fps survey cameras).
BUFFER_PER_SKIPPED_FRAME = 0.15
REFERENCE_FPS = 30.0


def matching_buffer(analysed_fps: float, tracker: str) -> float:
    if tracker not in ("bytetrack", "botsort") or analysed_fps <= 0:
        return 0.0
    return round(min(0.6, BUFFER_PER_SKIPPED_FRAME * max(0.0, REFERENCE_FPS / analysed_fps - 1)), 3)


@dataclass(frozen=True)
class SpeedPlan:
    frame_stride: int
    image_size: int
    sliced: bool
    tracker: str
    analysed_fps: float
    buffer: float = 0.0  # tracker box buffer for matching


def plan(speed: str, fps: float, frame_stride: int = 1, image_size: int = 640, sliced: bool = False,
         tracker: str = "bytetrack", timelapse: bool = False) -> SpeedPlan:
    """Effective processing settings for one video.

    ``frame_stride`` is the user's own minimum stride; a preset only ever makes
    processing faster than that. Time-lapse footage already has few frames per
    event, so its frames are never skipped.
    """
    if speed not in PRESETS:
        raise ValueError(f"speed must be one of {SPEEDS}")
    p = PRESETS[speed]
    fps = fps if fps and fps > 0 else 25.0
    stride = max(1, frame_stride)
    if p.target_fps and not timelapse:
        stride = max(stride, round(fps / p.target_fps))
    size = min(image_size, p.max_image_size) if p.max_image_size else image_size
    analysed = fps / stride
    if (not timelapse and stride > 1 and analysed < MIN_FPS_FOR_IOU_TRACKERS
            and tracker in ("bytetrack", "botsort", "iou")):
        tracker = "timelapse"
    return SpeedPlan(stride, size, sliced and p.allow_sliced, tracker, analysed, matching_buffer(analysed, tracker))


def auto_image_size(width: int) -> int:
    """Detector input for a video width. 960 px for everything below 4K: at 640 px a
    frame-by-frame audit of real footage (UK motorway, fog, night, a dense junction,
    cyclists, motorcycles) found 69% of vehicles; at 960 px with tiles 78%, and the
    first motorcycles. 4K keeps 1280 px so distant vehicles do not vanish."""
    return 1280 if width >= 3000 else 960


def auto_sliced(width: int) -> bool:
    """Tile scan on for every size: distant vehicles, cyclists and motorcycles are
    small in SD footage too (the same audit: 1 of 3 vehicles found on a 960x540
    motorway frame without tiles, 3 of 3 with). The Fast and Fastest speeds turn it off."""
    return True
