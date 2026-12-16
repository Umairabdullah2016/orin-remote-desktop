import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

import streamlit as st
from PIL import Image, ImageDraw
from streamlit_image_coordinates import streamlit_image_coordinates

st.set_page_config(
    page_title="Orin Virtual Desktop",
    page_icon="🍃",
    layout="wide",
    initial_sidebar_state="expanded",
)

OS_NAME = platform.system()
CAN_RUN_VIRTUAL_MINT = (OS_NAME == "Linux") and bool(shutil.which("Xvfb"))

DISPLAY = ":99"
VIRTUAL_W, VIRTUAL_H = 1280, 720
SCREENSHOT_PATH = "/tmp/desktop.png"
WALLPAPER_PATH = "/tmp/mint_wallpaper.png"
CHROME_LOG_PATH = "/tmp/chrome.log"
CHROME_PROFILE_DIR = "/tmp/chrome-profile"

for key, default in {
    "launched": False,
    "fullscreen_ui": False,
    "kb_enabled": True,
    "last_key_sent": "None",
    "last_coords": None,
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


def find_browser_binary() -> str | None:
    for candidate in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def cleanup_chrome_locks(profile_dir: str = CHROME_PROFILE_DIR):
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


def launch_chrome_on_display(display: str = DISPLAY) -> tuple[bool, str]:
    browser_bin = find_browser_binary()
    if not browser_bin:
        return False, "Google Chrome / Chromium is not installed. Click 'Install / Repair Chrome' first."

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
        return False, f"Chrome exited early (code {proc.returncode}). Log: {tail}"

    return True, f"Launched {Path(browser_bin).name}"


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


def install_chrome_now() -> tuple[bool, str]:
    if platform.system() != "Linux":
        return False, "Linux is required."
    if find_browser_binary():
        return True, "Chrome is already installed."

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
        return True, "Installed Google Chrome successfully."

    err_tail = (res.stderr or res.stdout or "Unknown error")[-400:]
    return False, f"Chrome install failed: {err_tail}"


@st.cache_resource(show_spinner="Installing Google Chrome...")
def ensure_chrome_installed() -> bool:
    ok, _ = install_chrome_now()
    return ok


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
