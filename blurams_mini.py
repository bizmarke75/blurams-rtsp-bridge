import ctypes
import json
import os
import time
import webview

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STORAGE_DIR = os.path.join(BASE_DIR, "blurams_session")
CONFIG_PATH = os.path.join(BASE_DIR, "blurams_config.json")
WINDOW_TITLE = "Blurams A22C"

SIZE_PRESETS = [
    ("S", 320, 200),
    ("M", 640, 400),
    ("L", 960, 600),
]

OPACITY_PRESETS = [
    ("100%", 255),
    ("80%", 204),
    ("60%", 153),
]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def load_config():
    defaults = {"x": 80, "y": 80, "size_idx": 0, "on_top": True}
    if not os.path.exists(CONFIG_PATH):
        return defaults
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        defaults.update(data)
    except Exception:
        pass
    return defaults


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


class WindowApi:
    def __init__(self, cfg):
        self._window = None
        self._cfg = cfg
        self._size_idx = cfg.get("size_idx", 0) % len(SIZE_PRESETS)
        self._opacity_idx = 0
        self._on_top = cfg.get("on_top", True)

    def set_window(self, window):
        self._window = window

    def get_initial_state(self):
        return {
            "size_label": SIZE_PRESETS[self._size_idx][0],
            "opacity_label": OPACITY_PRESETS[self._opacity_idx][0],
            "on_top": self._on_top,
        }

    def close(self):
        if self._window:
            self._cfg["x"] = self._window.x
            self._cfg["y"] = self._window.y
            self._cfg["size_idx"] = self._size_idx
            self._cfg["on_top"] = self._on_top
            save_config(self._cfg)
            self._window.destroy()

    def cycle_size(self):
        if not self._window:
            return SIZE_PRESETS[self._size_idx][0]
        self._size_idx = (self._size_idx + 1) % len(SIZE_PRESETS)
        label, w, h = SIZE_PRESETS[self._size_idx]
        self._window.resize(w, h)
        self._cfg["size_idx"] = self._size_idx
        save_config(self._cfg)
        return label

    def toggle_pin(self):
        if not self._window:
            return self._on_top
        self._on_top = not self._on_top
        self._window.on_top = self._on_top
        self._cfg["on_top"] = self._on_top
        save_config(self._cfg)
        return self._on_top

    def cycle_opacity(self):
        self._opacity_idx = (self._opacity_idx + 1) % len(OPACITY_PRESETS)
        label, alpha = OPACITY_PRESETS[self._opacity_idx]
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.FindWindowW(None, WINDOW_TITLE)
            if hwnd:
                GWL_EXSTYLE = -20
                WS_EX_LAYERED = 0x00080000
                LWA_ALPHA = 0x00000002
                style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
                user32.SetLayeredWindowAttributes(hwnd, 0, alpha, LWA_ALPHA)
        except Exception:
            pass
        return label

    def start_drag(self):
        if not self._window:
            return
        user32 = ctypes.windll.user32
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        start_cx, start_cy = pt.x, pt.y
        start_wx, start_wy = self._window.x, self._window.y
        last_cx, last_cy = start_cx, start_cy

        while user32.GetAsyncKeyState(0x01) & 0x8000:
            user32.GetCursorPos(ctypes.byref(pt))
            if pt.x != last_cx or pt.y != last_cy:
                new_x = start_wx + (pt.x - start_cx)
                new_y = start_wy + (pt.y - start_cy)
                self._window.move(new_x, new_y)
                last_cx, last_cy = pt.x, pt.y
            time.sleep(0.008)

        self._cfg["x"] = self._window.x
        self._cfg["y"] = self._window.y
        save_config(self._cfg)


MINI_JS = """
(function() {
    if (window.__bluramsMiniInstalled) return;
    window.__bluramsMiniInstalled = true;

    let miniActive = false;
    let pickMode = false;
    let muted = false;

    const style = document.createElement('style');
    style.id = 'blurams-mini-style';
    style.textContent = `
        #blurams-bar {
            position: fixed !important;
            top: 5px !important;
            right: 5px !important;
            z-index: 2147483647 !important;
            display: flex !important;
            gap: 3px !important;
            opacity: 0.25 !important;
            transition: opacity 0.15s ease !important;
        }
        #blurams-bar:hover, body.pick-active #blurams-bar { opacity: 1 !important; }

        #blurams-bar button, #blurams-drag {
            background: rgba(15, 15, 15, 0.85) !important;
            color: #fff !important;
            border: 1px solid #555 !important;
            border-radius: 4px !important;
            padding: 2px 6px !important;
            font: bold 11px/1.4 sans-serif !important;
            user-select: none !important;
        }
        #blurams-drag { cursor: grab !important; }
        #blurams-drag:active { cursor: grabbing !important; }
        #blurams-bar button { cursor: pointer !important; }
        #blurams-bar button:hover { background: #333 !important; border-color: #888 !important; }
        #blurams-bar button.active-btn { background: #1e6f50 !important; border-color: #2ecc71 !important; }
        #blurams-close:hover { background: #c0392b !important; border-color: #e74c3c !important; }

        body.pick-active * { cursor: crosshair !important; }

        body.mini-mode { overflow: hidden !important; background: #000 !important; }
        body.mini-mode * { visibility: hidden !important; }
        body.mini-mode #blurams-bar, body.mini-mode #blurams-bar * { visibility: visible !important; }

        body.mini-mode .mini-ancestor {
            visibility: visible !important;
            transform: none !important;
            filter: none !important;
            perspective: none !important;
            contain: none !important;
            overflow: visible !important;
        }
        body.mini-mode .mini-target {
            visibility: visible !important;
            position: fixed !important;
            top: 0 !important;
            left: 0 !important;
            width: 100vw !important;
            height: 100vh !important;
            max-width: none !important;
            max-height: none !important;
            object-fit: contain !important;
            border: none !important;
            z-index: 2147483646 !important;
            background: #000 !important;
        }
    `;
    document.head.appendChild(style);

    const bar = document.createElement('div');
    bar.id = 'blurams-bar';

    const drag = document.createElement('div');
    drag.id = 'blurams-drag';
    drag.title = 'Hold and drag to move window';
    drag.textContent = '⋮⋮';
    drag.addEventListener('mousedown', (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.start_drag();
        }
    });

    const sizeBtn = document.createElement('button');
    sizeBtn.textContent = 'S';
    sizeBtn.title = 'Cycle size (S / M / L)';
    sizeBtn.addEventListener('click', () => {
        window.pywebview?.api?.cycle_size().then((lbl) => { if (lbl) sizeBtn.textContent = lbl; });
    });

    const pinBtn = document.createElement('button');
    pinBtn.textContent = '📌';
    pinBtn.title = 'Toggle Always-on-Top';
    pinBtn.classList.add('active-btn');
    pinBtn.addEventListener('click', () => {
        window.pywebview?.api?.toggle_pin().then((pinned) => {
            pinBtn.classList.toggle('active-btn', !!pinned);
        });
    });

    const opBtn = document.createElement('button');
    opBtn.textContent = '100%';
    opBtn.title = 'Cycle window opacity';
    opBtn.addEventListener('click', () => {
        window.pywebview?.api?.cycle_opacity().then((lbl) => { if (lbl) opBtn.textContent = lbl; });
    });

    const muteBtn = document.createElement('button');
    muteBtn.textContent = '🔊';
    muteBtn.title = 'Mute / Unmute audio';
    muteBtn.addEventListener('click', () => {
        muted = !muted;
        document.querySelectorAll('video, audio').forEach(el => { el.muted = muted; });
        muteBtn.textContent = muted ? '🔇' : '🔊';
    });

    const reloadBtn = document.createElement('button');
    reloadBtn.textContent = '↻';
    reloadBtn.title = 'Reload stream';
    reloadBtn.addEventListener('click', () => location.reload());

    const pickBtn = document.createElement('button');
    pickBtn.textContent = 'PICK';
    pickBtn.title = 'Click this, then click directly on the video to isolate it';

    const miniBtn = document.createElement('button');
    miniBtn.textContent = 'MINI';
    miniBtn.title = 'Toggle Video-Only Mini Mode (Ctrl+M)';

    const closeBtn = document.createElement('button');
    closeBtn.id = 'blurams-close';
    closeBtn.textContent = '×';
    closeBtn.title = 'Close';
    closeBtn.addEventListener('click', () => window.pywebview?.api?.close());

    [drag, sizeBtn, pinBtn, opBtn, muteBtn, reloadBtn, pickBtn, miniBtn, closeBtn].forEach(el => bar.appendChild(el));
    document.body.appendChild(bar);

    // Sync initial button labels with Python state
    setTimeout(() => {
        window.pywebview?.api?.get_initial_state().then((st) => {
            if (!st) return;
            sizeBtn.textContent = st.size_label;
            opBtn.textContent = st.opacity_label;
            pinBtn.classList.toggle('active-btn', !!st.on_top);
        });
    }, 300);

    function collectMedia(root, found = []) {
        const nodes = root.querySelectorAll('*');
        for (const el of nodes) {
            const tag = el.tagName.toLowerCase();
            if (tag === 'video' || tag === 'canvas') found.push(el);
            if (el.shadowRoot) collectMedia(el.shadowRoot, found);
        }
        return found;
    }

    function pickLargest(elements) {
        const visible = elements.filter(el => {
            const r = el.getBoundingClientRect();
            return r.width > 50 && r.height > 50;
        });
        if (!visible.length) return null;
        return visible.sort((a, b) => {
            const ra = a.getBoundingClientRect();
            const rb = b.getBoundingClientRect();
            return (rb.width * rb.height) - (ra.width * ra.height);
        })[0];
    }

    function findPlayerTarget() {
        const media = collectMedia(document);
        let best = pickLargest(media);
        if (best) {
            let root = best.getRootNode();
            while (root && root.host) {
                best = root.host;
                root = best.getRootNode();
            }
            return best;
        }
        return pickLargest(Array.from(document.querySelectorAll('iframe')));
    }

    function applyMiniTarget(target) {
        document.querySelectorAll('.mini-target').forEach(el => el.classList.remove('mini-target'));
        document.querySelectorAll('.mini-ancestor').forEach(el => el.classList.remove('mini-ancestor'));
        target.classList.add('mini-target');
        let p = target.parentElement;
        while (p && p !== document.body) {
            p.classList.add('mini-ancestor');
            p = p.parentElement;
        }
        miniActive = true;
        document.body.classList.add('mini-mode');
        miniBtn.textContent = 'EXIT';
        miniBtn.classList.add('active-btn');
    }

    function exitMini() {
        miniActive = false;
        document.body.classList.remove('mini-mode');
        document.querySelectorAll('.mini-target').forEach(el => el.classList.remove('mini-target'));
        document.querySelectorAll('.mini-ancestor').forEach(el => el.classList.remove('mini-ancestor'));
        miniBtn.textContent = 'MINI';
        miniBtn.classList.remove('active-btn');
    }

    function toggleMini() {
        if (!miniActive) {
            const target = findPlayerTarget();
            if (!target) {
                alert('Auto-detect missed the player. Click PICK, then click directly on the video.');
                return;
            }
            applyMiniTarget(target);
        } else {
            exitMini();
        }
    }

    // Manual PICK mode: click PICK, then click directly on the video box
    pickBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        pickMode = !pickMode;
        document.body.classList.toggle('pick-active', pickMode);
        pickBtn.classList.toggle('active-btn', pickMode);
    });

    document.addEventListener('click', (e) => {
        if (!pickMode) return;
        if (bar.contains(e.target)) return;
        e.preventDefault();
        e.stopPropagation();
        pickMode = false;
        document.body.classList.remove('pick-active');
        pickBtn.classList.remove('active-btn');
        applyMiniTarget(e.target);
    }, true);

    miniBtn.addEventListener('click', toggleMini);

    // Redirect Blurams' native fullscreen button into movable MINI mode
    Element.prototype.requestFullscreen = function() {
        toggleMini();
        return Promise.resolve();
    };

    window.addEventListener('keydown', (e) => {
        if (e.ctrlKey && e.key.toLowerCase() === 'm') {
            e.preventDefault();
            toggleMini();
        } else if (e.key === 'Escape') {
            if (document.fullscreenElement) document.exitFullscreen();
            if (pickMode) {
                pickMode = false;
                document.body.classList.remove('pick-active');
                pickBtn.classList.remove('active-btn');
            }
            if (miniActive) exitMini();
        }
    }, true);
})();
"""


def on_loaded(window):
    window.evaluate_js(MINI_JS)


def launch_blurams_viewer():
    cfg = load_config()
    api = WindowApi(cfg)
    _, init_w, init_h = SIZE_PRESETS[cfg.get("size_idx", 0) % len(SIZE_PRESETS)]

    window = webview.create_window(
        title=WINDOW_TITLE,
        url="https://client.blurams.com/login",
        x=cfg.get("x", 80),
        y=cfg.get("y", 80),
        width=init_w,
        height=init_h,
        on_top=cfg.get("on_top", True),
        frameless=True,
        easy_drag=False,
        js_api=api,
    )
    api.set_window(window)
    window.events.loaded += lambda: on_loaded(window)
    webview.start(private_mode=False, storage_path=STORAGE_DIR)


if __name__ == "__main__":
    launch_blurams_viewer()