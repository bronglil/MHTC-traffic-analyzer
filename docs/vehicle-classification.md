# Identifying vehicle types (UK classes)

Traffic Vision separates **finding** a vehicle from **deciding what it is**:

```
Frame → Detection → Tracking → Classification → ROI / line analysis → Counting
          (where?)   (same one?)  (what type?)      (front or rear? In or Out?)
```

Classification runs **per vehicle (track)**: evidence from every frame of a vehicle is
combined, so a single bad frame can't turn a van into a car. Every record for a vehicle
(each area and each line) shares one final type.

## UK vehicle classes

The classes follow the Department for Transport definitions used in road traffic counts
(<https://roadtraffic.dft.gov.uk/about>, "Vehicle definitions"), with the usual survey
splits of light vans (LGV1/LGV2) and heavy goods vehicles (OGV1/OGV2):

| Key | Label | DfT definition (abridged) | Examples |
|---|---|---|---|
| `car` | Car | Cars and taxis: passenger vehicles with nine or fewer seats, incl. three-wheeled cars and SUVs. A car towing a caravan or trailer counts as one vehicle | cars, taxis, SUVs |
| `lgv1` | LGV1 | Light vans ≤ 3.5 t: car-based vans; the DfT also puts **pickups** and ambulances here | VW Caddy, Transit Connect, Berlingo, pickups |
| `lgv2` | LGV2 | Light vans ≤ 3.5 t of the next size up ("transit vans") | Ford Transit, Sprinter, Crafter, Luton / dropside |
| `ogv1` | OGV1 | Rigid goods vehicles over 3.5 t with two or three axles | box lorries, tippers, refuse trucks |
| `ogv2` | OGV2 | Rigid goods vehicles with four or more axles, and all articulated goods vehicles (and rigids drawing trailers) | articulated lorries, 4-axle tippers |
| `bus` | Bus / Coach | Public service vehicles and works buses over 3.5 t | buses, coaches |
| `motorcycle` | Motorcycle | Motorcycles, scooters and mopeds, incl. combinations | |
| `bicycle` | Pedal cycle | All non-motorised pedal cycles, incl. electric bicycles | |

The DfT counts HGVs by the axles **on the road**: raised ("sleeping") axles don't count. The
OGV1/OGV2 split is the common survey convention built on those axle classes (rigid 2–3 axles vs
4+ axles or articulated); it is not itself on the DfT page above.

If your survey specification differs, only the training labels change. The software doesn't
hard-code a definition.

## How each vehicle is classified

1. The **detector** finds vehicles. Generic COCO weights only know car / truck / bus /
   motorcycle / bicycle, and see vans as cars or trucks. "truck" becomes an unsplit HGV and
   "van" an unsplit LGV, which the next step resolves.
2. The **classification stage** decides the UK class per vehicle:
   - **Custom classification model** (recommended). A model trained on your own footage with
     `train_classifier` (below). It classifies up to 15 crops per vehicle and combines them.
     Confidences are calibrated, and a vehicle it is unsure of is marked **Needs review**
     instead of silently getting a possibly wrong class.
   - **Size rules** (no model). The size of a vehicle compared with a car at the same place in
     the picture (perspective learned from confidently detected cars) splits LGV1 / LGV2 /
     OGV1 / OGV2. Approximate: size can't tell a car-derived van from a car, or count axles.
   - **Detector classes only**, for a detector already trained on the UK classes.

## Training your own classifier

This is what makes the classes reliable on your sites. In 2026, Silva et al. tested
vehicle-attribute classifiers across camera setups ("A Benchmark for Vehicle Attribute
Classification in Cross-Domain Surveillance Scenarios", arXiv:2609.01584). They found that a
change of camera domain costs more accuracy than the choice of network. A model must
therefore learn **your** camera heights, angles, lighting and UK fleet.

```bash
cd backend
# 1. Crops of every tracked vehicle, sorted into folders by the current best guess
python -m app.tools.export_crops site1/*.mp4 site2/*.mp4 --out crops

# 2. A person moves each crop into labelled/<class>/ (car, lgv1, lgv2, ogv1, ogv2, bus,
#    motorcycle, bicycle), fixing wrong guesses. Keep the file names: they identify the
#    video and the vehicle, which the split below needs.

# 3. Train, calibrate, report and install
python -m app.tools.train_classifier labelled --out runs/uk-classes --install uk-classes.pt
```

Then choose **Vehicle classification → Custom classification model** and enter `uk-classes.pt`
(or set `TV_CLASSIFIER_MODEL`). In Docker, run the commands with
`docker compose run --rm -v "$PWD/videos:/videos" api python -m app.tools...`.

What `train_classifier` does, and why:

| Step | Why |
|---|---|
| **Grouped split** into train / validation / test. Whole videos are held out when there are at least 5; otherwise whole vehicles. All crops of one vehicle stay on one side. | Splitting crop by crop puts near-identical images of the same vehicle in both training and test, which overstates accuracy. Held-out videos measure performance on new footage. |
| **Class-balanced repeats** by *effective number of samples* (Cui et al., CVPR 2019, arXiv:1901.05555): weight ∝ (1 − β)/(1 − βⁿ), β = 0.999, capped at 8 repeats. | Cars outnumber coaches and articulated lorries a hundred to one; without balancing, the rare classes are learnt poorly. |
| **Survey-condition augmentation** of training images: night (dark, low contrast, sensor noise), motion blur, low resolution, heavy JPEG. | That's what roadside survey footage looks like. |
| **Fine-tune** an ImageNet-pretrained YOLO classifier (`yolo11s-cls.pt`, 224 px). | Strong starting point; fast enough to classify every vehicle. |
| **Temperature scaling** on the validation set (Guo et al., ICML 2017, arXiv:1706.04599). | Modern networks are over-confident; after scaling, "90 % sure" means right about 90 % of the time (measured as expected calibration error). |
| **Per-vehicle decision**: normalised geometric mean of the calibrated probabilities of all of a vehicle's crops. | One blurred or occluded frame can't flip the class. |
| **Review threshold** (selective classification, Geifman & El-Yaniv, NeurIPS 2017, arXiv:1705.08500): the lowest confidence at which the vehicles kept stay within `--target-error` (default 1 %) on validation. | Uncertain vehicles are flagged **Needs review** in the results and exports (`needs_review`, `class_confidence`), so a person checks them instead of an error slipping into the counts. |
| **Report** on the held-out test set (`runs/.../report.md`): per-class recall/precision, confusion matrix, calibration error, share classified automatically, and error among those. | Shows where the model still struggles before you rely on it. |

No classifier is error-free, and the hardest boundaries are visual near-neighbours. On the
MIO-TCD benchmark, even the best published methods are weakest on *single-unit truck* and
*work van* (about 0.83 recall; <https://tcd.miovision.com/results/classification.html>),
which is the LGV2 / OGV1 boundary. The review flag exists for exactly these cases. As a
rough guide, label at least 300–500 vehicles per class from several sites, times of day
and weather, then add more of whichever classes the report shows are confused.

### Public data

**MIO-TCD** (648,959 traffic-camera crops in 11 classes; <https://tcd.miovision.com>) maps
directly onto the UK classes: *articulated truck* → OGV2, *single unit truck* → OGV1,
*pickup truck* → LGV1, *work van* → (LGV1/LGV2, needs splitting), *bus*, *car*,
*motorcycle*, *bicycle*. `train_classifier` accepts its folder names as they are.
**Its licence is CC BY-NC-SA 4.0 (non-commercial)**, so it is suitable for research and
evaluation, not for training a model used in paid survey work. It is also North American
footage. Your own labelled UK footage is the main training set either way.

### Axle counts (DfT HGV sub-classes)

Counting axles from video is a detection task in its own right. Marcomini & Cunha ("Truck
Axle Detection with Convolutional Neural Networks", 2022, arXiv:2204.01868) report over
96 % mAP with YOLO on side views. It needs a camera that sees the side of the lorry; it is the
next step if you need the full rigid 2/3/4+ and articulated 3–4/5/6+ axle classes.

## Front, rear, In and Out on one line

Draw **one counting line** and leave its direction on **Automatic** (the default). Every
vehicle is then marked **front** (coming towards the camera) or **rear** (driving away),
and its crossing is labelled **In** or **Out** (rename them as you like):

- For a fixed roadside camera, a vehicle coming closer **grows** in the picture and **moves
  down** it; one driving away shrinks and moves up. Box size change is the main cue;
  vertical motion settles vehicles whose size hardly changes. Boxes cut off by the picture
  edge are ignored for this.
- The line decides by **majority** which crossing direction is "towards the camera", over all
  the vehicles that crossed it. Every crossing is labelled consistently, even a vehicle whose
  own cue was weak.
- Tested on 200 simulated vehicles in both directions with camera perspective, 3–20 %
  box jitter and every 1st–6th frame analysed, including vehicles seen only within ±40 px of
  the line: every front/rear and In/Out decision was right. All three vehicles in the
  real dual-carriageway clip were also right.
- A camera looking **across** the road (side-on) sees vehicles neither grow nor move down.
  Such crossings are reported as *unclear* instead of guessed. For those cameras choose
  **By the side of the line crossed to** when naming the line.

### Tested on real footage

| Clip | What was checked | Result |
|---|---|---|
| **M62 motorway**, footbridge camera (UK, Wikimedia Commons, CC BY-SA 3.0), 30.7 s | One automatic line across both carriageways. Every crossing counted independently on a *time-slice* image (the pixel row at the line, frame after frame: each vehicle is one streak). Front/rear checked on crops by **UK number-plate colour** (white front, yellow rear). | **16 / 16 counted** (10 In, 6 Out) and **16 / 16 front/rear right**, on all four tracker / frame-skip settings. Kept as a permanent test (`tests/data/videos/m62_footbridge.*`). |
| **Pexels 2944631** (UK street, 4K), stationary part 0–16 s | Same method | **4 / 4 counted, 4 / 4 front/rear right** |
| M62 cut into **3 videos of one site**, line drawn **on the first only**, run as a batch in the app | Each part against the time-slice count | Part 1: In 5, Out 4 · Part 2: In 2, Out 1 · Part 3: In 2, Out 1: **all exact** |

![Front/rear check: system verdicts on every vehicle crossing the M62 line](img/m62-front-rear-check.jpg)

*Every vehicle that crossed the M62 line, labelled with the system's verdict. Rear views show
yellow plates and tail lights; front views show white plates and grilles.*

![Time-slice at the line](img/m62-time-slice.jpg)

*Time-slice at the line (time runs downwards): each streak is one vehicle crossing. Left
carriageway, 6 going away; right carriageway, 10 coming towards the camera.*

![One line on the first video of a site is used by the others](img/same-site-batch.png)

These real clips found two counting bugs, both now fixed and covered by tests:

- A vehicle **driving into view** at the bottom of the picture was joined onto the track of a
  small car further up the road whose tracking had just dropped out, so one car counted twice
  (a false In and the real Out). Re-linking now ignores vehicles entering at the picture edge,
  requires plausible sizes, and searches only around the lost vehicle's own size.
- An estate car was detected as both a **car and a truck** with near-identical boxes, and both
  were tracked, so it counted twice. Duplicate boxes are now removed across classes; the class is
  decided per vehicle afterwards.

The camera in the 4K clip moves after 16 s (it's on a bus). Front/rear from motion needs a
**fixed** camera, as survey cameras are.

## Fixed overhead cameras: the motion detector

For fixed overhead cameras without a suitable model, **Detector → Motion** finds moving
vehicles by background subtraction. It counts and gives directions accurately (exact on
the overhead test clip), but it doesn't classify. Every vehicle is reported as a car
unless a crop classifier is configured. Set **Camera view → Overhead**.

## Night footage

1. **Sliced detection** (*Detect small / distant vehicles*): night vehicles are mostly
   small and distant. It found +64 % vehicles on a night bridge clip.
2. **Higher detection resolution** (1280 px) helps for the same reason.
3. **CLAHE low-light enhancement** helps on dark, unlit roads; it was neutral on a lit bridge.
4. **Night crops in training**: `train_classifier` adds simulated night versions of
   your training images. Real night footage from your sites is still the best training data.

## Proving accuracy: ground-truth clips

`backend/tests/data/videos/` holds short clips with **hand-counted** ground truth;
`tests/test_real_videos.py` fails if counts per area, line, direction or type drift. To
validate a model on your own sites, add a 30–120 s clip and its JSON (copy
`dual_carriageway.json`) listing the vehicles, regions, expected totals and types, then run
`pytest tests/test_real_videos.py`.

The pipeline-stage view (live while an analysis runs, or the "All pipeline stages"
annotated video) shows where an error comes from. A missing box is a **detection** problem,
two IDs for one vehicle is **tracking**, a wrong label the detection panel got right is
**classification**, and a vehicle in the wrong road is an **ROI** or anchor-point problem.
