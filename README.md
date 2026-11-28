# Blurams A22C Local RTSP Bridge (Proof of Concept)

> **Disclaimer:** Experimental proof of concept provided **AS IS** with no warranty. Not affiliated with or endorsed by Blurams.

Converts a Blurams A22C cloud WebSocket camera feed into a local **RTSP (`:8554`)**, **WebRTC (`:8889`)**, and **HLS (`:8888`)** stream on Windows 11 using Playwright, FFmpeg (Intel Quick Sync `h264_qsv` with `libx264` fallback), and MediaMTX.

## Requirements
- Windows 11 + Python 3.10+
- [FFmpeg](https://ffmpeg.org/) (`ffmpeg`, `ffprobe`, `ffplay` in `PATH`)
- [MediaMTX](https://github.com/bluenviron/mediamtx) installed at `C:\mediamtx\`

## Setup
```powershell
pip install -r requirements.txt
playwright install chromium