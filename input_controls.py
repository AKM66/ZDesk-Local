"""Bounded Windows input actions for a verified foreground window.

This module dispatches ordinary OS input only; it does not discover targets,
grant permission, bypass focus checks, or establish that a GUI goal succeeded.
The caller must provide guard() and point_guard(x, y) tied to a confirmed window.
"""
import ctypes
from ctypes import wintypes
import math
import sys
import time

EXTENDED_ACTIONS = frozenset({"move", "click", "double_click", "right_click", "drag",
                              "scroll", "key_tap", "key_hold", "type"})
KEYS = {"tab": 9, "enter": 13, "return": 13, "esc": 27, "escape": 27, "space": 32,
        "backspace": 8, "pageup": 33, "pagedown": 34, "end": 35, "home": 36,
        "left": 37, "up": 38, "right": 39, "down": 40, "insert": 45, "delete": 46,
        "ctrl": 17, "shift": 16, "alt": 18, "win": 91}
KEYS.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
KEYS.update({f"f{i}": 111 + i for i in range(1, 13) if i != 8})
# System-wide hotkeys, clipboard paste, destructive key chords and arbitrary
# modifier combinations do not belong in this generic input primitive.
SAFE_CHORDS = frozenset({
    ("ctrl", "a"), ("ctrl", "c"), ("ctrl", "f"), ("ctrl", "home"),
    ("ctrl", "end"), ("ctrl", "left"), ("ctrl", "right"),
    ("shift", "left"), ("shift", "right"), ("shift", "up"), ("shift", "down"),
    ("shift", "home"), ("shift", "end"), ("shift", "tab"),
})
MODIFIERS = frozenset({"ctrl", "shift", "alt", "win"})
HOLD_KEYS = frozenset({"left", "right", "up", "down", "pageup", "pagedown", "space",
                       *"abcdefghijklmnopqrstuvwxyz0123456789"})
DOUBLE_CLICK_MS = 90
# This allowlist is used ONLY for a separately validated browser navigation
# request. It is never accepted as generic model-generated key_tap.
BROWSER_SHORTCUTS = {
    "new_tab": ("ctrl", "t"), "next_tab": ("ctrl", "tab"),
    "previous_tab": ("ctrl", "shift", "tab"),
    "back": ("alt", "left"), "forward": ("alt", "right"),
    "refresh": ("ctrl", "r"), "page_down": ("pagedown",),
    "page_up": ("pageup",), "focus_find": ("ctrl", "f"),
    "focus_address": ("ctrl", "l"), "submit_address": ("enter",),
}



class InputStopped(RuntimeError):
    """The target/stop guard changed. A dispatched partial action cannot be undone."""


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", INPUT_UNION)]


# Windows maps absolute SendInput values to virtual desktop pixels. Choose
# the center of each pixel's 16-bit normalized interval, avoiding the one-pixel
# error of using coordinate*65535/(extent-1).
def normalized_absolute(coordinate,origin,extent):
    if (type(coordinate) is not int or type(origin) is not int or type(extent) is not int
            or not 1<=extent<=65536 or not origin<=coordinate<origin+extent):
        raise ValueError("physical coordinate outside virtual desktop")
    offset=coordinate-origin
    return ((2*offset+1)*65536)//(2*extent)


class WindowsDriver:
    """Standard documented User32 SendInput operations only.

    Movement is also injected via SendInput (not SetCursorPos), allowing the
    physical-input monitor to distinguish low-level injected move events.
    """
    deferred_motion=True

    def __init__(self):
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.user.SendInput.restype = wintypes.UINT
        self.user.GetSystemMetrics.argtypes = [ctypes.c_int]
        self.user.GetSystemMetrics.restype = ctypes.c_int
        self.user.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        self.user.GetCursorPos.restype = wintypes.BOOL
        self.user.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.user.GetAsyncKeyState.restype = ctypes.c_short

    def _send(self, event):
        if self.user.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
            raise OSError("Windows rejected input; check the verified target and normal desktop permissions")

    def move_to(self, x, y):
        # SM_X/Y/CX/CYVIRTUALSCREEN, in the process's DPI-aware physical
        # coordinate space. MOUSEEVENTF_VIRTUALDESK handles negative origins.
        left=int(self.user.GetSystemMetrics(76));top=int(self.user.GetSystemMetrics(77))
        width=int(self.user.GetSystemMetrics(78));height=int(self.user.GetSystemMetrics(79))
        px=normalized_absolute(x,left,width);py=normalized_absolute(y,top,height)
        event=INPUT()
        event.type=0
        # MOVE | VIRTUALDESK | ABSOLUTE. Standard SendInput marks the event as
        # injected; never synthesize a physical-input monitor exception.
        event.u.mi=MOUSEINPUT(px,py,0,0x0001|0x4000|0x8000,0,0)
        self._send(event)

    def position(self):
        point = wintypes.POINT()
        if not self.user.GetCursorPos(ctypes.byref(point)):
            raise OSError("GetCursorPos failed")
        return point.x, point.y

    def is_key_down(self, vk):
        return bool(self.user.GetAsyncKeyState(vk) & 0x8000)

    def _mouse(self, flags, data=0):
        event = INPUT()
        event.type = 0
        event.u.mi = MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)
        self._send(event)

    def button_down(self, button):
        self._mouse({"left": 0x0002, "right": 0x0008}[button])

    def button_up(self, button):
        self._mouse({"left": 0x0004, "right": 0x0010}[button])

    def wheel(self, amount):
        self._mouse(0x0800, amount)

    def _key(self, vk, up=False):
        event = INPUT()
        event.type = 1
        extended = vk in (33, 34, 35, 36, 37, 38, 39, 40, 45, 46, 91)
        event.u.ki = KEYBDINPUT(vk, 0, (1 if extended else 0) | (2 if up else 0), 0, 0)
        self._send(event)

    def key_down(self, vk):
        self._key(vk)

    def key_up(self, vk):
        self._key(vk, True)

    def unicode_unit(self, unit, up=False):
        event = INPUT()
        event.type = 1
        event.u.ki = KEYBDINPUT(0, unit, 0x0004 | (0x0002 if up else 0), 0, 0)
        self._send(event)


def _integer(value, label, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError("invalid " + label)
    return value


def _point(action, size, x_name="x", y_name="y"):
    return (_integer(action.get(x_name), x_name, 0, size[0] - 1),
            _integer(action.get(y_name), y_name, 0, size[1] - 1))


def _size(size):
    if not isinstance(size, (tuple, list)) or len(size) != 2:
        raise ValueError("invalid screen size")
    return (_integer(size[0], "width", 1, 32768), _integer(size[1], "height", 1, 32768))


def _keys(action, hold):
    names = action.get("keys")
    if not isinstance(names, list) or not 1 <= len(names) <= 2:
        raise ValueError("invalid key list")
    if any(type(name) is not str for name in names):
        raise ValueError("invalid key name")
    names = tuple(name.lower() for name in names)
    if hold:
        if len(names) != 1 or names[0] not in HOLD_KEYS:
            raise ValueError("only one bounded navigation or character key may be held")
    elif len(names) == 2:
        if names not in SAFE_CHORDS:
            raise ValueError("shortcut is not on the allowed navigation/selection list")
    elif names[0] not in KEYS or names[0] in MODIFIERS:
        raise ValueError("unsupported key")
    return tuple(KEYS[name] for name in names)


def validate(action, size):
    """Normalize only supported fields into a typed action before OS dispatch."""
    if not isinstance(action, dict):
        raise ValueError("action must be a dictionary")
    size = _size(size)
    kind = action.get("action")
    if not isinstance(kind, str) or kind not in EXTENDED_ACTIONS:
        raise ValueError("unsupported input action")
    out = {"action": kind}
    if kind in ("move", "click", "double_click", "right_click", "drag", "scroll"):
        x, y = _point(action, size)
        out.update(x=x, y=y)
    if kind == "drag":
        ex, ey = _point(action, size, "to_x", "to_y")
        if (x, y) == (ex, ey):
            raise ValueError("drag must move to a different point")
        out.update(to_x=ex, to_y=ey,
                   duration_ms=_integer(action.get("duration_ms", 350), "drag duration", 100, 1500))
    elif kind == "scroll":
        amount = _integer(action.get("amount"), "scroll amount", -1200, 1200)
        if not amount:
            raise ValueError("scroll amount cannot be zero")
        out["amount"] = amount
    elif kind in ("key_tap", "key_hold"):
        out["codes"] = _keys(action, kind == "key_hold")
        if kind == "key_hold":
            out["duration_ms"] = _integer(action.get("duration_ms"), "key hold duration", 50, 1000)
    elif kind == "type":
        value = action.get("text")
        if not isinstance(value, str) or not value or len(value) > 1000:
            raise ValueError("invalid text")
        if any(ord(c) < 32 and c not in "\r\n\t" for c in value):
            raise ValueError("unsupported control character")
        # Preserve CRLF semantics and reject lone surrogates before dispatch.
        value = value.replace("\r\n", "\n").replace("\r", "\n")
        value.encode("utf-16-le")
        out["text"] = value
    return out


def perform(action, size, guard, point_guard, *, driver=None, sleep=time.sleep):
    """Dispatch a validated action, or stop when either live guard fails.

    Mouse x/y are screen coordinates (as in agent.perform). Guard and
    point_guard must be callables; no permissive defaults are provided.
    The caller must independently verify post-action GUI state.
    """
    a = validate(action, size)
    return _perform_validated(a, guard, point_guard, driver=driver, sleep=sleep)


def perform_browser_key(command, guard, *, driver=None, sleep=time.sleep):
    """Dispatch only a typed browser navigation command under a verified guard."""
    if not isinstance(command,str) or command not in BROWSER_SHORTCUTS:
        raise ValueError("unsupported browser navigation shortcut")
    codes=tuple(KEYS[k] for k in BROWSER_SHORTCUTS[command])
    return _perform_validated({"action":"key_tap","codes":codes},
                              guard, lambda x,y:False, driver=driver, sleep=sleep)


def request_foreground(hwnd, *, is_same_target, get_foreground,
                       request, allowed_previous, stopped=lambda:False,
                       timeout=1.2, clock=time.monotonic, sleep=time.sleep):
    """Request ordinary Windows foreground once and observe its result.

    This never presses Alt, attaches threads, restores unrelated windows,
    or forcefully takes focus. A new unrelated foreground or invalid target
    causes immediate stop. The caller must still verify focus on every action.
    """
    if not 0 < timeout <= 3:
        raise ValueError("invalid focus timeout")
    allowed=set(allowed_previous)
    allowed.update((None,0))
    def check():
        if stopped() or not is_same_target():
            raise InputStopped("target identity changed or stop requested")
        current=get_foreground()
        if current==hwnd:return True
        if current not in allowed:
            raise InputStopped("another foreground window is active; switch to the intended target and retry")
        return False
    if check():return True
    request(hwnd) # a single ordinary SetForegroundWindow request
    deadline=clock()+timeout
    while True:
        if check():return True
        remaining=deadline-clock()
        if remaining<=0:
            raise InputStopped("target did not receive actual foreground; click the target and retry")
        sleep(min(.04,remaining))


def _perform_validated(a, guard, point_guard, *, driver=None, sleep=time.sleep):
    if not callable(guard) or not callable(point_guard):
        raise ValueError("verified focus and point guards are required")
    if driver is None:
        driver = WindowsDriver()
    kind = a["action"]

    def check(point=None, actual=False):
        if not guard():
            raise InputStopped("target focus changed or stop requested")
        if point is not None:
            x, y = point
            if not point_guard(x, y):
                raise InputStopped("point does not belong to the verified target")
            if actual and driver.position() != point:
                raise InputStopped("cursor position changed outside the action")

    def idle_input():
        check()
        # Do not combine automation with physical user-held mouse/modifier keys.
        if any(driver.is_key_down(vk) for vk in (1, 2, 4, 16, 17, 18, 91, 92)):
            raise InputStopped("mouse button or modifier already held; release it before continuing")

    def move(point):
        check(point)
        driver.move_to(*point)
        # SendInput may queue movement briefly. Verify exact pointer receipt
        # within a bounded 80ms, without resending or relaxing any live guard.
        # A physical-input version change stops immediately during this wait.
        if getattr(driver,"deferred_motion",False):
            for _ in range(8):
                check(point)
                if driver.position()==point:break
                sleep(.01)
        check(point, actual=True)

    def pause(ms, point=None):
        while ms:
            check(point, actual=point is not None)
            n = min(ms, 25)
            sleep(n / 1000)
            ms -= n
        check(point, actual=point is not None)

    def release(buttons=(), keys=()):
        # Cleanup is intentionally independent of guard: never leave an input
        # we successfully pressed stuck simply because focus changed.
        active_error = sys.exc_info()[0]
        error = None
        for callback, values in ((driver.button_up, buttons), (driver.key_up, keys)):
            for value in reversed(values):
                try:
                    callback(value)
                except Exception as exc:
                    if error is None:
                        error = exc
        if error is not None and active_error is None:
            raise OSError("could not release an injected input") from error

    def click(point, button):
        check(point, actual=True)
        idle_input()
        pressed = []
        try:
            check(point, actual=True)
            driver.button_down(button)
            pressed.append(button)
            check(point, actual=True)
        finally:
            release(buttons=pressed)

    idle_input()
    if kind in ("move", "click", "double_click", "right_click", "scroll", "drag"):
        point = (a["x"], a["y"])
        if kind == "drag":
            end = (a["to_x"], a["to_y"])
            # Bound both time and spatial granularity, so an intervening
            # narrow non-target region is less likely to escape preflight.
            # Every actual dispatched cursor point is checked live as well.
            steps = min(160, max(2, math.ceil(a["duration_ms"] / 40),
                                 math.ceil(max(abs(end[0] - point[0]), abs(end[1] - point[1])) / 24)))
            path = [(round(point[0] + (end[0] - point[0]) * i / steps),
                     round(point[1] + (end[1] - point[1]) * i / steps))
                    for i in range(steps + 1)]
            # Preflight the whole path (not just endpoints), then revalidate
            # each point during the movement to prevent a cross-window drag.
            for p in path:
                check(p)
            move(point)
            idle_input()
            pressed = []
            try:
                check(point, actual=True)
                driver.button_down("left")
                pressed.append("left")
                previous = point
                for i, p in enumerate(path[1:], 1):
                    pause(round(a["duration_ms"] * i / steps) -
                          round(a["duration_ms"] * (i - 1) / steps), previous)
                    move(p)
                    previous = p
                check(end, actual=True)
            finally:
                release(buttons=pressed)
        else:
            move(point)
            if kind in ("click", "right_click", "double_click"):
                click(point, "right" if kind == "right_click" else "left")
                if kind == "double_click":
                    pause(DOUBLE_CLICK_MS, point)
                    click(point, "left")
            elif kind == "scroll":
                idle_input()
                check(point, actual=True)
                driver.wheel(a["amount"])
    elif kind == "type":
        # No clipboard writes and no unguarded whole-text injection. Each
        # character/unit is checked, including before/after key-down; stop
        # never replays text which might already have been entered.
        for char in a["text"]:
            idle_input()
            if char in "\n\t":
                vk = 13 if char == "\n" else 9
                if driver.is_key_down(vk):
                    raise InputStopped("requested key is already held")
                pressed = []
                try:
                    check()
                    driver.key_down(vk)
                    pressed.append(vk)
                    check()
                finally:
                    release(keys=pressed)
                continue
            encoded = char.encode("utf-16-le")
            for i in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[i:i+2], "little")
                check()
                pressed = False
                try:
                    driver.unicode_unit(unit)
                    pressed = True
                    check()
                finally:
                    if pressed:
                        driver.unicode_unit(unit, True)
            check()
    else:
        codes = a["codes"]
        pressed = []
        try:
            for vk in codes:
                check()
                if driver.is_key_down(vk):
                    raise InputStopped("requested key is already held")
                driver.key_down(vk)
                pressed.append(vk)
            pause(a.get("duration_ms", 0))
        finally:
            release(keys=pressed)
    check()
