import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageDraw
from streamlit_image_coordinates import streamlit_image_coordinates

st.set_page_config(
    page_title="Orin Linux Desktop",
    page_icon="🐧",
    layout="wide",
    initial_sidebar_state="expanded",
)

IS_LINUX = platform.system() == "Linux"
HAS_XVFB = IS_LINUX and bool(shutil.which("Xvfb"))

DISPLAY = ":99"
VIRTUAL_W, VIRTUAL_H = 1280, 720
SCREENSHOT_PATH = "/tmp/desktop.png"
WALLPAPER_PATH = "/tmp/linux_wallpaper.png"
CHROME_LOG_PATH = "/tmp/chrome.log"
CHROME_PROFILE_DIR = "/tmp/chrome-profile"
KEY_COMP_DIR = Path("/tmp/streamlit_key_listener")

for key, default in {
    "launched": False,
    "fullscreen_ui": False,
    "kb_enabled": True,
    "last_input": "None",
    "last_coords": None,
    "last_key_event_id": None,
    "status_note": "",
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


def linux_env() -> dict[str, str]:
    env = os.environ.copy()
    env["DISPLAY"] = DISPLAY
    return env


def find_browser_binary() -> str | None:
    for candidate in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
    ):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def cleanup_chrome_locks(profile_dir: str = CHROME_PROFILE_DIR) -> None:
    profile_path = Path(profile_dir)
    if not profile_path.exists():
        return
    for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        lock_file = profile_path / lock_name
        if lock_file.is_symlink() or lock_file.exists():
            try:
                lock_file.unlink()
            except OSError:
                pass


def install_chrome_now() -> tuple[bool, str]:
    if not IS_LINUX:
        return False, "Linux environment required."
    if find_browser_binary():
        return True, "Browser already installed."

    arch_res = subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True)
    arch = (arch_res.stdout or "amd64").strip()
    if arch not in ("amd64", "arm64"):
        return False, f"Unsupported architecture for Chrome .deb: {arch}"

    deb_path = f"/tmp/google-chrome-stable_current_{arch}.deb"
    url = f"https://dl.google.com/linux/direct/google-chrome-stable_current_{arch}.deb"
    cmd = (
        "set -e\n"
        "export DEBIAN_FRONTEND=noninteractive\n"
        f'curl -fsSL "{url}" -o "{deb_path}"\n'
        "apt-get update -qq\n"
        f'apt-get install -y -qq "{deb_path}"\n'
    )
    res = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
    if res.returncode == 0 and find_browser_binary():
        return True, "Google Chrome installed."

    err_tail = (res.stderr or res.stdout or "Unknown error")[-400:]
    return False, f"Chrome install failed: {err_tail}"


def configure_default_browser() -> None:
    browser_bin = find_browser_binary()
    if not browser_bin:
        return

    env = linux_env()
    subprocess.run(
        ["xfconf-query", "-c", "xfce4-mime-helper", "-p", "/web-browser", "-s", browser_bin],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    wrapper_script = (
        "#!/usr/bin/env bash\n"
        f'exec "{browser_bin}" --no-sandbox --disable-setuid-sandbox --disable-dev-shm-usage "$@"\n'
    )
    wrapper_path = Path("/usr/local/bin/www-browser")
    try:
        wrapper_path.write_text(wrapper_script, encoding="utf-8")
        wrapper_path.chmod(0o755)
    except OSError:
        local_bin = Path.home() / ".local/bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        local_wrapper = local_bin / "www-browser"
        local_wrapper.write_text(wrapper_script, encoding="utf-8")
        local_wrapper.chmod(0o755)


@st.cache_resource(show_spinner="Preparing browser for Linux desktop...")
def ensure_browser_ready() -> bool:
    ok, _ = install_chrome_now()
    configure_default_browser()
    return ok


def launch_browser_on_display(display: str = DISPLAY) -> tuple[bool, str]:
    configure_default_browser()
    browser_bin = find_browser_binary()
    if not browser_bin:
        return False, "No browser found. Click 'Install Chrome' first."

    cleanup_chrome_locks(CHROME_PROFILE_DIR)
    Path(CHROME_PROFILE_DIR).mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["DISPLAY"] = display

    args = [
        browser_bin,
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        f"--user-data-dir={CHROME_PROFILE_DIR}",
        "--window-size=1024,680",
        "about:blank",
    ]

    log_fp = open(CHROME_LOG_PATH, "a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            args,
            env=env,
            stdout=log_fp,
            stderr=log_fp,
            start_new_session=True,
        )
    finally:
        log_fp.close()

    time.sleep(1.5)
    if proc.poll() is not None:
        tail = ""
        if os.path.exists(CHROME_LOG_PATH):
            tail = Path(CHROME_LOG_PATH).read_text(encoding="utf-8", errors="ignore")[-400:]
        return False, f"Browser exited early (code {proc.returncode}): {tail}"

    return True, f"Opened {Path(browser_bin).name}"


def generate_wallpaper() -> None:
    if os.path.exists(WALLPAPER_PATH):
        return
    img = Image.new("RGB", (VIRTUAL_W, VIRTUAL_H), color=(20, 26, 29))
    draw = ImageDraw.Draw(img)
    for r in range(360, 0, -4):
        shade = int(26 + (360 - r) * 0.08)
        draw.ellipse(
            (
                VIRTUAL_W // 2 - r * 1.4,
                VIRTUAL_H // 2 - r,
                VIRTUAL_W // 2 + r * 1.4,
                VIRTUAL_H // 2 + r,
            ),
            fill=(20, shade + 10, 32),
        )
    cx, cy = VIRTUAL_W // 2, VIRTUAL_H // 2 - 20
    draw.ellipse(
        (cx - 58, cy - 58, cx + 58, cy + 58),
        fill=(62, 166, 214),
        outline=(255, 255, 255),
        width=4,
    )
    draw.text((cx - 26, cy - 14), "LX", fill=(18, 22, 26))
    draw.text((cx - 56, cy + 72), "Linux Desktop", fill=(200, 218, 228))
    img.save(WALLPAPER_PATH)


def apply_wallpaper(image_path: str) -> None:
    env = linux_env()
    res = subprocess.run(
        ["xfconf-query", "-c", "xfce4-desktop", "-l"],
        env=env,
        capture_output=True,
        text=True,
    )
    if res.returncode == 0:
        for prop in res.stdout.splitlines():
            if prop.endswith("/last-image"):
                subprocess.run(
                    ["xfconf-query", "-c", "xfce4-desktop", "-p", prop, "-s", image_path],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
    subprocess.run(
        ["xfdesktop", "--reload"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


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


@st.cache_resource
def start_linux_desktop() -> bool:
    generate_wallpaper()
    env = linux_env()

    subprocess.Popen(
        ["Xvfb", DISPLAY, "-screen", "0", f"{VIRTUAL_W}x{VIRTUAL_H}x24"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not wait_for_x11(DISPLAY, timeout=5.0):
        return False

    ensure_browser_ready()

    xfce_cmd = (
        ["dbus-run-session", "--", "startxfce4"]
        if shutil.which("dbus-run-session")
        else ["startxfce4"]
    )
    subprocess.Popen(xfce_cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.0)

    configure_default_browser()

    xfconf_cmds = [
        ["xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName", "-s", "Adwaita-dark"],
        ["xfconf-query", "-c", "xsettings", "-p", "/Net/IconThemeName", "-s", "Papirus-Dark"],
        ["xfconf-query", "-c", "xfce4-panel", "-p", "/panels/panel-1/position", "-s", "p=8;x=640;y=704"],
        ["xfconf-query", "-c", "xfce4-panel", "-p", "/panels/panel-1/size", "-s", "34"],
    ]
    for cmd in xfconf_cmds:
        subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    apply_wallpaper(WALLPAPER_PATH)
    return True


def send_mouse(x: int, y: int, action: str) -> None:
    env = linux_env()
    subprocess.run(["xdotool", "mousemove", str(x), str(y)], env=env)
    if action == "Left Click":
        subprocess.run(["xdotool", "click", "1"], env=env)
    elif action == "Double Click":
        subprocess.run(["xdotool", "click", "--repeat", "2", "1"], env=env)
    elif action == "Right Click":
        subprocess.run(["xdotool", "click", "3"], env=env)


def send_scroll(direction: int) -> None:
    env = linux_env()
    subprocess.run(["xdotool", "click", "4" if direction > 0 else "5"], env=env)


def send_text(text: str, press_enter: bool = False) -> None:
    env = linux_env()
    if text:
        subprocess.run(["xdotool", "type", "--delay", "5", text], env=env)
    if press_enter:
        subprocess.run(["xdotool", "key", "Return"], env=env)


def send_key(key_name: str) -> None:
    env = linux_env()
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


@st.cache_resource
def get_key_listener_component():
    KEY_COMP_DIR.mkdir(parents=True, exist_ok=True)
    index_html = KEY_COMP_DIR / "index.html"
    index_html.write_text(
        """<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <style>
    body {
      margin: 0;
      padding: 6px 10px;
      background: #1e2225;
      color: #cfd6dc;
      font-family: sans-serif;
      font-size: 12px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      border: 1px solid #343a40;
      border-radius: 6px;
      box-sizing: border-box;
      user-select: none;
      cursor: pointer;
    }
    body:focus {
      outline: 1px solid #3ea6d6;
    }
    .badge {
      padding: 2px 7px;
      border-radius: 4px;
      font-weight: 600;
      font-size: 11px;
    }
    .on { background: #1f4e36; color: #7ee2a8; }
    .off { background: #4a2328; color: #f59aa2; }
  </style>
</head>
<body tabindex="0">
  <span id="status-text">Physical Keyboard Capture</span>
  <span id="state-badge" class="badge off">OFF</span>

  <script>
    let enabled = false;
    let seq = 0;

    function sendToStreamlit(data) {
      window.parent.postMessage({
        isStreamlitMessage: true,
        type: "streamlit:setComponentValue",
        value: data
      }, "*");
    }

    function notifyReady() {
      window.parent.postMessage({
        isStreamlitMessage: true,
        type: "streamlit:componentReady",
        apiVersion: 1
      }, "*");
    }

    function shouldIgnoreTarget(target) {
      if (!target) return false;
      const tag = (target.tagName || "").toLowerCase();
      return tag === "input" || tag === "textarea" || tag === "select" || target.isContentEditable;
    }

    document.body.addEventListener("click", function() {
      document.body.focus();
    });

    window.addEventListener("message", function(event) {
      const data = event.data;
      if (!data || data.type !== "streamlit:render") return;
      const args = data.args || {};
      enabled = Boolean(args.enabled);
      const badge = document.getElementById("state-badge");
      const status = document.getElementById("status-text");
      if (enabled) {
        badge.textContent = "LISTENING";
        badge.className = "badge on";
        status.textContent = "Click this bar, then type keys";
      } else {
        badge.textContent = "PAUSED";
        badge.className = "badge off";
        status.textContent = "Keyboard capture is OFF";
      }
      window.parent.postMessage({
        isStreamlitMessage: true,
        type: "streamlit:setFrameHeight",
        height: 36
      }, "*");
    });

    function handleKeyDown(e) {
      if (!enabled) return;
      if (shouldIgnoreTarget(e.target)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;

      const specialKeys = [
        "Enter", "Backspace", "Tab", "Escape",
        "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Delete"
      ];

      let keyToSend = null;
      if (specialKeys.includes(e.key)) {
        keyToSend = e.key;
        if (["Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Backspace"].includes(e.key)) {
          e.preventDefault();
        }
      } else if (e.key.length === 1) {
        keyToSend = e.key;
        if (e.key === " ") {
          e.preventDefault();
        }
      }

      if (keyToSend !== null) {
        e.stopPropagation();
        seq += 1;
        sendToStreamlit({
          id: seq + "-" + Date.now() + "-" + Math.random().toString(36).slice(2, 7),
          key: keyToSend,
          ts: Date.now()
        });
      }
    }

    window.addEventListener("keydown", handleKeyDown, true);
    document.addEventListener("keydown", handleKeyDown, true);

    notifyReady();
  </script>
</body>
</html>
""",
        encoding="utf-8",
    )
    return components.declare_component("orin_key_listener", path=str(KEY_COMP_DIR))


def fetch_frame() -> tuple[Image.Image, int, int]:
    env = linux_env()
    subprocess.run(
        ["scrot", "-o", SCREENSHOT_PATH],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if os.path.exists(SCREENSHOT_PATH):
        img = Image.open(SCREENSHOT_PATH).convert("RGB")
    else:
        img = Image.new("RGB", (VIRTUAL_W, VIRTUAL_H), color=(20, 26, 29))
    return img, VIRTUAL_W, VIRTUAL_H


if st.session_state.fullscreen_ui and st.session_state.launched:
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
    .launch-card {{
        background: #23272a;
        border: 1px solid #383e42;
        border-radius: 12px;
        padding: 24px;
        max-width: 640px;
        margin: 0 auto;
    }}
</style>
""",
    unsafe_allow_html=True,
)

# ==============================================================================
# 1. LAUNCH SCREEN
# ==============================================================================
if not st.session_state.launched:
    st.markdown("<h1 style='text-align:center;'>🐧 Orin Linux Desktop</h1>", unsafe_allow_html=True)
    st.markdown(
        "<p style='text-align:center; color:#9aa0a6; font-size:16px;'>Full Linux desktop environment running in your browser.</p>",
        unsafe_allow_html=True,
    )
    st.write("")
    st.markdown(
        """
        <div class="launch-card">
            <h2>🐧 Linux XFCE Desktop</h2>
            <p style="color:#b0b7bd;">
                Starts a complete Linux X11/XFCE session with terminal, desktop controls, and browser support.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.write("")
    _, center_col, _ = st.columns([2, 3, 2])
    with center_col:
        if st.button("🚀 Start Linux Desktop", use_container_width=True, type="primary"):
            st.session_state.launched = True
            st.session_state.last_coords = None
            st.rerun()
    st.stop()


# ==============================================================================
# 2. LINUX DESKTOP SESSION
# ==============================================================================
if not HAS_XVFB:
    st.error("Linux with Xvfb is required to run the Linux desktop session.")
    if st.button("⬅️ Back to Start"):
        st.session_state.launched = False
        st.session_state.fullscreen_ui = False
        st.rerun()
    st.stop()

if not start_linux_desktop():
    st.error("Failed to initialize X11 display :99.")
    st.stop()

with st.sidebar:
    st.markdown("### 🐧 Orin Linux Desktop")
    if st.button("⬅️ Back to Start", use_container_width=True):
        st.session_state.launched = False
        st.session_state.fullscreen_ui = False
        st.rerun()

    fs_label = "🖥️ Exit Fullscreen Layout" if st.session_state.fullscreen_ui else "⛶ Enter Fullscreen Layout"
    if st.button(fs_label, use_container_width=True):
        st.session_state.fullscreen_ui = not st.session_state.fullscreen_ui
        st.rerun()

    st.success(f"Display: {DISPLAY} ({VIRTUAL_W}x{VIRTUAL_H})")
    if st.session_state.status_note:
        st.caption(st.session_state.status_note)

    st.divider()
    st.markdown("**Keyboard & Display**")
    kb_label = "⌨️ Keyboard Input: ON" if st.session_state.kb_enabled else "🚫 Keyboard Input: OFF"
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
        typed_text = st.text_input("Type or paste text", placeholder="Enter Linux command or text...")
        press_enter_after = st.checkbox("Press Enter after typing", value=True)
        submitted = st.form_submit_button("⌨️ Send Text", use_container_width=True)
        if submitted and typed_text:
            send_text(typed_text, press_enter_after)
            st.session_state.last_input = f"text: {typed_text[:24]}"

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("↵ Enter", use_container_width=True):
            send_key("Enter")
            st.session_state.last_input = "Enter"
    with c2:
        if st.button("⌫ Back", use_container_width=True):
            send_key("Backspace")
            st.session_state.last_input = "Backspace"
    with c3:
        if st.button("Esc", use_container_width=True):
            send_key("Escape")
            st.session_state.last_input = "Escape"

    c4, c5, c6 = st.columns(3)
    with c4:
        if st.button("Alt+Tab", use_container_width=True):
            send_key("alt_tab")
            st.session_state.last_input = "Alt+Tab"
    with c5:
        if st.button("Copy", use_container_width=True):
            send_key("copy")
            st.session_state.last_input = "Copy"
    with c6:
        if st.button("Super", use_container_width=True):
            send_key("super")
            st.session_state.last_input = "Super"

    st.divider()
    st.markdown("**Apps**")
    q1, q2 = st.columns(2)
    with q1:
        if st.button("🐚 Terminal", use_container_width=True):
            subprocess.Popen(
                ["xfce4-terminal"],
                env=linux_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            st.session_state.last_input = "launch: terminal"
    with q2:
        if st.button("🌐 Chrome", use_container_width=True):
            ok, msg = launch_browser_on_display(DISPLAY)
            if ok:
                st.session_state.last_input = msg
                st.session_state.status_note = ""
            else:
                st.session_state.status_note = msg
                st.error(msg)

    if not find_browser_binary():
        if st.button("⬇️ Install Chrome", use_container_width=True):
            st.cache_resource.clear()
            with st.spinner("Installing Google Chrome..."):
                ok, msg = install_chrome_now()
                if ok:
                    configure_default_browser()
            if ok:
                st.session_state.status_note = msg
                st.rerun()
            else:
                st.error(msg)

    st.divider()
    st.markdown("**Wallpaper**")
    uploaded_bg = st.file_uploader("Upload background image", type=["png", "jpg", "jpeg"])
    if uploaded_bg is not None:
        custom_bg_path = "/tmp/custom_wallpaper.png"
        Image.open(uploaded_bg).convert("RGB").resize((VIRTUAL_W, VIRTUAL_H)).save(custom_bg_path)
        apply_wallpaper(custom_bg_path)
        st.session_state.last_input = "wallpaper updated"
        st.success("Wallpaper applied!")

top_c1, top_c2, top_c3 = st.columns([2, 6, 2])
with top_c1:
    toggle_txt = "🖥️ Exit Fullscreen" if st.session_state.fullscreen_ui else "⛶ Fullscreen View"
    if st.button(toggle_txt, key="top_fullscreen_btn", use_container_width=True):
        st.session_state.fullscreen_ui = not st.session_state.fullscreen_ui
        st.rerun()
with top_c2:
    key_listener = get_key_listener_component()
    key_payload = key_listener(enabled=st.session_state.kb_enabled, key="physical_key_listener")
    if isinstance(key_payload, dict) and st.session_state.kb_enabled:
        ev_id = key_payload.get("id")
        ev_key = key_payload.get("key")
        if ev_id is not None and ev_id != st.session_state.last_key_event_id and ev_key:
            st.session_state.last_key_event_id = ev_id
            send_key(str(ev_key))
            st.session_state.last_input = f"key: {ev_key}"

    if st.session_state.kb_enabled:
        with st.form("quick_line_form", clear_on_submit=True):
            q_col1, q_col2 = st.columns([8, 2])
            with q_col1:
                line_in = st.text_input(
                    "Personal Keyboard Line",
                    placeholder="Type a command or text and press Enter...",
                    label_visibility="collapsed",
                )
            with q_col2:
                send_line_btn = st.form_submit_button("Send ↵", use_container_width=True)
            if send_line_btn and line_in:
                send_text(line_in, press_enter=True)
                st.session_state.last_input = f"line: {line_in[:24]}"
with top_c3:
    st.caption(f"Last input: `{st.session_state.last_input}`")

interval_arg = refresh_rate if auto_refresh else None


@st.fragment(run_every=interval_arg)
def desktop_screen_fragment(click_mode: str, width_px: int) -> None:
    img, real_w, real_h = fetch_frame()
    st.caption(f"🖱️ Click anywhere on the Linux desktop below to **{click_mode}** ({real_w}x{real_h})")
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
