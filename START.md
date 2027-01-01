# Start HoopCut

This is the local basketball highlight editor in `~/git/drjackchan/hoopcut`.

## Start it

1. Open Terminal.
2. Run:

```bash
cd ~/git/drjackchan/hoopcut
./start.sh
```

3. The browser opens [http://127.0.0.1:5173](http://127.0.0.1:5173).
4. Leave the Terminal window open while you use HoopCut. Press `Ctrl+C` in that window to stop it.

If HoopCut is already running, `./start.sh` just opens the page again.

## After a game

1. Open the workbench and upload the game video. Files up to 20 GB are accepted.
2. Wait for the highlight reel.
3. Open **Effects** if you want a glowing ball trail, a MAKE caption, a running make count, and a stats card.
4. Open **Vertical** if you want a 9:16 video whose frame follows the ball sideways.

The processing service listens on port 5001, because port 5000 is often taken by macOS. Logs are in `.hoopcut/studio.log` and `.hoopcut/vite.log`.

## If it does not start

- FFmpeg must be installed: `ffmpeg -version`
- The Python environment must exist at `.venv`
- Node.js must be installed: `npm -version`

The longer install notes are in [README.md](README.md).
