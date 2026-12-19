<div align="center">

# Baseus X1 Pro Dual Bridge

**Dual-lens RTSP streaming, reliable cloud P2P, local controls, and Ring Off dashboard support for the Baseus Security X1 Pro Dual.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Tested: Baseus X1 Pro Dual](https://img.shields.io/badge/Tested-Baseus%20X1%20Pro%20Dual-2ea44f)
![Runs with: Docker Compose](https://img.shields.io/badge/Runs%20with-Docker%20Compose-2496ed)

</div>

This is a working fork of [pickeld/baseus-cam-bridge](https://github.com/pickeld/baseus-cam-bridge). It combines the open pull requests for the X1 Pro Dual with the reliability fixes, replay cache, MQTT controls and local control API we built to make the camera work end to end. We believe this is the first public setup that gets the Baseus Security X1 Pro Dual streaming into a self-hosted dashboard with both lens paths and full camera controls.

> **No firmware changes.** The bridge uses the normal Baseus account login and the same cloud/P2P protocol as the official app. It does not flash, patch or modify camera firmware. Automatic camera reboots are off by default (`BASEUS_REBOOT_ON_FAIL=0`).

> **Read this first: why the video loops.** The X1 Pro Dual sends video in short bursts. One P2P session gives about 0.5 to 1 second of frames, then the camera goes silent and resets its connection. This bridge keeps the newest burst and replays it at 25 fps so MediaMTX and the dashboard stay alive, and switches to fresh frames when the camera reconnects. The result is a near-live refreshed loop, not continuous camera video. See [Why does the video loop?](#why-does-the-video-loop).

---

## Tested setup

| Item | Status |
|---|---|
| Camera | Baseus Security X1 Pro Dual (dual lens) |
| Video | Live RTSP, both lens paths exposed (`<slug>` and `<slug>-right`) |
| Reliability | Reconnects a fresh P2P session when the short camera burst ends; replays cached frames so the stream stays up |
| Pan / tilt / calibrate / tap-to-aim | Works through the token-protected control API and the Ring Off Baseus tab |
| Push-to-talk | Works through the control API (G.711 A-law, 16 kHz mono) and the Ring Off Baseus tab |
| Camera settings | Night vision, spotlight, siren, volumes, detection, patrol and auto-response are in the Ring Off Baseus tab over the account MQTT broker; the camera must be awake to confirm |
| Dashboard | [Zwyft/ring-off](https://github.com/Zwyft/ring-off) adds a separate Baseus tab and leaves the main Ring Off camera grid unchanged |
| Firmware | No flash, no patch, no custom firmware |

> **Note on the right lens:** the bridge exposes a second RTSP path for the right lens, and controls work for both lens channels. In our tests the camera only sent left-lens frames so far. On the X1 Pro Dual, turn off **Stitch both lenses** in the Baseus tab or app to ask the camera for separate lens streams. See [Right lens is blank or has no separate frames](#right-lens-is-blank-or-has-no-separate-frames).

---

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Open the streams](#open-the-streams)
- [Use it with Ring Off](#use-it-with-ring-off)
- [Control API](#control-api)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)
- [Patches and upstream work](#patches-and-upstream-work)
- [Credits](#credits)
- [License](#license)

---

## Features

- **Dual-lens RTSP for the X1 Pro Dual**
  - Left lens: `rtsp://<host>:8554/<slug>`
  - Right lens: `rtsp://<host>:8554/<slug>-right`
  - Both lenses come from one P2P session per camera. The camera allows one viewer, so the hub shares that session between both lenses, stills and controls.
- **Cloud P2P with MQTT wake**
  - Uses the same account login, device list, MQTT `WatchDevice` wake and PPCS rendezvous as the official app.
  - Works on networks where LAN discovery never answers, which is normal for the X1 Pro.
- **Short-burst replay cache**
  - Keeps the newest camera burst in memory and on disk.
  - Replays it at 25 fps while the camera is silent, then switches to new live frames when the camera reconnects.
  - A new hub can show the cached burst at once while it reconnects in the background.
- **Reliable session handling**
  - Fresh P2P reconnect after a stall instead of timing out on a dead session.
  - Keep-alive is not tracked, so a missing keep-alive ACK cannot kill the session.
  - Late command ACKs are tolerated instead of raising `PPCS ACK retries exhausted`.
  - Longer video command ACK budget and extra time for the first frame after wake.
  - Optional `BASEUS_HOST_MAP` to fix a stale LAN IP that the Baseus cloud reports.
  - Stale hub state cleanup and clean hub shutdown.
  - No automatic camera reboot unless you opt in.
- **Local control API** (`BASEUS_CONTROL_TOKEN`)
  - PTZ: pan/tilt hold-and-stop, calibrate, tap-to-aim.
  - Push-to-talk: start, raw G.711 A-law audio frames, stop.
  - Health and active hub status endpoints.
- **Home Assistant, VLC, Frigate, go2rtc and more**
  - Standard RTSP, HLS and WebRTC outputs from MediaMTX.
  - Still JPEG cache on `127.0.0.1:8098` (left and right).
- **Ring Off dashboard integration**
  - Separate **Baseus** tab with two lens panels, local 1x–8x zoom and drag pan.
  - Hold-to-talk, PTZ D-pad, tap-to-aim, calibrate.
  - Settings sections for camera/display, light and night vision, audio, detection and tracking, patrol, and auto response.
  - Main Ring Off camera grid is untouched; second-lens streams are hidden from `/api/cameras`.

---

## Requirements

- A **Linux host** with Docker and Docker Compose v2. Host networking is required so the bridge can reach the cameras on the LAN and serve RTSP directly. Docker Desktop on macOS and Windows does not handle host P2P networking well.
- The host should be on the **same LAN** as the cameras.
- Your Baseus Security app account (email or phone) and password.
- A long random token for the local control API.
- Free ports on the host:

| Port | Protocol | Service |
|---:|---|---|
| 8554 | TCP | RTSP — `/<slug>` and `/<slug>-right` |
| 8888 | TCP | HLS — `/<slug>/index.m3u8` |
| 8889 | TCP | WebRTC — `/<slug>` |
| 8189 | UDP | WebRTC ICE |
| 8098 | TCP | Still JPEG cache on `127.0.0.1` by default — `/<slug>.jpg` and `/<slug>-right.jpg` |
| 18097 | TCP | Token-protected control API — PTZ and push-to-talk |

---

## Quick start

```bash
git clone https://github.com/Zwyft/baseus-cam-bridge.git
cd baseus-cam-bridge

cp .env.example .env
# Edit .env and set BASEUS_ACCOUNT and BASEUS_PASSWORD.
# Also set a long random BASEUS_CONTROL_TOKEN:
openssl rand -hex 24
```

Put the token into `.env`, then start the bridge:

```bash
docker compose up -d --build
docker compose logs -f baseus-cam-bridge
```

In the logs, look for lines like:

```text
[cloud] logged in via US; found 2 camera(s)
[control] listening on 0.0.0.0:18097 (token required)
```

To list your cameras and their stream names:

```bash
docker compose run --rm baseus-cam-bridge python -m baseus_bridge discover
```

Camera discovery is also available while the container is running:

```bash
docker compose exec baseus-cam-bridge python -m baseus_bridge discover
```

The first open of a stream can take 1 to 2 minutes while a battery camera wakes. The bridge keeps the connection and publisher warm for 5 minutes after the last viewer leaves (`BASEUS_CLOSE_AFTER=300`).

---

## Open the streams

Replace `<bridge-host>` with the IP or DNS name of the Docker host, and `<slug>` with a camera slug from `discover`.

| Stream | URL |
|---|---|
| Left lens RTSP | `rtsp://<bridge-host>:8554/<slug>` |
| Right lens RTSP | `rtsp://<bridge-host>:8554/<slug>-right` |
| HLS | `http://<bridge-host>:8888/<slug>/index.m3u8` |
| WebRTC page | `http://<bridge-host>:8889/<slug>` |
| Left still JPEG | `http://127.0.0.1:8098/<slug>.jpg` |
| Right still JPEG | `http://127.0.0.1:8098/<slug>-right.jpg` |

Test with VLC (**Media → Open Network Stream**) or ffmpeg:

```bash
ffplay -rtsp_transport tcp rtsp://<bridge-host>:8554/<slug>

ffmpeg -hide_banner -rtsp_transport tcp -i rtsp://<bridge-host>:8554/<slug> \
  -t 30 -c copy /tmp/baseus-test.mp4
```

The bridge publishes the camera's native **H.265 / HEVC** video. VLC, Safari, ffmpeg and Home Assistant can often play HEVC directly. Most Chromium browsers (Chrome, Edge, Brave) cannot. Use a client that transcodes to H.264, or use Ring Off, which configures go2rtc to transcode each Baseus stream to H.264 automatically.

The still server binds to `127.0.0.1` by default. Change `BASEUS_STILL_BIND=0.0.0.0` only if you need LAN access to snapshots.

---

## Use it with Ring Off

[Ring Off](https://github.com/Zwyft/ring-off) has a separate **Baseus** tab that uses this bridge. The main Ring Off camera grid stays the same. The Baseus tab gives you:

- Camera tabs when you have more than one Baseus camera.
- **Lens 1** and **Lens 2** video panels. Zoom (1x to 8x) and drag-to-pan are local browser zoom. They do not move the camera.
- **PTZ controls** under each lens: hold a direction arrow to move, release to stop, or press **Stop**. **Tap to aim** sends one aim click at the point you choose. **Calibrate** runs camera calibration.
- **Hold to talk**: hold the button, speak, release to stop. The browser captures the microphone, converts audio to 16 kHz PCM16, sends it over an authenticated WebSocket, and the webapp converts it to G.711 A-law for the bridge.
- **Camera settings**: camera on, stitch both lenses, video quality, HDR, status light, night vision, spotlight and brightness, siren, speaker and prompt volume, microphone, record audio, motion detection and sensitivity, package detection, face detection, human tracking, scheduled cruise, timed cruise, auto response and its schedule. Settings use the account MQTT broker, not the bridge HTTP API. Every write waits for the camera's reply.
- **Right-lens stream** handling: right-lens go2rtc streams are hidden from `/api/cameras`, so they do not show up as extra cards on the main dashboard.

### Install both projects

Keep the folders next to each other. This example clones the bridge as `../baseus-stack`, which is the default path Ring Off expects:

```bash
git clone https://github.com/Zwyft/ring-off.git
cd ring-off

git clone https://github.com/Zwyft/baseus-cam-bridge.git ../baseus-stack
cp ../baseus-stack/.env.example ../baseus-stack/.env
# Edit ../baseus-stack/.env:
#   BASEUS_ACCOUNT, BASEUS_PASSWORD
#   BASEUS_CONTROL_TOKEN (same long random token for both projects)
#   BASEUS_HOST_MAP if the cloud advertises a stale camera IP

cp docker-compose.override.yml.example docker-compose.override.yml
```

If `host.docker.internal` does not reach your Docker host from the Ring Off containers, add your Docker host LAN IP to `ring-off/.env`:

```bash
# ring-off/.env
BASEUS_HOST_IP=192.168.1.50
```

Then start the combined stack:

```bash
docker compose -f docker-compose.yml -f docker-compose.override.yml \
  -f docker-compose.baseus.yml up -d --build
```

If the bridge folder is not `../baseus-stack`, set these before the command:

```bash
BASEUS_STACK_DIR=/srv/baseus-stack \
BASEUS_BRIDGE_SRC=/srv/baseus-stack \
BASEUS_HOST_IP=192.168.1.50 \
docker compose -f docker-compose.yml -f docker-compose.override.yml \
  -f docker-compose.baseus.yml up -d --build
```

What `docker-compose.baseus.yml` does:

- Builds `webapp` from source so the Baseus sign-in step and Baseus tab exist. The released Ring Off image does not have them.
- Mounts the bridge `.env` at `/baseus/.env` so the Ring Off setup wizard can write your Baseus account and read `BASEUS_CONTROL_TOKEN`.
- Mounts the bridge source read-only at `/baseus-bridge` so the wizard uses the bridge's cloud client instead of a second copy of the login code.
- Maps `host.docker.internal` to `BASEUS_HOST_IP` (default: `host-gateway`) so go2rtc and the webapp can reach the bridge on the host.

Open Ring Off, sign in, and use the **Baseus** toggle in the top bar. You can also sign in from **Settings → Run setup again → Baseus**. The wizard writes the account into the bridge's `.env`. If the bridge still shows the old account after a change, recreate its container so Docker reloads the env file:

```bash
cd ../baseus-stack
docker compose up -d --force-recreate
```

If the Baseus tab shows **Settings are offline**, PTZ and talk still work when the camera picture is live. If it shows **camera controls are not configured**, check that `BASEUS_CONTROL_TOKEN` is set in the bridge `.env` and restart both containers.

### Ring Off go2rtc stream lines

Ring Off writes two go2rtc streams per Baseus camera (`baseus_<slug>` and `baseus_<slug>_right`) with `exec:ffmpeg`, `starttimeout=330` and H.265 to H.264 conversion. This is required for browser playback. If you write your own go2rtc config, do not use a plain `ffmpeg:rtsp://...#timeout=...` line: go2rtc redirects that source to `exec` and drops its query parameters, including `starttimeout`, so it gives up after 30 seconds. Use the `exec:ffmpeg` form that Ring Off generates.

If your browser shows a black player but VLC plays the same RTSP URL, your player is not decoding HEVC/H.265. Transcode to H.264 in go2rtc or use Ring Off.

---

## Control API

The bridge runs a small HTTP server on port **18097** (set by `BASEUS_CONTROL_PORT`). All endpoints except `/health` require the token from `BASEUS_CONTROL_TOKEN`:

```http
Authorization: Bearer <BASEUS_CONTROL_TOKEN>
```

`X-Baseus-Token: <token>` also works. The server binds to `0.0.0.0` by default because Ring Off runs in a container. Use a long random token and do not expose port 18097 to the internet without a firewall or reverse proxy with TLS.

Control commands go to the live hub for that camera. The camera allows only one P2P viewer, so the hub must already own a live session. If the stream is not open yet, the API returns `409` with `stream_inactive` or `stream_connecting`. Wait for the picture, then retry.

### Health and status

```bash
curl -s http://127.0.0.1:18097/health
# {"ok":true}

curl -s -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  http://127.0.0.1:18097/control/status
# {"ok":true,"hubs":["your-camera-slug"]}
```

### Pan, tilt, aim and calibrate

```bash
# Hold a direction (1=right, 3=down, 5=left, 7=up), then stop.
curl -s -X POST -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"action":"direction","channel":0,"direction":5}' \
  http://127.0.0.1:18097/control/<slug>/ptz

curl -s -X POST -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"action":"stop","channel":0}' \
  http://127.0.0.1:18097/control/<slug>/ptz

# Tap-to-aim (x and y are non-negative coordinates; Ring Off sends 0..1000).
curl -s -X POST -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"action":"aim","channel":0,"x":500,"y":500}' \
  http://127.0.0.1:18097/control/<slug>/ptz

# Calibrate.
curl -s -X POST -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"action":"calibrate","channel":0}' \
  http://127.0.0.1:18097/control/<slug>/ptz
```

`channel` is `0` for the left lens and `1` for the right lens.

### Push-to-talk

```bash
curl -s -X POST -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  http://127.0.0.1:18097/control/<slug>/talk/start

curl -s -X POST -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @audio.alaw \
  http://127.0.0.1:18097/control/<slug>/talk/audio

curl -s -X POST -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
  http://127.0.0.1:18097/control/<slug>/talk/stop
```

Audio must be raw **G.711 A-law, 16 kHz mono** bytes. The bridge adds the 24-byte XM AV header and sends 320-byte frames (20 ms each). The maximum body size for one audio request is 32 KB. Ring Off's browser helper converts microphone PCM16 to A-law for you.

Camera settings (night vision, spotlight, siren, detection, patrol, auto response and so on) are not on the bridge HTTP API. Ring Off sends those over the account MQTT broker. See [Settings are ignored or time out](#settings-are-ignored-or-time-out) if a setting does not confirm.

---

## Configuration

All values live in `.env` (copy `.env.example`). The compose file passes the tuned defaults below and lets `.env` override any of them.

| Variable | Compose default | What it does |
|---|---|---|
| `BASEUS_ACCOUNT` | – | Baseus Security app email or phone (required) |
| `BASEUS_PASSWORD` | – | Baseus Security app password (required) |
| `BASEUS_CONTROL_TOKEN` | – | Bearer token for the control API (required for PTZ/talkback) |
| `BASEUS_REGION` | `AUTO` | `AUTO`, or force `US`, `EU` or `AU` |
| `BASEUS_COUNTRYCODE` | `1` | Phone country code used at login (`1`=US, `44`=UK, `61`=AU) |
| `BASEUS_TRANSPORT` | `cloud` | `cloud` for X1 Pro; `auto` tries LAN first then cloud; `lan` is LAN only |
| `BASEUS_HOST_MAP` | empty | Fix stale cloud LAN IP: `slug=ip,slug=ip` |
| `BASEUS_FORCE_HOST` | empty | Force one IP for every camera |
| `BASEUS_PPCS_TIMEOUT` | `45` | Seconds per P2P punch attempt |
| `BASEUS_PPCS_POST_WAKE` | `30` | Seconds to wait after MQTT wake before punching |
| `BASEUS_PPCS_ATTEMPTS` | `2` | Punch attempts before giving up |
| `BASEUS_PPCS_RETRY_DELAY` | `1` | Seconds between attempts |
| `BASEUS_START_TIMEOUT` | `300` | Seconds to wait for a wake and first frame |
| `BASEUS_FIRST_FRAME_SEC` | `8` | Extra time for the first frame after `OPENVIDEO` |
| `BASEUS_HEARTBEAT_SEC` | `0.5` | Heartbeat interval |
| `BASEUS_KEEPALIVE_SEC` | `10` | MQTT keep-alive interval while video is open |
| `BASEUS_KEEPALIVE_DURATION` | `60` | Keep-alive duration |
| `BASEUS_REBOOT_ON_FAIL` | `0` | Keep `0`: never reboot the camera automatically |
| `BASEUS_REBOOT_WAIT_SEC` | `30` | Wait after a recovery reboot request |
| `BASEUS_CLOSE_AFTER` | `300` | Seconds to keep the hub and publisher warm after the last viewer |
| `BASEUS_ALWAYS_ON` | `0` | `1` keeps every camera streaming from startup (mains-powered cameras only) |
| `BASEUS_LOOP_AFTER` | `1.0` | Seconds of silence before replaying the newest burst |
| `BASEUS_FRAMERATE` | `25` | Replay/assumed frame rate |
| `BASEUS_REPLAY_CACHE_MAX_AGE` | `1800` | Discard cached bursts older than this many seconds |
| `BASEUS_STILL_PORT` | `8098` | Still JPEG HTTP port |
| `BASEUS_STILL_BIND` | `127.0.0.1` | Still server bind address |
| `BASEUS_RTSP_PORT` | `8554` | RTSP port |
| `BASEUS_HLS_PORT` | `8888` | HLS port |
| `BASEUS_WEBRTC_PORT` | `8889` | WebRTC port |
| `BASEUS_CONTROL_PORT` | `18097` | Control API port |
| `BASEUS_CONTROL_BIND` | `0.0.0.0` | Control API bind address |
| `BASEUS_INCLUDE_OFFLINE` | `1` | Create paths for offline cameras too |
| `BASEUS_ENV_WATCH` | `/baseus-env` | Mounted env file to watch for account changes |

`BASEUS_HEARTBEAT_SEC`, `BASEUS_KEEPALIVE_SEC`, `BASEUS_PPCS_*`, `BASEUS_CLOSE_AFTER` and the other timing values above are the profile that kept the X1 Pro Dual stable. Change them only when troubleshooting a specific network or battery problem.

---

## How it works

```text
                  Baseus cloud
          (login, camera list, MQTT wake/settings)
                    │ HTTPS / MQTT
                    ▼
        baseus-cam-bridge (Docker, host network)
        ┌───────────────────────────────────────────────┐
        │ orchestrator: login, discovery, MediaMTX      │
        │ one hub per camera (one P2P session)          │
        │   ├─ MediaMTX RTSP  :8554/<slug>, /<slug>-right│
        │   ├─ HLS :8888, WebRTC :8889                   │
        │   ├─ still JPEG cache :8098                    │
        │   └─ control HTTP :18097 (Bearer token)        │
        └───────────────────────────────────────────────┘
                    │ RTSP (H.265)
                    ▼
        go2rtc (transcodes H.265 → H.264)
                    │
                    ▼
        Ring Off webapp (Baseus tab + main dashboard)
```

1. The orchestrator logs in with your Baseus account and discovers cameras. It saves the account MQTT settings in a mode-600 file under the container's tmpfs `/run/baseus`.
2. MediaMTX runs one `runOnDemand` path per camera and per lens. Opening a stream asks the hub to start.
3. The hub wakes the camera over MQTT (`AppAction` `WatchDevice`, with wake key and 120 s expiry), punches a P2P path through the cloud PPCS servers, logs in and asks for video.
4. The camera sends a short H.265 burst. The lens demux splits left and right frames using bit 14 (`0x4000`) of the AV header. The hub writes frames to the lens path.
5. When the camera goes silent, the replay loop (`live-loop`) repeats the newest burst at 25 fps so MediaMTX does not kill the publisher. The stream reconnect logic opens a fresh P2P session in the background. When new frames arrive, playback switches to them. The newest burst is also saved under `/run/baseus` so a newly started hub can show frames right away.
6. Controls travel over the existing hub P2P session through a Unix socket (`/run/baseus/<slug>.control.sock`). PTZ and talkback never open a second viewer session.
7. Ring Off handles camera settings over the account MQTT broker: `AppControl` for property writes (no `wake_key`), and `AppAction` for spotlight and quick replies (with `wake_key`). It waits for the camera's own reply, not the broker's status message.

### One viewer at a time

The camera allows one P2P viewer. The bridge hub holds that viewer session and shares it between both lens RTSP paths, stills, PTZ and push-to-talk. Do not watch the same camera in the official Baseus app while the bridge is streaming; close the app's live view first. Multiple RTSP clients can read from MediaMTX at the same time because MediaMTX fans out the hub's stream.

---

## Troubleshooting

These are the real problems we hit while getting the X1 Pro Dual reliable, and what fixed them. Start with `docker compose logs -f baseus-cam-bridge`.

### No cameras found or login fails

- Check `BASEUS_ACCOUNT` and `BASEUS_PASSWORD` in `.env`. Use the same login as the Baseus Security app.
- Set `BASEUS_REGION` to `US`, `EU` or `AU` if `AUTO` picks the wrong server. `BASEUS_COUNTRYCODE` should match your phone country code.
- Test login without opening a stream:

  ```bash
  docker compose run --rm baseus-cam-bridge python -m baseus_bridge discover
  ```

- Check the logs for `[cloud] logged in via ...; found N camera(s)`. If login fails, the bridge cannot move on to P2P.

### Connection attempts fail, hang, or take 1 to 2 minutes

- **Cause:** the X1 Pro Dual usually never answers LAN discovery. It is a battery camera and may be asleep or slow to wake. Low battery (under about 20%) makes it worse.
- **Fix:** keep `BASEUS_TRANSPORT=cloud`. The bridge wakes the camera with MQTT `WatchDevice`, then connects through the cloud PPCS servers.
- The tuned values in this repo are `BASEUS_PPCS_TIMEOUT=45`, `BASEUS_PPCS_POST_WAKE=30`, `BASEUS_PPCS_ATTEMPTS=2`, `BASEUS_PPCS_RETRY_DELAY=1`. A camera coming back from sleep can take 2 to 3 minutes on the first request. Leave `BASEUS_START_TIMEOUT=300` and let it finish.
- If attempts keep failing with the camera at low battery, charge the camera by USB-C (or bring it indoors). A weak battery camera can ignore P2P logins and MQTT settings until it has more power.
- Make sure the official Baseus app is not holding a live view of the same camera. The camera allows one viewer.

### Camera publishes a stale LAN IP (P2P punch goes to the wrong address)

- **Symptom:** the P2P server returns an IP such as `.25` or `.56`, but the camera actually answers from `.24` or `.55`. Logs show punches that never get a reply or `PPCS` attempts timing out.
- **Cause:** the camera's P2P registration and the cloud `lan` field can be stale or wrong.
- **Fix:** find the camera's real IP in your router and set:

  ```dotenv
  BASEUS_HOST_MAP=my-camera-slug=192.168.1.24,other-camera=192.168.1.55
  ```

  `BASEUS_FORCE_HOST=192.168.1.24` forces one IP for every camera. Keep the router's DHCP reservation stable so the IP does not change again. This repo also keeps room for the mapped LAN address in the PPCS punch candidate list (the default candidate cap used to drop it).

### Session closes after 2 to 3 seconds with `PPCS ACK retries exhausted`

- **Cause:** the first keep-alive was sent through the reliable send window. The camera did not ACK it, so the window retried, ran out and closed the session right when video started. The login code also reset the video command ACK budget to 1.8 seconds, which is too short for a camera that is still waking.
- **Fix in this repo:** keep-alive is sent untracked; a command that runs out of retries is abandoned instead of closing the session; the video command keeps a longer ACK budget; the first frame gets extra grace time. If you still see this message, you are probably running the unpatched upstream image instead of this fork. Rebuild with `docker compose up -d --build`.

### Video stops after about 0.5 to 1 second, or freezes after a short burst

- **Cause:** this is the camera. Every X1 Pro P2P session sends only a short burst (about 0.5 to 1 second, around 15 to 20 frames), then the camera goes silent and resets its P2P connection about 7 seconds later. The official iPad app capture showed the exact same burst, so it is not a Ring Off or bridge bug. True continuous live video would need a camera firmware change, which this project does not do.
- **Fix in this repo:** the hub keeps the newest burst and replays it at 25 fps while the camera is silent (`live-loop`). When the camera reconnects and sends a new burst, playback switches to it. A fresh P2P session is opened in the background after a stall (`stream-reconnect`), and the newest burst is cached on disk (`replay-cache`) so a new hub shows video at once. MediaMTX no longer kills the publisher after its 20 second packet timeout.
- **What to expect:** a short repeating loop of the latest camera burst that refreshes every time the camera reconnects. If the loop is old or frozen, check the logs for a hub reconnect and wait for the next burst.
- **If there are no frames at all:** test the exact stream with ffmpeg:

  ```bash
  docker exec ring-recorder ffmpeg -hide_banner -loglevel error \
    -rtsp_transport tcp -i rtsp://<bridge-host>:8554/<slug> -t 30 -c copy /tmp/test.mp4
  ```

  Then check that the file has a video stream:

  ```bash
  ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height \
    -of default=nw=1 /tmp/test.mp4
  ```

### Dashboard video disappears or goes black after about 20 seconds

- **Cause:** MediaMTX closes an RTSP publisher after 20 seconds with no packets. If the bridge is unpatched or the replay loop is not keeping frames flowing, the go2rtc/ffmpeg input stops.
- **Fix:** use this repo's bridge (the replay loop keeps frames flowing), keep `BASEUS_CLOSE_AFTER=300`, and make sure go2rtc uses the `exec:ffmpeg` source with `#starttimeout=330` that Ring Off writes. A plain `ffmpeg:rtsp://...#timeout=240` go2rtc entry does not work for Baseus: go2rtc converts it to `exec` and drops the query parameters, so it gives up after 30 seconds. The `exec:ffmpeg` line also sets low-latency input flags because FFmpeg's normal probe can consume the whole short camera burst before it decodes a frame.
- **Rule of thumb:** first open can take 1 to 2 minutes while the camera wakes. Later opens are faster because the hub stays warm for 5 minutes.

### Browser player is black, but VLC shows the picture

- **Cause:** the bridge publishes the camera's native H.265 / HEVC video. Most Chromium browsers (Chrome, Edge, Brave) cannot decode HEVC in WebRTC/MSE. Safari and VLC can.
- **Fix:** let go2rtc or ffmpeg transcode to H.264. Ring Off does this automatically for both Baseus streams. If you use go2rtc yourself, use Ring Off's generated `exec:ffmpeg` line, which includes `-c:v libx264 -preset:v superfast -tune:v zerolatency -pix_fmt:v yuv420p`.

### Ring Off cannot reach the bridge (`bridge_unreachable`, 502, 503, or controls show not configured)

- **Cause:** the Ring Off containers cannot reach the Docker host on port 18097 or RTSP port 8554. Common reasons: `host.docker.internal` resolves to an unreachable Docker bridge address (`172.17.0.1`), the containers are on different Docker networks, or the bridge is not running on the host network.
- **Fix:** in `ring-off/.env`, set the host's real LAN IP:

  ```dotenv
  BASEUS_HOST_IP=192.168.1.50
  ```

  The Baseus compose file maps `host.docker.internal` to this IP for both `webapp` and `go2rtc`. If you changed `BASEUS_CONTROL_PORT`, also set `BASEUS_CONTROL_URL=http://host.docker.internal:<port>`.
- Check from inside the webapp container:

  ```bash
  docker exec ring-webapp python -c "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:18097/health', timeout=5).read())"
  ```

- Make sure `../baseus-stack/.env` exists before starting Ring Off (copy it from `.env.example`). A missing bind-mount source can make Docker create a directory instead of a file.

### Control API returns 401 or the dashboard says the token was refused

- **Cause:** `BASEUS_CONTROL_TOKEN` is missing, empty, or different between the bridge `.env` and the Ring Off webapp.
- **Fix:** set one long random token in the bridge `.env`, then recreate both containers:

  ```bash
  openssl rand -hex 24   # paste the result into baseus-stack/.env
  cd baseus-stack && docker compose up -d --force-recreate
  cd ../ring-off && docker compose -f docker-compose.yml \
    -f docker-compose.override.yml -f docker-compose.baseus.yml up -d --force-recreate webapp
  ```

- Test the token directly. `/health` needs no token; `/control/status` does:

  ```bash
  curl -i http://127.0.0.1:18097/health
  curl -i -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
    http://127.0.0.1:18097/control/status
  ```

- Do not expose port 18097 to the internet without a firewall or TLS proxy.

### PTZ or push-to-talk returns 409 (`stream_inactive` or `stream_connecting`)

- **Cause:** the camera hub has no live session yet. PTZ and talkback share the one live P2P session the hub already owns; they do not open a second viewer. The camera also rejects a second viewer when the official app is watching.
- **Fix:** open the camera stream first and wait for the picture. Close the Baseus app's live view. Keep `BASEUS_CLOSE_AFTER=300` so the hub stays warm for 5 minutes after you stop watching.
- Check which hubs are warm:

  ```bash
  curl -s -H "Authorization: Bearer $BASEUS_CONTROL_TOKEN" \
    http://127.0.0.1:18097/control/status
  ```

- For push-to-talk, call `/talk/start` before sending audio and `/talk/stop` when done. In the Ring Off tab, the browser needs HTTPS or localhost and microphone permission. Release the button to stop.

### Settings are ignored or time out

- **Cause:** the camera is asleep, offline, or low on battery. During testing a camera at 16% battery stopped confirming settings writes and P2P logins. A setting write only counts as applied when the camera's own reply arrives.
- **What Ring Off does:** wakes the camera with MQTT `AppAction` `WatchDevice` (wake key in snake_case, 120 second expiry, QoS 2) and waits for the camera's `AppActionReply` with `payload.result == 1`, not the broker's status-only reply. Property writes use `AppControl` and **omit** `wake_key`; the camera ignores `AppControl` when `wake_key` is present. AppAction controls (spotlight and quick replies) **include** `wake_key`. Replies are matched by sequence number; a broker status-only echo is ignored.
- **Fix:** charge the camera or bring it indoors, wake it in the official app, then retry from the Baseus tab. Wait up to 30 seconds for the reply. If the camera still ignores writes, power-cycle the camera. No firmware flash is needed.
- If only the Baseus tab settings fail while video works, check `docker compose logs ring-webapp` for Baseus control errors. The settings link is the account MQTT broker, not the bridge HTTP API.

### Right lens is blank or has no separate frames

- **Cause:** the X1 Pro Dual muxes both lenses on one P2P session. The bridge splits them by bit 14 (`0x4000`) of the XM AV header and exposes `<slug>` for the left lens and `<slug>-right` for the right lens. The camera may keep sending one stitched or left-only stream while **Stitch both lenses** is on, and our own units only sent left-lens frames so far even though both paths exist.
- **Fix:** turn off **Stitch both lenses** in the Ring Off Baseus tab (or the Baseus app) and reopen the stream. Lens 2 controls still work while stitching is on, but separate right-lens video needs the camera to send those frames. Test both URLs with ffmpeg or VLC to see which paths have frames.
- On a single-lens Baseus camera, `<slug>-right` has no frames and will time out. That is expected.

### Camera is offline, slow, or gets stuck after testing

- Battery cameras at low charge (under about 20%) can drop P2P logins and video. Charge by USB-C, or bring the camera near the router. The solar panel may not keep up in winter.
- `BASEUS_REBOOT_ON_FAIL=0` is the default so the bridge never reboots the camera on its own. If a camera gets stuck after many reconnects, wake or power-cycle it from the official app, or power-cycle it by hand. An optional normal firmware update from the Baseus app is safe and unrelated to this project; do not flash modified firmware.
- If you must use the old automatic reboot fallback, set `BASEUS_REBOOT_ON_FAIL=1`, but we do not recommend it with a battery camera at low charge.

### Edited `.env` but the bridge still uses the old account

- Docker reads `env_file` only when it creates a container. The bridge watches `./.env` at `/baseus-env` and exits on a change so the restart policy brings it back, but a plain container restart can keep the old environment from creation time.
- Recreate the container after editing `.env`:

  ```bash
  docker compose up -d --force-recreate
  ```

- Check that `./.env` is a file and is mounted read-only at `/baseus-env`. The Ring Off wizard writes the account into this file, so keep `BASEUS_CONTROL_TOKEN` and any other settings in the same file.

### Port already in use

- Port 8099 is often used by other services (and was used by the still server in older upstream versions). This profile uses **8098** for stills and **18097** for controls so they do not collide.
- If you still hit a conflict, change `BASEUS_STILL_PORT` or `BASEUS_CONTROL_PORT` in `.env`, update `BASEUS_CONTROL_URL` in Ring Off to match, and recreate the container. Check listeners with `ss -ltnp`.

---

## FAQ

### Does this flash, root, or modify the camera firmware?

No. It logs in with your own Baseus account, wakes the camera over MQTT, uses the same cloud PPCS rendezvous as the app, and talks the normal P2P protocol to your own cameras. No firmware is flashed or patched, and automatic camera reboots are disabled by default.

### Why does the video loop?

The X1 Pro Dual itself stops sending video after a short burst (about 0.5 to 1 second) in every P2P session. We confirmed the same behaviour in a capture of the official iPad app. MediaMTX kills a publisher after 20 seconds without packets, so the raw bridge stream dies right away. The replay loop repeats the newest burst at 25 fps while the camera is silent and switches to fresh frames when the camera reconnects. That keeps the RTSP stream, go2rtc and Ring Off alive. It is a near-live refreshed loop, not continuous 25 fps camera video; true continuous live would require a camera firmware change, which we do not do.

### Is it live or is it a recording?

It is near-live: the newest burst from the camera is replayed, and new bursts replace it when the camera reconnects (typically every 1 to 2 minutes). The distance from real time depends on how fast the camera reconnects. PTZ, talkback and settings still go to the live hub session.

### Which cameras are supported?

This fork is tuned and tested for the **Baseus Security X1 Pro Dual**. The upstream project targets other Baseus/XM/PPPP cameras, and single-lens cameras may work with `BASEUS_TRANSPORT=auto` or `cloud`, but we have not tested them. Dual-lens right-path support is specific to cameras that mux both lenses the same way.

### Can I watch in the official Baseus app and the bridge at the same time?

No, not reliably. The camera allows one P2P viewer. Close the Baseus app's live view while the bridge or Ring Off is streaming. The bridge shares its one session between both lens paths, stills, PTZ and talkback. Multiple RTSP clients can watch through MediaMTX at the same time.

### Does it drain the battery?

Streams start on demand when a client connects. The hub and publisher stay warm for 5 minutes after the last viewer leaves (`BASEUS_CLOSE_AFTER=300`) to make reopening fast. Lower `BASEUS_CLOSE_AFTER` (for example to 30) if you want less battery use, or set `BASEUS_ALWAYS_ON=1` only for mains-powered cameras. Low battery cameras may drop P2P logins or ignore settings until charged.

### Where do my credentials and data go?

`BASEUS_ACCOUNT`, `BASEUS_PASSWORD` and `BASEUS_CONTROL_TOKEN` stay in `.env` on your host (`chmod 600` is a good idea). The image reads `.env` read-only. The bridge logs in to the Baseus cloud the same way the app does and saves the account MQTT settings in a mode-600 file inside the container's tmpfs (`/run/baseus`). Video goes directly between the camera and the bridge over P2P after the cloud rendezvous; it is not uploaded to a third-party server. The local control HTTP API is protected by `BASEUS_CONTROL_TOKEN`.

### Do camera settings work without the Ring Off dashboard?

The bridge HTTP API covers PTZ, calibrate, tap-to-aim and push-to-talk. Camera property settings (night vision, spotlight, siren, volumes, detection, patrol, auto response, quick replies) are implemented in the Ring Off Baseus tab over the account MQTT broker. You can call the MQTT broker yourself using the protocol notes in `docs/PROTOCOL.md` and the Ring Off source, but the bridge does not expose settings over its local HTTP API.

### Does this work with Home Assistant, Frigate, Blue Iris, or VLC?

Yes. The bridge serves standard RTSP from MediaMTX on port 8554. The upstream Home Assistant add-on files are still in `addon/`, and the `docs/` folder has protocol notes. For Home Assistant, add two Generic Camera entries for an X1 Pro Dual (one for `<slug>`, one for `<slug>-right`) with the RTSP stream and still URLs if you want snapshots. Keep in mind most browsers need H.264; Home Assistant's stream component can transcode.

### Why are the still and control ports 8098 and 18097 instead of 8099?

The host in our test setup already had a service on 8099. We moved stills to 8098 and the control API to 18097 so they do not collide. Both are configurable in `.env`.

### Does the Ring Off main dashboard change?

No. The main Ring Off camera grid and its endpoints stay the same. The Baseus work is a separate **Baseus** tab in the top bar. Right-lens go2rtc streams are hidden from `/api/cameras`, so they do not appear as extra cards on the main grid. The dashboard keeps working if the Baseus bridge is stopped.

### How do I update the bridge?

```bash
git pull
docker compose up -d --build
```

Your `.env` and camera settings stay in place. If upstream or a patch changes, rebuild with `docker compose up -d --build`; the patched source in this repository is the tested version.

### Is this affiliated with Baseus?

No. This is an independent community project built by reverse-engineering the traffic from our own cameras and app, based on the MIT-licensed `pickeld/baseus-cam-bridge` project. Baseus and Baseus Security are trademarks of their owner. Use it only with cameras you own or are authorized to manage.

---

## Patches and upstream work

The full patched source is committed in this repository, so you can clone and run it directly. The `patches/` folder records how this fork was built from upstream `pickeld/baseus-cam-bridge` and open pull requests:

- **PR #5** by Airfox75: cloud-brokered PPCS and MQTT wake for cameras that never answer LAN discovery.
- **PR #6** by Airfox75: X1 Pro Dual left/right lens demux on one shared P2P session, and H.265 support.
- **PR #2** by saschaweiss: keep live view open with XM heartbeat and repair DRW packet order.

On top of those, this fork adds:

- Better wake and keep-alive behavior (official app `AppAction` wake envelope, clean video close, PPCS recovery, no auto reboot by default).
- `BASEUS_HOST_MAP` / candidate limit for stale cloud LAN IPs.
- Short-burst replay loop and disk cache, fresh-session reconnect, first-frame grace, async still decoding and low-latency publishing.
- Stale hub cleanup and account env-file watcher.
- Token-protected PTZ/talkback control API and per-hub control socket.
- Test updates; the bridge test suite passes in the image (92 tests at the time of publishing).

See [`patches/README.md`](patches/README.md) for the patch list and build order.

---

## Credits

- [pickeld/baseus-cam-bridge](https://github.com/pickeld/baseus-cam-bridge) — the upstream project, protocol work and MIT license.
- [Airfox75](https://github.com/Airfox75) — PR #5 and PR #6 for cloud PPCS and X1 Pro Dual dual-lens support.
- [saschaweiss](https://github.com/saschaweiss) — PR #2 for keep-alive and DRW packet repair.
- [Zwyft](https://github.com/Zwyft) — X1 Pro Dual reliability work, replay cache, controls and Ring Off integration.
- Everyone who shared captures, protocol notes and issue reports on the upstream repository.

---

## License

MIT — see [LICENSE](LICENSE). This fork keeps the upstream MIT license and copyright notice.
