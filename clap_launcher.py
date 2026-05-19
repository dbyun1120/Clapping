"""Launch a prepared desktop workspace after detecting a double clap."""

import ctypes
import os
import subprocess
import time
from ctypes import wintypes

import numpy as np
import sounddevice as sd


# =========================
# Audio Detection Settings
# =========================

SAMPLE_RATE = 44100
BLOCK_SIZE = 2048
CLAP_THRESHOLD = 0.35
RESET_THRESHOLD = 0.10
DOUBLE_CLAP_WINDOW = 1.0


# =========================
# Window Management Settings
# =========================

WINDOW_FIND_TIMEOUT = 6.0
WINDOW_RETRY_DELAY = 0.05
APP_LAUNCH_GAP = 0.15
SNAP_RETRY_COUNT = 4
SNAP_VERIFY_TOLERANCE = 16
FOREGROUND_RETRY_DELAY = 0.08
FAST_PLACE_DELAYS = [0.0, 0.03, 0.08]
MIN_MONITOR_COUNT = 2


# =========================
# App Paths
# =========================

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

BACKGROUND_AUDIO_ALIAS = "clap_background_audio"


def first_existing_path(candidates, app_name, where_name=None):
    """Return the first existing path from a list of candidates."""
    for path in candidates:
        if os.path.exists(path):
            return path

    if where_name:
        try:
            result = subprocess.check_output(
                ["where", where_name],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            for line in result.splitlines():
                line = line.strip()
                if line and os.path.exists(line):
                    return line
        except Exception:
            pass

    raise FileNotFoundError(f"Could not find {app_name}. Checked: {candidates}")


def resolve_app_paths():
    chrome_path = first_existing_path(CHROME_CANDIDATES, "Chrome", "chrome")
    return chrome_path


# =========================
# Launch Targets
# =========================

TARGETS = [
    {
        "type": "chrome_url",
        "value": "https://waterlooworks.uwaterloo.ca/myAccount/dashboard.htm",
        "preferred_monitor": "external",
    },
    {
        "type": "chrome_url",
        "value": "https://docs.google.com/document/u/0/?tgif=d",
        "preferred_monitor": "external",
    },
    {
        "type": "chrome_url",
        "value": "https://chatgpt.com/",
    },
    {
        "type": "chrome_url",
        "value": "https://claude.ai/new",
    },
    {
        "type": "background_audio_file",
        "value": (
            r"C:\Users\dbyun\Downloads\The Clash - Should I Stay or Should I Go "
            r"(Official Audio) - The Clash (128k).mp3"
        ),
    },
]


# =========================
# Windows API Setup
# =========================


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


user32 = ctypes.windll.user32
winmm = ctypes.windll.winmm
dwmapi = ctypes.windll.dwmapi

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)


def configure_dpi_awareness():
    """Use per-monitor DPI awareness when Windows supports it."""
    try:
        if user32.SetProcessDpiAwarenessContext(
            DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        ):
            return
    except Exception:
        pass

    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


configure_dpi_awareness()


def get_monitors_work_area():
    monitors = []

    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def callback(hMonitor, hdcMonitor, lprcMonitor, dwData):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(hMonitor, ctypes.byref(info))

        monitors.append(
            {
                "left": info.rcWork.left,
                "top": info.rcWork.top,
                "right": info.rcWork.right,
                "bottom": info.rcWork.bottom,
                "width": info.rcWork.right - info.rcWork.left,
                "height": info.rcWork.bottom - info.rcWork.top,
                "is_primary": bool(info.dwFlags & 1),
            }
        )
        return True

    user32.EnumDisplayMonitors(
        0,
        0,
        MONITORENUMPROC(callback),
        0,
    )

    if not monitors:
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)
        monitors.append(
            {
                "left": 0,
                "top": 0,
                "right": width,
                "bottom": height,
                "width": width,
                "height": height,
                "is_primary": True,
            }
        )

    return monitors


def monitor_area(monitor):
    return monitor["width"] * monitor["height"]


def vertical_overlap(a, b):
    return max(0, min(a["bottom"], b["bottom"]) - max(a["top"], b["top"]))


def horizontal_gap(a, b):
    if a["right"] < b["left"]:
        return b["left"] - a["right"]
    if b["right"] < a["left"]:
        return a["left"] - b["right"]
    return 0


def score_monitor_match(primary, candidate):
    overlap = vertical_overlap(primary, candidate)
    overlap_ratio = overlap / max(1, min(primary["height"], candidate["height"]))
    gap = horizontal_gap(primary, candidate)

    return (
        overlap_ratio,
        -gap,
        monitor_area(candidate),
    )


def pick_primary_and_second_monitor(monitors):
    primary = None

    for m in monitors:
        if m["is_primary"]:
            primary = m
            break

    if primary is None:
        primary = monitors[0]

    others = [m for m in monitors if m is not primary]

    if others:
        second = max(others, key=lambda m: score_monitor_match(primary, m))
    else:
        second = None

    return primary, second


def build_half_slots_for_monitor(monitor):
    left_width = monitor["width"] // 2
    right_width = monitor["width"] - left_width

    return [
        {
            "x": monitor["left"],
            "y": monitor["top"],
            "width": left_width,
            "height": monitor["height"],
            "monitor": monitor,
            "snap_horizontal": "left",
            "snap_vertical": None,
        },
        {
            "x": monitor["left"] + left_width,
            "y": monitor["top"],
            "width": right_width,
            "height": monitor["height"],
            "monitor": monitor,
            "snap_horizontal": "right",
            "snap_vertical": None,
        },
    ]


def has_required_monitor_setup(monitors=None):
    if monitors is None:
        monitors = get_monitors_work_area()

    return len(monitors) >= MIN_MONITOR_COUNT


def build_slots(monitors=None):
    if monitors is None:
        monitors = get_monitors_work_area()

    if not has_required_monitor_setup(monitors):
        raise RuntimeError("This launcher requires at least two monitors.")

    primary, second = pick_primary_and_second_monitor(monitors)

    return build_half_slots_for_monitor(primary) + build_half_slots_for_monitor(second)


def get_target_monitor_preference(target):
    return target.get("preferred_monitor", "any")


def split_slots_by_monitor(slots):
    primary_slots = []
    external_slots = []

    for slot in slots:
        if slot["monitor"]["is_primary"]:
            primary_slots.append(slot)
        else:
            external_slots.append(slot)

    return primary_slots, external_slots


def build_target_slot_plan(targets, slots):
    primary_slots, external_slots = split_slots_by_monitor(slots)

    if not external_slots:
        return list(zip(targets[: len(slots)], slots))

    remaining_primary_slots = list(primary_slots)
    remaining_external_slots = list(external_slots)
    target_slot_plan = []
    unassigned_targets = []

    for target in targets:
        preference = get_target_monitor_preference(target)

        if preference == "external" and remaining_external_slots:
            slot = remaining_external_slots.pop(0)
            target_slot_plan.append((target, slot))
            continue

        if preference == "primary" and remaining_primary_slots:
            slot = remaining_primary_slots.pop(0)
            target_slot_plan.append((target, slot))
            continue

        unassigned_targets.append(target)

    remaining_slots = remaining_primary_slots + remaining_external_slots

    for target, slot in zip(unassigned_targets, remaining_slots):
        target_slot_plan.append((target, slot))

    return target_slot_plan


# =========================
# Window Enumeration
# =========================


def get_window_text(hwnd):
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""

    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def get_window_rect(hwnd):
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return {
        "left": rect.left,
        "top": rect.top,
        "right": rect.right,
        "bottom": rect.bottom,
        "width": rect.right - rect.left,
        "height": rect.bottom - rect.top,
    }


def get_extended_frame_bounds(hwnd):
    rect = wintypes.RECT()
    result = dwmapi.DwmGetWindowAttribute(
        hwnd,
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )

    if result != 0:
        return get_window_rect(hwnd)

    return {
        "left": rect.left,
        "top": rect.top,
        "right": rect.right,
        "bottom": rect.bottom,
        "width": rect.right - rect.left,
        "height": rect.bottom - rect.top,
    }


def get_top_level_windows():
    windows = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, lParam):
        if not user32.IsWindowVisible(hwnd):
            return True

        if user32.GetParent(hwnd) != 0:
            return True

        title = get_window_text(hwnd)
        if not title.strip():
            return True

        rect = get_window_rect(hwnd)
        if rect["width"] < 120 or rect["height"] < 120:
            return True

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        windows.append(
            {
                "hwnd": hwnd,
                "pid": pid.value,
                "title": title,
                "rect": rect,
            }
        )
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return windows


def get_window_snapshot():
    return {w["hwnd"] for w in get_top_level_windows()}


def get_new_windows(before_handles):
    return [w for w in get_top_level_windows() if w["hwnd"] not in before_handles]


def choose_best_new_window(before_handles):
    candidates = []
    for w in get_top_level_windows():
        if w["hwnd"] not in before_handles:
            candidates.append(w)

    if not candidates:
        return None

    return max(
        candidates,
        key=lambda w: (w["rect"]["width"] * w["rect"]["height"], len(w["title"])),
    )


def wait_for_new_window(before_handles, timeout=WINDOW_FIND_TIMEOUT):
    deadline = time.time() + timeout

    while time.time() < deadline:
        match = choose_best_new_window(before_handles)
        if match is not None:
            return match
        time.sleep(WINDOW_RETRY_DELAY)

    return None


def wait_for_new_windows(before_handles, expected_count, timeout=WINDOW_FIND_TIMEOUT):
    deadline = time.time() + timeout
    best_matches = []

    while time.time() < deadline:
        matches = get_new_windows(before_handles)

        if len(matches) > len(best_matches):
            best_matches = matches

        if len(matches) >= expected_count:
            return matches

        time.sleep(WINDOW_RETRY_DELAY)

    return best_matches


# =========================
# Window Positioning
# =========================

VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_SHIFT = 0x10
VK_LWIN = 0x5B
KEYEVENTF_KEYUP = 0x0002


def press_win_arrow(vk_code):
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(vk_code, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.02)
    user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.06)


def press_win_shift_arrow(vk_code):
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(VK_SHIFT, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(vk_code, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.02)
    user32.keybd_event(VK_SHIFT, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.02)
    user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.08)


def activate_window(hwnd, attempts=6):
    SW_RESTORE = 9
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001

    for _ in range(attempts):
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        user32.SetForegroundWindow(hwnd)
        time.sleep(FOREGROUND_RETRY_DELAY)

        if user32.GetForegroundWindow() == hwnd:
            return True

    return False


def move_window_to_monitor(hwnd, monitor):
    SWP_NOZORDER = 0x0004
    SWP_SHOWWINDOW = 0x0040

    seed_width = max(500, monitor["width"] // 2)
    seed_height = max(500, monitor["height"] // 2)
    seed_x = monitor["left"] + (monitor["width"] - seed_width) // 2
    seed_y = monitor["top"] + (monitor["height"] - seed_height) // 2

    user32.SetWindowPos(
        hwnd,
        0,
        seed_x,
        seed_y,
        seed_width,
        seed_height,
        SWP_NOZORDER | SWP_SHOWWINDOW,
    )
    time.sleep(0.08)


def get_window_monitor(hwnd):
    MONITOR_DEFAULTTONEAREST = 2
    hmonitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)

    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmonitor, ctypes.byref(info))

    return {
        "left": info.rcWork.left,
        "top": info.rcWork.top,
        "right": info.rcWork.right,
        "bottom": info.rcWork.bottom,
        "width": info.rcWork.right - info.rcWork.left,
        "height": info.rcWork.bottom - info.rcWork.top,
        "is_primary": bool(info.dwFlags & 1),
    }


def move_window_to_target_monitor(hwnd, target_monitor):
    for _ in range(3):
        current_monitor = get_window_monitor(hwnd)

        if (
            current_monitor["left"] == target_monitor["left"]
            and current_monitor["top"] == target_monitor["top"]
            and current_monitor["right"] == target_monitor["right"]
            and current_monitor["bottom"] == target_monitor["bottom"]
        ):
            return

        if target_monitor["left"] > current_monitor["left"]:
            press_win_shift_arrow(VK_RIGHT)
        elif target_monitor["left"] < current_monitor["left"]:
            press_win_shift_arrow(VK_LEFT)
        else:
            break

        time.sleep(0.12)


def rect_matches_slot(actual_rect, slot):
    expected = {
        "left": slot["x"],
        "top": slot["y"],
        "right": slot["x"] + slot["width"],
        "bottom": slot["y"] + slot["height"],
    }

    return all(
        abs(actual_rect[key] - expected[key]) <= SNAP_VERIFY_TOLERANCE
        for key in expected
    )


def place_window_fast(hwnd, rect):
    SW_RESTORE = 9
    SWP_NOZORDER = 0x0004
    SWP_SHOWWINDOW = 0x0040
    SWP_NOACTIVATE = 0x0010

    user32.ShowWindow(hwnd, SW_RESTORE)

    for delay in FAST_PLACE_DELAYS:
        if delay > 0:
            time.sleep(delay)

        window_rect = get_window_rect(hwnd)
        frame_rect = get_extended_frame_bounds(hwnd)

        left_inset = max(0, frame_rect["left"] - window_rect["left"])
        top_inset = max(0, frame_rect["top"] - window_rect["top"])
        right_inset = max(0, window_rect["right"] - frame_rect["right"])
        bottom_inset = max(0, window_rect["bottom"] - frame_rect["bottom"])

        user32.SetWindowPos(
            hwnd,
            0,
            rect["x"] - left_inset,
            rect["y"] - top_inset,
            rect["width"] + left_inset + right_inset,
            rect["height"] + top_inset + bottom_inset,
            SWP_NOZORDER | SWP_SHOWWINDOW | SWP_NOACTIVATE,
        )

    return rect_matches_slot(get_extended_frame_bounds(hwnd), rect)


def snap_window(hwnd, rect):
    monitor = rect["monitor"]

    if place_window_fast(hwnd, rect):
        return

    for _ in range(SNAP_RETRY_COUNT):
        move_window_to_monitor(hwnd, monitor)
        activate_window(hwnd)
        move_window_to_target_monitor(hwnd, monitor)
        activate_window(hwnd)

        if rect["snap_horizontal"] == "left":
            press_win_arrow(VK_LEFT)
        else:
            press_win_arrow(VK_RIGHT)

        if rect["snap_vertical"] == "up":
            press_win_arrow(VK_UP)
        elif rect["snap_vertical"] == "down":
            press_win_arrow(VK_DOWN)

        time.sleep(0.18)
        actual_rect = get_extended_frame_bounds(hwnd)

        if rect_matches_slot(actual_rect, rect):
            return

    raise RuntimeError(
        f"Snap verification failed: {get_extended_frame_bounds(hwnd)} vs {rect}"
    )


def mci_send_string(command):
    error_code = winmm.mciSendStringW(command, None, 0, 0)
    if error_code != 0:
        raise RuntimeError(f"MCI command failed ({error_code}): {command}")


def play_audio_in_background(audio_path):
    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    try:
        mci_send_string(f"close {BACKGROUND_AUDIO_ALIAS}")
    except Exception:
        pass

    mci_send_string(f'open "{audio_path}" type mpegvideo alias {BACKGROUND_AUDIO_ALIAS}')
    mci_send_string(f"play {BACKGROUND_AUDIO_ALIAS} from 0")


def rect_center(rect, x_key, y_key):
    return (
        rect[x_key] + (rect["width"] / 2.0),
        rect[y_key] + (rect["height"] / 2.0),
    )


def assign_windows_to_slots(windows, slots):
    remaining_windows = list(windows)
    assignments = []

    for slot in slots:
        if not remaining_windows:
            break

        slot_center = rect_center(slot, "x", "y")
        best_window = min(
            remaining_windows,
            key=lambda window: (
                rect_center(window["rect"], "left", "top")[0] - slot_center[0]
            )
            ** 2
            + (rect_center(window["rect"], "left", "top")[1] - slot_center[1])
            ** 2,
        )

        assignments.append((best_window, slot))
        remaining_windows.remove(best_window)

    return assignments


# =========================
# App Launching
# =========================


def target_uses_slot(target):
    return target["type"] != "background_audio_file"


def open_target(target, chrome_path, slot_rect=None):
    target_type = target["type"]
    value = target["value"]

    creationflags = 0
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        creationflags |= subprocess.CREATE_NEW_PROCESS_GROUP

    if target_type == "chrome_url":
        launch_args = [
            chrome_path,
            "--new-window",
            "--disable-session-crashed-bubble",
            "--disable-features=Translate,MediaRouter",
        ]

        if slot_rect is not None:
            launch_args.extend(
                [
                    f"--window-position={slot_rect['x']},{slot_rect['y']}",
                    f"--window-size={slot_rect['width']},{slot_rect['height']}",
                ]
            )

        launch_args.append(value)

        subprocess.Popen(
            launch_args,
            shell=False,
            creationflags=creationflags,
        )

    elif target_type == "background_audio_file":
        play_audio_in_background(value)

    elif target_type in ("shortcut", "file", "folder"):
        os.startfile(value)

    elif target_type == "exe":
        subprocess.Popen([value], shell=False, creationflags=creationflags)

    else:
        raise ValueError(f"Unsupported target type: {target_type}")


def launch_targets():
    monitors = get_monitors_work_area()
    if not has_required_monitor_setup(monitors):
        print("\nTwo monitors are required. Nothing was opened.\n")
        return

    print("\nDouble clap detected. Opening targets...\n")

    chrome_path = resolve_app_paths()
    slots = build_slots(monitors)
    visible_targets = [target for target in TARGETS if target_uses_slot(target)]
    background_targets = [target for target in TARGETS if not target_uses_slot(target)]

    for target in background_targets:
        try:
            open_target(target, chrome_path)
            print(f"Opened first: {target['value']}")
        except Exception as e:
            print(f"Could not open {target['value']}: {e}")

    if not visible_targets:
        return

    visible_targets = visible_targets[: len(slots)]
    target_slot_plan = build_target_slot_plan(visible_targets, slots)

    before_handles = get_window_snapshot()

    for target, slot in target_slot_plan:
        try:
            open_target(target, chrome_path, slot)
            print(f"Opened: {target['value']}")
        except Exception as e:
            print(f"Could not open {target['value']}: {e}")

    new_windows = wait_for_new_windows(before_handles, len(target_slot_plan))

    if not new_windows:
        print("Could not detect new Chrome windows to snap.")
        return

    planned_slots = [slot for _, slot in target_slot_plan]

    for new_window, slot in assign_windows_to_slots(
        new_windows,
        planned_slots[: len(new_windows)],
    ):
        try:
            snap_window(new_window["hwnd"], slot)
            print(f"Snapped: {new_window['title']}")
        except Exception as e:
            print(f"Could not snap {new_window['title']}: {e}")

    time.sleep(APP_LAUNCH_GAP)


# =========================
# Clap Detection
# =========================


def main():
    if not has_required_monitor_setup():
        print("Two monitors are required for this launcher.")
        print("Connect a second monitor, then run the script again.\n")
        return

    print("Listening for 2 claps...")
    print("Press Ctrl + C in the terminal to stop.\n")

    clap_times = []
    armed = True
    already_launched = False

    with sd.InputStream(
        channels=1,
        samplerate=SAMPLE_RATE,
        blocksize=BLOCK_SIZE,
        dtype="float32",
    ) as stream:
        while True:
            audio_block, overflowed = stream.read(BLOCK_SIZE)

            if overflowed:
                print("Warning: audio overflow")

            volume = float(np.max(np.abs(audio_block)))
            now = time.time()

            if volume < RESET_THRESHOLD:
                armed = True

            if armed and volume >= CLAP_THRESHOLD:
                armed = False
                clap_times.append(now)
                clap_times = [t for t in clap_times if now - t <= DOUBLE_CLAP_WINDOW]

                print(
                    f"Clap heard | volume={volume:.3f} | "
                    f"recent_claps={len(clap_times)}"
                )

                if len(clap_times) >= 2:
                    if already_launched:
                        clap_times.clear()
                        print("\nTabs already opened once. Ignoring this double clap.\n")
                        continue

                    already_launched = True
                    launch_targets()
                    clap_times.clear()
                    print(
                        "\nTargets opened. Tabs will not open again, "
                        "but the program will keep running.\n"
                    )


if __name__ == "__main__":
    main()
