# Raspberry Pi setup

End-to-end install on a Raspberry Pi: OS, the matrix library, this app, and an
auto-start service. You can also use the helper script `deploy/install-pi.sh`
which automates most of steps 3–6.

> Works on any 40-pin Pi. **Pi 4 recommended**; Pi 3 B/B+ and Zero 2 W are fine
> for a single panel. Avoid the Pi 5 (RP1 GPIO is poorly supported by the matrix
> library). Commands below use `<user>` for your Linux username — substitute your
> own (the default is often `pi`).

## 1. Flash Raspberry Pi OS

Use Raspberry Pi Imager → **Raspberry Pi OS Lite (64-bit)** (no desktop needed).
In the Imager's settings (gear icon) set:
- hostname: `raspberrypi` (you'll reach the app at `http://raspberrypi.local:8000`)
- enable **SSH**, set a username/password
- configure your **Wi-Fi** (same network as the machine you'll browse from)

Boot the Pi, then from your PC:

```bash
ssh <user>@raspberrypi.local
```

## 2. System packages

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y git python3-venv python3-dev python3-pillow \
    build-essential libgraphicsmagick++-dev libwebp-dev cython3
```

## 3. Build the matrix driver (`rpi-rgb-led-matrix`)

This compiles hzeller's library and its Python bindings, which provide the
`rgbmatrix` module the app prefers on hardware.

```bash
cd ~
git clone https://github.com/hzeller/rpi-rgb-led-matrix.git

# Install with pip from the REPO ROOT (pyproject.toml lives at the root, NOT in
# bindings/python). The build compiles the C++ library + Cython bindings for you.
sudo apt install -y python3-dev python3-pip cython3
cd rpi-rgb-led-matrix
sudo python3 -m pip install . --break-system-packages
```

> Notes / gotchas (each of these produces a distinct error if you get it wrong):
> - Run `pip install .` from the **repo root** (`~/rpi-rgb-led-matrix`), not
>   `bindings/python` — the latter has no build file and gives
>   `Directory '.' is not installable. Neither 'setup.py' nor 'pyproject.toml' found`.
> - Old guides say `make build-python` — that target doesn't exist; you'd get
>   `No rule to make target 'build-python'`.
> - Use `sudo python3 -m pip …` (not `sudo pip …`); the bare `pip` wrapper often
>   isn't on root's PATH → `pip: command not found`.
> - `--break-system-packages` is required on Raspberry Pi OS Bookworm (PEP 668).
> - If the build fails on **Cython**, add `--no-build-isolation` so it uses the
>   system `cython3` you just installed.

Verify it installed — **from your home directory, not from `bindings/python`**
(that folder holds an uncompiled `rgbmatrix/` source dir that shadows the real
package and would raise `No module named 'rgbmatrix.core'`):

```bash
cd ~
python3 -c "import rgbmatrix; print('rgbmatrix OK')"
```

Quick hardware test (Ctrl-C to stop):

```bash
sudo ~/rpi-rgb-led-matrix/examples-api-use/demo -D0 \
  --led-rows=64 --led-cols=64 --led-gpio-mapping=adafruit-hat
```
If you see moving squares, the wiring is good.

## 4. Disable on-board sound (prevents glitching)

```bash
echo "blacklist snd_bcm2835" | sudo tee /etc/modprobe.d/blacklist-rgb-matrix.conf
sudo update-initramfs -u
```

## 5. Get this project onto the Pi

Copy it over (from your PC):

```bash
# from the project root on your PC
scp -r . <user>@raspberrypi.local:~/pixel-pusher
```
…or `git clone` it if you've pushed it to a repo.

> **Gotcha:** if you `scp -r .`, you also copy the Windows `node_modules` and
> `.venv`. Those are platform-specific and won't run on the Pi (e.g. you'll get
> `sh: 1: vite: Permission denied` when building the frontend). Delete them on
> the Pi before continuing, so they get rebuilt natively:
> ```bash
> rm -rf ~/pixel-pusher/frontend/node_modules ~/pixel-pusher/backend/.venv
> ```
> Better: copy with rsync excluding them —
> `rsync -av --exclude node_modules --exclude .venv --exclude data ./ <user>@raspberrypi.local:~/pixel-pusher/`

## 6. Python environment

```bash
cd ~/pixel-pusher/backend
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
# Note: the 'rgbmatrix' module from step 3 is installed system-wide; allow the
# venv to see it, OR create the venv with --system-site-packages:
#   python3 -m venv --system-site-packages .venv
```

> **Important:** the venv must be able to import `rgbmatrix`. The simplest path is
> to recreate the venv with `--system-site-packages` so it picks up the
> system-installed binding from step 3. The included `install-pi.sh` does this.

Create your config:

```bash
cp .env.example .env
nano .env   # set MATRIX_BACKEND=hardware, MATRIX_GPIO_SLOWDOWN=1 or 2, music creds
```

## 7. Build the frontend

The backend just needs `frontend/dist` to exist. If the Pi has a `git clone` of the
repo on `main`, GitHub has usually built it already:

```bash
cd ~/pixel-pusher && bash deploy/get-ui.sh
```

`install-pi.sh` and `update.sh` try this by themselves. If it says there is no
ready-made web app (a fork without GitHub Actions, another branch, your own edits),
there are two other ways:

**Option A — build on your PC and copy only `dist/` (avoids Node on the slow Pi):**

```bash
# on your PC
cd frontend && npm run build
scp -r dist <user>@raspberrypi.local:~/pixel-pusher/frontend/
```

**Option B — build on the Pi (Node 18+):**

```bash
# on the Pi
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs
cd ~/pixel-pusher/frontend
rm -rf node_modules       # in case a Windows node_modules was copied over
npm install               # installs the correct Linux binaries
npm run build             # produces frontend/dist, which the backend serves
```

> `sh: 1: vite: Permission denied` means a Windows `node_modules` was copied to
> the Pi. `rm -rf node_modules && npm install` fixes it.

## 8. First run (manual)

The matrix library needs root for GPIO timing:

```bash
cd ~/pixel-pusher/backend
sudo .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --loop asyncio
```

Open **http://raspberrypi.local:8000** from any machine on your network.

> `--loop asyncio` avoids a harmless-but-noisy `RuntimeError: Event loop stopped
> before Future completed` that `uvloop` throws on Ctrl-C under Python 3.13. It
> only affects shutdown, not operation.

## 9. Auto-start on boot (systemd)

Install the service so it runs headless and restarts on crash/boot:

```bash
sudo cp ~/pixel-pusher/deploy/pixel-pusher.service /etc/systemd/system/
# edit paths/user in the unit if your username/dir differ
sudo nano /etc/systemd/system/pixel-pusher.service
sudo systemctl daemon-reload
sudo systemctl enable --now pixel-pusher
sudo systemctl status pixel-pusher      # check it's running
journalctl -u pixel-pusher -f           # live logs
```

The panel doesn't wait for the wifi: it shows your scene as soon as the app has
started, and music, weather and notifications join in once the network is up. If you
installed before this was added, `update.sh` changes the service for you the *second*
time you run it. To do it now:

```bash
sudo sed -i -E '/^(After|Wants)=network-online\.target$/d' /etc/systemd/system/pixel-pusher.service && sudo systemctl daemon-reload
```

## 10. Updating to a newer version

When you've pushed new code, apply it on the Pi with the helper script:

```bash
ssh <user>@raspberrypi.local
cd ~/pixel-pusher
bash deploy/update.sh
```

`update.sh` does the whole update in order: `git pull`, update backend deps, get the
web app (ready-made from GitHub, else built here if `npm` is present), and `sudo systemctl restart pixel-pusher`. Watch
it come back up with:

```bash
journalctl -u pixel-pusher -f
```

> **The Pi pulls from git**, so first **commit and push** your changes from your PC
> (`git push`), and make sure the Pi is a `git clone` of that repo (not a one-off
> `scp` copy). Your secrets are safe — `backend/.env` and `backend/data/` are
> git-ignored, so an update never touches your config, uploaded media, or scenes.

**If there's no ready-made web app and no `npm` on the Pi**, `update.sh` keeps the old
one and tells you so. GitHub needs a minute or two after a push to `main`, so running
it again later is often enough. Otherwise build `dist/` on your PC and copy just that over each update:

```bash
# on your PC, after git pull
cd frontend && npm run build
scp -r dist <user>@raspberrypi.local:~/pixel-pusher/frontend/
ssh <user>@raspberrypi.local 'sudo systemctl restart pixel-pusher'
```

**If the Pi was copied over with `scp`/`rsync` (no git)**, either re-clone it as a
git repo, or push your changes and `rsync` the update over (excluding the
platform-specific and local dirs), then restart:

```bash
# on your PC
rsync -av --exclude node_modules --exclude .venv --exclude data \
  ./ <user>@raspberrypi.local:~/pixel-pusher/
ssh <user>@raspberrypi.local \
  'cd ~/pixel-pusher && backend/.venv/bin/pip install -q -r backend/requirements.txt && sudo systemctl restart pixel-pusher'
```

> Some updates change hardware/panel settings behaviour — those apply on the
> service restart that `update.sh` performs, so no extra step is needed.

## Tuning notes

- **`MATRIX_GPIO_SLOWDOWN`** depends on the Pi: Pi 3 usually wants **1–2**, Pi 4
  wants **3–4**. Raise it if the image flickers or shows side-lines.
- **`MATRIX_PANEL_TYPE=FM6126A`** — many 64×64 panels use FM6126A chips and show
  garbled/red/half-lit output until you set this. If your panel looks wrong, try it.
- If you did the GPIO4↔GPIO18 solder mod, set
  `MATRIX_HARDWARE_MAPPING=adafruit-hat-pwm` for less flicker.
- Lower `MATRIX_BRIGHTNESS` if the panel draws more current than your PSU likes.
- **A CPU core just for the panel** makes for smoother output — worth it on any Pi with
  four cores, more so at higher panel counts. Run this and reboot (`--undo` puts back
  what was there):

  ```bash
  bash ~/pixel-pusher/deploy/tune-pi.sh
  ```

A solid **white turning reddish** with uneven brightness means the panel isn't
getting enough clean current — that's a power/wiring issue, not software. See
[HARDWARE.md](HARDWARE.md).

## How fast is my Pi?

This times drawing on your Pi, with and without the editor open. It takes about a
minute, needs no panel, and doesn't touch your library or scenes. Stop the service
first so the two don't compete:

```bash
sudo systemctl stop pixel-pusher
cd ~/pixel-pusher/backend && .venv/bin/python -m app.bench
sudo systemctl start pixel-pusher
```

## Trying the engine

The [engine](../native/engine/README.md) is a separate small program that drives the panel
instead of the app. Worlds and sprites move at up to 60 pictures a second instead of 30, also
while the app is busy, and they live on while the app restarts. After a power cut the last
scene is back before the app is. It needs a Pi 2 or newer.

> It has passed its tests on a pretend panel but hasn't run on a real one yet.

```bash
cd ~/pixel-pusher && bash deploy/use-engine.sh
```

The panel goes dark for a moment. If the engine can't use it, the script switches back by
itself. The tooltip of the CPU badge in the web app shows the panel's refresh rate. To go back:

```bash
cd ~/pixel-pusher && bash deploy/use-engine.sh --undo
```

- The ready-made engine comes from GitHub, which builds it for `main`. On another branch, the
  script builds it on the Pi if [Rust](https://rustup.rs) is installed.
- `update.sh` keeps the engine up to date.
- `app.bench` (above) measures the engine too, once the script has put it there.
- What the engine has to say: `journalctl -u pixel-engine -f`

## Fixing flicker (a proven recipe)

If colours are correct but you see a faint line flicker, it's a **refresh-rate**
problem — you want the panel refreshing above ~120 Hz. Check the live rate:

```bash
sudo ~/rpi-rgb-led-matrix/examples-api-use/demo -D0 --led-rows=64 --led-cols=64 \
  --led-gpio-mapping=adafruit-hat --led-panel-type=FM6126A --led-show-refresh
```

Work through these (most were discovered the hard way on a Pi 3 + Adafruit HAT):

1. **Blacklist on-board sound** (it shares hardware with the matrix and causes
   flicker): `lsmod | grep snd_bcm2835` should print nothing — see step 4 above.
2. **Give the panel its own core**: `bash deploy/tune-pi.sh`, then reboot. Stabilises the
   low end of the refresh. (It does what `isolcpus=3` did, and also keeps the kernel's
   own chores off that core.)
3. **`MATRIX_PWM_LSB_NANOSECONDS`** is usually the real fix. Lower it (e.g. **100**)
   to raise the refresh rate. Too low causes **ghosting** (trails, blacks not fully
   off) — back off if you see that. This one knob took a Pi 3 from ~98 Hz to ~125 Hz.
4. Note: reducing **colour depth** (`MATRIX_PWM_BITS`) and **GPIO slowdown** often
   do *not* help refresh much — test with `--led-pwm-lsb-nanoseconds` /
   `--led-pwm-bits` on the demo before committing to a setting. Keep 11-bit if
   lowering it doesn't buy refresh.
5. **Dither the darkest tones** (`MATRIX_PWM_DITHER_BITS`, 1 or 2) raises the refresh rate
   by showing the dimmest steps only some of the time. It can look slightly darker.
6. **Data and clock slowdown** (`MATRIX_SLOWDOWN_DATA`, `MATRIX_SLOWDOWN_CLOCK`) split GPIO
   slowdown in two, because panels often need the wait in only one of the two places.
   Set both to your GPIO slowdown, then lower them one at a time until the picture
   glitches, and go back one. They need a recent matrix library; Settings tells you if
   yours is too old.
7. The definitive hardware fix: the **GPIO4↔GPIO18 solder mod** +
   `MATRIX_HARDWARE_MAPPING=adafruit-hat-pwm` (hardware PWM for output-enable).

All of `MATRIX_PWM_BITS`, `MATRIX_PWM_LSB_NANOSECONDS`, `MATRIX_LIMIT_REFRESH_RATE_HZ`,
`MATRIX_PWM_DITHER_BITS`, the three slowdowns, and orientation/geometry are editable from **Settings →
Panel** in the web UI (a restart applies the hardware ones).

## Music setup quick-reference

- **Last.fm (covers YouTube Music):** create an API key at
  <https://www.last.fm/api/account/create>, set `LASTFM_API_KEY` + `LASTFM_USER`.
  Make sure your players scrobble (YouTube Music: use a scrobbler browser
  extension; VLC: the "audioscrobbler" plugin; phones: Last.fm app / Pano Scrobbler).
- **Plex:** set `PLEX_BASE_URL` (e.g. `http://192.168.1.50:32400`) and `PLEX_TOKEN`.
- **VLC:** enable VLC's Web interface and set `VLC_BASE_URL` + `VLC_PASSWORD`.

Then pick the source and hit **Start syncing** in the web UI.

## Screen mirror & secure context (HTTPS)

The **Screen mirror** feature captures your PC's screen in the browser and streams
panel-sized frames to the Pi. Browsers only allow screen capture in a **secure
context** (HTTPS or localhost), so it's **blocked over plain
`http://raspberrypi.local:8000`**. Two ways to use it:

**Easiest — run the web UI on your PC** (localhost is a secure context), pointed at
the Pi. The dev server proxies the stream WebSocket to the Pi:

```bash
cd frontend
# macOS/Linux:
VITE_API_TARGET=http://raspberrypi.local:8000 npm run dev
# Windows PowerShell:
$env:VITE_API_TARGET="http://raspberrypi.local:8000"; npm run dev
```
Open the Vite URL, click **Share screen** — frames stream to the real panel.

**Production — serve the app over HTTPS on the Pi** with a self-signed cert:

```bash
cd ~/pixel-pusher/backend
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
  -keyout key.pem -out cert.pem -subj "/CN=raspberrypi.local"
```
Add to the systemd unit's `ExecStart`: `--ssl-keyfile key.pem --ssl-certfile cert.pem`,
restart, then open **https://raspberrypi.local:8000** and accept the self-signed
warning once. Everything (including screen mirror) then works over HTTPS.
