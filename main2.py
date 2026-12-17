import asyncio
import base64
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path


def ensure_python_deps() -> None:
    required = {
        "fastapi": "fastapi>=0.115.0",
        "uvicorn": "uvicorn[standard]>=0.30.0",
        "PIL": "pillow>=10.0.0",
    }
    missing = [pkg for mod, pkg in required.items() if importlib.util.find_spec(mod) is None]
    if missing:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-q", *missing],
            check=True,
        )


ensure_python_deps()

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from PIL import Image, ImageDraw

DISPLAY = ":99"
VIRTUAL_W, VIRTUAL_H = 1280, 720
SCREENSHOT_PATH = "/tmp/desktop.jpg"
WALLPAPER_PATH = "/tmp/linux_wallpaper.png"
CHROME_PROFILE_DIR = "/tmp/chrome-profile"
CHROME_LOG_PATH = "/tmp/chrome.log"

desktop_started = False

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Orin Linux Desktop</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: #141719;
      color: #e8eaed;
      font-family: system-ui, -apple-system, sans-serif;
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .toolbar {
      height: 48px;
      background: #202325;
      border-bottom: 1px solid #33383b;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 14px;
      gap: 12px;
    }
    .brand { font-weight: 600; font-size: 14px; white-space: nowrap; }
    .controls { display: flex; align-items: center; gap: 8px; flex: 1; justify-content: flex-end; }
    button {
      background: #2c3135;
      color: #e8eaed;
      border: 1px solid #444b50;
      border-radius: 6px;
      padding: 6px 10px;
      font-size: 12px;
      cursor: pointer;
    }
    button:hover { background: #383e42; }
    button.active { background: #1f4e36; border-color: #2f7a53; color: #a8f0c6; }
    #paste-box {
      background: #181a1b;
      color: #e8eaed;
      border: 1px solid #444b50;
      border-radius: 6px;
      padding: 6px 10px;
      width: 240px;
      font-size: 12px;
    }
    #status { font-size: 12px; color: #9aa0a6; min-width: 95px; text-align: right; }
    .viewport {
      flex: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 8px;
      overflow: hidden;
    }
    #screen {
      max-width: 100%;
      max-height: 100%;
      border: 1px solid #33383b;
      border-radius: 6px;
      cursor: crosshair;
      user-select: none;
    }
  </style>
</head>
<body>
  <header class="toolbar">
    <div class="brand">🐧 Orin Linux Desktop</div>
    <div class="controls">
      <button id="btn-terminal">🐚 Terminal</button>
      <button id="btn-chrome">🌐 Chrome</button>
      <button id="btn-kb" class="active">⌨️ Keyboard: ON</button>
      <input id="paste-box" type="text" placeholder="Paste or type text & press Enter..." />
      <span id="status">Connecting...</span>
    </div>
  </header>

  <main class="viewport">
    <img id="screen" alt="Linux Desktop" draggable="false" />
  </main>

  <script>
    const VIRTUAL_W = 1280;
    const VIRTUAL_H = 720;

    const screen = document.getElementById("screen");
    const statusEl = document.getElementById("status");
    const btnKb = document.getElementById("btn-kb");
    const pasteBox = document.getElementById("paste-box");

    let kbEnabled = true;

    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws`);

    ws.onopen = () => { statusEl.textContent = "🟢 Connected"; };
    ws.onclose = () => { statusEl.textContent = "🔴 Disconnected"; };
    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.type === "frame") {
        screen.src = `data:image/jpeg;base64,${msg.data}`;
      }
    };

    function send(payload) {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(payload));
      }
    }

    function getCoords(e) {
      const rect = screen.getBoundingClientRect();
      const x = Math.round(((e.clientX - rect.left) / rect.width) * VIRTUAL_W);
      const y = Math.round(((e.clientY - rect.top) / rect.height) * VIRTUAL_H);
      return { x, y };
    }

    screen.addEventListener("click", (e) => {
      const { x, y } = getCoords(e);
      send({ type: "mouse", x, y, button: 1, action: "click" });
    });

    screen.addEventListener("dblclick", (e) => {
      const { x, y } = getCoords(e);
      send({ type: "mouse", x, y, button: 1, action: "dblclick" });
    });

    screen.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      const { x, y } = getCoords(e);
      send({ type: "mouse", x, y, button: 3, action: "click" });
    });

    screen.addEventListener("wheel", (e) => {
      e.preventDefault();
      send({ type: "scroll", deltaY: e.deltaY });
    }, { passive: false });

    window.addEventListener("keydown", (e) => {
      if (!kbEnabled) return;
      if (document.activeElement === pasteBox) return;

      const preventList = ["Tab", "Backspace", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", " "];
      if (preventList.includes(e.key) || e.ctrlKey || e.altKey) {
        e.preventDefault();
      }
      if (["Shift", "Control", "Alt", "Meta"].includes(e.key)) return;

      send({
        type: "key",
        key: e.key,
        ctrl: e.ctrlKey,
        alt: e.altKey,
        shift: e.shiftKey,
        meta: e.metaKey,
      });
    });

    btnKb.addEventListener("click", () => {
      kbEnabled = !kbEnabled;
      btnKb.textContent = kbEnabled ? "⌨️ Keyboard: ON" : "🚫 Keyboard: OFF";
      btnKb.classList.toggle("active", kbEnabled);
    });

    document.getElementById("btn-terminal").addEventListener("click", () => {
      send({ type: "launch", app: "terminal" });
    });

    document.getElementById("btn-chrome").addEventListener("click", () => {
      send({ type: "launch", app: "chrome" });
    });

    pasteBox.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && pasteBox.value) {
        send({ type: "text", text: pasteBox.value, enter: true });
        pasteBox.value = "";
        pasteBox.blur();
      }
    });
  </script>
</body>
</html>
"""


def linux_env() -> dict[str, str]:
    env = os.environ.copy()
    env["DISPLAY"] = DISPLAY
    return env


def find_browser_binary() -> str | None:
    for candidate in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def generate_wallpaper() -> None:
    if os.path.exists(WALLPAPER_PATH):
        return
    img = Image.new("RGB", (VIRTUAL_W, VIRTUAL_H), color=(20, 26, 29))
    draw = ImageDraw.Draw(img)
    for r in range(360, 0, -4):
        shade = int(26 + (360 - r) * 0.08)
        draw.ellipse(
            (VIRTUAL_W // 2 - r * 1.4, VIRTUAL_H // 2 - r, VIRTUAL_W // 2 + r * 1.4, VIRTUAL_H // 2 + r),
            fill=(20, shade + 10, 32),
        )
    cx, cy = VIRTUAL_W // 2, VIRTUAL_H // 2 - 20
    draw.ellipse((cx - 58, cy - 58, cx + 58, cy + 58), fill=(62, 166, 214), outline=(255, 255, 255), width=4)
    draw.text((cx - 26, cy - 14), "LX", fill=(18, 22, 26))
    draw.text((cx - 56, cy + 72), "Linux Desktop", fill=(200, 218, 228))
    img.save(WALLPAPER_PATH)


def apply_wallpaper(image_path: str) -> None:
    env = linux_env()
    res = subprocess.run(["xfconf-query", "-c", "xfce4-desktop", "-l"], env=env, capture_output=True, text=True)
    if res.returncode == 0:
        for prop in res.stdout.splitlines():
            if prop.endswith("/last-image"):
                subprocess.run(
                    ["xfconf-query", "-c", "xfce4-desktop", "-p", prop, "-s", image_path],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
    subprocess.run(["xfdesktop", "--reload"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_linux_desktop() -> None:
    global desktop_started
    if desktop_started:
        return
    if platform.system() != "Linux" or not shutil.which("Xvfb"):
        return

    generate_wallpaper()
    env = linux_env()

    subprocess.Popen(
        ["Xvfb", DISPLAY, "-screen", "0", f"{VIRTUAL_W}x{VIRTUAL_H}x24"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1.5)

    xfce_cmd = ["dbus-run-session", "--", "startxfce4"] if shutil.which("dbus-run-session") else ["startxfce4"]
    subprocess.Popen(xfce_cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.0)

    for cmd in (
        ["xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName", "-s", "Adwaita-dark"],
        ["xfconf-query", "-c", "xsettings", "-p", "/Net/IconThemeName", "-s", "Papirus-Dark"],
        ["xfconf-query", "-c", "xfce4-panel", "-p", "/panels/panel-1/position", "-s", "p=8;x=640;y=704"],
        ["xfconf-query", "-c", "xfce4-panel", "-p", "/panels/panel-1/size", "-s", "34"],
    ):
        subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    apply_wallpaper(WALLPAPER_PATH)
    desktop_started = True


def launch_browser() -> None:
    browser_bin = find_browser_binary()
    if not browser_bin:
        return
    Path(CHROME_PROFILE_DIR).mkdir(parents=True, exist_ok=True)
    for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        p = Path(CHROME_PROFILE_DIR) / lock_name
        if p.is_symlink() or p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    log_fp = open(CHROME_LOG_PATH, "a", encoding="utf-8")
    try:
        subprocess.Popen(
            [
                browser_bin,
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={CHROME_PROFILE_DIR}",
                "--window-size=1024,680",
                "about:blank",
            ],
            env=linux_env(),
            stdout=log_fp,
            stderr=log_fp,
            start_new_session=True,
        )
    finally:
        log_fp.close()


KEY_MAP = {
    "Enter": "Return",
    "Backspace": "BackSpace",
    "Tab": "Tab",
    "Escape": "Escape",
    "ArrowUp": "Up",
    "ArrowDown": "Down",
    "ArrowLeft": "Left",
    "ArrowRight": "Right",
    "Delete": "Delete",
    "Home": "Home",
    "End": "End",
    "PageUp": "Prior",
    "PageDown": "Next",
    " ": "space",
}


def handle_input(msg: dict) -> None:
    env = linux_env()
    kind = msg.get("type")

    if kind == "mouse":
        x, y = int(msg["x"]), int(msg["y"])
        btn = str(msg.get("button", 1))
        subprocess.run(["xdotool", "mousemove", str(x), str(y)], env=env)
        action = msg.get("action")
        if action == "click":
            subprocess.run(["xdotool", "click", btn], env=env)
        elif action == "dblclick":
            subprocess.run(["xdotool", "click", "--repeat", "2", "1"], env=env)

    elif kind == "scroll":
        direction = "4" if msg.get("deltaY", 0) < 0 else "5"
        subprocess.run(["xdotool", "click", direction], env=env)

    elif kind == "key":
        key = msg.get("key", "")
        mods = []
        if msg.get("ctrl"):
            mods.append("ctrl")
        if msg.get("alt"):
            mods.append("alt")
        if msg.get("meta"):
            mods.append("super")
        if msg.get("shift") and len(key) > 1:
            mods.append("shift")

        xkey = KEY_MAP.get(key, key)
        if mods:
            combo = "+".join(mods + [xkey.lower() if len(xkey) == 1 else xkey])
            subprocess.run(["xdotool", "key", combo], env=env)
        elif xkey in KEY_MAP.values():
            subprocess.run(["xdotool", "key", xkey], env=env)
        elif len(key) == 1:
            subprocess.run(["xdotool", "type", "--delay", "0", key], env=env)

    elif kind == "text":
        text = msg.get("text", "")
        if text:
            subprocess.run(["xdotool", "type", "--delay", "5", text], env=env)
        if msg.get("enter"):
            subprocess.run(["xdotool", "key", "Return"], env=env)

    elif kind == "launch":
        app_name = msg.get("app")
        if app_name == "terminal":
            subprocess.Popen(
                ["xfce4-terminal"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif app_name == "chrome":
            launch_browser()


def capture_frame_b64() -> str:
    env = linux_env()
    subprocess.run(
        ["scrot", "-o", "-q", "75", SCREENSHOT_PATH],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if os.path.exists(SCREENSHOT_PATH):
        with open(SCREENSHOT_PATH, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")
    return ""


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_linux_desktop()
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML_PAGE


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()

    async def send_frames():
        while True:
            frame = await asyncio.to_thread(capture_frame_b64)
            if frame:
                await ws.send_text(json.dumps({"type": "frame", "data": frame}))
            await asyncio.sleep(0.25)

    sender_task = asyncio.create_task(send_frames())
    try:
        while True:
            raw = await ws.receive_text()
            msg = json.loads(raw)
            await asyncio.to_thread(handle_input, msg)
    except WebSocketDisconnect:
        pass
    finally:
        sender_task.cancel()


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port)
