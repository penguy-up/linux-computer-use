"""Persistent pure-Python Wayland virtual keyboard over zwp_virtual_keyboard_manager_v1."""

from __future__ import annotations

import atexit
import os
import struct
import threading
import time
from typing import Dict, List, Optional, Tuple

from .client import WaylandConnection

# Modifier bits matching standard XKB 8-bit modifier mask
MODIFIER_BITS: Dict[str, int] = {
    "shift": 1,
    "caps": 2,
    "ctrl": 4,
    "alt": 8,
    "logo": 64,
}

# Standard Linux evdev keycodes -> (unshifted_char_or_keysym, shifted_char_or_keysym)
_EVDEV_SPECIAL_KEYS: Dict[str, Tuple[int, bool]] = {
    "Escape": (1, False),
    "BackSpace": (14, False),
    "Tab": (15, False),
    "Return": (28, False),
    "ctrl": (29, False),
    "shift": (42, False),
    "alt": (56, False),
    "space": (57, False),
    "Caps_Lock": (58, False),
    "F1": (59, False),
    "F2": (60, False),
    "F3": (61, False),
    "F4": (62, False),
    "F5": (63, False),
    "F6": (64, False),
    "F7": (65, False),
    "F8": (66, False),
    "F9": (67, False),
    "F10": (68, False),
    "F11": (87, False),
    "F12": (88, False),
    "Print": (99, False),
    "Home": (102, False),
    "Up": (103, False),
    "Prior": (104, False),
    "Left": (105, False),
    "Right": (106, False),
    "End": (107, False),
    "Down": (108, False),
    "Next": (109, False),
    "Insert": (110, False),
    "Delete": (111, False),
    "logo": (125, False),
    "minus": (12, False),
    "plus": (13, True),
}

# ASCII character -> (Linux evdev keycode, requires_shift)
_ASCII_KEYMAP: Dict[str, Tuple[int, bool]] = {
    "1": (2, False), "!": (2, True),
    "2": (3, False), "@": (3, True),
    "3": (4, False), "#": (4, True),
    "4": (5, False), "$": (5, True),
    "5": (6, False), "%": (6, True),
    "6": (7, False), "^": (7, True),
    "7": (8, False), "&": (8, True),
    "8": (9, False), "*": (9, True),
    "9": (10, False), "(": (10, True),
    "0": (11, False), ")": (11, True),
    "-": (12, False), "_": (12, True),
    "=": (13, False), "+": (13, True),
    "\t": (15, False),
    "q": (16, False), "Q": (16, True),
    "w": (17, False), "W": (17, True),
    "e": (18, False), "E": (18, True),
    "r": (19, False), "R": (19, True),
    "t": (20, False), "T": (20, True),
    "y": (21, False), "Y": (21, True),
    "u": (22, False), "U": (22, True),
    "i": (23, False), "I": (23, True),
    "o": (24, False), "O": (24, True),
    "p": (25, False), "P": (25, True),
    "[": (26, False), "{": (26, True),
    "]": (27, False), "}": (27, True),
    "\n": (28, False),
    "a": (30, False), "A": (30, True),
    "s": (31, False), "S": (31, True),
    "d": (32, False), "D": (32, True),
    "f": (33, False), "F": (33, True),
    "g": (34, False), "G": (34, True),
    "h": (35, False), "H": (35, True),
    "j": (36, False), "J": (36, True),
    "k": (37, False), "K": (37, True),
    "l": (38, False), "L": (38, True),
    ";": (39, False), ":": (39, True),
    "'": (40, False), '"': (40, True),
    "`": (41, False), "~": (41, True),
    "\\": (43, False), "|": (43, True),
    "z": (44, False), "Z": (44, True),
    "x": (45, False), "X": (45, True),
    "c": (46, False), "C": (46, True),
    "v": (47, False), "V": (47, True),
    "b": (48, False), "B": (48, True),
    "n": (49, False), "N": (49, True),
    "m": (50, False), "M": (50, True),
    ",": (51, False), "<": (51, True),
    ".": (52, False), ">": (52, True),
    "/": (53, False), "?": (53, True),
    " ": (57, False),
}

_US_XKB_KEYMAP = """xkb_keymap {
  xkb_keycodes "evdev_minimal" {
    minimum = 8;
    maximum = 255;
    <ESC> = 9;
    <AE01> = 10; <AE02> = 11; <AE03> = 12; <AE04> = 13; <AE05> = 14;
    <AE06> = 15; <AE07> = 16; <AE08> = 17; <AE09> = 18; <AE10> = 19;
    <AE11> = 20; <AE12> = 21; <BKSP> = 22;
    <TAB> = 23;
    <AD01> = 24; <AD02> = 25; <AD03> = 26; <AD04> = 27; <AD05> = 28;
    <AD06> = 29; <AD07> = 30; <AD08> = 31; <AD09> = 32; <AD10> = 33;
    <AD11> = 34; <AD12> = 35; <RTRN> = 36;
    <LCTL> = 37;
    <AC01> = 38; <AC02> = 39; <AC03> = 40; <AC04> = 41; <AC05> = 42;
    <AC06> = 43; <AC07> = 44; <AC08> = 45; <AC09> = 46; <AC10> = 47;
    <AC11> = 48; <TLDE> = 49; <LFSH> = 50; <BKSL> = 51;
    <AB01> = 52; <AB02> = 53; <AB03> = 54; <AB04> = 55; <AB05> = 56;
    <AB06> = 57; <AB07> = 58; <AB08> = 59; <AB09> = 60; <AB10> = 61;
    <LALT> = 64; <SPCE> = 65; <CAPS> = 66;
    <FK01> = 67; <FK02> = 68; <FK03> = 69; <FK04> = 70; <FK05> = 71;
    <FK06> = 72; <FK07> = 73; <FK08> = 74; <FK09> = 75; <FK10> = 76;
    <FK11> = 95; <FK12> = 96;
    <PRSC> = 107;
    <HOME> = 110; <UP> = 111; <PGUP> = 112; <LEFT> = 113; <RGHT> = 114;
    <END> = 115; <DOWN> = 116; <PGDN> = 117; <INS> = 118; <DELE> = 119;
    <LWIN> = 133;
  };
  xkb_types "minimal" {
    virtual_modifiers Super;
    type "ONE_LEVEL" { modifiers = none; map[none] = Level1; level_name[Level1] = "Any"; };
    type "TWO_LEVEL" { modifiers = Shift; map[Shift] = Level2; level_name[Level1] = "Base"; level_name[Level2] = "Shift"; };
    type "ALPHABETIC" {
      modifiers = Shift+Lock;
      map[Shift] = Level2;
      map[Lock] = Level2;
      level_name[Level1] = "Base";
      level_name[Level2] = "Caps";
    };
  };
  xkb_compatibility "minimal" {
    virtual_modifiers Super;
    interpret Shift_L { action = SetMods(modifiers=Shift); };
    interpret Control_L { action = SetMods(modifiers=Control); };
    interpret Alt_L { action = SetMods(modifiers=Mod1); };
    interpret Super_L { action = SetMods(modifiers=Mod4); };
    interpret Caps_Lock { action = LockMods(modifiers=Lock); };
  };
  xkb_symbols "us_minimal" {
    key <ESC>  { [ Escape ] };
    key <AE01> { [ 1, exclam ] };
    key <AE02> { [ 2, at ] };
    key <AE03> { [ 3, numbersign ] };
    key <AE04> { [ 4, dollar ] };
    key <AE05> { [ 5, percent ] };
    key <AE06> { [ 6, asciicircum ] };
    key <AE07> { [ 7, ampersand ] };
    key <AE08> { [ 8, asterisk ] };
    key <AE09> { [ 9, parenleft ] };
    key <AE10> { [ 0, parenright ] };
    key <AE11> { [ minus, underscore ] };
    key <AE12> { [ equal, plus ] };
    key <BKSP> { [ BackSpace ] };
    key <TAB>  { [ Tab ] };
    key <AD01> { [ q, Q ] };
    key <AD02> { [ w, W ] };
    key <AD03> { [ e, E ] };
    key <AD04> { [ r, R ] };
    key <AD05> { [ t, T ] };
    key <AD06> { [ y, Y ] };
    key <AD07> { [ u, U ] };
    key <AD08> { [ i, I ] };
    key <AD09> { [ o, O ] };
    key <AD10> { [ p, P ] };
    key <AD11> { [ bracketleft, braceleft ] };
    key <AD12> { [ bracketright, braceright ] };
    key <RTRN> { [ Return ] };
    key <LCTL> { [ Control_L ] };
    key <AC01> { [ a, A ] };
    key <AC02> { [ s, S ] };
    key <AC03> { [ d, D ] };
    key <AC04> { [ f, F ] };
    key <AC05> { [ g, G ] };
    key <AC06> { [ h, H ] };
    key <AC07> { [ j, J ] };
    key <AC08> { [ k, K ] };
    key <AC09> { [ l, L ] };
    key <AC10> { [ semicolon, colon ] };
    key <AC11> { [ apostrophe, quotedbl ] };
    key <TLDE> { [ grave, asciitilde ] };
    key <LFSH> { [ Shift_L ] };
    key <BKSL> { [ backslash, bar ] };
    key <AB01> { [ z, Z ] };
    key <AB02> { [ x, X ] };
    key <AB03> { [ c, C ] };
    key <AB04> { [ v, V ] };
    key <AB05> { [ b, B ] };
    key <AB06> { [ n, N ] };
    key <AB07> { [ m, M ] };
    key <AB08> { [ comma, less ] };
    key <AB09> { [ period, greater ] };
    key <AB10> { [ slash, question ] };
    key <LALT> { [ Alt_L ] };
    key <SPCE> { [ space ] };
    key <CAPS> { [ Caps_Lock ] };
    key <FK01> { [ F1 ] };
    key <FK02> { [ F2 ] };
    key <FK03> { [ F3 ] };
    key <FK04> { [ F4 ] };
    key <FK05> { [ F5 ] };
    key <FK06> { [ F6 ] };
    key <FK07> { [ F7 ] };
    key <FK08> { [ F8 ] };
    key <FK09> { [ F9 ] };
    key <FK10> { [ F10 ] };
    key <FK11> { [ F11 ] };
    key <FK12> { [ F12 ] };
    key <PRSC> { [ Print ] };
    key <HOME> { [ Home ] };
    key <UP>   { [ Up ] };
    key <PGUP> { [ Prior ] };
    key <LEFT> { [ Left ] };
    key <RGHT> { [ Right ] };
    key <END>  { [ End ] };
    key <DOWN> { [ Down ] };
    key <PGDN> { [ Next ] };
    key <INS>  { [ Insert ] };
    key <DELE> { [ Delete ] };
    key <LWIN> { [ Super_L ] };
    modifier_map Shift   { <LFSH> };
    modifier_map Lock    { <CAPS> };
    modifier_map Control { <LCTL> };
    modifier_map Mod1    { <LALT> };
    modifier_map Mod4    { <LWIN> };
  };
};
"""


def resolve_key_to_evdev(key: str) -> Optional[Tuple[int, bool]]:
    """Resolve a normalized XKB key name or single ASCII character to (evdev_keycode, needs_shift)."""
    if key in _EVDEV_SPECIAL_KEYS:
        return _EVDEV_SPECIAL_KEYS[key]
    if len(key) == 1 and key in _ASCII_KEYMAP:
        return _ASCII_KEYMAP[key]
    return None


class WaylandVirtualKeyboard:
    """Persistent Wayland virtual keyboard using zwp_virtual_keyboard_manager_v1."""

    def __init__(self, socket_path: Optional[str] = None):
        self.socket_path = socket_path
        self._lock = threading.Lock()
        self._conn: Optional[WaylandConnection] = None
        self._vk_id: Optional[int] = None
        self._ts_base = time.monotonic()
        self._depressed_mods: int = 0

    def _ts_ms(self) -> int:
        return int((time.monotonic() - self._ts_base) * 1000) & 0xFFFFFFFF

    def _ensure_connected(self) -> None:
        if self._conn is not None and self._vk_id is not None:
            return
        conn = WaylandConnection(socket_path=self.socket_path, timeout=2.0).connect()
        seat_id = conn.bind("wl_seat", max_version=1)
        mgr_id = conn.bind("zwp_virtual_keyboard_manager_v1", max_version=1)
        if seat_id is None or mgr_id is None:
            conn.close()
            raise RuntimeError("zwp_virtual_keyboard_manager_v1 / wl_seat not available")

        vk_id = conn.alloc_id()
        # create_virtual_keyboard(seat, id) op=0
        conn.send_msg(mgr_id, 0, struct.pack("<II", seat_id, vk_id))

        km_bytes = _US_XKB_KEYMAP.encode("utf-8") + b"\x00"
        fd = os.memfd_create("dcu_keymap")
        try:
            os.write(fd, km_bytes)
            os.lseek(fd, 0, os.SEEK_SET)
            # keymap(format=1 XKB_V1, fd, size) op=0
            conn.send_msg(vk_id, 0, struct.pack("<II", 1, len(km_bytes)), fds=[fd])
        finally:
            os.close(fd)

        conn.roundtrip()
        # Warmup harmless Shift tap to absorb first-event drop on wlroots seats
        ts = self._ts_ms()
        conn.send_msg(vk_id, 1, struct.pack("<III", ts, 42, 1))
        conn.send_msg(vk_id, 1, struct.pack("<III", ts + 1, 42, 0))
        conn.roundtrip()

        self._conn = conn
        self._vk_id = vk_id

    def _reset(self) -> None:
        if self._conn is not None:
            try:
                if self._vk_id is not None:
                    self._conn.send_msg(self._vk_id, 3)  # destroy op=3
            except Exception:
                pass
            self._conn.close()
        self._conn = None
        self._vk_id = None
        self._depressed_mods = 0

    def _send_shift_transition(self, active: bool, delay_ms: int = 0) -> None:
        """Update XKB Shift modifier mask and flush to the compositor."""
        assert self._conn is not None and self._vk_id is not None
        mask = MODIFIER_BITS["shift"] if active else 0
        self._conn.send_msg(self._vk_id, 2, struct.pack("<IIII", mask, 0, 0, 0))
        self._conn.roundtrip()
        wait_s = max(0.015, min(delay_ms, 20) / 1000.0) if (active or delay_ms > 0) else 0.0
        if wait_s > 0:
            time.sleep(wait_s)

    def press_key_combo(self, modifiers: List[str], key: str) -> bool:
        """Send a key combination over the persistent Wayland virtual keyboard."""
        eff_key = key.lower() if (modifiers and len(key) == 1 and "A" <= key <= "Z") else key
        resolved = resolve_key_to_evdev(eff_key)
        if resolved is None:
            return False
        code, needs_shift = resolved

        mod_mask = 0
        mod_codes: List[int] = []
        for m in modifiers:
            if m not in MODIFIER_BITS:
                return False
            mod_mask |= MODIFIER_BITS[m]
            if m in _EVDEV_SPECIAL_KEYS:
                mc = _EVDEV_SPECIAL_KEYS[m][0]
                if mc not in mod_codes:
                    mod_codes.append(mc)
        if needs_shift:
            mod_mask |= MODIFIER_BITS["shift"]
            shift_code = _EVDEV_SPECIAL_KEYS["shift"][0]
            if shift_code not in mod_codes:
                mod_codes.append(shift_code)

        with self._lock:
            try:
                self._ensure_connected()
                assert self._conn is not None and self._vk_id is not None
                if mod_mask:
                    # Send physical modifier key-down events alongside modifiers() mask
                    # so Chromium/Ozone-Wayland clients recognize the active modifier state.
                    for mc in mod_codes:
                        self._conn.send_msg(self._vk_id, 1, struct.pack("<III", self._ts_ms(), mc, 1))
                    # modifiers(mods_depressed, mods_latched, mods_locked, group) op=2
                    self._conn.send_msg(self._vk_id, 2, struct.pack("<IIII", mod_mask, 0, 0, 0))
                    self._conn.roundtrip()
                    time.sleep(0.01)
                # key(time, key, state) op=1
                ts_down = self._ts_ms()
                self._conn.send_msg(self._vk_id, 1, struct.pack("<III", ts_down, code, 1))
                self._conn.roundtrip()
                ts_up = max(ts_down + 1, self._ts_ms())
                self._conn.send_msg(self._vk_id, 1, struct.pack("<III", ts_up, code, 0))
                if mod_mask:
                    for mc in reversed(mod_codes):
                        self._conn.send_msg(self._vk_id, 1, struct.pack("<III", max(ts_up, self._ts_ms()), mc, 0))
                    self._conn.send_msg(self._vk_id, 2, struct.pack("<IIII", 0, 0, 0, 0))
                self._conn.roundtrip()
                return True
            except Exception:
                self._reset()
                return False

    def type_ascii(self, text: str, delay_ms: int = 0) -> bool:
        """Type an ASCII string over the persistent Wayland virtual keyboard."""
        codes: List[Tuple[int, bool]] = []
        for ch in text:
            item = _ASCII_KEYMAP.get(ch)
            if item is None:
                return False
            codes.append(item)

        with self._lock:
            try:
                self._ensure_connected()
                assert self._conn is not None and self._vk_id is not None
                cur_shift = False
                for code, needs_shift in codes:
                    if needs_shift != cur_shift:
                        self._send_shift_transition(needs_shift, delay_ms=delay_ms)
                        cur_shift = needs_shift
                    ts_down = self._ts_ms()
                    self._conn.send_msg(self._vk_id, 1, struct.pack("<III", ts_down, code, 1))
                    self._conn.roundtrip()
                    if delay_ms > 0:
                        time.sleep(max(0.005, min(delay_ms, 16) / 2000.0))
                    ts_up = max(ts_down + 1, self._ts_ms())
                    self._conn.send_msg(self._vk_id, 1, struct.pack("<III", ts_up, code, 0))
                    self._conn.roundtrip()
                    if delay_ms > 0:
                        time.sleep(delay_ms / 1000.0)
                if cur_shift:
                    self._send_shift_transition(False, delay_ms=0)
                return True
            except Exception:
                self._reset()
                return False

    def send_key_event(self, key: str, pressed: bool) -> bool:
        """Send an individual key-down or key-up event over the persistent Wayland virtual keyboard."""
        mod_aliases = {
            "ctrl": "ctrl",
            "control": "ctrl",
            "shift": "shift",
            "alt": "alt",
            "option": "alt",
            "logo": "logo",
            "super": "logo",
            "meta": "logo",
            "win": "logo",
            "cmd": "logo",
            "command": "logo",
        }
        low = key.strip().lower()
        mod_name = mod_aliases.get(low)
        state = 1 if pressed else 0

        with self._lock:
            try:
                self._ensure_connected()
                assert self._conn is not None and self._vk_id is not None
                ts = self._ts_ms()
                if mod_name is not None:
                    bit = MODIFIER_BITS[mod_name]
                    if pressed:
                        self._depressed_mods |= bit
                    else:
                        self._depressed_mods &= ~bit
                    code, _ = _EVDEV_SPECIAL_KEYS[mod_name]
                    self._conn.send_msg(self._vk_id, 1, struct.pack("<III", ts, code, state))
                    self._conn.send_msg(self._vk_id, 2, struct.pack("<IIII", self._depressed_mods, 0, 0, 0))
                    self._conn.roundtrip()
                    return True

                resolved = resolve_key_to_evdev(key)
                if resolved is None:
                    return False
                code, needs_shift = resolved
                if needs_shift:
                    shift_bit = MODIFIER_BITS["shift"]
                    eff_mods = (self._depressed_mods | shift_bit) if pressed else self._depressed_mods
                    self._conn.send_msg(self._vk_id, 2, struct.pack("<IIII", eff_mods, 0, 0, 0))
                self._conn.send_msg(self._vk_id, 1, struct.pack("<III", ts, code, state))
                if needs_shift and not pressed:
                    self._conn.send_msg(self._vk_id, 2, struct.pack("<IIII", self._depressed_mods, 0, 0, 0))
                self._conn.roundtrip()
                return True
            except Exception:
                self._reset()
                return False

    def close(self) -> None:
        with self._lock:
            self._reset()


_vk_instances: Dict[Optional[str], WaylandVirtualKeyboard] = {}
_vk_lock = threading.Lock()


def get_virtual_keyboard(socket_path: Optional[str] = None) -> WaylandVirtualKeyboard:
    """Get or create a per-socket WaylandVirtualKeyboard instance."""
    with _vk_lock:
        inst = _vk_instances.get(socket_path)
        if inst is None:
            inst = WaylandVirtualKeyboard(socket_path=socket_path)
            _vk_instances[socket_path] = inst
        return inst


def close_virtual_keyboard(socket_path: Optional[str] = None) -> None:
    """Shut down cached WaylandVirtualKeyboard instance(s)."""
    with _vk_lock:
        if socket_path is not None:
            inst = _vk_instances.pop(socket_path, None)
            if inst is not None:
                inst.close()
        else:
            for inst in _vk_instances.values():
                inst.close()
            _vk_instances.clear()


atexit.register(close_virtual_keyboard)
