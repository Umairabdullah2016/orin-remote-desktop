import base64
import io
import os
import platform
import shutil
import subprocess
import time
import requests
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageDraw
from streamlit_image_coordinates import streamlit_image_coordinates

st.set_page_config(
    page_title="Orin Remote Desktop",
    page_icon="🖥️",
    layout="wide",
    initial_sidebar_state="expanded",
)

OS_NAME = platform.system()
HAS_PHYSICAL_DISPLAY = (OS_NAME in ("Windows", "Darwin")) or bool(os.environ.get("DISPLAY"))
CAN_RUN_VIRTUAL_MINT = (OS_NAME == "Linux") and bool(shutil.which("Xvfb"))

DISPLAY = ":99"
VIRTUAL_W, VIRTUAL_H = 1280, 720
SCREENSHOT_PATH = "/tmp/desktop.png"
WALLPAPER_PATH = "/tmp/mint_wallpaper.png"

HOST_AGENT_CODE = """import base64
import io
import os
import platform
from flask import Flask, jsonify, request
from PIL import Image
import mss
import pyautogui

pyautogui.FAILSAFE = False
OS_NAME = platform.system()
ACCESS_PIN = os.environ.get("REMOTE_PIN", "123456")

app = Flask(__name__)


def check_auth():
    return request.headers.get("X-Pin", "") == ACCESS_PIN


@app.get("/screen")
def get_screen():
    if not check_auth():
        return jsonify({"error": "Invalid PIN"}), 401
    with mss.mss() as sct:
        mon = sct.monitors[1]
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=70, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return jsonify({"image": b64, "w": mon["width"], "h": mon["height"]})


@app.post("/mouse")
def do_mouse():
    if not check_auth():
        return jsonify({"error": "Invalid PIN"}), 401
    data = request.json or {}
    x, y, action = int(data["x"]), int(data["y"]), data.get("action", "Left Click")
    pyautogui.moveTo(x, y)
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
    pyautogui.write(data.get("text", ""), interval=0.02)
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
        pyautogui.write(key_name)
    return jsonify({"ok": True})


if __name__ == "__main__":
    print(f"Starting Orin Host Agent on port 5000 (PIN: {ACCESS_PIN})")
    app.run(host="0.0.0.0", port=5000)
"""

if "app_mode" not in st.session_state:
    st.session_state.app_mode = None
if "kb_enabled" not in st.session_state:
    st.session_state.kb_enabled = True
if "last_key_id" not in st.session_state:
    st.session_state.last_key_id = ""
if "last_click" not in st.session_state:
    st.session_state.last_click = None
if "remote_url" not in st.session_state:
    st.session_state.remote_url = ""
if "remote_pin" not in st.session_state:
    st.session_state.remote_pin = ""


def generate_mint_wallpaper():
    if os.path.exists(WALLPAPER_PATH):
        return
    img = Image.new("RGB", (VIRTUAL_W, VIRTUAL_H), color=(24, 30, 27))
    draw = ImageDraw.Draw(img)
    for r in range(360, 0, -4):
        shade = int(28 + (360 - r) * 0.08)
        draw.ellipse(
            (VIRTUAL_W // 2 - r * 1.4, VIRTUAL_H // 2 - r, VIRTUAL_W // 2 + r * 1.4, VIRTUAL_H // 2 + r),
            fill=(24, shade + 12, 30),
        )
    cx, cy = VIRTUAL_W // 2, VIRTUAL_H // 2 - 20
    draw.ellipse((cx - 58, cy - 58, cx + 58, cy + 58), fill=(135, 207, 62), outline=(255, 255, 255), width=4)
    draw.text((cx - 26, cy - 14), "LM", fill=(20, 26, 22))
    draw.text((cx - 64, cy + 72), "Linux Mint Virtual", fill=(195, 215, 195))
    img.save(WALLPAPER_PATH)


@st.cache_resource
def start_virtual_mint():
    generate_mint_wallpaper()
    env = os.environ.copy()
    env["DISPLAY"] = DISPLAY

    subprocess.Popen(
        ["Xvfb", DISPLAY, "-screen", "0", f"{VIRTUAL_W}x{VIRTUAL_H}x24"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1.5)

    subprocess.Popen(
        ["startxfce4"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(2.5)

    xfconf_cmds = [
        ["xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName", "-s", "Adwaita-dark"],
        ["xfconf-query", "-c", "xsettings", "-p", "/Net/IconThemeName", "-s", "Papirus-Dark"],
        ["xfconf-query", "-c", "xfce4-panel", "-p", "/panels/panel-1/position", "-s", "p=8;x=640;y=704"],
        ["xfconf-query", "-c", "xfce4-panel", "-p", "/panels/panel-1/size", "-s", "34"],
        ["xfconf-query", "-c", "xfce4-desktop", "-p", "/backdrop/screen0/monitorscreen/workspace0/last-image", "-s", WALLPAPER_PATH],
        ["xfconf-query", "-c", "xfce4-desktop", "-p", "/backdrop/screen0/monitor0/workspace0/last-image", "-s", WALLPAPER_PATH],
    ]
    for cmd in xfconf_cmds:
        subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return True


st.markdown("""
<style>
    .block-container { padding-top: 1.5rem; padding-bottom: 1rem; max-width: 100%; }
    .stApp { background-color: #181a1b; color: #e8eaed; }
    section[data-testid="stSidebar"] { background-color: #202325; border-right: 1px solid #33383b; }
    .mode-card {
        background: #23272a;
        border: 1px solid #383e42;
        border-radius: 12px;
        padding: 24px;
        height: 100%;
    }
</style>
""", unsafe_allow_html=True)

# ==============================================================================
# 1. STARTUP LAUNCHER GUI
# ==============================================================================
if st.session_state.app_mode is None:
    st.markdown("<h1 style='text-align:center;'>🖥️ Orin Remote Desktop</h1>", unsafe_allow_html=True)
    st.markdown(
        "<p style='text-align:center; color:#9aa0a6; font-size:16px;'>Choose which desktop you want to open and control:</p>",
        unsafe_allow_html=True,
    )
    st.write("")

    col1, col2 = st.columns(2, gap="large")

    with col1:
        st.markdown(
            """
            <div class="mode-card">
                <h2>🍃 Linux Mint (Virtual)</h2>
                <p style="color:#b0b7bd;">
                    Launch a cloud-hosted virtual Linux Mint desktop right inside your browser.
                    Needs zero setup on your home PC.
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.write("")
        if st.button("🚀 Launch Virtual Linux Mint", use_container_width=True, type="primary"):
            st.session_state.app_mode = "virtual_mint"
            st.rerun()

    with col2:
        st.markdown(
            """
            <div class="mode-card">
                <h2>🖥️ Your Desktop (Remote PC)</h2>
                <p style="color:#b0b7bd;">
                    Download <code>host_agent.py</code> onto the PC you want to control, run it,
                    and connect right from here.
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.write("")
        st.download_button(
            label="⬇️ Download Host Agent.py",
            data=HOST_AGENT_CODE,
            file_name="host_agent.py",
            mime="text/x-python",
            use_container_width=True,
            type="primary",
            key="home_download_agent",
        )

        if HAS_PHYSICAL_DISPLAY:
            if st.button(f"💻 Control This PC Directly ({OS_NAME})", use_container_width=True):
                st.session_state.app_mode = "local_host"
                st.rerun()

        with st.expander("🌐 Connect to Remote PC via URL & PIN", expanded=True):
            st.caption("Run on target PC: `pip install flask pillow mss pyautogui` then `python host_agent.py`")
            r_url = st.text_input(
                "Host Agent URL",
                value=st.session_state.remote_url,
                placeholder="https://your-pc.trycloudflare.com or http://192.168.1.50:5000",
            )
            r_pin = st.text_input("Access PIN", value=st.session_state.remote_pin, type="password", placeholder="Default: 123456")
            if st.button("🔗 Connect to My Desktop", use_container_width=True):
                if r_url.strip():
                    st.session_state.remote_url = r_url.strip().rstrip("/")
                    st.session_state.remote_pin = r_pin.strip() or "123456"
                    st.session_state.app_mode = "remote_agent"
                    st.rerun()
                else:
                    st.error("Enter your Host Agent URL first.")

    st.stop()


# ==============================================================================
# 2. ACTIVE DESKTOP SESSION
# ==============================================================================
mode = st.session_state.app_mode

if mode == "virtual_mint" and not CAN_RUN_VIRTUAL_MINT:
    st.error("Virtual Linux Mint requires a Linux server with Xvfb (such as Streamlit Community Cloud).")
    if st.button("⬅️ Back to Start Menu"):
        st.session_state.app_mode = None
        st.rerun()
    st.stop()

if mode == "virtual_mint":
    start_virtual_mint()
elif mode == "local_host":
    import mss
    import pyautogui
    pyautogui.FAILSAFE = False


def remote_post(endpoint, payload=None):
    try:
        headers = {"X-Pin": st.session_state.remote_pin}
        res = requests.post(
            f"{st.session_state.remote_url}{endpoint}",
            json=payload or {},
            headers=headers,
            timeout=4,
        )
        return res
    except Exception as exc:
        st.error(f"Connection lost to Host Agent: {exc}")
        return None


def send_mouse(x, y, action):
    if mode == "virtual_mint":
        env = os.environ.copy()
        env["DISPLAY"] = DISPLAY
        subprocess.run(["xdotool", "mousemove", str(x), str(y)], env=env)
        if action == "Left Click":
            subprocess.run(["xdotool", "click", "1"], env=env)
        elif action == "Double Click":
            subprocess.run(["xdotool", "click", "--repeat", "2", "1"], env=env)
        elif action == "Right Click":
            subprocess.run(["xdotool", "click", "3"], env=env)
    elif mode == "local_host":
        pyautogui.moveTo(x, y)
        if action == "Left Click":
            pyautogui.click(x, y, button="left")
        elif action == "Double Click":
            pyautogui.doubleClick(x, y, button="left")
        elif action == "Right Click":
            pyautogui.click(x, y, button="right")
    elif mode == "remote_agent":
        remote_post("/mouse", {"x": x, "y": y, "action": action})


def send_scroll(direction):
    if mode == "virtual_mint":
        env = os.environ.copy()
        env["DISPLAY"] = DISPLAY
        subprocess.run(["xdotool", "click", "4" if direction > 0 else "5"], env=env)
    elif mode == "local_host":
        pyautogui.scroll(300 if direction > 0 else -300)
    elif mode == "remote_agent":
        remote_post("/scroll", {"direction": direction})


def send_text(text, press_enter=False):
    if mode == "virtual_mint":
        env = os.environ.copy()
        env["DISPLAY"] = DISPLAY
        subprocess.run(["xdotool", "type", "--delay", "20", text], env=env)
        if press_enter:
            subprocess.run(["xdotool", "key", "Return"], env=env)
    elif mode == "local_host":
        pyautogui.write(text, interval=0.02)
        if press_enter:
            pyautogui.press("enter")
    elif mode == "remote_agent":
        remote_post("/type", {"text": text, "enter": press_enter})


def send_key(key_name):
    if mode == "virtual_mint":
        env = os.environ.copy()
        env["DISPLAY"] = DISPLAY
        mapping = {
            "Enter": "Return",
            "Backspace": "BackSpace",
            "Tab": "Tab",
            "Escape": "Escape",
            "ArrowUp": "Up",
            "ArrowDown": "Down",
            "ArrowLeft": "Left",
            "ArrowRight": "Right",
            "Delete": "Delete",
            " ": "space",
            "alt_tab": "alt+Tab",
            "copy": "ctrl+c",
            "super": "Super_L",
        }
        if key_name in mapping:
            subprocess.run(["xdotool", "key", mapping[key_name]], env=env)
        elif len(key_name) == 1:
            subprocess.run(["xdotool", "type", "--delay", "10", key_name], env=env)
    elif mode == "local_host":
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
            pyautogui.write(key_name)
    elif mode == "remote_agent":
        remote_post("/key", {"key": key_name})


with st.sidebar:
    st.markdown("### 🖥️ Orin Remote Desktop")
    if st.button("⬅️ Switch Desktop / Back to Home", use_container_width=True):
        st.session_state.app_mode = None
        st.rerun()

    st.download_button(
        label="⬇️ Download Host Agent.py",
        data=HOST_AGENT_CODE,
        file_name="host_agent.py",
        mime="text/x-python",
        use_container_width=True,
        key="sidebar_download_agent",
    )

    if mode == "virtual_mint":
        st.success("Mode: 🍃 Virtual Linux Mint")
    elif mode == "local_host":
        st.success(f"Mode: 💻 Local {OS_NAME} Desktop")
    else:
        st.success(f"Mode: 🌐 Remote PC ({st.session_state.remote_url})")

    st.divider()
    st.markdown("**Direct Keyboard Mode**")
    kb_label = (
        "⌨️ Direct Typing: ON (Click to Disable)"
        if st.session_state.kb_enabled
        else "🚫 Direct Typing: OFF (Click to Enable)"
    )
    if st.button(kb_label, use_container_width=True, type="primary" if st.session_state.kb_enabled else "secondary"):
        st.session_state.kb_enabled = not st.session_state.kb_enabled
        st.rerun()

    auto_refresh = st.toggle("Live Auto-Refresh Screen", value=True)
    refresh_rate = st.slider("Refresh Speed (seconds)", 0.5, 5.0, 1.5, 0.5)

    st.divider()
    st.markdown("**Mouse Click Action**")
    click_type = st.radio(
        "When I click the screen:",
        ["Left Click", "Double Click", "Right Click", "Move Only"],
        horizontal=True,
    )

    col_s1, col_s2 = st.columns(2)
    with col_s1:
        if st.button("⬆️ Scroll Up", use_container_width=True):
            send_scroll(1)
            st.rerun()
    with col_s2:
        if st.button("⬇️ Scroll Down", use_container_width=True):
            send_scroll(-1)
            st.rerun()

    st.divider()
    st.markdown("**Shortcuts & Paste**")
    with st.form("type_form", clear_on_submit=True):
        typed_text = st.text_input("Paste Long Text", placeholder="Paste text here...")
        press_enter_after = st.checkbox("Press Enter after pasting", value=True)
        submitted = st.form_submit_button("📋 Paste to Screen", use_container_width=True)
        if submitted and typed_text:
            send_text(typed_text, press_enter_after)
            time.sleep(0.2)
            st.rerun()

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("↵ Enter", use_container_width=True):
            send_key("Enter")
            st.rerun()
    with c2:
        if st.button("⌫ Back", use_container_width=True):
            send_key("Backspace")
            st.rerun()
    with c3:
        if st.button("Esc", use_container_width=True):
            send_key("Escape")
            st.rerun()

    c4, c5, c6 = st.columns(3)
    with c4:
        if st.button("Alt+Tab", use_container_width=True):
            send_key("alt_tab")
            st.rerun()
    with c5:
        if st.button("Copy", use_container_width=True):
            send_key("copy")
            st.rerun()
    with c6:
        if st.button("Menu/Win", use_container_width=True):
            send_key("super")
            st.rerun()

    if mode == "virtual_mint":
        st.divider()
        st.markdown("**Quick Launch (Virtual Mint)**")
        q1, q2 = st.columns(2)
        with q1:
            if st.button("🐚 Terminal", use_container_width=True):
                env = os.environ.copy()
                env["DISPLAY"] = DISPLAY
                subprocess.Popen(["xfce4-terminal"], env=env)
                time.sleep(0.5)
                st.rerun()
        with q2:
            if st.button("🦊 Firefox", use_container_width=True):
                env = os.environ.copy()
                env["DISPLAY"] = DISPLAY
                subprocess.Popen(["firefox-esr"], env=env)
                time.sleep(0.8)
                st.rerun()

qp = st.query_params
if st.session_state.kb_enabled and "k" in qp and "kid" in qp:
    kid = qp["kid"]
    if kid != st.session_state.last_key_id:
        st.session_state.last_key_id = kid
        send_key(qp["k"])

if st.session_state.kb_enabled:
    components.html(
        """
        <div id="kb-box" tabindex="0" style="
            background:#263b2a; color:#b8f2c2; border:1px solid #4caf50;
            border-radius:6px; padding:8px 14px; font-family:sans-serif;
            font-size:13px; cursor:text; outline:none; display:flex;
            justify-content:space-between; align-items:center;">
          <span>⌨️ <strong>Direct Keyboard Active:</strong> Click this green bar once, then type normally on your keyboard!</span>
          <span id="last-typed" style="background:#1b2b1e; padding:2px 8px; border-radius:4px; font-size:12px;">Ready</span>
        </div>
        <script>
          const box = document.getElementById("kb-box");
          const badge = document.getElementById("last-typed");
          box.focus();
          box.addEventListener("keydown", (e) => {
            if (["Shift", "Control", "Alt", "Meta", "CapsLock"].includes(e.key)) return;
            e.preventDefault();
            badge.innerText = "Sent: " + (e.key === " " ? "Space" : e.key);
            const url = new URL(window.parent.location.href);
            url.searchParams.set("k", e.key);
            url.searchParams.set("kid", Date.now().toString());
            window.parent.history.replaceState({}, "", url);
            window.parent.dispatchEvent(new PopStateEvent("popstate"));
          });
        </script>
        """,
        height=48,
    )
else:
    st.info("🚫 Direct Keyboard is disabled — click **Direct Typing: OFF** in the sidebar to turn it back on.")

if mode == "virtual_mint":
    env = os.environ.copy()
    env["DISPLAY"] = DISPLAY
    subprocess.run(["scrot", "-o", SCREENSHOT_PATH], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.path.exists(SCREENSHOT_PATH):
        img = Image.open(SCREENSHOT_PATH)
    else:
        img = Image.new("RGB", (VIRTUAL_W, VIRTUAL_H), color=(24, 30, 27))
    real_w, real_h = VIRTUAL_W, VIRTUAL_H
elif mode == "local_host":
    with mss.mss() as sct:
        mon = sct.monitors[1]
        raw = sct.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        real_w, real_h = mon["width"], mon["height"]
else:
    try:
        res = requests.get(
            f"{st.session_state.remote_url}/screen",
            headers={"X-Pin": st.session_state.remote_pin},
            timeout=4,
        )
        data = res.json()
        img_bytes = base64.b64decode(data["image"])
        img = Image.open(io.BytesIO(img_bytes))
        real_w, real_h = data["w"], data["h"]
    except Exception as e:
        st.error(f"Could not fetch screen from Host Agent: {e}")
        st.stop()

st.caption(f"🖱️ Click anywhere on the screen below to **{click_type}** ({real_w}x{real_h})")

display_w = 1024
coords = streamlit_image_coordinates(img, width=display_w, key="desktop_screen")

if coords is not None:
    scale_factor = real_w / float(display_w)
    target_x = int(coords["x"] * scale_factor)
    target_y = int(coords["y"] * scale_factor)
    click_sig = (target_x, target_y, coords.get("unix_time"))

    if click_sig != st.session_state.last_click:
        st.session_state.last_click = click_sig
        send_mouse(target_x, target_y, click_type)
        time.sleep(0.15)
        st.rerun()

if auto_refresh:
    time.sleep(refresh_rate)
    st.rerun()
