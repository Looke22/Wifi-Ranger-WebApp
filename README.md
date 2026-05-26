# WiFi Indoor Positioning Web App

Web interface for setting up indoor positioning environments, placing access points on a floor plan or blank canvas, and viewing real-time device positions from trilateration.

## Setup

```bash
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
python wifi_positioning_app.py
```

Open http://localhost:5001 in your browser.

Set `FLASK_DEBUG=0` to disable debug mode in production-like runs.

## Features

- **Blank canvas** — Draw walls and rooms; set building size in meters.
- **Floor plan** — Upload a PNG/JPEG image, calibrate scale with a known wall length, overlay optional vector walls.
- **Access points** — Place, edit, and drag APs on the map (coordinates in meters).
- **Positioning** — Android client sends WiFi distance measurements; server runs trilateration and displays the latest device position.

## Android API

**POST** `/api/measurements`

```json
{
  "device_name": "My Phone",
  "measurements": [
    { "mac": "AA:BB:CC:DD:EE:FF", "distance": 3.5 }
  ]
}
```

- Requires at least 3 APs registered with matching MAC addresses (case/format normalized server-side).
- Distances in meters.

**GET** `/api/position/latest` — Latest computed position (x, y, confidence, device name, method).

## Other API endpoints

| Method | Route | Description |
|--------|-------|-------------|
| GET/PUT | `/api/building` | Building config and layout |
| POST/GET/DELETE | `/api/building/floor-plan` | Floor plan image upload/serve/remove |
| GET/POST/PUT/DELETE | `/api/access-points` | Access point CRUD |
| GET/PUT | `/api/method` | Trilateration method selection |
