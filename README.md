<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img alt="Beacon logo" src="docs/logo-light.svg" width="72">
</picture>

# beacon-telemetry

**A real-time IoT telemetry platform. Send JSON from any device and watch it chart itself live.**

</div>

A full-stack project: a Python backend that checks, stores and streams sensor readings, and a browser dashboard that charts them as they arrive. Each user signs in with GitHub and sees only their own devices, every device has its own revocable key, and a device that goes quiet is flagged as offline.

<div align="center">

### [▶️ Try Beacon in your browser](https://beacon.trikzen.dev/?demo=1)

[Quick start](#quick-start) · [How it works](#how-it-works) · [Design choices](#design-choices)

</div>

**Built with:** Python, FastAPI, Pydantic, WebSockets, PostgreSQL / SQLite, vanilla JavaScript, Chart.js, Docker and Arduino C++ (ESP32).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/dashboard-dark.png">
  <img alt="The dashboard in demo mode: eight devices in a sidebar, two of them marked offline in red, next to live line and bar charts" src="docs/dashboard-light.png">
</picture>

The demo needs no sign-in, and its devices are simulated by the server. It runs on a free host, so the first load can take up to a minute if it has been idle.

## What it does

<table>
  <tr>
    <td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/add-device-dark.png"><img alt="The add-a-device dialog, which shows the new device's key and the address to send readings to" src="docs/add-device-light.png"></picture></td>
    <td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/live-feed-dark.png"><img alt="Charts for a signed-in user's kitchen and greenhouse sensors, with the live feed of readings below" src="docs/live-feed-light.png"></picture></td>
  </tr>
  <tr>
    <td align="center">Add a device and get its own key, shown once</td>
    <td align="center">Readings appear in the charts and live feed as they arrive</td>
  </tr>
</table>


- **Live, and private to each user.** Every saved event is pushed over a WebSocket. With accounts on, people sign in with GitHub and see only their own devices, in both the history and the live feed.
- **Secure device keys.** Each key works for one device, is stored only as a hash, can be revoked on its own, and is rate limited.
- **Offline detection that adapts.** A device is marked offline when it goes silent for more than 30 seconds and 5 times its usual time between readings, so slow sensors are not flagged by mistake.
- **Any device, one endpoint.** Motion sensors, thermometers and water probes all send to `POST /events`. Their readings go in a free-form `data` object, so a new kind of sensor needs no server change. Events that break the format are rejected with a clear error.
- **Charts that build themselves.** A numeric field becomes a line chart with one line per device, and a text field with a few distinct values becomes a bar chart.
- **SQLite or Postgres.** SQLite by default with nothing to set up, or Postgres with one setting.
- **Wi-Fi or USB.** A bridge script sends readings from a board on a USB cable, and holds up to 1000 of them while the server can't be reached.
- **No hardware needed.** Use the built-in demo mode, or a simulator for motion, climate and water quality sensors.

## How it works

```mermaid
flowchart LR
    wifi["Device on Wi-Fi<br>(ESP32, Pi, script)"] -->|"POST /events"| key
    usb["Board on USB"] -->|"JSON lines"| bridge["usb_bridge.py"]
    bridge -->|"POST /events"| key
    subgraph server["FastAPI server"]
        key["Check key*"] --> valid["Validate<br>(Pydantic)"] --> save["Save"] --> push["Broadcast to<br>the owner"]
    end
    save <--> db[("SQLite or<br>Postgres")]
    push -->|"WebSocket /ws"| dash["Dashboard"]
    db -.->|"GET /events (recent history)"| dash
```

*\* When `BEACON_REQUIRE_KEY` or `BEACON_ACCOUNTS` is on.*

**More in this README:** [Connect a device](#connect-a-device) · [USB](#send-events-over-usb) · [User accounts](#user-accounts) · [API](#api) · [Configuration](#configuration) · [Limitations and roadmap](#limitations-and-roadmap)

## Quick start

With [Docker](https://www.docker.com/products/docker-desktop/):

```bash
git clone https://github.com/trikzen/beacon-telemetry.git
cd beacon-telemetry
docker compose up --build
```

Open <http://localhost:8000>. Nothing else needs setting up: it starts with a local SQLite database and no sign-in. Data is kept between restarts, and `docker compose down -v` wipes it.

<details>
<summary><b>Run it with Python instead</b></summary>
<br>

Requires Python 3.10 or newer (developed on 3.14, tested on 3.13).

Windows (PowerShell):

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
.\run.bat
```

macOS / Linux:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r backend/requirements.txt
cd backend
python -m uvicorn main:app --reload
```

The database file `telemetry.db` is created in `backend/`.

</details>

<details>
<summary><b>Demo mode: simulated devices, made by the server</b></summary>
<br>

Set `BEACON_DEMO=1` and the server makes up eight devices of its own, named `demo_*`. Six send motion, climate and water quality readings. The other two, a soil moisture sensor and a door sensor, are offline on purpose, to show the offline warning.

- macOS / Linux: `BEACON_DEMO=1 docker compose up --build`
- PowerShell: `$env:BEACON_DEMO=1; docker compose up --build`. The variable stays set for that window; remove it with `Remove-Item Env:BEACON_DEMO`.

Demo events go through the same validation, storage and live feed as real ones. Only the newest few thousand are kept, and events from other devices are never deleted. With accounts on, the demo is at `/?demo=1`, needs no sign-in, and never appears in anyone's account.

</details>

<details>
<summary><b>Simulator: send test events from a script</b></summary>
<br>

In a second terminal, from the repository root:

```bash
python examples/fake_device.py --devices 3 --count 30 --interval 0.5
python examples/fake_device.py --rand                                      # random settings
python examples/fake_device.py --type all --devices 6 --count 0            # a mix, until Ctrl+C
python examples/fake_device.py --device-id kitchen --key bk_YOUR_KEY --type climate --count 0   # as a device you added
```

| Type | Device names | Event type | Readings |
| :--- | :--- | :--- | :--- |
| `motion` | `esp32_sim_01`, ... | `motion` | `state` (Idle, Continuous_Vibration, Tilted_Abnormal), `confidence` |
| `climate` | `climate_01`, ... | `climate` | `temperature` (C), `humidity` (%) |
| `water` | `water_01`, ... | `water_quality` | `ph`, `temperature` (C), `status` (OK, Too_Acidic, Too_Alkaline) |

| Option | Default | Meaning |
| :--- | :--- | :--- |
| `--url` | `http://localhost:8000/events` | Where to send events |
| `--rand` | off | Pick random settings for anything you don't give. Prints what it chose and a `--seed` to repeat the run |
| `--devices` | `1` | Number of simulated devices |
| `--type` | `motion` | `motion`, `climate`, `water`, `all`, or a comma list such as `climate,water`. With several types, devices take turns |
| `--count` | `10` | Rounds to send (`0` = run until Ctrl+C) |
| `--interval` | `1.0` | Seconds between rounds |
| `--invalid-rate` | `0` | Fraction of events deliberately broken (`0` to `1`), to see validation at work |
| `--seed` | none | Random seed, for repeatable runs |
| `--key` | none | The device's key (or set the `BEACON_API_KEY` environment variable) |
| `--device-id` | none | Use this exact device id instead of the generated names (needs `--devices 1`) |

</details>

## Connect a device

Anything that can make an HTTP request can be a device: a microcontroller, a Raspberry Pi, a script.

1. Sign in, press **+ Add**, name the device, and copy the key it shows once. **Remove** stops that key from working.
2. Have the device send each reading to `POST /events`, with the key in the `X-API-Key` header and the name as `device_id`:

```bash
curl -X POST http://localhost:8000/events \
  -H "Content-Type: application/json" -H "X-API-Key: bk_YOUR_KEY" \
  -d '{"device_id":"kitchen","event_type":"climate","sequence":1,"timestamp":1767225600,"data":{"temperature":22.5,"humidity":41}}'
```

The key tells the server whose reading it is. On a server without [accounts](#user-accounts), such as the quick start, skip step 1 and leave the key out.

A microcontroller on your Wi-Fi cannot reach `localhost`. Use the server computer's network address instead, such as `http://192.168.1.20:8000/events`. If you started the server with Python, also add `--host 0.0.0.0`.

<details>
<summary><b>Event format</b></summary>
<br>

| Field | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `device_id` | string (1 to 64 chars) | yes | Unique name for the sending device. Names starting with `demo_` are reserved |
| `event_type` | string (1 to 64 chars) | yes | Kind of event, such as `motion` or `temperature` |
| `sequence` | integer, 0 or more | yes | Per-device counter, so gaps and repeats can be spotted |
| `timestamp` | Unix seconds or ISO 8601 string | yes | When the reading happened (stored as UTC) |
| `data` | object | no | The reading itself. Any fields you like |
| `schema_version` | integer, 1 or more | no | Version of this format. Defaults to `1` |
| `transport` | `wifi` or `usb` | no | How the reading left the device. Defaults to `wifi`. The USB bridge sets it to `usb` |

</details>

<details>
<summary><b>Responses and errors</b></summary>
<br>

An accepted event comes back as it was stored:

```json
{
  "status": "accepted",
  "id": 1,
  "event": {
    "id": 1,
    "schema_version": 1,
    "device_id": "kitchen",
    "event_type": "climate",
    "sequence": 1,
    "timestamp": "2026-01-01T00:00:00+00:00",
    "data": { "temperature": 22.5, "humidity": 41 },
    "received_at": "2026-01-01T00:00:00.123Z",
    "transport": "wifi"
  }
}
```

| Response | Meaning |
| :--- | :--- |
| `401` | No key, or a key that is wrong or revoked (the same answer for all three) |
| `403` | The key belongs to a different `device_id`, or has no owner while accounts are on |
| `422` | The event is invalid. The message names the field, and nothing is stored |
| `429` | Too many events from this key. Wait `Retry-After` seconds. The default limit is 300 per minute |

</details>

<details>
<summary><b>PowerShell example</b></summary>
<br>

```powershell
$body = @{
  device_id  = "kitchen"
  event_type = "climate"
  sequence   = 1
  timestamp  = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
  data       = @{ temperature = 22.5; humidity = 41 }
} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Uri http://localhost:8000/events -Method Post -ContentType "application/json" `
  -Headers @{ "X-API-Key" = "bk_YOUR_KEY" } -Body $body
```

</details>

<details>
<summary><b>Good to know about keys</b></summary>
<br>

- Only a SHA-256 hash of a key is stored, so a copy of the database does not reveal it. A lost key cannot be recovered: remove the device and add it again.
- Keep keys out of committed code. If one leaks, remove the device.
- Use HTTPS on a public server (most hosts provide it), so keys are not sent in the clear.
- The rate limit lives in memory, per server process, and resets on restart. Requests with bad keys are rejected cheaply but are not themselves limited.

</details>

## Send events over USB

For testing a sensor at your desk, or anywhere without Wi-Fi. The board prints each reading as one line of JSON, and a script on your computer sends it to Beacon.

1. Open `examples/beacon_usb/beacon_usb.ino` in the Arduino IDE, set `DEVICE_ID`, and upload it. Then close the Serial Monitor, because only one program can use the port.
2. Run the bridge from the repository root. It finds the board by itself:

```bash
pip install pyserial
python examples/usb_bridge.py --key bk_YOUR_KEY
```

<details>
<summary><b>Options and limits</b></summary>
<br>

- It sends to `http://localhost:8000/events`. Use `--url` for another server, and `--port COM5` to choose a port.
- The key must be the one made for that `DEVICE_ID`. You can set `BEACON_API_KEY` instead of `--key`, or leave it out if the server has no accounts.
- Any board works if it prints the event format above, one event per line, at 115200 baud. Leave out `timestamp` and the bridge fills it in. Other text the board prints is shown, not sent.
- The computer has to stay on and keep the bridge running.
- If Beacon can't be reached, the bridge keeps up to 1000 readings and sends them when it is back. Closing the bridge loses them.

</details>

## User accounts

With accounts on, people sign in with GitHub, and each user sees only the devices they added. The live site runs this way. They are off by default, so the quick start works with no setup.

<details>
<summary><b>Set up GitHub sign-in</b></summary>
<br>

1. On GitHub, go to **Settings > Developer settings > OAuth Apps > New OAuth App**. Set the homepage URL to `http://localhost:8000` and the authorization callback URL to `http://localhost:8000/auth/callback`.
2. Add the lines from `.env.example` to a file named `.env` in the repository root (git ignores it). Fill in the client ID and a newly generated client secret.
3. Start the server. Docker Compose and `run.bat` read `.env` by themselves. Otherwise, from `backend/`: `python -m uvicorn main:app --reload --env-file ../.env`

On a public server, set `BEACON_BASE_URL` to its `https://` address, and give the OAuth app the matching callback URL.

- Beacon never sees a password. It stores only the user's GitHub id and username.
- A sign-in lasts 30 days. The browser holds a random token in an `HttpOnly` cookie, and only its hash is stored.
- Events and keys from before accounts were on have no owner, so no account shows them and those keys are refused. They are kept, and work again if accounts are turned off.

</details>

<details>
<summary><b>Use keys without accounts</b></summary>
<br>

Set `BEACON_REQUIRE_KEY=1` to require a key for sending while viewing stays open to everyone. These keys are made by hand, from `backend/`, and only work while accounts are off:

```bash
python manage_keys.py create alice_esp     # prints the key ONCE. Copy it now
python manage_keys.py list                 # shows ids, devices and when each was made. Never the keys
python manage_keys.py revoke 3             # stops key number 3 working straight away
```

With Docker, put `docker compose exec backend` in front.

On a host without a shell, set `BEACON_ADMIN_TOKEN` to a long secret (20+ characters) and use the admin API instead:

```bash
curl -X POST https://YOUR-SERVER/admin/keys -H "X-Admin-Token: $TOKEN" -H "Content-Type: application/json" -d '{"device_id":"alice_esp"}'
curl https://YOUR-SERVER/admin/keys -H "X-Admin-Token: $TOKEN"
curl -X DELETE https://YOUR-SERVER/admin/keys/3 -H "X-Admin-Token: $TOKEN"
```

</details>

## API

A running server has interactive API documentation at `/docs`.

<details>
<summary><b>Endpoints</b></summary>
<br>

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/` | The dashboard |
| `POST` | `/events` | Submit an event (needs an `X-API-Key` header when accounts or `BEACON_REQUIRE_KEY` are on) |
| `GET` | `/events` | Recent events, newest first. Query: `limit` (1 to 500, default 50), `device_id`, `demo`. When accounts are on: your own events after a sign-in, or the demo's with `demo=1` |
| `WS` | `/ws` | Live feed of new events. Same sign-in rule |
| `GET` | `/auth/me` | Whether accounts are on, and who is signed in |
| `GET` | `/auth/login` | Starts the GitHub sign-in |
| `GET` | `/auth/callback` | Where GitHub sends the user back |
| `POST` | `/auth/logout` | Signs out |
| `GET`, `POST` | `/devices` | List your devices, or add one and get its key. Needs a sign-in |
| `DELETE` | `/devices/{id}` | Remove a device: its key stops working, its readings are kept |
| `GET` | `/health` | Health check. Also says whether demo mode and key checking are on (`"demo"`, `"auth_required"`), and lists the demo's devices (`"demo_devices"`) |

</details>

<details>
<summary><b>WebSocket messages</b></summary>
<br>

The server sends JSON text messages. On connect:

```json
{ "type": "hello", "message": "connected" }
```

Then one message per saved event, in the same shape as the items returned by `GET /events`:

```json
{ "type": "event", "event": { "id": 2, "device_id": "kitchen", "...": "..." } }
```

</details>

## Design choices

- **One processing function.** `handle_event()` in `backend/main.py` is the single place where an already-validated event is saved and broadcast. Any new way of receiving data (such as MQTT) only needs to call it.
- **Storage is isolated.** All SQL lives in `backend/db.py`. That is how Postgres was added next to SQLite without touching the endpoints or the dashboard.
- **The server stays responsive.** Blocking database calls run in a worker thread, so a slow write does not stall other devices or open dashboards.
- **No duplicates on reconnect.** The dashboard reloads recent history whenever its WebSocket reconnects, and de-duplicates by event id.
- **Keys are checked first.** The key check runs before the event is parsed, so a stranger without a key learns nothing about the event format.
- **Untrusted data is treated as text.** The dashboard never inserts device data as HTML.

## Project structure

Click a folder to see what is in it.

<details>
<summary><b><code>backend/</code></b> The FastAPI server</summary>
<br>

| File | What it does |
| :--- | :--- |
| `main.py` | The app: endpoints, WebSocket, event handling |
| `models.py` | The event schema (the data contract) |
| `db.py` | All database code (SQLite and Postgres) |
| `ws_manager.py` | Tracks WebSocket clients and sends each one its own events |
| `accounts.py` | GitHub sign-in, sessions and sign-out |
| `devices.py` | The signed-in user's devices: add, list, remove |
| `auth.py` | Device keys (hashing, checks) and the rate limiter |
| `demo.py` | Demo mode: the server's own simulated devices |
| `settings.py` | Reads settings from environment variables |
| `manage_keys.py`, `admin.py` | Making keys by hand, for servers without accounts |
| `requirements.txt` | Python packages |

</details>

<details>
<summary><b><code>dashboard/</code></b> The web page</summary>
<br>

| File | What it does |
| :--- | :--- |
| `index.html` | Page layout: login page, device list, charts and live feed |
| `style.css` | Styling, plus the light and dark themes |
| `app.js` | Live WebSocket feed, charts, device filter and offline warning |
| `images/` | Logo and browser icons |

</details>

<details>
<summary><b><code>examples/</code></b> Things that send events</summary>
<br>

| File | What it does |
| :--- | :--- |
| `fake_device.py` | Simulated devices for testing without hardware |
| `usb_bridge.py` | Sends readings from a USB board to Beacon |
| `beacon_usb/` | ESP32 sketch that prints readings over USB |

</details>

<details>
<summary><b>Everything else</b></summary>
<br>

| File | What it does |
| :--- | :--- |
| `Dockerfile`, `docker-compose.yml` | Build and run it with Docker |
| `run.bat` | Starts the server on Windows with one command |
| `.env.example` | Settings for GitHub sign-in |
| `docs/` | Images for this README |

</details>

## Configuration

Everything has a working default, so set only what you need.

<details>
<summary><b>All environment variables</b></summary>
<br>

| Environment variable | Default | Meaning |
| :--- | :--- | :--- |
| `DATABASE_URL` | none | Address of a Postgres database. Empty means SQLite. It contains the password, so treat it like one |
| `BEACON_DB` | `telemetry.db` (`/data/telemetry.db` in Docker) | Path of the SQLite database file. Not used when `DATABASE_URL` is set |
| `BEACON_DASHBOARD_DIR` | `../dashboard` (next to `backend/`) | Folder containing the dashboard files |
| `BEACON_DEMO` | off | `1`, `true`, `yes` or `on` turns demo mode on |
| `BEACON_DEMO_INTERVAL` | `1.0` | Seconds between demo ticks (0.2 to 60) |
| `BEACON_DEMO_KEEP` | `3000` | Newest demo events kept while demo mode runs (at least 100) |
| `BEACON_REQUIRE_KEY` | off | `1`, `true`, `yes` or `on`: events need a valid `X-API-Key`. Always the case when accounts are on |
| `BEACON_RATE_LIMIT` | `300` | Events per minute allowed per key. `0` means no limit |
| `BEACON_ADMIN_TOKEN` | off | Turns on the `/admin` API for making keys without accounts. Must be 20+ characters. Treat it like a password |
| `BEACON_ACCOUNTS` | off | `1`, `true`, `yes` or `on`: viewing needs a GitHub sign-in, and each user sees only their own devices |
| `BEACON_GITHUB_CLIENT_ID` | none | From your GitHub OAuth app. Required when accounts are on |
| `BEACON_GITHUB_CLIENT_SECRET` | none | From your GitHub OAuth app. Required when accounts are on. Treat it like a password |
| `BEACON_BASE_URL` | `http://localhost:8000` | The address people open. Must match the OAuth app's callback URL |

</details>

## Limitations and roadmap

- **No automated tests yet.**
- **Accounts have no limits yet.** Anyone with a GitHub account can sign in and store as much as they like.
- **Charts need internet access.** Chart.js is loaded from a CDN. Without it, the device list and live feed still work.
- **SQLite** suits one server and modest traffic. Hosts that wipe their disk on restart, such as Render's free tier, need Postgres.
- **Readings can be personal.** Telemetry can identify people (RFID tag IDs, for example), so store only what you need.

Planned, not built yet:

- An example device: ESP32 with an IMU, running a small neural network on the device (TinyML)
- MQTT ingestion alongside HTTP
- More device details (locations, firmware versions)
- Reliable delivery over Wi-Fi (buffering while offline, sequence-based de-duplication)
- Automated tests and CI
- CSV export from the dashboard

## License

[MIT](LICENSE)
