import argparse
import base64
import os
import subprocess
import time
from playwright.sync_api import sync_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SESSION_DIR = os.path.join(BASE_DIR, "pw_session")

BLURAMS_URL = "https://client.blurams.com/login"
MEDIAMTX_RTSP_PUSH = "rtsp://127.0.0.1:8554/a22c"

TARGET_FPS = 15
STALL_TIMEOUT_SEC = 30  # Reload page if no chunks arrive for this long

# Runs in every frame (including h5player iframe) before page scripts load.
# Masks webdriver and taps Web Audio API output in case Blurams decodes audio via WASM/AudioContext.
INIT_HOOK_JS = """
(() => {
    Object.defineProperty(navigator, 'webdriver', {
        get: () => undefined
    });

    try {
        const origConnect = AudioNode.prototype.connect;
        AudioNode.prototype.connect = function(dest, ...args) {
            try {
                if (this.context && dest === this.context.destination) {
                    if (!this.context.__bridgeDest) {
                        this.context.__bridgeDest = this.context.createMediaStreamDestination();
                        window.__bridgeAudioStream = this.context.__bridgeDest.stream;
                    }
                    origConnect.call(this, this.context.__bridgeDest);
                }
            } catch (e) {}
            return origConnect.call(this, dest, ...args);
        };
    } catch (e) {}
})();
"""

AUTO_CLICK_JS = """
(cameraName) => {
    if (window.location.href.toLowerCase().includes('/login')) {
        return 'on_login_page';
    }

    const playerFrame = document.querySelector('iframe[src*="h5player"], iframe[src*="player"]');
    if (playerFrame) {
        return 'player_loading';
    }

    function isVisible(el) {
        if (!el) return false;
        const r = el.getBoundingClientRect();
        return r.width > 20 && r.height > 20;
    }

    if (cameraName) {
        const needle = cameraName.toLowerCase();
        const nodes = Array.from(document.querySelectorAll('div, span, p, h1, h2, h3, h4, button, a'));
        const match = nodes.find(el => {
            if (!isVisible(el)) return false;
            const txt = (el.innerText || '').trim().toLowerCase();
            return txt === needle || (txt.includes(needle) && txt.length < 60);
        });
        if (match) {
            const card = match.closest('[class*="card"], [class*="device"], [class*="camera"], [class*="item"]') || match;
            card.click();
            return 'clicked_name:' + cameraName;
        }
    }

    const selectors = [
        '[class*="play-btn"]',
        '[class*="playIcon"]',
        '[class*="play-icon"]',
        '[class*="device-card"]',
        '[class*="camera-card"]',
        '[class*="device-item"]',
        '[class*="camera-item"]'
    ];
    for (const sel of selectors) {
        const el = Array.from(document.querySelectorAll(sel)).find(isVisible);
        if (el) {
            el.click();
            return 'clicked_selector:' + sel;
        }
    }

    const imgs = Array.from(document.querySelectorAll('img')).filter(el => {
        const r = el.getBoundingClientRect();
        return r.width >= 160 && r.height >= 90;
    }).sort((a, b) => {
        const ra = a.getBoundingClientRect();
        const rb = b.getBoundingClientRect();
        return (rb.width * rb.height) - (ra.width * ra.height);
    });

    if (imgs.length) {
        imgs[0].click();
        return 'clicked_largest_img';
    }

    return 'not_found';
}
"""

CAPTURE_JS = """
(wantAudio) => {
    if (window.__rtspBridgeRunning) return 'already_running';

    function findMedia(root, found = []) {
        for (const el of root.querySelectorAll('*')) {
            const tag = el.tagName.toLowerCase();
            if (tag === 'video' || tag === 'canvas') found.push(el);
            if (el.shadowRoot) findMedia(el.shadowRoot, found);
        }
        return found;
    }

    const candidates = findMedia(document).filter(el => {
        const r = el.getBoundingClientRect();
        return r.width > 100 && r.height > 80;
    });

    if (!candidates.length) return 'waiting';

    const target = candidates.sort((a, b) => {
        const ra = a.getBoundingClientRect();
        const rb = b.getBoundingClientRect();
        return (rb.width * rb.height) - (ra.width * ra.height);
    })[0];

    if (typeof window.sendVideoChunk !== 'function') {
        return 'error: window.sendVideoChunk is not exposed in this frame';
    }

    // Unmute media elements and try clicking a mute toggle inside the player frame
    if (wantAudio) {
        for (const m of document.querySelectorAll('video, audio')) {
            try {
                m.muted = false;
                m.volume = 1.0;
            } catch (e) {}
        }
        const muteBtn = document.querySelector(
            '[class*="mute" i], [class*="sound-off" i], [class*="audio-off" i], [title*="unmute" i], [aria-label*="unmute" i]'
        );
        if (muteBtn && !window.__triedUnmuteClick) {
            window.__triedUnmuteClick = true;
            try { muteBtn.click(); } catch (e) {}
        }
    }

    let rawStream;
    try {
        rawStream = target.captureStream ? target.captureStream(15) : target.mozCaptureStream(15);
    } catch (e) {
        return 'error: captureStream failed - ' + e.message;
    }

    const videoTracks = rawStream.getVideoTracks();
    if (!videoTracks.length) {
        return 'error: captureStream returned 0 video tracks';
    }

    let audioTracks = [];
    if (wantAudio) {
        audioTracks = rawStream.getAudioTracks();

        // Fallback 1: Web Audio API AudioContext tap
        if (!audioTracks.length && window.__bridgeAudioStream) {
            audioTracks = window.__bridgeAudioStream.getAudioTracks();
        }

        // Fallback 2: Separate <audio> or <video> element in the same frame
        if (!audioTracks.length) {
            for (const el of document.querySelectorAll('audio, video')) {
                if (el === target) continue;
                try {
                    const s = el.captureStream ? el.captureStream() : null;
                    if (s && s.getAudioTracks().length) {
                        audioTracks = s.getAudioTracks();
                        break;
                    }
                } catch (e) {}
            }
        }
    }

    const combinedStream = new MediaStream([...videoTracks, ...audioTracks]);

    let mime = 'video/webm';
    if (wantAudio && audioTracks.length && MediaRecorder.isTypeSupported('video/webm;codecs=vp8,opus')) {
        mime = 'video/webm;codecs=vp8,opus';
    } else if (MediaRecorder.isTypeSupported('video/webm;codecs=vp8')) {
        mime = 'video/webm;codecs=vp8';
    }

    const recorder = new MediaRecorder(combinedStream, {
        mimeType: mime,
        videoBitsPerSecond: 1500000,
        ...(wantAudio && audioTracks.length ? { audioBitsPerSecond: 64000 } : {})
    });

    recorder.onerror = (err) => {
        console.error('[RECORDER ERROR]', err.error ? err.error.message : err);
    };

    recorder.ondataavailable = async (e) => {
        if (e.data && e.data.size > 0) {
            const buf = await e.data.arrayBuffer();
            const bytes = new Uint8Array(buf);
            let binary = '';
            const chunk = 0x8000;
            for (let i = 0; i < bytes.length; i += chunk) {
                binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
            }
            window.sendVideoChunk(btoa(binary));
        }
    };

    recorder.start(250);
    window.__rtspBridgeRunning = true;
    const rect = target.getBoundingClientRect();
    return (
        'started:' + target.tagName.toLowerCase() +
        ':' + mime +
        ':' + Math.round(rect.width) + 'x' + Math.round(rect.height) +
        ':audio_tracks=' + audioTracks.length
    );
}
"""


def has_qsv_encoder() -> bool:
    """Check if the installed FFmpeg build supports Intel Quick Sync (h264_qsv)."""
    try:
        out = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-encoders"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return "h264_qsv" in out
    except Exception:
        return False


def start_ffmpeg_stdin(use_qsv: bool, enable_audio: bool, use_opus: bool) -> subprocess.Popen:
    """Read WebM chunks from stdin and push H.264 (+ optional audio) RTSP to MediaMTX."""
    cmd = [
        "ffmpeg",
        "-loglevel", "warning",
        "-fflags", "nobuffer",
        "-flags", "low_delay",
    ]

    if enable_audio:
        cmd += ["-analyzeduration", "2000000", "-probesize", "1000000"]

    cmd += ["-i", "pipe:0", "-map", "0:v:0"]

    if enable_audio:
        cmd += ["-map", "0:a?"]

    if use_qsv:
        cmd += [
            "-vf", f"fps={TARGET_FPS},format=nv12",
            "-r", str(TARGET_FPS),
            "-c:v", "h264_qsv",
            "-preset", "veryfast",
            "-look_ahead", "0",
            "-b:v", "1500k",
            "-maxrate", "2000k",
            "-bufsize", "2000k",
            "-g", str(TARGET_FPS * 2),
        ]
        enc_label = "FFMPEG-QSV"
    else:
        cmd += [
            "-vf", f"fps={TARGET_FPS},format=yuv420p",
            "-r", str(TARGET_FPS),
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-tune", "zerolatency",
            "-b:v", "1500k",
            "-maxrate", "2000k",
            "-bufsize", "2000k",
            "-g", str(TARGET_FPS * 2),
        ]
        enc_label = "FFMPEG-CPU"

    if enable_audio:
        if use_opus:
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "64k", "-ar", "44100", "-ac", "1"]
    else:
        cmd += ["-an"]

    cmd += [
        "-f", "rtsp",
        "-rtsp_transport", "tcp",
        MEDIAMTX_RTSP_PUSH,
    ]

    print(f"\n[{enc_label}] Pushing live feed to {MEDIAMTX_RTSP_PUSH} ...")
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def stop_ffmpeg(proc: subprocess.Popen | None):
    if not proc:
        return
    try:
        if proc.stdin:
            proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_bridge(headless: bool, enable_audio: bool, use_opus: bool, force_cpu: bool, camera_name: str):
    use_qsv = (not force_cpu) and has_qsv_encoder()
    audio_mode = f"ON ({'Opus' if use_opus else 'AAC'})" if enable_audio else "OFF"
    print(
        f"[INIT] Encoder: {'Intel Quick Sync (h264_qsv)' if use_qsv else 'Software (libx264)'} "
        f"| Audio: {audio_mode} "
        f"| Headless: {headless} "
        f"| Auto-Click Target: '{camera_name or 'First Camera'}'"
    )

    ffmpeg_proc = None
    chunk_count = 0
    total_kb = 0.0
    last_chunk_time = 0.0
    needs_restart = False

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=SESSION_DIR,
            headless=headless,
            ignore_default_args=["--enable-automation"],
            args=[
                "--disable-blink-features=AutomationControlled",
                "--autoplay-policy=no-user-gesture-required",
            ],
            viewport={"width": 1280, "height": 800},
        )

        context.add_init_script(INIT_HOOK_JS)

        def send_video_chunk(b64_data: str):
            nonlocal ffmpeg_proc, chunk_count, total_kb, last_chunk_time, needs_restart
            if needs_restart:
                return

            raw = base64.b64decode(b64_data)
            chunk_count += 1
            total_kb += len(raw) / 1024.0
            last_chunk_time = time.time()

            if chunk_count == 1:
                print(f"[STREAM] First media chunk received ({len(raw)} bytes)!")
            elif chunk_count % 40 == 0:
                print(f"[STATS] {chunk_count} chunks pushed ({total_kb / 1024.0:.1f} MB total)")

            if ffmpeg_proc is None:
                ffmpeg_proc = start_ffmpeg_stdin(use_qsv, enable_audio, use_opus)

            if ffmpeg_proc.poll() is None and ffmpeg_proc.stdin:
                try:
                    ffmpeg_proc.stdin.write(raw)
                    ffmpeg_proc.stdin.flush()
                except BrokenPipeError:
                    print("[FFMPEG] Pipe closed unexpectedly. Triggering recovery...")
                    needs_restart = True
            else:
                print(f"[FFMPEG] Exited with code {ffmpeg_proc.returncode}. Triggering recovery...")
                needs_restart = True

        context.expose_function("sendVideoChunk", send_video_chunk)

        page = context.pages[0] if context.pages else context.new_page()
        page.on(
            "console",
            lambda msg: print(f"[BROWSER {msg.type.upper()}] {msg.text}")
            if "[RECORDER ERROR]" in msg.text
            else None,
        )

        print(f"[1/2] Opening {BLURAMS_URL} ...")
        page.goto(BLURAMS_URL, wait_until="domcontentloaded")
        print("[2/2] Waiting for dashboard & auto-opening camera... (Ctrl+C to stop)")

        started = False
        ticks = 0
        last_click_time = 0.0
        login_warned = False

        try:
            while True:
                if not context.pages:
                    break

                if started and (needs_restart or (last_chunk_time > 0 and time.time() - last_chunk_time > STALL_TIMEOUT_SEC)):
                    reason = "FFmpeg dropped" if needs_restart else f"no chunks for {STALL_TIMEOUT_SEC}s"
                    print(f"[WATCHDOG] Recovery triggered ({reason}). Resetting FFmpeg and reloading page...")
                    stop_ffmpeg(ffmpeg_proc)
                    ffmpeg_proc = None
                    chunk_count = 0
                    last_chunk_time = 0.0
                    started = False
                    needs_restart = False
                    last_click_time = 0.0
                    try:
                        context.pages[0].reload(wait_until="domcontentloaded")
                    except Exception:
                        break
                    continue

                if not started:
                    now = time.time()
                    if now - last_click_time >= 5.0:
                        last_click_time = now
                        try:
                            click_result = context.pages[0].evaluate(AUTO_CLICK_JS, camera_name)
                            if click_result.startswith("clicked_"):
                                print(f"[AUTO-CLICK] Triggered camera open ({click_result})")
                            elif click_result == "on_login_page" and headless and not login_warned:
                                print("[AUTH] Session expired in headless mode! Re-run once without --headless to log in.")
                                login_warned = True
                        except Exception:
                            pass

                    for active_page in context.pages:
                        if active_page.is_closed():
                            continue
                        for frame in active_page.frames:
                            try:
                                status = frame.evaluate(CAPTURE_JS, enable_audio)
                                if status.startswith("started:"):
                                    print(f"[BRIDGE ACTIVE] {status}")
                                    started = True
                                    last_chunk_time = time.time()
                                    break
                                elif status.startswith("error:"):
                                    print(f"[CAPTURE ERROR] {status}")
                            except Exception:
                                pass
                        if started:
                            break

                    ticks += 1
                    if not started and ticks % 20 == 0:
                        frame_count = sum(len(pg.frames) for pg in context.pages if not pg.is_closed())
                        print(f"[WAITING] Checked {frame_count} frame(s) across {len(context.pages)} tab(s)...")

                try:
                    context.pages[0].wait_for_timeout(500)
                except Exception:
                    break

        except KeyboardInterrupt:
            print("\nShutting down...")
        finally:
            stop_ffmpeg(ffmpeg_proc)
            try:
                context.close()
            except Exception:
                pass
            print("[DONE] Bridge stopped cleanly.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Blurams A22C Playwright -> FFmpeg -> MediaMTX RTSP Bridge")
    parser.add_argument("--headless", action="store_true", help="Run Chromium in headless mode (after logging in once)")
    parser.add_argument("--audio", action="store_true", help="Include AAC audio in the RTSP stream (best for tinyCam PRO, VLC, ffplay, HLS)")
    parser.add_argument("--opus", action="store_true", help="Pass through Opus audio instead of AAC (use with --audio for WebRTC browser/:8889 sound)")
    parser.add_argument("--cpu", action="store_true", help="Force libx264 software encoding instead of Intel Quick Sync")
    parser.add_argument("--camera", default="A22C", help="Camera name to auto-click on the Blurams dashboard (default: A22C)")
    args = parser.parse_args()

    run_bridge(
        headless=args.headless,
        enable_audio=args.audio,
        use_opus=args.opus,
        force_cpu=args.cpu,
        camera_name=args.camera,
    )
