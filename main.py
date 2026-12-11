import base64
import io
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

import requests
import streamlit as st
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
CHROME_LOG_PATH = "/tmp/chrome.log"

FALLBACK_HOST_AGENT_CODE = """# Save this as host_agent.py and run: python host_agent.py
import os
from flask import Flask, jsonify, request

app = Flask(__name__)
PIN = os.environ.get("REMOTE_PIN", "123456")

@app.get("/health")
def health():
    if request.headers.get("X-Pin", "") != PIN:
        return jsonify({"ok": False, "error": "Invalid PIN"}), 401
    return jsonify({"ok": True})
"""


def get_host_agent_code() -> str:
    agent_path = Path(__file__).with_name("host_agent.py")
    if agent_path.exists():
        return agent_path.read_text(encoding="utf-8")
    return FALLBACK_HOST_AGENT_CODE


HOST_AGENT_CODE = get_host_agent_code()

for key, default in {
    "app_mode": None,
    "fullscreen_ui": False,
    "kb_enabled": True,
    "last_key_sent": "None",
    "last_coords": None,
    "remote_url": "",
    "remote_pin": "",
    "status_msg": "",
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


def find_browser_binary() -> str | None:
    for candidate in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def generate_mint_wallpaper():
    if os.path.exists(WALLPAPER_PATH):
        return
    img = Image.new("RGB", (VIRTUAL_W, VIRTUAL_H), color=(24, 30, 27))
    draw = ImageDraw.Draw(img)
    for r in range(360, 0, -4):
        shade = int(28 + (360 - r) * 0.08)
        draw.ellipse(
            (
                VIRTUAL_W // 2 - r * 1.4,
                VIRTUAL_H // 2 - r,
                VIRTUAL_W // 2 + r * 1.4,
                VIRTUAL_H // 2 + r,
            ),
            fill=(24, shade + 12, 30),
        )
    cx, cy = VIRTUAL_W // 2, VIRTUAL_H // 2 - 20
    draw.ellipse(
        (cx - 58, cy - 58, cx + 58, cy + 58),
        fill=(135, 207, 62),
        outline=(255, 255, 255),
        width=4,
    )
    draw.text((cx - 26, cy - 14), "LM", fill=(20, 26, 22))
    draw.text((cx - 64, cy + 72), "Linux Mint Virtual", fill=(195, 215, 195))
    img.save(WALLPAPER_PATH)


def wait_for_x11(display: str, timeout: float = 5.0) -> bool:
    if not shutil.which("xdpyinfo"):
        time.sleep(1.5)
        return True
    deadline = time.time() + timeout
    env = os.environ.copy()
    env["DISPLAY"] = display
    while time.time() < deadline:
        res = subprocess.run(
            ["xdpyinfo"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if res.returncode == 0:
            return True
        time.sleep(0.2)
    return False


@st.cache_resource(show_spinner="Installing Google Chrome...")
def ensure_chrome_installed() -> bool:
    if platform.system() != "Linux":
        return False
    if find_browser_binary():
        return True

    arch_res = subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True)
    arch = (arch_res.stdout or "amd64").strip()
    deb_path = f"/tmp/google-chrome-stable_current_{arch}.deb"
    url = f"https://dl.google.com/linux/direct/google-chrome-stable_current_{arch}.deb"

    cmd = (
        f'set -e\n'
        f'wget -q "{url}" -O "{deb_path}"\n'
        f'sudo apt-get update\n'
        f'sudo apt-get install -y "{deb_path}"\n'
    )
    res = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
    return res.returncode == 0 or bool(find_browser_binary())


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
    if not wait_for_x11(DISPLAY, timeout=5.0):
        return False

    ensure_chrome_installed()

    xfce_cmd = (
        ["dbus-run-session", "--", "startxfce4"]
        if shutil.which("dbus-run-session")
        else ["startxfce4"]
    )
    subprocess.Popen(xfce_cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.0)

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


def test_remote_health(url: str, pin: str):
    try:
        res = requests.get(f"{url}/health", headers={"X-Pin": pin}, timeout=4)
        if res.status_code == 401:
            return False, "Invalid PIN (401 Unauthorized)."
        res.raise_for_status()
        data = res.json()
        if data.get("ok"):
            return True, f"Connected ({data.get('os', 'Remote PC')})"
        return False, "Agent responded, but health check returned ok=False."
    except requests.exceptions.RequestException as exc:
        return False, f"Cannot reach Host Agent: {exc}"
    except ValueError:
        return False, "Received non-JSON response (check URL or reverse proxy/tunnel)."


if st.session_state.fullscreen_ui and st.session_state.app_mode is not None:
    fullscreen_css = """
        section[data-testid="stSidebar"] { display: none !important; }
        header[data-testid="stHeader"] { display: none !important; }
        .block-container {
            padding-top: 0.4rem !important;
            padding-bottom: 0.4rem !important;
            padding-left: 0.6rem !important;
            padding-right: 0.6rem !important;
        }
    """
else:
    fullscreen_css = """
        .block-container { padding-top: 1.5rem; padding-bottom: 1rem; max-width: 100%; }
    """

st.markdown(
    f"""
<style>
    {fullscreen_css}
    .stApp {{ background-color: #181a1b; color: #e8eaed; }}
    section[data-testid="stSidebar"] {{ background-color: #202325; border-right: 1px solid #33383b; }}
    .mode-card {{
        background: #23272a;
        border: 1px solid #383e42;
        border-radius: 12px;
        padding: 24px;
        height: 100%;
    }}
</style>
""",
    unsafe_allow_html=True,
)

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
            st.session_state.last_coords = None
            st.rerun()

    with col2:
        st.markdown(
            """
            <div class="mode-card">
                <h2>🖥️ Your Desktop (Remote PC)</h2>
                <p style="color:#b0b7bd;">
                    Download <code>host_agent.py</code> onto the PC you want to control, run it,
                    and connect via a public tunnel URL.
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.write("")
        st.download_button(
            label="⬇️ Download host_agent.py",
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
                st.session_state.last_coords = None
                st.rerun()

        with st.expander("🌐 Connect to Remote PC via URL & PIN", expanded=True):
            st.caption(
                "On your PC: run `python host_agent.py`, then expose port 5000 "
                "(e.g. `cloudflared tunnel --url http://localhost:5000`) and paste the HTTPS URL below."
            )
            r_url = st.text_input(
                "Host Agent Public URL",
                value=st.session_state.remote_url,
                placeholder="https://your-pc.trycloudflare.com",
            )
            r_pin = st.text_input(
                "Access PIN",
                value=st.session_state.remote_pin,
                type="password",
                placeholder="Default: 123456",
            )
            if st.button("🔗 Connect to My Desktop", use_container_width=True):
                clean_url = r_url.strip().rstrip("/")
                clean_pin = r_pin.strip() or "123456"
                if not clean_url:
                    st.error("Enter your Host Agent URL first.")
                else:
                    ok, msg = test_remote_health(clean_url, clean_pin)
                    if ok:
                        st.session_state.remote_url = clean_url
                        st.session_state.remote_pin = clean_pin
                        st.session_state.status_msg = msg
                        st.session_state.app_mode = "remote_agent"
                        st.session_state.last_coords = None
                        st.rerun()
                    else:
                        st.error(msg)

    st.stop()


# ==============================================================================
# 2. ACTIVE DESKTOP SESSION
# ==============================================================================
mode = st.session_state.app_mode

if mode == "virtual_mint" and not CAN_RUN_VIRTUAL_MINT:
    st.error("Virtual Linux Mint requires a Linux server with Xvfb (such as Streamlit Community Cloud).")
    if st.button("⬅️ Back to Start Menu"):
        st.session_state.app_mode = None
        st.session_state.fullscreen_ui = False
        st.rerun()
    st.stop()

if mode == "virtual_mint":
    if not start_virtual_mint():
        st.error("Failed to start Xvfb display :99.")
        st.stop()
elif mode == "local_host":
    import mss
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.01


def remote_post(endpoint, payload=None):
    try:
        res = requests.post(
            f"{st.session_state.remote_url}{endpoint}",
            json=payload or {},
            headers={"X-Pin": st.session_state.remote_pin},
            timeout=5,
        )
        if res.status_code == 401:
            st.session_state.status_msg = "Invalid PIN (401)"
            return None
        res.raise_for_status()
        return res
    except Exception as exc:
        st.session_state.status_msg = f"Action error: {exc}"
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
        pyautogui.moveTo(x, y, duration=0)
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
        subprocess.run(["xdotool", "type", "--delay", "5", text], env=env)
        if press_enter:
            subprocess.run(["xdotool", "key", "Return"], env=env)
    elif mode == "local_host":
        if text:
            pyautogui.write(text, interval=0)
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
            subprocess.run(["xdotool", "type", "--delay", "5", key_name], env=env)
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
            pyautogui.write(key_name, interval=0)
    elif mode == "remote_agent":
        remote_post("/key", {"key": key_name})


with st.sidebar:
    st.markdown("### 🖥️ Orin Remote Desktop")
    if st.button("⬅️ Switch Desktop / Back to Home", use_container_width=True):
        st.session_state.app_mode = None
        st.session_state.fullscreen_ui = False
        st.rerun()

    fs_label = "🖥️ Exit Fullscreen Layout" if st.session_state.fullscreen_ui else "⛶ Enter Fullscreen Layout"
    if st.button(fs_label, use_container_width=True):
        st.session_state.fullscreen_ui = not st.session_state.fullscreen_ui
        st.rerun()

    st.download_button(
        label="⬇️ Download host_agent.py",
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
        if st.session_state.status_msg:
            st.caption(st.session_state.status_msg)

    st.divider()
    st.markdown("**Keyboard & Display**")
    kb_label = (
        "⌨️ Keyboard Input: ON"
        if st.session_state.kb_enabled
        else "🚫 Keyboard Input: OFF"
    )
    if st.button(
        kb_label,
        use_container_width=True,
        type="primary" if st.session_state.kb_enabled else "secondary",
    ):
        st.session_state.kb_enabled = not st.session_state.kb_enabled
        st.rerun()

    auto_refresh = st.toggle("Live Auto-Refresh Screen", value=True)
    refresh_rate = st.slider("Refresh Speed (seconds)", 0.5, 5.0, 1.2, 0.2)
    display_w = st.select_slider("Screen Preview Width", options=[960, 1152, 1280], value=1280)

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
    with col_s2:
        if st.button("⬇️ Scroll Down", use_container_width=True):
            send_scroll(-1)

    st.divider()
    st.markdown("**Type / Paste Text**")
    with st.form("type_form", clear_on_submit=True):
        typed_text = st.text_input("Type or paste text", placeholder="Enter command or text...")
        press_enter_after = st.checkbox("Press Enter after typing", value=True)
        submitted = st.form_submit_button("⌨️ Send Text", use_container_width=True)
        if submitted and typed_text:
            send_text(typed_text, press_enter_after)
            st.session_state.last_key_sent = f"text: {typed_text[:24]}"

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("↵ Enter", use_container_width=True):
            send_key("Enter")
            st.session_state.last_key_sent = "Enter"
    with c2:
        if st.button("⌫ Back", use_container_width=True):
            send_key("Backspace")
            st.session_state.last_key_sent = "Backspace"
    with c3:
        if st.button("Esc", use_container_width=True):
            send_key("Escape")
            st.session_state.last_key_sent = "Escape"

    c4, c5, c6 = st.columns(3)
    with c4:
        if st.button("Alt+Tab", use_container_width=True):
            send_key("alt_tab")
            st.session_state.last_key_sent = "Alt+Tab"
    with c5:
        if st.button("Copy", use_container_width=True):
            send_key("copy")
            st.session_state.last_key_sent = "Copy"
    with c6:
        if st.button("Menu/Win", use_container_width=True):
            send_key("super")
            st.session_state.last_key_sent = "Super"

    if mode == "virtual_mint":
        st.divider()
        st.markdown("**Quick Launch (Virtual Mint)**")
        q1, q2 = st.columns(2)
        with q1:
            if st.button("🐚 Terminal", use_container_width=True):
                env = os.environ.copy()
                env["DISPLAY"] = DISPLAY
                subprocess.Popen(["xfce4-terminal"], env=env)
        with q2:
            if st.button("🌐 Chrome", use_container_width=True):
                env = os.environ.copy()
                env["DISPLAY"] = DISPLAY
                browser_bin = find_browser_binary()
                if not browser_bin:
                    st.error("Chrome/Chromium not found. Add `chromium` to `packages.txt`.")
                else:
                    log_file = open(CHROME_LOG_PATH, "a", encoding="utf-8")
                    subprocess.Popen(
                        [
                            browser_bin,
                            "--no-sandbox",
                            "--disable-dev-shm-usage",
                            "--user-data-dir=/tmp/chrome-profile",
                            "about:blank",
                        ],
                        env=env,
                        stdout=log_file,
                        stderr=log_file,
                    )
                    st.session_state.last_key_sent = f"launch: {Path(browser_bin).name}"

top_c1, top_c2, top_c3 = st.columns([2, 6, 2])
with top_c1:
    toggle_txt = "🖥️ Exit Fullscreen" if st.session_state.fullscreen_ui else "⛶ Fullscreen View"
    if st.button(toggle_txt, key="top_fullscreen_btn", use_container_width=True):
        st.session_state.fullscreen_ui = not st.session_state.fullscreen_ui
        st.rerun()
with top_c2:
    if st.session_state.kb_enabled:
        with st.form("quick_line_form", clear_on_submit=True):
            q_col1, q_col2 = st.columns([8, 2])
            with q_col1:
                line_in = st.text_input(
                    "Personal Keyboard Line",
                    placeholder="Type text here and press Enter to send to desktop...",
                    label_visibility="collapsed",
                )
            with q_col2:
                send_line_btn = st.form_submit_button("Send ↵", use_container_width=True)
            if send_line_btn and line_in:
                send_text(line_in, press_enter=True)
                st.session_state.last_key_sent = f"line: {line_in[:24]}"
with top_c3:
    st.caption(f"Last input: `{st.session_state.last_key_sent}`")


def fetch_frame(preview_width: int):
    if mode == "virtual_mint":
        env = os.environ.copy()
        env["DISPLAY"] = DISPLAY
        subprocess.run(
            ["scrot", "-o", SCREENSHOT_PATH],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if os.path.exists(SCREENSHOT_PATH):
            img = Image.open(SCREENSHOT_PATH).convert("RGB")
        else:
            img = Image.new("RGB", (VIRTUAL_W, VIRTUAL_H), color=(24, 30, 27))
        return img, VIRTUAL_W, VIRTUAL_H, None

    if mode == "local_host":
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            return img, mon["width"], mon["height"], None

    try:
        res = requests.get(
            f"{st.session_state.remote_url}/screen",
            params={"q": 65, "max_w": max(preview_width, 1024)},
            headers={"X-Pin": st.session_state.remote_pin},
            timeout=5,
        )
        if res.status_code == 401:
            return None, 0, 0, "Invalid PIN (401 Unauthorized). Go back and re-enter your PIN."
        res.raise_for_status()
        data = res.json()
        img = Image.open(io.BytesIO(base64.b64decode(data["image"]))).convert("RGB")
        return img, int(data["w"]), int(data["h"]), None
    except Exception as exc:
        return None, 0, 0, f"Could not fetch screen from Host Agent: {exc}"


interval_arg = refresh_rate if auto_refresh else None


@st.fragment(run_every=interval_arg)
def desktop_screen_fragment(click_mode: str, width_px: int):
    img, real_w, real_h, err = fetch_frame(width_px)
    if err or img is None:
        st.error(err or "No frame available.")
        return

    st.caption(f"🖱️ Click anywhere on the screen below to **{click_mode}** ({real_w}x{real_h})")
    coords = streamlit_image_coordinates(img, width=width_px, key="desktop_screen")

    if coords is not None:
        raw_pair = (coords.get("x"), coords.get("y"))
        if raw_pair[0] is not None and raw_pair[1] is not None and raw_pair != st.session_state.last_coords:
            st.session_state.last_coords = raw_pair
            scale_x = real_w / float(width_px)
            rendered_h = img.height * (width_px / float(img.width))
            scale_y = real_h / float(rendered_h)
            target_x = int(raw_pair[0] * scale_x)
            target_y = int(raw_pair[1] * scale_y)
            send_mouse(target_x, target_y, click_mode)
            st.rerun(scope="fragment")


desktop_screen_fragment(click_type, display_w)
