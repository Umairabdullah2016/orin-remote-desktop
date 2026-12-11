import importlib.util
import os
import platform
import subprocess
import sys

# Map pip package names -> Python import names
REQUIRED_PACKAGES = [
    ("flask", "flask"),
    ("pillow", "PIL"),
    ("mss", "mss"),
    ("pyautogui", "pyautogui"),
]


def ensure_requirements(packages):
    missing = [pip_name for pip_name, mod_name in packages if importlib.util.find_spec(mod_name) is None]
    if not missing:
        return

    print(f"Missing requirements: {', '.join(missing)}. Installing with pip...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])


ensure_requirements(REQUIRED_PACKAGES)

import base64
import io
from flask import Flask, jsonify, request
from PIL import Image
import mss
import pyautogui

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.01
OS_NAME = platform.system()
ACCESS_PIN = os.environ.get("REMOTE_PIN", "123456")

app = Flask(__name__)


def check_auth():
    return request.headers.get("X-Pin", "") == ACCESS_PIN


def capture_screen_jpeg(quality=65, max_width=1280):
    with mss.mss() as sct:
        mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        orig_w, orig_h = img.size
        if orig_w > max_width:
            ratio = max_width / float(orig_w)
            img = img.resize((max_width, int(orig_h * ratio)), Image.Resampling.BILINEAR)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return b64, orig_w, orig_h


@app.get("/health")
def health():
    if not check_auth():
        return jsonify({"ok": False, "error": "Invalid PIN"}), 401
    return jsonify({"ok": True, "os": OS_NAME})


@app.get("/screen")
def get_screen():
    if not check_auth():
        return jsonify({"error": "Invalid PIN"}), 401
    quality = int(request.args.get("q", 65))
    max_w = int(request.args.get("max_w", 1280))
    b64, w, h = capture_screen_jpeg(quality=quality, max_width=max_w)
    return jsonify({"image": b64, "w": w, "h": h})


@app.post("/mouse")
def do_mouse():
    if not check_auth():
        return jsonify({"error": "Invalid PIN"}), 401
    data = request.json or {}
    x, y = int(data["x"]), int(data["y"])
    action = data.get("action", "Left Click")

    pyautogui.moveTo(x, y, duration=0)
    if action == "Left Click":
        pyautogui.click(x, y, button="left")
    elif action == "Double Click":
        pyautogui.doubleClick(x, y, button="left")
    elif action == "Right Click":
        pyautogui.click(x, y, button="right")
    return jsonify({"ok": True})


@app.post("/scroll")
def do_scroll():
    if not check_auth():
        return jsonify({"error": "Invalid PIN"}), 401
    direction = int((request.json or {}).get("direction", 1))
    pyautogui.scroll(300 if direction > 0 else -300)
    return jsonify({"ok": True})


@app.post("/type")
def do_type():
    if not check_auth():
        return jsonify({"error": "Invalid PIN"}), 401
    data = request.json or {}
    text = data.get("text", "")
    interval = 0.01 if len(text) <= 80 else 0.0
    if text:
        pyautogui.write(text, interval=interval)
    if data.get("enter"):
        pyautogui.press("enter")
    return jsonify({"ok": True})


@app.post("/key")
def do_key():
    if not check_auth():
        return jsonify({"error": "Invalid PIN"}), 401
    key_name = (request.json or {}).get("key", "")
    cmd_key = "command" if OS_NAME == "Darwin" else "ctrl"
    mapping = {
        "Enter": "enter",
        "Backspace": "backspace",
        "Tab": "tab",
        "Escape": "esc",
        "ArrowUp": "up",
        "ArrowDown": "down",
        "ArrowLeft": "left",
        "ArrowRight": "right",
        "Delete": "delete",
        " ": "space",
    }
    if key_name == "alt_tab":
        pyautogui.hotkey("command" if OS_NAME == "Darwin" else "alt", "tab")
    elif key_name == "copy":
        pyautogui.hotkey(cmd_key, "c")
    elif key_name == "super":
        pyautogui.press("command" if OS_NAME == "Darwin" else "win")
    elif key_name in mapping:
        pyautogui.press(mapping[key_name])
    elif len(key_name) == 1:
        pyautogui.write(key_name, interval=0)
    return jsonify({"ok": True})


if __name__ == "__main__":
    print(f"Starting Orin Host Agent on port 5000 (PIN: {ACCESS_PIN})")
    app.run(host="0.0.0.0", port=5000, threaded=True)
