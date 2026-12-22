# Traffic Vision

Count vehicles in traffic videos. Upload a video, draw a line or an area on the road, and get the
number of vehicles by type and direction, ready to download as Excel.

![Counting two lines on a link road](docs/img/link-road-demo.gif)

*Two lines, one per road: the slip road counts **In 1** (coming towards the camera), the left
carriageway counts **Out 2** (going away). The other carriageway isn't counted.*

## What it does

- Counts each vehicle **once** per line or area.
- Sorts them into UK classes: **Car, LGV1, LGV2, OGV1, OGV2, Bus, Motorcycle (MCL), Pedal cycle (PCL)**.
- Works out **In / Out** by itself from whether it sees a vehicle's front or rear.
- Runs **many videos** at once. For videos from the same site, draw the line once.
- Shows the **vehicle types in every count**: each road, each line and each direction (e.g. *In 3: Car 2, LGV1 1*).
- Exports to **Excel, CSV or JSON**, plus an optional video with the boxes drawn on it.

## Start it

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and open it.
2. In a terminal, run:

   ```bash
   git clone https://github.com/MHTC-TOMs/MHTC_VEHICLES_COUNTS.git
   cd MHTC_VEHICLES_COUNTS
   docker compose up --build -d
   ```

   The first start takes 5–10 minutes. After that it takes seconds.
3. Open **http://localhost:8080**.

To stop it: `docker compose down`. Your videos and results are kept.

## Use it

1. **Upload** one or more videos on the **Videos** page.
2. **Draw** on the first video:
   - **Counting line**: click across the road. In / Out is worked out automatically.
   - **Road (rectangle)** or **Area (polygon)**: to count everything that passes through.
   - Draw only on the roads you want. Anything else is not counted.
3. Click **Run analysis**. For several videos, tick them and click **Run selected**.
4. **Download** the results as Excel. Each counted vehicle has its type, In / Out and front / rear.

### Example: count one side of a link road

On a dual carriageway, draw one line across the slip road only and one across the left carriageway
only. The result is **Slip road In 1** and **Left carriageway Out 2**. The other carriageway is
ignored because nothing is drawn on it.

The results page for this example:

![Analysis results](docs/analysis-full-page.png)

## Tips

- Leave the settings on **Auto**. It picks the best detection for your video size.
- Use **Fast** speed for long videos. Use **Accurate** for night, rain or busy junctions.
- For time-lapse footage, set **Footage → Time-lapse**.

## Accuracy

On 146 vehicles checked by eye in hard footage (fog, night, rain, busy junctions), it finds **80%**.
Ordinary daytime traffic is found **100%**. Motorcycles and night glare are the hardest cases.

## More detail

- [Full user guide](docs/user-guide.md): every setting, the command line, development and tests.
- [Vehicle classes and training your own model](docs/vehicle-classification.md)
