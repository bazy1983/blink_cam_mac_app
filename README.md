# Blink Desktop

A native macOS window for Blink cameras, built on the unofficial
[blinkpy](https://github.com/fronzbot/blinkpy) library.

Open **Blink Desktop** from `~/Applications` (Launchpad and Spotlight find it too).

- `./build_app.sh` rebuilds the app and reinstalls it into `~/Applications`.
  Run it after changing the code. The build lives in `dist/` (scratch files in `build/`).
- `./make_dmg.sh` also builds a drag-to-install disk image,
  `dist/Blink-Desktop-<version>-arm64.dmg`, for installing on other Macs.
  It runs only on Apple Silicon Macs (M1 or newer) with macOS 11 or later.
  The app isn't notarized by Apple, so the first time it opens on another Mac,
  macOS blocks it. To allow it, open System Settings → Privacy & Security, scroll down
  and click **Open Anyway**, then confirm. Each Mac signs in to Blink separately.
- `./run.sh` runs it straight from source, which is handy while developing.
- The packaged app logs to `~/Library/Logs/BlinkDesktop/blink-desktop.log`
  (reset on each launch).
- `packaging/` holds the PyInstaller spec and the icon (`make_icon.py` redraws it).

Features: sign in with 2FA, a camera grid with status, live view, new snapshots,
per-camera motion detection toggles, arming and disarming each system,
and browsing, playing and saving recent clips.

- `app.py` opens the window and starts the backend on a random localhost port.
- `backend.py` wraps blinkpy as a small HTTP API that requires a per-launch token.
- `static/` holds the UI. Live video plays through the vendored `mpegts.js`.

The login and refresh tokens are stored in the macOS Keychain
(service `BlinkDesktop`). The app is ad-hoc signed, so each rebuild is a new program
to macOS and can't change the previous build's Keychain item. When that happens the
app moves the login to a new item it owns. The name of the current item is kept in
`~/Library/Application Support/BlinkDesktop/keychain-item`. Downloaded clips are cached in
`~/Library/Caches/BlinkDesktop`, and signing out clears them.
