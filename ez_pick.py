"""
ez-pick — Real-Time MTG Arena Draft Assistant, Auto-Deckbuilder & Match Tracker
Reads MTG Arena Player.log in real time (<30ms), decodes cards from the local MTGA SQLite DB,
merges live 17Lands data, and scores every pack in <1ms based on the WHOLE deck strategy.

Launch modes:
  ez-pick.exe          -> Opens the overlay immediately.
  ez-pick.exe --auto   -> Silent standby mode: auto-shows when MTGA opens, auto-hides when MTGA closes.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import glob
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple
import tkinter as tk
from tkinter import ttk


# ---------------------------------------------------------------------------
# App Identity & Paths
# ---------------------------------------------------------------------------

APP_NAME = "ez-pick"
APP_VERSION = "1.4.0"

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
    APP_EXECUTABLE = os.path.abspath(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    APP_EXECUTABLE = os.path.abspath(__file__)

DATA_DIR = APP_DIR
if not os.access(DATA_DIR, os.W_OK):
    DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", APP_DIR), "ez-pick")
    os.makedirs(DATA_DIR, exist_ok=True)

STATE_EXPORT_PATH = os.path.join(DATA_DIR, "latest_state.json")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LOG_PATH = os.path.join(
    os.environ.get("USERPROFILE", ""),
    r"AppData\LocalLow\Wizards Of The Coast\MTGA\Player.log",
)
STARTUP_DIR = os.path.join(
    os.environ.get("APPDATA", ""),
    r"Microsoft\Windows\Start Menu\Programs\Startup",
)
STARTUP_SHORTCUT = os.path.join(STARTUP_DIR, "ez-pick.lnk")

MTGA_SEARCH_DIRS = [
    r"C:\Program Files (x86)\Steam\steamapps\common\MTGA",
    r"C:\Program Files\Wizards of the Coast\MTGA",
    r"C:\Program Files (x86)\Wizards of the Coast\MTGA",
    r"D:\SteamLibrary\steamapps\common\MTGA",
]

COLOR_MAP = {"1": "W", "2": "U", "3": "B", "4": "R", "5": "G"}
COLOR_ITALIAN = {"W": "Bianco", "U": "Blu", "B": "Nero", "R": "Rosso", "G": "Verde"}
BASIC_LAND_NAME = {"W": "Plains", "U": "Island", "B": "Swamp", "R": "Mountain", "G": "Forest"}
RARITY_MAP = {0: "T", 1: "L", 2: "C", 3: "U", 4: "R", 5: "M"}
RARITY_COLOR = {
    "M": "#ff6b35",
    "R": "#f5c542",
    "U": "#9bb7d4",
    "C": "#c8ccd4",
    "L": "#8a919e",
    "T": "#6b7280",
}
MANA_BG = {
    "W": "#f4f1d6",
    "U": "#4da6ff",
    "B": "#9b72cf",
    "R": "#f26457",
    "G": "#4cc37b",
    "M": "#e0b34c",
    "C": "#9ca3af",
}
MANA_FG = {
    "W": "#111318",
    "U": "#0b1220",
    "B": "#f8fafc",
    "R": "#111318",
    "G": "#09170f",
    "M": "#111318",
    "C": "#111318",
}
COLOR_SORT_ORDER = {"W": 0, "U": 1, "B": 2, "R": 3, "G": 4, "M": 5, "C": 6}


def card_color_rank(c: "CardInfo") -> Tuple[int, str]:
    return (COLOR_SORT_ORDER.get(c.color_key, 9), c.color_str)

# Star Trek (TRK) color-pair archetypes: (Name, keywords, target_creatures, target_2drops, is_aggro)
TRK_ARCHETYPES: Dict[Tuple[str, str], Tuple[str, List[str], int, int, bool]] = {
    ("W", "U"): ("Spacecraft / Artificers", ["spacecraft", "artificer", "artifact", "station", "crew", "flying"], 14, 5, False),
    ("W", "B"): ("Borg / Artifact Creatures", ["borg", "artifact", "artifact creature", "assimilat", "token"], 16, 6, False),
    ("W", "R"): ("Command / Aggro Power", ["command", "power", "attack", "first strike", "haste", "token", "klingon"], 16, 7, True),
    ("W", "G"): ("Doctors / +1/+1 Counters", ["doctor", "+1/+1 counter", "counter", "life", "vigilance"], 16, 6, False),
    ("U", "B"): ("Dilemma / Control", ["dilemma", "choose", "counter target", "draw", "destroy", "surveil"], 12, 4, False),
    ("U", "R"): ("Scientists / Spells", ["scientist", "instant", "sorcery", "noncreature", "draw", "prowess", "cast"], 12, 5, False),
    ("B", "R"): ("Klingons / Sacrifice", ["klingon", "dies", "sacrifice", "menace", "haste"], 16, 6, True),
    ("B", "G"): ("Archaeology / Graveyard", ["graveyard", "mill", "return", "archaeolog", "exile", "from your graveyard"], 15, 5, False),
    ("R", "G"): ("Away Team / Landfall", ["landfall", "land", "enters", "search your library for a", "trample", "ramp"], 16, 5, False),
    ("U", "G"): ("Exploration / Value", ["explore", "draw", "land", "counter", "modal", "flash", "beam"], 14, 5, False),
}


# ---------------------------------------------------------------------------
# Windows Helpers (Kernel Process Detection, Single Instance, Startup Shortcut)
# ---------------------------------------------------------------------------

class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def is_mtga_running() -> bool:
    """Zero-subprocess Win32 kernel process snapshot check for MTGA.exe (<0.5ms, immune to window/fullscreen changes)."""
    if sys.platform != "win32":
        return True
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k32.Process32NextW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        TH32CS_SNAPPROCESS = 0x00000002
        INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return True
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            if k32.Process32FirstW(snap, ctypes.byref(entry)):
                while True:
                    if entry.szExeFile.lower() == "mtga.exe":
                        return True
                    if not k32.Process32NextW(snap, ctypes.byref(entry)):
                        break
            return False
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return True


_MUTEX_HANDLE = None


def acquire_single_instance_mutex() -> bool:
    """Prevents duplicate ez-pick instances using proper Win32 HANDLE + get_last_error."""
    global _MUTEX_HANDLE
    if sys.platform != "win32":
        return True
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        handle = k32.CreateMutexW(None, False, "Local\\ez_pick_mtga_overlay_mutex")
        err = ctypes.get_last_error()
        if err == 183:  # ERROR_ALREADY_EXISTS
            if handle:
                k32.CloseHandle(handle)
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            u32.FindWindowW.restype = wintypes.HWND
            hwnd = u32.FindWindowW(None, f"{APP_NAME} — MTGA Draft Overlay")
            if hwnd:
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
                u32.SetForegroundWindow(hwnd)
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def load_user_config() -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "x": 20, "y": 40, "w": 455, "h": 760,
        "alpha": 94, "italian_names": False, "pinned": True,
        "view_mode": "AUTO", "sort_mode": "MANA_COLOR", "show_prof": True,
    }
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                defaults.update(data)
    except Exception:
        pass
    # Validate coordinates against the full multi-monitor virtual screen
    try:
        if sys.platform == "win32":
            u32 = ctypes.windll.user32
            vx = u32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
            vy = u32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
            vw = u32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
            vh = u32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
            w = max(385, min(540, int(defaults.get("w", 455))))
            h = max(500, min(920, int(defaults.get("h", 760))))
            x = int(defaults.get("x", 20))
            y = int(defaults.get("y", 40))
            if x < vx - 40 or x > vx + vw - 80 or y < vy - 20 or y > vy + vh - 80:
                x, y = 20, 40
            defaults["x"], defaults["y"], defaults["w"], defaults["h"] = x, y, w, h
    except Exception:
        pass
    return defaults


def save_user_config(cfg: Dict[str, Any]) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class GlobalHotkeyListener:
    """
    Zero-CPU Win32 system-wide hotkey listener (works even while MTG Arena has focus!).
    Registers Ctrl+Shift+X and F9 to toggle ez-pick visibility without breaking Ctrl+X Cut.
    """
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    VK_X = 0x58
    VK_F9 = 0x78

    def __init__(self, on_toggle) -> None:
        self.on_toggle = on_toggle
        self._thread_id: Optional[int] = None
        self.registered: List[str] = []
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        if sys.platform == "win32":
            self._thread.start()

    def stop(self) -> None:
        if sys.platform == "win32" and self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        try:
            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32
            self._thread_id = int(k32.GetCurrentThreadId())
            # Register Ctrl+Shift+X (ID=1) and F9 (ID=2)
            if u32.RegisterHotKey(None, 1, self.MOD_CONTROL | self.MOD_SHIFT | self.MOD_NOREPEAT, self.VK_X):
                self.registered.append("Ctrl+Shift+X")
            if u32.RegisterHotKey(None, 2, self.MOD_NOREPEAT, self.VK_F9):
                self.registered.append("F9")
            msg = wintypes.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    try:
                        self.on_toggle()
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            try:
                u32 = ctypes.windll.user32
                u32.UnregisterHotKey(None, 1)
                u32.UnregisterHotKey(None, 2)
            except Exception:
                pass


def disable_window_maximize(tk_root: tk.Tk) -> None:
    """Disables the Windows Maximize button (WS_MAXIMIZEBOX) so the overlay can never go fullscreen."""
    if sys.platform != "win32":
        return
    try:
        tk_root.update_idletasks()
        u32 = ctypes.windll.user32
        u32.GetParent.argtypes = [wintypes.HWND]
        u32.GetParent.restype = wintypes.HWND
        u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.GetWindowLongW.restype = ctypes.c_long
        u32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        u32.SetWindowLongW.restype = ctypes.c_long
        u32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        hwnd = u32.GetParent(tk_root.winfo_id()) or tk_root.winfo_id()
        GWL_STYLE = -16
        WS_MAXIMIZEBOX = 0x00010000
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_FRAMECHANGED = 0x0020
        style = u32.GetWindowLongW(hwnd, GWL_STYLE)
        u32.SetWindowLongW(hwnd, GWL_STYLE, style & ~WS_MAXIMIZEBOX)
        u32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
    except Exception:
        pass


def is_autostart_enabled() -> bool:
    return os.path.exists(STARTUP_SHORTCUT)


def set_autostart(enabled: bool) -> bool:
    """Creates or removes the Windows Startup shortcut for `ez-pick --auto`."""
    if sys.platform != "win32":
        return False
    try:
        if not enabled:
            if os.path.exists(STARTUP_SHORTCUT):
                os.remove(STARTUP_SHORTCUT)
            return True

        os.makedirs(STARTUP_DIR, exist_ok=True)
        if getattr(sys, "frozen", False):
            target = APP_EXECUTABLE
            args = "--auto"
            workdir = APP_DIR
        else:
            # Prefer ez-pick.exe if built in dist/, otherwise pyw ez_pick.py
            dist_exe = os.path.join(APP_DIR, "dist", "ez-pick.exe")
            root_exe = os.path.join(APP_DIR, "ez-pick.exe")
            if os.path.exists(root_exe):
                target, args, workdir = root_exe, "--auto", APP_DIR
            elif os.path.exists(dist_exe):
                target, args, workdir = dist_exe, "--auto", os.path.dirname(dist_exe)
            else:
                target = "pyw.exe"
                args = f'"{APP_EXECUTABLE}" --auto'
                workdir = APP_DIR

        ps_cmd = (
            f'$ws = New-Object -ComObject WScript.Shell; '
            f'$sc = $ws.CreateShortcut("{STARTUP_SHORTCUT}"); '
            f'$sc.TargetPath = "{target}"; '
            f'$sc.Arguments = "{args}"; '
            f'$sc.WorkingDirectory = "{workdir}"; '
            f'$sc.Description = "ez-pick — Auto-open MTGA Draft Overlay"; '
            f'$sc.Save()'
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            check=True,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        return os.path.exists(STARTUP_SHORTCUT)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Card Database
# ---------------------------------------------------------------------------

@dataclass
class CardInfo:
    grp_id: int
    name_en: str
    name_it: str
    expansion: str
    rarity: str
    mana_cost: str
    cmc: int
    colors: Tuple[str, ...]
    color_identity: Tuple[str, ...]
    types: Tuple[str, ...]
    subtypes: Tuple[str, ...]
    power: str
    toughness: str
    text_en: str
    text_it: str

    @property
    def is_creature(self) -> bool:
        return "Creature" in self.types

    @property
    def is_land(self) -> bool:
        return "Land" in self.types

    @property
    def is_basic_land(self) -> bool:
        return self.is_land and (
            self.name_en in ("Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes")
            or (self.rarity == "L" and not self.text_en)
        )

    @property
    def is_artifact(self) -> bool:
        return "Artifact" in self.types

    @property
    def color_key(self) -> str:
        if not self.colors:
            return "C"
        if len(self.colors) == 1:
            return self.colors[0]
        return "M"

    @property
    def color_str(self) -> str:
        return "".join(self.colors) if self.colors else "C"

    @property
    def pt_str(self) -> str:
        if self.power or self.toughness:
            return f"{self.power}/{self.toughness}"
        return ""

    def mana_tokens(self) -> List[str]:
        return re.findall(r"\{([^}]+)\}", self.mana_cost)

    def pip_counts(self) -> Dict[str, int]:
        counts = {c: 0 for c in "WUBRG"}
        for tok in self.mana_tokens():
            for ch in tok:
                if ch in counts:
                    counts[ch] += 1
        return counts

    def off_color_pips_for(self, deck_colors: List[str]) -> int:
        """
        True MTG mana-casting check: handles Hybrid mana like {(U/R)} or {U/B}!
        A hybrid pip {(U/R)} requires 0 off-color pips if EITHER U or R is in deck_colors.
        """
        if not deck_colors:
            return 0
        allowed = set(deck_colors)
        tokens = self.mana_tokens()
        if not tokens:
            return sum(1 for c in self.colors if c not in allowed)
        off = 0
        for tok in tokens:
            clean = tok.replace("(", "").replace(")", "")
            if "/" in clean:
                # Hybrid / twobrid token (e.g. U/R, 2/W, W/P)
                parts = clean.split("/")
                color_opts = [p for p in parts if p in "WUBRG"]
                has_generic = any(p.isdigit() or p == "P" for p in parts)
                if color_opts and not has_generic and not any(c in allowed for c in color_opts):
                    off += 1
            else:
                for ch in clean:
                    if ch in "WUBRG" and ch not in allowed:
                        off += 1
        return off

    def is_castable_with(self, deck_colors: List[str]) -> bool:
        return self.off_color_pips_for(deck_colors) == 0

    def effective_pips_for(self, deck_colors: List[str]) -> Dict[str, float]:
        """Counts colored pips paid by deck_colors (hybrid {(U/R)} in BR counts as R, not U!)."""
        allowed = set(deck_colors)
        counts: Dict[str, float] = {c: 0.0 for c in "WUBRG"}
        for tok in self.mana_tokens():
            clean = tok.replace("(", "").replace(")", "")
            if "/" in clean:
                color_opts = [p for p in clean.split("/") if p in "WUBRG"]
                matching = [c for c in color_opts if c in allowed]
                if len(matching) == 1:
                    counts[matching[0]] += 1.0
                elif len(matching) >= 2:
                    for c in matching:
                        counts[c] += 1.0 / len(matching)
                elif color_opts:
                    counts[color_opts[0]] += 1.0
            else:
                for ch in clean:
                    if ch in counts:
                        counts[ch] += 1.0
        return counts


def clean_mana(raw: Optional[str]) -> str:
    if not raw:
        return ""
    tokens = re.findall(r"o([A-Z0-9/]+|\([^)]+\))", raw)
    if not tokens:
        return raw.replace("o", "")
    return "".join(f"{{{t}}}" for t in tokens)


def clean_loc_text(s: Optional[str]) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\{o([^}]+)\}", r"{\1}", s)
    s = re.sub(r"\{(\d+)o([WUBRG])\}", r"{\1}{\2}", s)
    s = re.sub(
        r"STATIONLEVEL\s*\[([^\]]+)\]\s*\[([^\]]*)\]\s*\[([^\]]*)\]",
        lambda m: f"Station {m.group(1)}" + (f" ({m.group(2)})" if m.group(2) else "") + f": {m.group(3)}",
        s,
    )
    return s.strip()


def find_card_db() -> Optional[str]:
    candidates = []
    for base in MTGA_SEARCH_DIRS:
        pattern = os.path.join(base, "MTGA_Data", "Downloads", "Raw", "Raw_CardDatabase_*.mtga")
        candidates.extend(glob.glob(pattern))
    if not candidates:
        return None
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return candidates[0]


class CardDatabase:
    def __init__(self) -> None:
        self.cards: Dict[int, CardInfo] = {}
        self.by_name: Dict[str, CardInfo] = {}
        self.db_path = find_card_db()
        if self.db_path:
            self._load(self.db_path)

    def _load(self, path: str) -> None:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        cur = con.cursor()
        en_loc: Dict[int, str] = {}
        for lid, txt in cur.execute("SELECT LocId, Loc FROM Localizations_enUS"):
            if lid not in en_loc:
                en_loc[lid] = clean_loc_text(txt)
        it_loc: Dict[int, str] = {}
        try:
            for lid, txt in cur.execute("SELECT LocId, Loc FROM Localizations_itIT"):
                if lid not in it_loc:
                    it_loc[lid] = clean_loc_text(txt)
        except Exception:
            it_loc = en_loc

        type_enum: Dict[str, str] = {}
        subtype_enum: Dict[str, str] = {}
        for etype, val, lid in cur.execute("SELECT Type, Value, LocId FROM Enums WHERE Type IN ('CardType', 'SubType')"):
            label = en_loc.get(lid, "")
            if etype == "CardType":
                type_enum[str(val)] = label
            elif etype == "SubType":
                subtype_enum[str(val)] = label

        query = """
            SELECT GrpId, TitleId, ExpansionCode, Rarity, OldSchoolManaText,
                   Colors, ColorIdentity, Types, Subtypes, Power, Toughness,
                   AbilityIds, Order_CMCWithXLast
            FROM Cards
        """
        for row in cur.execute(query):
            (
                grp_id, title_id, exp, rarity, mana_raw,
                colors_raw, ci_raw, types_raw, subtypes_raw,
                power, toughness, ability_ids, cmc,
            ) = row
            name_en = en_loc.get(title_id, f"Card #{grp_id}")
            name_it = it_loc.get(title_id, name_en)
            colors = tuple(
                COLOR_MAP[c.strip()]
                for c in (colors_raw or "").split(",")
                if c.strip() in COLOR_MAP
            )
            ci = tuple(
                COLOR_MAP[c.strip()]
                for c in (ci_raw or "").split(",")
                if c.strip() in COLOR_MAP
            )
            types = tuple(
                type_enum[t.strip()]
                for t in (types_raw or "").split(",")
                if t.strip() in type_enum
            )
            subtypes = tuple(
                subtype_enum[t.strip()]
                for t in (subtypes_raw or "").split(",")
                if t.strip() in subtype_enum
            )
            en_abilities: List[str] = []
            it_abilities: List[str] = []
            seen_en: Set[str] = set()
            if ability_ids:
                for part in ability_ids.split(","):
                    if ":" in part:
                        try:
                            tid = int(part.split(":")[1])
                            t_en = en_loc.get(tid, "")
                            t_it = it_loc.get(tid, t_en)
                            if t_en and t_en not in seen_en:
                                seen_en.add(t_en)
                                en_abilities.append(t_en)
                                it_abilities.append(t_it)
                        except ValueError:
                            pass
            card = CardInfo(
                grp_id=int(grp_id),
                name_en=name_en,
                name_it=name_it,
                expansion=(exp or "").upper(),
                rarity=RARITY_MAP.get(rarity, "C"),
                mana_cost=clean_mana(mana_raw),
                cmc=int(cmc) if cmc is not None and cmc < 99 else 0,
                colors=colors,
                color_identity=ci,
                types=types,
                subtypes=subtypes,
                power=str(power) if power is not None else "",
                toughness=str(toughness) if toughness is not None else "",
                text_en="\n".join(en_abilities),
                text_it="\n".join(it_abilities),
            )
            self.cards[card.grp_id] = card
            self.by_name[name_en.lower()] = card
        con.close()

    def get(self, grp_id: int) -> CardInfo:
        c = self.cards.get(grp_id)
        if c:
            return c
        return CardInfo(
            grp_id=grp_id, name_en=f"Unknown #{grp_id}", name_it=f"Sconosciuta #{grp_id}",
            expansion="???", rarity="C", mana_cost="", cmc=0, colors=(), color_identity=(),
            types=(), subtypes=(), power="", toughness="", text_en="", text_it="",
        )


# ---------------------------------------------------------------------------
# 17Lands Client
# ---------------------------------------------------------------------------

@dataclass
class CardRating17L:
    name: str
    mtga_id: Optional[int]
    gih_wr: Optional[float] = None
    gih_games: int = 0
    gp_wr: Optional[float] = None
    gp_games: int = 0
    iwd: Optional[float] = None
    alsa: Optional[float] = None
    ata: Optional[float] = None
    play_rate: Optional[float] = None
    seen_count: int = 0
    pick_count: int = 0
    game_count: int = 0
    pool_count: int = 0

    @property
    def pick_rate(self) -> Optional[float]:
        if self.seen_count >= 20:
            return self.pick_count / self.seen_count
        return None

    @property
    def play_proxy(self) -> Optional[float]:
        if self.play_rate is not None:
            return self.play_rate
        if self.pool_count >= 25:
            return min(1.0, self.game_count / max(1, self.pool_count))
        return None


class SeventeenLandsClient:
    def __init__(self) -> None:
        self.ratings_by_id: Dict[int, CardRating17L] = {}
        self.ratings_by_name: Dict[str, CardRating17L] = {}
        self.loaded_sets: Set[str] = set()
        self.status_text: str = "17Lands: caricamento..."
        self._lock = threading.Lock()

    def load_set_async(self, expansion: str, callback=None) -> None:
        exp = expansion.upper()
        if not exp or exp in self.loaded_sets:
            return
        self.loaded_sets.add(exp)

        def worker():
            self._load_set(exp)
            if callback:
                callback()

        threading.Thread(target=worker, daemon=True).start()

    def _load_set(self, exp: str) -> None:
        cache_path = os.path.join(DATA_DIR, f"17lands_cache_{exp}.json")
        combined: List[Dict[str, Any]] = []
        used_cache = False
        if os.path.exists(cache_path):
            if (time.time() - os.path.getmtime(cache_path)) < 7200:
                try:
                    with open(cache_path, "r", encoding="utf-8") as f:
                        combined = json.load(f)
                    used_cache = True
                except Exception:
                    combined = []

        if not combined:
            merged: Dict[str, Dict[str, Any]] = {}
            for fmt in ("PremierDraft", "QuickDraft"):
                url = f"https://www.17lands.com/card_ratings/data?expansion={exp}&format={fmt}"
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        rows = json.loads(resp.read().decode("utf-8"))
                    for r in rows:
                        key = str(r.get("mtga_id") or r.get("name"))
                        if key not in merged:
                            merged[key] = dict(r)
                        else:
                            cur = merged[key]
                            if cur.get("ever_drawn_win_rate") is None and r.get("ever_drawn_win_rate") is not None:
                                cur["ever_drawn_win_rate"] = r["ever_drawn_win_rate"]
                                cur["ever_drawn_game_count"] = r.get("ever_drawn_game_count")
                                cur["drawn_improvement_win_rate"] = r.get("drawn_improvement_win_rate")
                            if cur.get("win_rate") is None and r.get("win_rate") is not None:
                                cur["win_rate"] = r["win_rate"]
                            if cur.get("play_rate") is None and r.get("play_rate") is not None:
                                cur["play_rate"] = r["play_rate"]
                            if cur.get("avg_seen") is None and r.get("avg_seen") is not None:
                                cur["avg_seen"] = r["avg_seen"]
                            if cur.get("avg_pick") is None and r.get("avg_pick") is not None:
                                cur["avg_pick"] = r["avg_pick"]
                            cur["seen_count"] = (cur.get("seen_count") or 0) + (r.get("seen_count") or 0)
                            cur["pick_count"] = (cur.get("pick_count") or 0) + (r.get("pick_count") or 0)
                            cur["game_count"] = (cur.get("game_count") or 0) + (r.get("game_count") or 0)
                            cur["pool_count"] = (cur.get("pool_count") or 0) + (r.get("pool_count") or 0)
                except Exception:
                    pass
            combined = list(merged.values())
            if combined:
                try:
                    with open(cache_path, "w", encoding="utf-8") as f:
                        json.dump(combined, f)
                except Exception:
                    pass

        with self._lock:
            rated_cnt = 0
            for r in combined:
                mid = r.get("mtga_id")
                name = r.get("name", "")
                cr = CardRating17L(
                    name=name,
                    mtga_id=int(mid) if mid is not None else None,
                    gih_wr=r.get("ever_drawn_win_rate"),
                    gih_games=int(r.get("ever_drawn_game_count") or 0),
                    gp_wr=r.get("win_rate"),
                    gp_games=int(r.get("game_count") or 0),
                    iwd=r.get("drawn_improvement_win_rate"),
                    alsa=r.get("avg_seen"),
                    ata=r.get("avg_pick"),
                    play_rate=r.get("play_rate"),
                    seen_count=int(r.get("seen_count") or 0),
                    pick_count=int(r.get("pick_count") or 0),
                    game_count=int(r.get("game_count") or 0),
                    pool_count=int(r.get("pool_count") or 0),
                )
                if cr.gih_wr is not None:
                    rated_cnt += 1
                if cr.mtga_id is not None:
                    self.ratings_by_id[cr.mtga_id] = cr
                if name:
                    self.ratings_by_name[name.lower()] = cr
            src = "cache" if used_cache else "live"
            self.status_text = f"17Lands {exp} ({src}): {len(combined)} carte ({rated_cnt} GIH WR)"

    def lookup(self, card: CardInfo) -> Optional[CardRating17L]:
        with self._lock:
            r = self.ratings_by_id.get(card.grp_id)
            if r:
                return r
            return self.ratings_by_name.get(card.name_en.lower())


# ---------------------------------------------------------------------------
# Whole-Deck Strategic Draft Engine & Auto-Deckbuilder
# ---------------------------------------------------------------------------

def score_to_grade(score: float) -> str:
    if score >= 92:
        return "A+"
    if score >= 86:
        return "A"
    if score >= 81:
        return "A-"
    if score >= 76:
        return "B+"
    if score >= 70:
        return "B"
    if score >= 65:
        return "B-"
    if score >= 60:
        return "C+"
    if score >= 54:
        return "C"
    if score >= 48:
        return "C-"
    if score >= 41:
        return "D+"
    if score >= 33:
        return "D"
    return "F"


@dataclass
class ScoredPick:
    card: CardInfo
    rating: Optional[CardRating17L]
    total_score: float
    base_score: float
    color_bonus: float
    curve_bonus: float
    synergy_bonus: float
    grade: str
    source_tag: str
    reasons: List[str]
    role_badge: str = ""


class DraftScorer:
    def __init__(self, db: CardDatabase, stats: SeventeenLandsClient) -> None:
        self.db = db
        self.stats = stats

    def is_removal(self, card: CardInfo) -> bool:
        if card.is_land:
            return False
        t = card.text_en.lower()
        # Specifically creature / permanent / any-target removal (NOT pure artifact/enchantment hate!)
        if any(k in t for k in (
            "destroy target creature",
            "destroy target nonland",
            "destroy target nonartifact creature",
            "destroy target permanent",
            "destroy target planeswalker",
            "exile target creature",
            "exile target nonland",
            "exile target permanent",
            "gets -",
            "fight",
            "can't attack or block",
            "return target creature",
            "tap target creature",
            "put a stun counter",
        )):
            return True
        if "deals " in t and ("target creature" in t or "any target" in t or "target attacking" in t):
            return True
        return False

    def is_fixing(self, card: CardInfo) -> bool:
        t = card.text_en.lower()
        if card.is_land:
            return len(card.color_identity) >= 2 or "any color" in t or "search your library for a basic land" in t
        return (
            "add one mana of any color" in t
            or "create a treasure" in t
            or "search your library for a basic land" in t
        )

    def _heuristic_base(self, card: CardInfo) -> float:
        t = card.text_en.lower()
        score = {"M": 72.0, "R": 68.0, "U": 58.0, "C": 51.0, "L": 44.0}.get(card.rarity, 50.0)
        if "destroy target" in t or "exile target" in t:
            score += 9.0
        elif "deals " in t and ("target creature" in t or "any target" in t):
            score += 7.0
        elif "gets -" in t and ("-2/-2" in t or "-3/-3" in t or "-4/-4" in t or "-x/-x" in t):
            score += 7.0
        if "draw two" in t or "draw three" in t or "draw a card" in t:
            score += 5.5
        if "create " in t and ("creature token" in t or "treasure token" in t or "token that's a copy" in t):
            score += 4.5
        if "+1/+1 counter" in t and ("beginning of" in t or "whenever" in t):
            score += 5.5
        if "destroy all" in t or "exile all" in t:
            score += 8.0
        for kw, val in (
            ("flying", 3.5), ("deathtouch", 3.5), ("lifelink", 2.5), ("menace", 2.5),
            ("first strike", 2.5), ("double strike", 4.5), ("trample", 2.0), ("haste", 2.0),
            ("vigilance", 1.5), ("flash", 2.0), ("ward", 2.5), ("indestructible", 5.0),
        ):
            if kw in t:
                score += val
        if card.is_creature:
            try:
                p, th = int(card.power), int(card.toughness)
                if card.cmc <= 2 and (p + th) >= 4:
                    score += 4.0
                elif card.cmc == 3 and (p + th) >= 6:
                    score += 3.0
                elif card.cmc >= 6:
                    score -= 4.0
            except ValueError:
                pass
        elif card.is_land and self.is_fixing(card):
            score += 9.0
        if len(card.colors) >= 2 and not any("/" in tok for tok in card.mana_tokens()):
            score -= 2.5 * (len(card.colors) - 1)
        return max(20.0, min(92.0, score))

    def base_score(self, card: CardInfo, rating: Optional[CardRating17L], omni: bool) -> Tuple[float, str, List[str]]:
        if omni:
            return self._omniscience_score(card)
        reasons: List[str] = []
        heur = self._heuristic_base(card)

        if not rating:
            reasons.append(f"Stima ({card.rarity})")
            return heur, "EST", reasons

        signals: List[Tuple[float, float]] = []
        has_wr = False

        if rating.gih_wr is not None:
            n = max(200, rating.gih_games or 500)
            shrunk_gih = (rating.gih_wr * n + 0.54 * 450.0) / (n + 450.0)
            gih_score = 52.0 + (shrunk_gih - 0.50) * 325.0
            if rating.iwd is not None:
                gih_score += max(-4.0, min(5.0, rating.iwd * 40.0))
            signals.append((max(18.0, min(96.0, gih_score)), 0.52))
            reasons.append(f"GIH {rating.gih_wr*100:.1f}%")
            has_wr = True
        elif rating.gp_wr is not None:
            n = max(200, rating.gp_games or 400)
            shrunk_gp = (rating.gp_wr * n + 0.535 * 500.0) / (n + 500.0)
            gp_score = 52.0 + (shrunk_gp - 0.50) * 310.0
            signals.append((max(18.0, min(93.0, gp_score)), 0.42))
            reasons.append(f"WR {rating.gp_wr*100:.1f}%")
            has_wr = True

        pr = rating.pick_rate
        if pr is not None:
            if pr >= 0.70:
                pr_score = 88.0 + min(0.25, pr - 0.70) * 44.0
            elif pr >= 0.40:
                pr_score = 73.0 + (pr - 0.40) * 50.0
            elif pr >= 0.18:
                pr_score = 58.0 + (pr - 0.18) * 68.0
            else:
                pr_score = 34.0 + pr * 133.0
            pr_w = 0.58 if (not has_wr and pr >= 0.50) else (0.40 if not has_wr else 0.24)
            signals.append((max(20.0, min(99.0, pr_score)), pr_w))
            if not has_wr or pr >= 0.35:
                reasons.append(f"Pick {pr*100:.0f}%")

        if rating.ata is not None:
            ata_score = 97.0 - rating.ata * 6.0
            signals.append((max(22.0, min(96.0, ata_score)), 0.18))
        if rating.alsa is not None:
            alsa_score = 93.0 - rating.alsa * 6.4
            signals.append((max(20.0, min(92.0, alsa_score)), 0.18))
            reasons.append(f"ALSA {rating.alsa:.1f}")

        pp = rating.play_proxy
        if pp is not None:
            heur += max(-10.0, min(7.0, (pp - 0.72) * 28.0))

        w_sum = sum(w for _, w in signals)
        h_w = 0.14 if has_wr else (0.18 if (pr is not None and pr >= 0.55) else 0.28)
        s = (sum(v * w for v, w in signals) + heur * h_w) / (w_sum + h_w)
        s = max(16.0, min(99.0, s))
        tag = "17L" if has_wr else ("17L~" if signals else "EST")
        return s, tag, reasons[:3]

    def _omniscience_score(self, card: CardInfo) -> Tuple[float, str, List[str]]:
        t = card.text_en.lower()
        reasons = ["OMNI"]
        if card.is_land:
            return 5.0, "OMNI", ["OMNI: mai terre!"]
        score = 45.0
        if "draw three" in t or "draw four" in t or "draw cards equal" in t:
            score += 42.0
            reasons.append("Pesca massiccia!")
        elif "draw two" in t:
            score += 34.0
            reasons.append("Pesca 2!")
        elif "draw a card" in t or "draw x" in t:
            score += 22.0
            reasons.append("Cantrip/Pesca")
        if "return " in t and "graveyard to your hand" in t:
            score += 14.0
            reasons.append("Ricorsione")
        if "counter target" in t:
            score += 20.0
            reasons.append("Counter gratis")
        if "discard" in t and ("opponent" in t or "target player" in t):
            score += 14.0
            reasons.append("Scarta-mano")
        if "destroy target" in t or "exile target" in t:
            score += 12.0
            reasons.append("Rimozione gratis")
        if "create " in t and "token" in t:
            score += 8.0
        if "haste" in t or "flying" in t or "flash" in t:
            score += 6.0
        if card.cmc >= 6:
            score += 18.0
            reasons.append(f"Bomba CMC {card.cmc}")
        elif card.cmc >= 4:
            score += 9.0
        elif card.cmc <= 1 and "draw" not in t and "counter" not in t:
            score -= 10.0
        if ":" in card.text_en:
            score += 6.0
            reasons.append("Abilità WUBRG")
        if card.rarity in ("R", "M"):
            score += 6.0
        return max(10.0, min(99.0, score)), "OMNI", reasons

    def analyze_pool(
        self,
        picked_ids: List[int],
        locked_colors: Optional[List[str]] = None,
        pack_num: int = 1,
        pick_num: int = 1,
    ) -> Dict[str, Any]:
        cards = [self.db.get(g) for g in picked_ids]
        color_weights = {c: 0.0 for c in "WUBRG"}
        color_counts = {c: 0 for c in "WUBRG"}

        card_bases: List[Tuple[CardInfo, float]] = []
        for card in cards:
            r = self.stats.lookup(card)
            b, _, _ = self.base_score(card, r, omni=False)
            card_bases.append((card, b))
            if card.is_land:
                continue
            w = max(0.35, (b - 38.0) / 22.0)
            if len(card.colors) == 1:
                color_weights[card.colors[0]] += w
                color_counts[card.colors[0]] += 1
            elif len(card.colors) >= 2:
                for col in card.colors:
                    color_weights[col] += w * 0.7
                    color_counts[col] += 1

        ranked_colors = sorted(color_weights.items(), key=lambda kv: kv[1], reverse=True)
        if locked_colors:
            top_colors = list(locked_colors[:2])
            strategy_locked = True
        else:
            strategy_locked = False
            top_colors = [c for c, w in ranked_colors[:2] if w >= 1.1]
            if len(top_colors) == 2 and ranked_colors[1][1] < 1.8 and len(cards) <= 5:
                top_colors = [ranked_colors[0][0]]

        arch_name = ""
        arch_keywords: List[str] = []
        target_creatures = 15
        target_2drops = 6
        is_aggro = False
        if len(top_colors) == 2:
            pair = (top_colors[0], top_colors[1])
            rev = (top_colors[1], top_colors[0])
            info = TRK_ARCHETYPES.get(pair) or TRK_ARCHETYPES.get(rev)
            if info:
                arch_name, arch_keywords, target_creatures, target_2drops, is_aggro = info

        curve = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
        creatures = 0
        noncreatures = 0
        removal = 0
        fixing = 0
        playables = 0
        artifacts = 0
        off_color_bombs: List[CardInfo] = []

        for card, b in card_bases:
            if self.is_fixing(card):
                fixing += 1
            on_col = (not top_colors) or (not card.colors) or all(c in top_colors for c in card.colors)
            if not on_col:
                if b >= 76 and not card.is_land:
                    off_color_bombs.append(card)
                continue
            if card.is_land:
                continue
            if b >= 45:
                playables += 1
            if card.is_creature:
                creatures += 1
            else:
                noncreatures += 1
            if card.is_artifact:
                artifacts += 1
            if self.is_removal(card):
                removal += 1
            bucket = min(5, max(1, card.cmc))
            curve[bucket] += 1

        n = len(cards)
        if strategy_locked:
            phase_label = f"BLOCCATO {'/'.join(top_colors)}"
        elif n <= 3:
            phase_label = "FASE 1 · Resta Aperto (prendi potere)"
        elif pack_num == 1 and n <= 9:
            phase_label = "FASE 2 · Cerca la Corsia Aperta"
        elif pack_num <= 2:
            phase_label = "FASE 3 · Costruisci Archetipo"
        else:
            phase_label = "FASE 4 · Chiudi Buchi del Mazzo"

        needs: List[str] = []
        if n >= 5:
            if curve[2] < target_2drops and (pack_num >= 2 or n >= 8):
                needs.append(f"2-drop ({curve[2]}/{target_2drops})")
            if creatures < min(target_creatures, max(6, int(playables * 0.65))) and n >= 7:
                needs.append(f"creature ({creatures}/{target_creatures})")
            if removal < 3 and n >= 7:
                needs.append(f"rimozioni ({removal}/4)")
            if curve[5] >= 4:
                needs.append("stop drop 5+!")
            if off_color_bombs and fixing < 2:
                needs.append(f"fixing per splash ({off_color_bombs[0].name_en})")
            if playables >= 22:
                needs.append("23 giocabili pronte: punta a bombe/fixing!")

        return {
            "count": n,
            "playables": playables,
            "color_weights": color_weights,
            "color_counts": color_counts,
            "top_colors": top_colors,
            "strategy_locked": strategy_locked,
            "archetype": arch_name,
            "arch_keywords": arch_keywords,
            "target_creatures": target_creatures,
            "target_2drops": target_2drops,
            "is_aggro": is_aggro,
            "curve": curve,
            "creatures": creatures,
            "noncreatures": noncreatures,
            "removal": removal,
            "fixing": fixing,
            "artifacts": artifacts,
            "phase_label": phase_label,
            "needs": needs,
            "off_color_bombs": [c.name_en for c in off_color_bombs[:2]],
        }

    def detect_pack_signals(
        self,
        pack_ids: List[int],
        pack_num: int,
        pick_num: int,
        omni: bool = False,
    ) -> Tuple[Dict[str, float], Dict[str, Tuple[str, float, int]], Set[int]]:
        """
        Detects open-lane table signals in Pack 1 Picks 4–10 by comparing cards still
        in the pack against their 17Lands ALSA and standalone base score.
        Returns: (color_signal_scores, best_signal_card_per_color, signaling_card_grpids)
        """
        col_scores: Dict[str, float] = {c: 0.0 for c in "WUBRG"}
        best_card: Dict[str, Tuple[str, float, int]] = {}
        signal_gids: Set[int] = set()
        if omni or pack_num != 1 or pick_num < 4 or pick_num > 10:
            return col_scores, best_card, signal_gids

        for gid in pack_ids:
            card = self.db.get(gid)
            if card.is_land or not card.colors:
                continue
            rating = self.stats.lookup(card)
            base, _, _ = self.base_score(card, rating, omni=False)
            alsa = rating.alsa if (rating and rating.alsa is not None) else None

            # How unexpectedly late is this card?
            strength = 0.0
            if alsa is not None and alsa <= 5.2 and (pick_num - alsa) >= 1.25 and base >= 58.0:
                strength = (pick_num - alsa) * 0.75 + max(0.0, (base - 58.0) / 14.0)
            elif base >= 70.0 and pick_num >= 4:
                strength = 1.4 + (base - 70.0) / 10.0
            elif base >= 64.0 and pick_num >= 6:
                strength = 1.1 + (base - 64.0) / 12.0

            if strength <= 0.0:
                continue

            # Monocolor cards are much cleaner signals than gold cards
            mult = 1.0 if len(card.colors) == 1 else 0.38
            signal_gids.add(gid)
            for col in card.colors:
                s_val = strength * mult
                col_scores[col] += s_val
                prev = best_card.get(col)
                if prev is None or s_val > prev[1]:
                    best_card[col] = (card.name_en, alsa if alsa is not None else 0.0, pick_num)

        return col_scores, best_card, signal_gids

    def score_pack(
        self,
        pack_ids: List[int],
        picked_ids: List[int],
        pack_num: int,
        pick_num: int,
        omni: bool = False,
        locked_colors: Optional[List[str]] = None,
        table_signals: Optional[Dict[str, float]] = None,
    ) -> Tuple[List[ScoredPick], Dict[str, Any]]:
        pool = self.analyze_pool(picked_ids, locked_colors=locked_colors, pack_num=pack_num, pick_num=pick_num)
        n_picked = len(picked_ids)
        top_colors: List[str] = pool["top_colors"]
        arch_keywords: List[str] = pool["arch_keywords"]
        locked = pool["strategy_locked"]

        # Detect live open signals on this pack
        cur_sig_scores, cur_sig_best, cur_sig_gids = self.detect_pack_signals(pack_ids, pack_num, pick_num, omni=omni)
        combined_signals = {c: (table_signals.get(c, 0.0) if table_signals else 0.0) for c in "WUBRG"}
        if not table_signals:
            for c, v in cur_sig_scores.items():
                combined_signals[c] += v
        open_colors = [c for c, v in sorted(combined_signals.items(), key=lambda kv: kv[1], reverse=True) if v >= 1.5][:2]
        pool["open_colors"] = open_colors
        pool["pack_signal_best"] = cur_sig_best

        if omni:
            commit = 0.0
        elif locked:
            commit = 1.0
        elif n_picked <= 2:
            commit = 0.12 if n_picked >= 1 else 0.0
        elif pack_num == 1:
            commit = min(0.75, 0.20 + (n_picked - 2) * 0.075)
        elif pack_num == 2:
            commit = 0.92
        else:
            commit = 1.10

        late_need_mult = 1.5 if pack_num >= 3 else (1.15 if pack_num == 2 else 0.75)

        results: List[ScoredPick] = []
        for gid in pack_ids:
            card = self.db.get(gid)
            rating = self.stats.lookup(card)

            # Basic lands are FREE after the draft — NEVER pick a basic land over any spell!
            if card.is_basic_land:
                results.append(
                    ScoredPick(
                        card=card, rating=rating, total_score=1.0, base_score=1.0,
                        color_bonus=0.0, curve_bonus=0.0, synergy_bonus=0.0,
                        grade="F", source_tag="BASE",
                        reasons=["Terra base (gratis dopo il draft!)"],
                        role_badge="SKIP",
                    )
                )
                continue

            base, src_tag, reasons = self.base_score(card, rating, omni=omni)
            color_bonus = 0.0
            curve_bonus = 0.0
            synergy_bonus = 0.0
            role_badge = ""

            # Mark open-table signal cards & give a smart lane-finding boost in Phase 2 (P1P4-P1P9)
            if not omni and gid in cur_sig_gids:
                role_badge = "📡 OPEN"
                reasons.append("Segnale aperto!")
                if not locked and pack_num == 1 and 4 <= pick_num <= 9:
                    synergy_bonus += min(4.0, 1.5 + max(combined_signals.get(c, 0.0) for c in card.colors) * 0.6)

            if not omni and commit > 0 and top_colors:
                off_pips = card.off_color_pips_for(top_colors)
                castable = (off_pips == 0)

                if not card.colors:
                    if card.is_land and self.is_fixing(card):
                        matches = sum(1 for c in card.color_identity if c in top_colors)
                        if matches >= 2:
                            color_bonus = 11.0 * commit
                            reasons.append("Dual perfetta!")
                            role_badge = "FIX"
                        elif matches == 1 and (pool["off_color_bombs"] or pool["playables"] >= 16):
                            color_bonus = 6.5 * commit
                            reasons.append("Fixing splash")
                            role_badge = "FIX"
                        else:
                            color_bonus = -8.0 * commit
                    elif card.is_land:
                        # Non-fixing utility land (e.g. off-color activation)
                        color_bonus = -9.0 * commit
                        reasons.append("Terra utilità")
                    else:
                        color_bonus = 5.5 * commit
                        reasons.append("Incolore OK")
                elif castable:
                    is_hybrid_cast = any(c not in top_colors for c in card.colors)
                    if is_hybrid_cast:
                        color_bonus = (10.5 if len(top_colors) == 2 else 6.5) * commit
                        reasons.append(f"Ibrida OK ({''.join(top_colors)})")
                    elif len(card.colors) == 2 and len(top_colors) == 2:
                        color_bonus = 13.5 * commit
                        reasons.append(f"Gold {''.join(top_colors)}!")
                    else:
                        color_bonus = (11.5 if len(top_colors) == 2 else 7.0) * commit
                        reasons.append(f"In colore ({''.join(top_colors)})")
                elif len(top_colors) == 1 and pack_num == 1 and not locked:
                    color_bonus = 1.5 if base >= 68 else -3.0 * commit
                    if base >= 72:
                        reasons.append(f"2° colore? ({card.color_str})")
                elif off_pips == 1 and base >= 74 and (pool["fixing"] >= 1 or pack_num <= 2):
                    color_bonus = -3.5 if pool["fixing"] >= 2 else -7.0
                    reasons.append("✨ Splash bomba!")
                    role_badge = "SPLASH"
                else:
                    pen = -17.0 * commit
                    if pack_num == 1 and n_picked <= 5 and base >= 78 and not locked:
                        pen *= 0.35
                        reasons.append("Pivot bomba?")
                    else:
                        # Counter-pick / hate-draft ordering among off-color spells:
                        # Rank dangerous bombs, removal, and rares above weak off-color filler
                        hate_tie = 0.0
                        if card.rarity in ("M", "R"):
                            hate_tie += 4.0
                        if self.is_removal(card):
                            hate_tie += 2.5
                        if not card.is_land:
                            hate_tie += 1.5
                        pen += hate_tie
                        reasons.append("Fuori colore")
                    color_bonus = pen

                if color_bonus >= -1.0 and not card.is_land and (n_picked >= 4 or locked):
                    c_cnt = pool["curve"]
                    if card.is_creature and card.cmc == 2:
                        deficit = pool["target_2drops"] - c_cnt[2]
                        if deficit > 0:
                            curve_bonus += min(8.0, (2.2 + deficit * 1.0) * late_need_mult)
                            reasons.append(f"Buco 2-drop ({c_cnt[2]}/{pool['target_2drops']})")
                            role_badge = role_badge or "2-DROP"
                    elif card.is_creature and card.cmc == 1 and pool["is_aggro"] and c_cnt[1] < 3:
                        curve_bonus += 3.5 * late_need_mult
                        reasons.append("Aggro 1-drop")
                    elif card.is_creature and card.cmc == 3 and c_cnt[3] < 4:
                        curve_bonus += 3.0 * late_need_mult
                        reasons.append("Curva 3-drop")
                    elif card.cmc == 4 and c_cnt[4] >= 5:
                        curve_bonus -= 3.0 * late_need_mult
                    elif card.cmc >= 5:
                        if c_cnt[5] >= 4:
                            curve_bonus -= 7.5 * late_need_mult
                            reasons.append("Troppi 5+ drop!")
                        elif c_cnt[5] == 0 and pack_num >= 2 and base >= 64:
                            curve_bonus += 2.5
                            reasons.append("Chiusura curva")

                    if card.is_creature:
                        crea_gap = pool["target_creatures"] - pool["creatures"]
                        if crea_gap >= 5 and n_picked >= 10:
                            curve_bonus += 4.5 * late_need_mult
                            if "Buco" not in " ".join(reasons):
                                reasons.append(f"Serve creatura ({pool['creatures']}/{pool['target_creatures']})")
                    else:
                        if pack_num >= 2 and pool["creatures"] < 9 and not self.is_removal(card):
                            curve_bonus -= 4.5

                    if self.is_removal(card):
                        if pool["removal"] < 4:
                            curve_bonus += 5.5 * late_need_mult
                            reasons.append(f"Rimozione ({pool['removal']}/4)")
                            role_badge = "REM"
                        else:
                            curve_bonus += 1.5

                    if self.is_fixing(card) and pool["off_color_bombs"] and pool["fixing"] < 2:
                        curve_bonus += 5.0
                        reasons.append("Fixing per bomba")
                        role_badge = "FIX"

                if arch_keywords and color_bonus >= -1.0:
                    blob = (
                        card.name_en + " " + " ".join(card.types) + " "
                        + " ".join(card.subtypes) + " " + card.text_en
                    ).lower()
                    hits = sum(1 for kw in arch_keywords if kw in blob)
                    if hits >= 2:
                        synergy_bonus += 6.0
                        reasons.append(f"🔥 Sinergia {pool['archetype'].split('/')[0].strip()}")
                    elif hits == 1:
                        synergy_bonus += 2.8
                        reasons.append("Sinergia archetipo")
                    if pool["artifacts"] >= 4 and ("artifact" in blob or card.is_artifact) and set(top_colors) in ({"W", "B"}, {"W", "U"}):
                        synergy_bonus += 2.5

            total = max(5.0, min(100.0, base + color_bonus + curve_bonus + synergy_bonus))
            results.append(
                ScoredPick(
                    card=card,
                    rating=rating,
                    total_score=total,
                    base_score=base,
                    color_bonus=color_bonus,
                    curve_bonus=curve_bonus,
                    synergy_bonus=synergy_bonus,
                    grade=score_to_grade(total),
                    source_tag=src_tag,
                    reasons=reasons[:3],
                    role_badge=role_badge,
                )
            )

        results.sort(key=lambda sp: sp.total_score, reverse=True)

        # Counter-pick / Hate-draft labeling: if top non-land pick is off-color, highlight it clearly!
        if not omni and results and results[0].color_bonus < -5.0 and not results[0].card.is_basic_land:
            top = results[0]
            top.role_badge = "💎 RARA" if top.card.rarity in ("M", "R") else "🛡️ HATE"
            top.reasons = ["Counter-pick (togli minaccia!)"] + [r for r in top.reasons if r != "Fuori colore"][:2]

        return results, pool

    def _is_combat_trick_or_situational(self, card: CardInfo) -> bool:
        if card.is_creature or card.is_land:
            return False
        t = card.text_en.lower()
        if self.is_removal(card):
            return False
        return (
            "gets +" in t
            or "until end of turn" in t
            or "look at the top" in t
            or "exile the top two" in t
        )

    def _is_fragile_dork(self, card: CardInfo) -> bool:
        if not card.is_creature:
            return False
        t = card.text_en.lower()
        return ("{t}: add " in t) and card.toughness in ("1", "2") and card.cmc <= 2

    def _deck_card_power(self, card: CardInfo, rating: Optional[CardRating17L], omni: bool) -> float:
        """
        Win-rate-first score specifically for DECKBUILDING (ignores ALSA/ATA pick order!).
        Uses GIH WR + GP WR + play_rate + high pick_rate (for low-sample Rares/Uncommons).
        """
        if omni:
            b, _, _ = self._omniscience_score(card)
            return b
        heur = self._heuristic_base(card)
        if not rating:
            return heur
        signals: List[Tuple[float, float]] = []
        if rating.gih_wr is not None:
            n = max(200, rating.gih_games or 500)
            shrunk = (rating.gih_wr * n + 0.545 * 280.0) / (n + 280.0)
            gih_s = 50.0 + (shrunk - 0.50) * 390.0
            if rating.iwd is not None:
                gih_s += max(-4.0, min(6.0, rating.iwd * 45.0))
            signals.append((max(18.0, min(98.0, gih_s)), 0.65))
        if rating.gp_wr is not None:
            n = max(200, rating.gp_games or 400)
            shrunk_gp = (rating.gp_wr * n + 0.54 * 320.0) / (n + 320.0)
            gp_s = 50.0 + (shrunk_gp - 0.50) * 360.0
            signals.append((max(18.0, min(96.0, gp_s)), 0.42 if not signals else 0.18))
        # High pick_rate & play_rate are strong signals for Rares/Uncommons that lack GIH WR yet
        if rating.gih_wr is None and rating.pick_rate is not None:
            # 2-color cards are only pickable by a fraction of the draft table -> normalize pick_rate
            pr = rating.pick_rate * (1.35 if len(card.colors) >= 2 else 1.0)
            pr_s = 48.0 + min(0.85, pr) * 62.0
            signals.append((pr_s, 0.38 if pr >= 0.30 else 0.22))
        if rating.play_proxy is not None:
            heur += max(-8.0, min(12.0, (rating.play_proxy - 0.65) * 40.0))
        if rating.gih_wr is None and rating.alsa is not None and rating.alsa <= 3.8:
            signals.append((92.0 - rating.alsa * 5.0, 0.28))
        if not signals:
            return max(15.0, min(98.0, heur))
        w_sum = sum(w for _, w in signals)
        h_w = 0.15 if rating.gih_wr is not None else 0.26
        return max(15.0, min(99.0, (sum(v * w for v, w in signals) + heur * h_w) / (w_sum + h_w)))

    def build_40_card_deck(
        self,
        picked_ids: List[int],
        locked_colors: Optional[List[str]] = None,
        omni: bool = False,
    ) -> Dict[str, Any]:
        pool = self.analyze_pool(picked_ids, locked_colors=locked_colors, pack_num=3, pick_num=14)
        top_colors = pool["top_colors"] or ["W", "B"]
        arch_keywords: List[str] = pool["arch_keywords"]
        target_creatures = max(12, min(14, int(pool.get("target_creatures", 15)) - 2))
        cards = [self.db.get(g) for g in picked_ids]

        if omni:
            scored_omni = [(c, self._deck_card_power(c, self.stats.lookup(c), True)) for c in cards if not c.is_land]
            scored_omni.sort(key=lambda x: x[1], reverse=True)
            main = [c for c, _ in scored_omni[:40]]
            side = [c for c in cards if c.is_land] + [c for c, _ in scored_omni[40:]]
            return {
                "main": main, "side": side, "basics": {},
                "top_colors": top_colors, "archetype": "Omniscience (0 terre!)",
                "creatures": sum(1 for c in main if c.is_creature),
                "noncreatures": sum(1 for c in main if not c.is_creature and not c.is_land),
            }

        # Step 1: Score every card for deckbuilding (win-rate-first + Hybrid-aware + synergy!)
        nonbasic_lands: List[Tuple[CardInfo, float]] = []
        castable_spells: List[Tuple[CardInfo, float]] = []
        off_color_spells: List[Tuple[CardInfo, float]] = []
        nonplayable_lands: List[CardInfo] = []

        for c in cards:
            r = self.stats.lookup(c)
            pwr = self._deck_card_power(c, r, omni=False)
            if arch_keywords:
                blob = (c.name_en + " " + " ".join(c.subtypes) + " " + c.text_en).lower()
                hits = sum(1 for kw in arch_keywords if kw in blob)
                if hits >= 2:
                    pwr += 3.5
                elif hits == 1:
                    pwr += 1.5

            if c.is_land:
                matches = sum(1 for col in c.color_identity if col in top_colors)
                if self.is_fixing(c) and matches >= 2:
                    nonbasic_lands.append((c, pwr + 10.0))
                else:
                    nonplayable_lands.append(c)
                continue

            off_pips = c.off_color_pips_for(top_colors)
            if off_pips == 0:
                # 100% castable (including Hybrid cards like Gray and Adira / Lore!)
                castable_spells.append((c, pwr))
            elif off_pips == 1 and pwr >= 82.0 and pool["fixing"] >= 2:
                # True splash bomb with real fixing
                castable_spells.append((c, pwr - 8.0))
            else:
                off_color_spells.append((c, pwr))

        # Step 2: Apply diminishing returns on duplicate tricks / cantrips / fragile dorks
        castable_spells.sort(key=lambda x: x[1], reverse=True)
        seen_copies: Dict[str, int] = {}
        adjusted_spells: List[Tuple[CardInfo, float]] = []
        for c, pwr in castable_spells:
            n_prev = seen_copies.get(c.name_en, 0)
            seen_copies[c.name_en] = n_prev + 1
            adj = pwr
            if n_prev >= 1 and (self._is_combat_trick_or_situational(c) or self._is_fragile_dork(c)):
                adj -= 7.0 if n_prev == 1 else 15.0
            adjusted_spells.append((c, adj))

        # Step 3: Greedy curve-, removal- & creature-balanced selection of 23 spells
        target_spells = 23
        selected: List[CardInfo] = []
        remaining = list(adjusted_spells)
        curve_counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
        crea_cnt = 0
        rem_cnt = 0

        while len(selected) < target_spells and remaining:
            slots_left = target_spells - len(selected)
            crea_needed = max(0, target_creatures - crea_cnt)
            best_idx = 0
            best_val = -999.0
            for idx, (c, base_p) in enumerate(remaining):
                val = base_p
                bkt = min(5, max(1, c.cmc))
                is_rem = self.is_removal(c)
                # Dynamic removal bonus: prioritize efficient removal (CMC <= 3), modest for clunky 5+ mana removal
                if is_rem:
                    if rem_cnt < 5:
                        val += 6.0 if c.cmc <= 3 else (3.5 if c.cmc == 4 else 1.0)
                    elif rem_cnt < 7:
                        val += 3.0 if c.cmc <= 3 else 0.0
                    else:
                        val += 0.5 if c.cmc <= 3 else -2.5
                # Protect healthy creature count (~13-14) without cutting true bombs or removal
                if c.is_creature:
                    if crea_needed >= slots_left:
                        val += 12.0
                    elif crea_needed > 0:
                        val += 3.0
                else:
                    is_premium_noncrea = is_rem or base_p >= 69.0
                    if crea_needed >= slots_left and not is_premium_noncrea:
                        val -= 12.0
                    elif crea_needed > 4 and not is_premium_noncrea:
                        val -= 3.5
                # Smooth curve guardrails (don't flood 5+ drops or 12 mediocre 2-drops)
                if bkt == 5 and curve_counts[5] >= 4:
                    val -= 10.0
                elif bkt == 5 and curve_counts[5] < 3 and base_p >= 66.0:
                    val += 3.0
                elif bkt == 2 and c.is_creature and curve_counts[2] < 5:
                    val += 3.0
                elif bkt == 2 and curve_counts[2] >= 11:
                    val -= 4.0
                elif bkt == 3 and curve_counts[3] < 4:
                    val += 2.0
                if val > best_val:
                    best_val = val
                    best_idx = idx
            chosen_c, _ = remaining.pop(best_idx)
            selected.append(chosen_c)
            curve_counts[min(5, max(1, chosen_c.cmc))] += 1
            if chosen_c.is_creature:
                crea_cnt += 1
            if self.is_removal(chosen_c):
                rem_cnt += 1

        # Fallback if pool had <23 on-color spells
        if len(selected) < target_spells:
            off_color_spells.sort(key=lambda x: x[1], reverse=True)
            for c, _ in off_color_spells:
                if len(selected) >= target_spells:
                    break
                selected.append(c)

        main_nonbasics = [c for c, _ in sorted(nonbasic_lands, key=lambda x: x[1], reverse=True)[:3]]
        main = selected + main_nonbasics
        main_obj_ids = {id(c) for c in main}
        side = [c for c in cards if id(c) not in main_obj_ids]

        # Step 4: Accurate 17-land manabase (Hybrid-aware + early-drop weight + Karsten floors!)
        total_lands = max(0, 40 - len(selected))
        basics_needed = max(0, total_lands - len(main_nonbasics))
        pip_totals = {col: 0.0 for col in "WUBRG"}
        color_card_counts = {col: 0 for col in "WUBRG"}
        early_card_counts = {col: 0 for col in "WUBRG"}
        has_double_pip: Set[str] = set()
        for c in selected:
            early_w = 1.25 if c.cmc <= 2 else 1.0
            eff = c.effective_pips_for(top_colors)
            for col, cnt in eff.items():
                if cnt > 0:
                    pip_totals[col] += cnt * early_w
                    color_card_counts[col] += 1
                    if c.cmc <= 2:
                        early_card_counts[col] += 1
                    if cnt >= 2.0 and c.cmc <= 4:
                        has_double_pip.add(col)

        used_colors = [col for col, cnt in pip_totals.items() if cnt > 0]
        if not used_colors:
            used_colors = top_colors[:2]
        total_pips = sum(pip_totals[col] for col in used_colors) or 1.0
        basics: Dict[str, int] = {}
        assigned = 0
        sorted_cols = sorted(used_colors, key=lambda x: pip_totals[x], reverse=True)
        for i, col in enumerate(sorted_cols):
            if i == len(sorted_cols) - 1:
                cnt = max(0, basics_needed - assigned)
            else:
                cnt = max(1, round(basics_needed * pip_totals[col] / total_pips))
                cnt = min(cnt, basics_needed - assigned)
            if cnt > 0:
                basics[col] = cnt
                assigned += cnt
        # Frank Karsten Limited manabase guardrails for 2-color 17-land decks:
        #   - Secondary color with double-pip (CC) at CMC <= 4 -> minimum 8 sources (9/8)
        #   - Secondary color with 5+ cards OR 3+ early drops (CMC <= 2) -> minimum 7 sources (10/7)
        if len(sorted_cols) == 2 and basics_needed >= 16:
            c1, c2 = sorted_cols[0], sorted_cols[1]
            min_c2 = 0
            if c2 in has_double_pip:
                min_c2 = 8
            elif color_card_counts[c2] >= 5 or early_card_counts[c2] >= 3:
                min_c2 = 7
            while min_c2 > 0 and basics.get(c2, 0) < min_c2 and basics.get(c1, 0) > 9:
                basics[c1] -= 1
                basics[c2] = basics.get(c2, 0) + 1

        return {
            "main": main,
            "side": side,
            "basics": basics,
            "top_colors": top_colors,
            "archetype": pool["archetype"],
            "creatures": sum(1 for c in selected if c.is_creature),
            "noncreatures": sum(1 for c in selected if not c.is_creature),
        }


# ---------------------------------------------------------------------------
# Incremental MTGA Player.log Parser (Draft + Match)
# ---------------------------------------------------------------------------

def _to_int_list(val: Any) -> List[int]:
    if not val:
        return []
    if isinstance(val, list):
        out = []
        for x in val:
            try:
                out.append(int(x))
            except (ValueError, TypeError):
                pass
        return out
    if isinstance(val, str):
        return [int(x) for x in re.findall(r"\d+", val)]
    return []


def _extract_json_objects(line: str) -> List[Dict[str, Any]]:
    objs: List[Dict[str, Any]] = []
    start = line.find("{")
    if start < 0:
        return objs
    dec = json.JSONDecoder()
    pos = start
    n = len(line)
    while pos < n:
        idx = line.find("{", pos)
        if idx < 0:
            break
        try:
            obj, end = dec.raw_decode(line, idx)
            if isinstance(obj, dict):
                objs.append(obj)
            pos = end
        except Exception:
            pos = idx + 1
    return objs


def _unwrap_payloads(obj: Dict[str, Any], max_depth: int = 5) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    stack: List[Tuple[Any, int]] = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            continue
        if isinstance(cur, dict):
            out.append(cur)
            for k, v in cur.items():
                if k == "greToClientEvent":
                    continue
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))
                elif isinstance(v, str) and len(v) > 2:
                    s = v.strip()
                    if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
                        try:
                            parsed = json.loads(s)
                            stack.append((parsed, depth + 1))
                        except Exception:
                            pass
        elif isinstance(cur, list):
            for item in cur:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))
    return out


class LogWatcher:
    def __init__(self, log_path: str) -> None:
        self.log_path = log_path
        self.offset = 0
        self.detailed_logs: Optional[bool] = None
        self.active_mode: str = "IDLE"
        self.last_event_name: str = ""
        self.version: int = 0

        self.is_test_mode: bool = False
        self.draft_event: str = ""
        self.draft_pack_num: int = 0
        self.draft_pick_num: int = 0
        self.draft_pack: List[int] = []
        self.draft_picked: List[int] = []
        self.is_omni_event: bool = False
        self._draft_id: str = ""
        self._last_draft_sig: Tuple = ()
        self._draft_completed: bool = False
        self._expect_draft_json_next: bool = False

        self.match_active: bool = False
        self.match_event: str = ""
        self.my_deck_name: str = ""
        self.my_starting_deck: Dict[int, int] = {}
        self.my_seat: Optional[int] = None
        self.players: Dict[int, str] = {}
        self.turn_info: Dict[str, Any] = {}
        self.player_life: Dict[int, int] = {}
        self.zones: Dict[int, Dict[str, Any]] = {}
        self.objects: Dict[int, Dict[str, Any]] = {}
        self.opp_seen_grpids: Dict[int, int] = {}

    def clear_match_state(self) -> None:
        self.match_active = False
        self.match_event = ""
        self.my_starting_deck.clear()
        self.my_seat = None
        self.players.clear()
        self.turn_info.clear()
        self.player_life.clear()
        self.zones.clear()
        self.objects.clear()
        self.opp_seen_grpids.clear()
        if self.active_mode == "MATCH":
            self.active_mode = "DRAFT" if self.draft_pack else "IDLE"

    def get_remaining_deck(self) -> Tuple[Dict[int, int], int]:
        """Subtracts all cards owned by my_seat currently outside Library from my_starting_deck."""
        if not self.my_starting_deck:
            return {}, 0
        out_of_lib: Dict[int, int] = {}
        non_lib_zones = (
            "ZoneType_Hand", "ZoneType_Battlefield", "ZoneType_Graveyard",
            "ZoneType_Exile", "ZoneType_Stack", "ZoneType_Command", "ZoneType_Revealed",
        )
        for z in self.zones.values():
            if z.get("type") not in non_lib_zones:
                continue
            for oid in z.get("objectInstanceIds", []):
                obj = self.objects.get(oid)
                if not obj:
                    continue
                grp = obj.get("grpId")
                owner = obj.get("ownerSeatId")
                if not grp or not owner or (self.my_seat and int(owner) != self.my_seat):
                    continue
                if obj.get("type") in ("GameObjectType_Card", "GameObjectType_SplitCard"):
                    g = int(grp)
                    out_of_lib[g] = out_of_lib.get(g, 0) + 1
        remaining: Dict[int, int] = {}
        total = 0
        for g, start_cnt in self.my_starting_deck.items():
            rem = max(0, start_cnt - out_of_lib.get(g, 0))
            if rem > 0:
                remaining[g] = rem
                total += rem
        return remaining, total

    def clear_draft_state(self) -> None:
        self.is_test_mode = False
        self.draft_event = ""
        self.draft_pack = []
        self.draft_picked = []
        self.draft_pack_num = 0
        self.draft_pick_num = 0
        self._draft_id = ""
        self._last_draft_sig = ()
        self._draft_completed = False
        if self.active_mode == "DRAFT":
            self.active_mode = "MATCH" if self.match_active else "IDLE"

    def reset_all_state(self) -> None:
        self.clear_match_state()
        self.clear_draft_state()
        self.active_mode = "IDLE"
        self.detailed_logs = None
        self.version += 1

    def clear_test(self) -> None:
        if self.is_test_mode:
            self.clear_draft_state()

    def poll(self) -> bool:
        if not os.path.exists(self.log_path):
            return False
        try:
            size = os.path.getsize(self.log_path)
        except OSError:
            return False
        changed = False
        if size < self.offset:
            # Arena restarted and truncated Player.log -> wipe all stale session state!
            self.offset = 0
            self.reset_all_state()
            changed = True
        if size == self.offset:
            return changed

        try:
            with open(self.log_path, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(self.offset)
                chunk = f.read()
                self.offset = f.tell()
        except OSError:
            return changed

        for line in chunk.splitlines():
            if self._process_line(line):
                changed = True
        if changed:
            self.version += 1
        return changed

    def _process_line(self, line: str) -> bool:
        if "DETAILED LOGS: DISABLED" in line:
            self.detailed_logs = False
            return True
        if "DETAILED LOGS: ENABLED" in line:
            self.detailed_logs = True
            return True

        # Match end / DuelScene unload markers (auto-clear finished matches!)
        if "OnSceneUnloaded for DuelScene" in line or '"new":"MatchCompleted"' in line or "MatchGameRoomStateType_MatchCompleted" in line:
            if self.match_active or self.players or self.zones:
                self.clear_match_state()
                return True
            return False

        if any(h in line for h in ("BotDraft", "PlayerDraft", "DraftStatus", "DraftPick", "Draft.Notify", "EventJoin", "EventGetCourses")):
            self._expect_draft_json_next = True

        interesting = (
            self._expect_draft_json_next
            or "Draft" in line or "draft" in line
            or "PackCards" in line or "packCards" in line
            or "DraftPack" in line or "PickedCards" in line
            or "CardsInPack" in line or "PackNumber" in line
            or "SelfPack" in line or "GrpIds" in line or "CardIds" in line
            or "greToClientEvent" in line
            or "matchGameRoomStateChangedEvent" in line
            or "EventSetDeck" in line or "CourseDeckSummary" in line
            or "SceneChange" in line
        )
        if not interesting:
            return False
        if "{" in line:
            self._expect_draft_json_next = False

        changed = False
        if "Client.SceneChange" in line:
            for obj in _extract_json_objects(line):
                ctx = str(obj.get("context", ""))
                to_scene = str(obj.get("toSceneName", ""))
                if ctx and ("Draft" in ctx or "TRK" in ctx):
                    self.last_event_name = ctx
                    if "Emblem" in ctx or "Omniscience" in ctx:
                        self.is_omni_event = True
                    elif "Draft" in ctx:
                        self.is_omni_event = False
                if to_scene == "Draft":
                    self.clear_test()
                    self.clear_match_state()
                    self.active_mode = "DRAFT"
                    changed = True
                elif to_scene in ("Home", "EventLanding", "DeckBuilder", "Store", "Profile"):
                    if self.match_active or self.players or self.zones:
                        self.clear_match_state()
                        changed = True

        for root in _extract_json_objects(line):
            for obj in _unwrap_payloads(root):
                if self._handle_draft_obj(obj):
                    changed = True
                if self._handle_match_obj(obj):
                    changed = True
        return changed

    def _handle_draft_obj(self, obj: Dict[str, Any]) -> bool:
        changed = False

        if "DraftPack" in obj or "PickedCards" in obj or "draftPack" in obj or "DraftStatus" in obj:
            status = str(obj.get("DraftStatus", ""))
            pack = _to_int_list(obj.get("DraftPack") or obj.get("draftPack"))
            picked_key = "PickedCards" if "PickedCards" in obj else ("pickedCards" if "pickedCards" in obj else None)
            picked = _to_int_list(obj.get(picked_key)) if picked_key else None
            ev = obj.get("EventName") or obj.get("InternalEventName") or self.draft_event or self.last_event_name
            pnum = int(obj.get("PackNumber", obj.get("packNumber", 0))) + 1
            knum = int(obj.get("PickNumber", obj.get("pickNumber", 0))) + 1
            if status == "Completed" and picked:
                self.is_test_mode = False
                self.draft_picked = picked
                self.draft_pack = []
                self._draft_completed = True
                self.active_mode = "DRAFT"
                return True
            if pack or (picked is not None and len(picked) > 0):
                self.is_test_mode = False
                self._draft_completed = False
                if ev and not str(ev).startswith("TEST_"):
                    self.draft_event = str(ev)
                    self.is_omni_event = ("Emblem" in self.draft_event) or ("Omniscience" in self.draft_event)
                if pack:
                    self.draft_pack = pack
                if picked is not None:
                    self.draft_picked = picked
                self.draft_pack_num = pnum
                self.draft_pick_num = knum
                self.active_mode = "DRAFT"
                changed = True

        if "CardIds" in obj and ("PackNumber" in obj or "EventName" in obj) and "DraftPack" not in obj:
            cids = _to_int_list(obj.get("CardIds"))
            sig = ("botpick", obj.get("EventName"), obj.get("PackNumber"), obj.get("PickNumber"), tuple(cids))
            if cids and sig != self._last_draft_sig:
                self._last_draft_sig = sig
                if len(self.draft_picked) < (int(obj.get("PackNumber", 0)) * 14 + int(obj.get("PickNumber", 0)) + len(cids)):
                    self.draft_picked.extend(cids)
                    changed = True

        pack_cards_raw = obj.get("PackCards") or obj.get("packCards")
        if pack_cards_raw and ("SelfPack" in obj or "selfPack" in obj or "DraftId" in obj or "draftId" in obj):
            did = str(obj.get("DraftId") or obj.get("draftId") or "")
            if did and did != self._draft_id:
                self._draft_id = did
                self.draft_picked = []
            pack = _to_int_list(pack_cards_raw)
            pnum = int(obj.get("SelfPack", obj.get("selfPack", 1)))
            knum = int(obj.get("SelfPick", obj.get("selfPick", 1)))
            if pack:
                self.is_test_mode = False
                self._draft_completed = False
                self.draft_pack = pack
                self.draft_pack_num = pnum
                self.draft_pick_num = knum
                if (not self.draft_event or self.draft_event.startswith("TEST_")) and self.last_event_name:
                    self.draft_event = self.last_event_name
                self.is_omni_event = ("Emblem" in self.draft_event) or ("Omniscience" in self.draft_event)
                self.active_mode = "DRAFT"
                changed = True

        if ("GrpIds" in obj or "GrpId" in obj or "grpIds" in obj) and (
            "DraftId" in obj or "draftId" in obj or "Pack" in obj or "Pick" in obj
        ) and not pack_cards_raw:
            gids = (
                _to_int_list(obj.get("GrpIds") or obj.get("grpIds"))
                or _to_int_list([obj.get("GrpId")] if obj.get("GrpId") else [])
            )
            sig = (obj.get("DraftId") or obj.get("draftId"), obj.get("Pack"), obj.get("Pick"), tuple(gids))
            if gids and sig != self._last_draft_sig:
                self.is_test_mode = False
                self._last_draft_sig = sig
                self.draft_picked.extend(gids)
                changed = True

        if "CardsInPack" in obj and not pack_cards_raw and "DraftPack" not in obj:
            pack = _to_int_list(obj.get("CardsInPack"))
            if pack:
                self.is_test_mode = False
                self._draft_completed = False
                self.draft_pack = pack
                if "PackNumber" in obj:
                    self.draft_pack_num = int(obj["PackNumber"]) + 1
                if "PickNumber" in obj:
                    self.draft_pick_num = int(obj["PickNumber"]) + 1
                if "PickedCards" in obj:
                    self.draft_picked = _to_int_list(obj["PickedCards"])
                self.active_mode = "DRAFT"
                changed = True

        return changed

    def _recompute_opp_seen(self) -> None:
        """Counts max simultaneous visible copies per GrpId (never double-counts zone transitions)."""
        if not self.my_seat:
            return
        visible_zones = ("ZoneType_Battlefield", "ZoneType_Graveyard", "ZoneType_Exile", "ZoneType_Stack", "ZoneType_Revealed")
        cur_counts: Dict[int, int] = {}
        for z in self.zones.values():
            if z.get("type") not in visible_zones:
                continue
            for oid in z.get("objectInstanceIds", []):
                obj = self.objects.get(oid)
                if not obj:
                    continue
                grp = obj.get("grpId")
                owner = obj.get("ownerSeatId")
                if not grp or not owner or int(owner) == self.my_seat:
                    continue
                if obj.get("type") in ("GameObjectType_Card", "GameObjectType_SplitCard"):
                    g = int(grp)
                    cur_counts[g] = cur_counts.get(g, 0) + 1
        for g, cnt in cur_counts.items():
            if cnt > self.opp_seen_grpids.get(g, 0):
                self.opp_seen_grpids[g] = cnt

    def _handle_match_obj(self, obj: Dict[str, Any]) -> bool:
        changed = False
        # Capture active deck name from EventSetDeck / CourseDeckSummary
        if "CourseDeckSummary" in obj and isinstance(obj["CourseDeckSummary"], dict):
            nm = obj["CourseDeckSummary"].get("Name")
            if nm and not str(nm).startswith("?=?"):
                self.my_deck_name = str(nm)
        elif "Summary" in obj and isinstance(obj["Summary"], dict) and "EventName" in obj:
            nm = obj["Summary"].get("Name")
            if nm:
                self.my_deck_name = str(nm)

        if "matchGameRoomStateChangedEvent" in obj:
            info = obj["matchGameRoomStateChangedEvent"].get("gameRoomInfo", {})
            state_type = str(info.get("stateType", ""))
            if "MatchCompleted" in state_type or "Invalid" in state_type:
                self.clear_match_state()
                return True
            cfg = info.get("gameRoomConfig", {})
            if "Playing" in state_type:
                self.clear_match_state()
                self.match_active = True
                self.active_mode = "MATCH"
                changed = True
            for p in cfg.get("reservedPlayers", []):
                sid = p.get("systemSeatId")
                if sid:
                    self.players[int(sid)] = p.get("playerName", f"Seat {sid}")
                if p.get("eventId"):
                    self.match_event = p["eventId"]

        if "greToClientEvent" in obj:
            self.detailed_logs = True
            for msg in obj["greToClientEvent"].get("greToClientMessages", []):
                mtype = msg.get("type", "")
                if msg.get("systemSeatIds"):
                    self.my_seat = int(msg["systemSeatIds"][0])

                if mtype == "GREMessageType_ConnectResp":
                    deck_cards = msg.get("connectResp", {}).get("deckMessage", {}).get("deckCards", [])
                    if deck_cards:
                        self.my_starting_deck.clear()
                        for gid in deck_cards:
                            g = int(gid)
                            self.my_starting_deck[g] = self.my_starting_deck.get(g, 0) + 1
                        changed = True

                elif mtype == "GREMessageType_GameStateMessage":
                    gsm = msg.get("gameStateMessage", {})
                    mstate = str(gsm.get("gameInfo", {}).get("matchState", ""))
                    if "MatchComplete" in mstate:
                        self.clear_match_state()
                        return True
                    if gsm.get("type") == "GameStateType_Full":
                        self.zones.clear()
                        self.objects.clear()
                    if "turnInfo" in gsm:
                        self.turn_info.update(gsm["turnInfo"])
                    for p in gsm.get("players", []):
                        sid = p.get("systemSeatNumber") or p.get("controllerSeatId")
                        if sid and "lifeTotal" in p:
                            self.player_life[int(sid)] = int(p["lifeTotal"])
                    for z in gsm.get("zones", []):
                        zid = int(z["zoneId"])
                        self.zones.setdefault(zid, {}).update(z)
                    for did in gsm.get("diffDeletedInstanceIds", []):
                        self.objects.pop(int(did), None)
                    for go in gsm.get("gameObjects", []):
                        oid = int(go["instanceId"])
                        self.objects[oid] = go
                    self._recompute_opp_seen()
                    self.match_active = True
                    self.active_mode = "MATCH"
                    changed = True

        return changed


# ---------------------------------------------------------------------------
# 🎓 Match Professor v2 — Hyper-Detailed Live Tactical Brain (<3ms)
# ---------------------------------------------------------------------------

@dataclass
class BFCreature:
    instance_id: int
    card: CardInfo
    tapped: bool
    power: int
    toughness: int
    damage: int
    summoning_sick: bool
    attacking: bool
    stun_counters: int
    flying: bool
    reach: bool
    deathtouch: bool
    first_strike: bool
    double_strike: bool
    trample: bool
    lifelink: bool
    menace: bool
    vigilance: bool
    haste: bool
    cant_block: bool

    @property
    def can_attack_now(self) -> bool:
        return (not self.tapped) and self.power > 0 and (self.haste or not self.summoning_sick)

    @property
    def can_block_now(self) -> bool:
        return (not self.tapped) and (not self.cant_block)

    @property
    def effective_damage(self) -> int:
        return self.power * (2 if self.double_strike else 1)

    @property
    def label(self) -> str:
        tags = []
        if self.flying:
            tags.append("Vol")
        if self.reach:
            tags.append("Reach")
        if self.deathtouch:
            tags.append("DT")
        if self.first_strike or self.double_strike:
            tags.append("FS" if not self.double_strike else "DS")
        if self.trample:
            tags.append("Trample")
        if self.menace:
            tags.append("Menace")
        t_str = f" [{'/'.join(tags)}]" if tags else ""
        return f"{self.card.name_en} ({self.power}/{self.toughness}{t_str})"


# Set-specific Star Trek (TRK) Instant / Flash Interaction Radar: (color, min_total_mana, min_color_pips, name, effect)
TRK_INSTANT_RADAR: List[Tuple[str, int, int, str, str]] = [
    ("W", 1, 1, "Set Phasers to...", "Tap+Stun o 3 danni a creatura attaccante"),
    ("U", 2, 1, "Test of Priorities", "Blink (salva creatura) o Surveil 2 + pesca"),
    ("U", 2, 1, "Cloistered Telepath", "2/1 Flash (bloccante a sorpresa)"),
    ("U", 3, 1, "Consider the Prime Directive", "Counter (paga {3}) o Tap+Stun + pesca"),
    ("U", 4, 2, "Wesley Crusher", "2/2 Flash · counter non-creatura / bounce / imbloccabile"),
    ("B", 2, 1, "Eject the Warp Core", "-2/-2 oppure -6/-6 Instant (con sacrificio)!"),
    ("R", 2, 1, "Captain's Tutelage", "Flash +2/+0 e FIRST STRIKE (occhio ai doppi blocchi!)"),
    ("R", 2, 1, "Perils of the Past", "+3/+2 Instant o spacca artefatto"),
    ("R", 2, 1, "Khaaaaaaaaaaaannn!", "2X danni + esilia (Instant!)"),
    ("R", 3, 1, "Plasma Cascade", "3 danni a qualsiasi bersaglio + loot (Instant)"),
    ("R", 3, 1, "Red Alert!", "+2/+0 a tutte le sue creature (costa {R} se attacchi!)"),
    ("R", 5, 1, "Genesis Effect", "6 danni Instant a creatura"),
    ("G", 2, 1, "Moopsy (abilità {2})", "Dà Reach a 1/1 Deathtouch"),
]


class MatchProfessor:
    """
    Hyper-detailed real-time tactical coach (<3ms):
      1) Role & Clock ("Who's the Beatdown?" + exact Lethal & Crackback math)
      2) Card-by-Card Combat Simulator (optimal Attackers on your turn, optimal Blockers on opp turn)
      3) Play Sequence & Live Board+Hand+Graveyard Combos
      4) Opponent Instant/Flash Radar (exact colors of opp's open mana in TRK)
      5) Named Deck Outs & Draw Probabilities (burn, removal, bombs, mill race)
      6) Advanced Opening Hand / Mulligan Score (lands + color coverage + curve)
    """

    def __init__(self, db: CardDatabase, scorer: DraftScorer) -> None:
        self.db = db
        self.scorer = scorer

    def _direct_face_damage(self, card: CardInfo) -> int:
        if card.is_land or card.is_creature:
            return 0
        t = card.text_en.lower()
        m = re.search(r"deals (\d+) damage to (?:any target|each opponent|target player|target opponent)", t)
        return int(m.group(1)) if m else 0

    def _pump_power(self, card: CardInfo) -> int:
        if card.is_land or card.is_creature:
            return 0
        t = card.text_en.lower()
        m = re.search(r"gets \+(\d+)/\+\d+ until end of turn", t)
        if m:
            return int(m.group(1))
        if "enchanted creature gets +2/+0" in t and "flash" in t:
            return 2
        return 0

    def _land_mana_colors(self, card: CardInfo) -> Set[str]:
        cols: Set[str] = set()
        n = card.name_en.lower()
        t = card.text_en.lower()
        if "plains" in n or "{w}" in t:
            cols.add("W")
        if "island" in n or "{u}" in t:
            cols.add("U")
        if "swamp" in n or "{b}" in t:
            cols.add("B")
        if "mountain" in n or "{r}" in t:
            cols.add("R")
        if "forest" in n or "{g}" in t:
            cols.add("G")
        if "any color" in t or "new planet" in n:
            cols.update({"W", "U", "B", "R", "G"})
        if not cols and card.color_identity:
            cols.update(card.color_identity)
        return cols

    def _can_pay_mana(self, card: CardInfo, open_total: int, open_colors: Dict[str, int]) -> bool:
        if card.is_land:
            return True
        if card.cmc > open_total:
            return False
        # Check color pip requirements (handling hybrid!)
        needed: Dict[str, int] = {c: 0 for c in "WUBRG"}
        for tok in card.mana_tokens():
            clean = tok.replace("(", "").replace(")", "")
            if "/" in clean:
                opts = [p for p in clean.split("/") if p in "WUBRG"]
                if opts and not any(open_colors.get(o, 0) > needed[o] for o in opts):
                    return False
                if opts:
                    best_o = max(opts, key=lambda o: open_colors.get(o, 0) - needed[o])
                    needed[best_o] += 1
            else:
                for ch in clean:
                    if ch in needed:
                        needed[ch] += 1
        return all(open_colors.get(c, 0) >= cnt for c, cnt in needed.items())

    def _build_bf_creatures(
        self, watcher: "LogWatcher", seat: Optional[int]
    ) -> Tuple[List[BFCreature], List[Tuple[CardInfo, bool]], Dict[str, int], int]:
        """Extracts live creatures (with exact keywords/sickness/attackState) and mana availability."""
        creatures: List[BFCreature] = []
        noncrea_bf: List[Tuple[CardInfo, bool]] = []
        open_colors: Dict[str, int] = {c: 0 for c in "WUBRG"}
        open_total = 0

        for z in watcher.zones.values():
            if z.get("type") != "ZoneType_Battlefield":
                continue
            for oid in z.get("objectInstanceIds", []):
                obj = watcher.objects.get(oid)
                if not obj or not obj.get("grpId"):
                    continue
                if seat is not None and obj.get("controllerSeatId") != seat:
                    continue
                card = self.db.get(int(obj["grpId"]))
                tapped = bool(obj.get("isTapped"))
                ctypes = obj.get("cardTypes", [])
                is_crea = ("CardType_Creature" in ctypes) or (card.is_creature and not ctypes)

                # Track open mana from untapped lands & mana dorks
                if card.is_land or ("CardType_Land" in ctypes):
                    if not tapped:
                        open_total += 1
                        for col in self._land_mana_colors(card):
                            open_colors[col] += 1
                elif not tapped and "{t}: add " in card.text_en.lower() and not obj.get("hasSummoningSickness"):
                    open_total += 1
                    for col in self._land_mana_colors(card):
                        open_colors[col] += 1

                if is_crea:
                    p = int(obj["power"].get("value", 0)) if "power" in obj else (int(card.power) if card.power.isdigit() else 0)
                    th = int(obj["toughness"].get("value", 0)) if "toughness" in obj else (int(card.toughness) if card.toughness.isdigit() else 0)
                    dmg = int(obj.get("damage", 0) or 0)
                    sick = bool(obj.get("hasSummoningSickness", False))
                    astate = str(obj.get("attackState", ""))
                    attacking = astate in ("AttackState_Declared", "AttackState_Attacking")
                    stuns = sum(int(ct.get("count", 0)) for ct in obj.get("counters", []) if "Stun" in str(ct.get("type", "")))
                    txt = card.text_en.lower()
                    creatures.append(
                        BFCreature(
                            instance_id=int(oid), card=card, tapped=tapped,
                            power=p, toughness=th, damage=dmg,
                            summoning_sick=sick, attacking=attacking, stun_counters=stuns,
                            flying=("flying" in txt and "gains flying" not in txt),
                            reach=("reach" in txt and "gains reach" not in txt),
                            deathtouch=("deathtouch" in txt and "gains deathtouch" not in txt),
                            first_strike="first strike" in txt,
                            double_strike="double strike" in txt,
                            trample="trample" in txt, lifelink="lifelink" in txt,
                            menace="menace" in txt, vigilance="vigilance" in txt,
                            haste="haste" in txt, cant_block="can't block" in txt,
                        )
                    )
                else:
                    noncrea_bf.append((card, tapped))
        return creatures, noncrea_bf, open_colors, open_total

    def _can_block(self, blocker: BFCreature, attacker: BFCreature) -> bool:
        if not blocker.can_block_now:
            return False
        if attacker.flying and not (blocker.flying or blocker.reach):
            return False
        return True

    def _eval_attackers(
        self, my_ready: List[BFCreature], opp_blockers: List[BFCreature], opp_life: int, my_life: int, opp_crackback: int
    ) -> List[Tuple[str, str]]:
        """Card-by-card attack evaluation: returns list of (status_icon, explanation)."""
        out: List[Tuple[str, str]] = []
        for atk in sorted(my_ready, key=lambda c: (c.flying, c.effective_damage), reverse=True):
            valid_blks = [b for b in opp_blockers if self._can_block(b, atk)]
            if not valid_blks:
                out.append(("🟢", f"ATTACCA {atk.label} — IMBLOCCABILE ({atk.effective_damage} danni gratis!)"))
                continue
            if atk.menace and len(valid_blks) < 2:
                out.append(("🟢", f"ATTACCA {atk.label} — Menace vs 1 solo bloccante (IMBLOCCABILE!)"))
                continue
            # Check worst-case single block
            kills_atk_for_free = [
                b for b in valid_blks
                if ((b.power >= atk.toughness or b.deathtouch) and not (atk.power >= b.toughness or atk.deathtouch))
                or (b.first_strike and (b.power >= atk.toughness or b.deathtouch) and not (atk.first_strike or atk.double_strike))
            ]
            trades_with_smaller = [
                b for b in valid_blks
                if (b.deathtouch and b.power < atk.power)
                or (b.power >= atk.toughness and b.power + b.toughness < atk.power + atk.toughness)
            ]
            # Check double block danger
            can_dbl_kill = False
            if len(valid_blks) >= 2:
                top2_p = sum(sorted([b.power for b in valid_blks], reverse=True)[:2])
                if top2_p >= atk.toughness:
                    can_dbl_kill = True

            if kills_atk_for_free:
                b0 = kills_atk_for_free[0]
                out.append(("🔴", f"FERMO {atk.label} — muore GRATIS contro {b0.label}"))
            elif trades_with_smaller:
                b0 = trades_with_smaller[0]
                out.append(("🟡", f"CAUTO {atk.label} — scambia male contro {b0.label}"))
            elif can_dbl_kill and not atk.vigilance:
                out.append(("🟡", f"VALUTA {atk.label} — batte ogni 1v1, ma occhio a doppio blocco ({len(valid_blks)} bloccanti)"))
            elif opp_crackback >= my_life and not atk.vigilance:
                out.append(("🟡", f"PRUDENZA {atk.label} — attacco buono ma tieni difesa contro {opp_crackback} danni di ritorno!"))
            else:
                out.append(("🟢", f"ATTACCA {atk.label} — domina il board (o Vigilance)"))
        return out

    def _eval_blocks(
        self, incoming: List[BFCreature], my_blockers: List[BFCreature], my_life: int
    ) -> Tuple[int, List[Tuple[str, str]]]:
        """Computes optimal greedy block pairings for incoming (or projected) attackers."""
        total_in = sum(a.effective_damage for a in incoming)
        plans: List[Tuple[str, str]] = []
        avail = list(my_blockers)
        unblocked_dmg = 0

        # Prioritize biggest threats first
        for atk in sorted(incoming, key=lambda c: (c.effective_damage, c.flying), reverse=True):
            cands = [b for b in avail if self._can_block(b, atk)]
            if not cands:
                unblocked_dmg += atk.effective_damage
                plans.append(("🟣", f"Incassa {atk.label} (nessun bloccante valido)"))
                continue

            # 1) Best FREE EAT (blocker kills attacker AND blocker survives!)
            free_eats = [
                b for b in cands
                if (b.power >= atk.toughness or b.deathtouch)
                and not (atk.power >= b.toughness or atk.deathtouch)
                and not (atk.first_strike and (atk.power >= b.toughness or atk.deathtouch))
            ]
            if free_eats:
                best = min(free_eats, key=lambda b: b.power + b.toughness)
                avail.remove(best)
                plans.append(("🟢", f"MANGIA GRATIS: {best.label} blocca {atk.label}!"))
                continue

            # 2) Favorable trade (smaller or Deathtouch blocker kills big attacker)
            good_trades = [
                b for b in cands
                if (b.power >= atk.toughness or b.deathtouch)
                and (b.power + b.toughness <= atk.power + atk.toughness)
            ]
            if good_trades and (atk.effective_damage >= 4 or total_in >= my_life - 4):
                best = min(good_trades, key=lambda b: b.power + b.toughness)
                avail.remove(best)
                plans.append(("🟡", f"SCAMBIO TOP: {best.label} blocca {atk.label}"))
                continue

            # 3) Necessary chump if lethal / critical life
            if (unblocked_dmg + atk.effective_damage) >= my_life or (total_in >= my_life and atk.effective_damage >= 4):
                chump = min(cands, key=lambda b: b.power + b.toughness + (3 if b.flying else 0))
                avail.remove(chump)
                plans.append(("🛡️", f"CHUMP OBBLIGATO: {chump.label} blocca {atk.label} (salva {atk.effective_damage} vite!)"))
                continue

            # 4) Safe to absorb damage and keep board intact
            unblocked_dmg += atk.effective_damage
            plans.append(("🟣", f"INCASSA {atk.label} (resti a {max(0, my_life - unblocked_dmg)} vite e salvi il board)"))

        return unblocked_dmg, plans

    def analyze(
        self,
        watcher: "LogWatcher",
        my_hand: List[CardInfo],
        rem_deck: Dict[int, int],
        rem_total: int,
    ) -> Dict[str, Any]:
        """Full structured 6-module tactical analysis."""
        my_seat = watcher.my_seat
        opp_seat = 2 if my_seat == 1 else (1 if my_seat == 2 else None)
        my_life = watcher.player_life.get(my_seat, 20) if my_seat else 20
        opp_life = watcher.player_life.get(opp_seat, 20) if opp_seat else 20
        turn_n = int(watcher.turn_info.get("turnNumber") or 1)
        phase = str(watcher.turn_info.get("phase", ""))
        step = str(watcher.turn_info.get("step", ""))
        is_my_turn = (watcher.turn_info.get("activePlayer") == my_seat)

        opp_hand_cnt = 0
        opp_lib_cnt = 0
        my_lib_cnt = rem_total
        my_gy: List[CardInfo] = []
        for z in watcher.zones.values():
            zt = z.get("type", "")
            owner = z.get("ownerSeatId")
            ids = z.get("objectInstanceIds", [])
            if zt == "ZoneType_Hand" and owner == opp_seat:
                opp_hand_cnt = len(ids)
            elif zt == "ZoneType_Library" and owner == opp_seat:
                opp_lib_cnt = len(ids)
            elif zt == "ZoneType_Library" and owner == my_seat and not my_lib_cnt:
                my_lib_cnt = len(ids)
            elif zt == "ZoneType_Graveyard" and owner == my_seat:
                for oid in ids:
                    obj = watcher.objects.get(oid)
                    if obj and obj.get("grpId"):
                        my_gy.append(self.db.get(int(obj["grpId"])))

        my_creas, my_other_bf, my_open_cols, my_open_total = self._build_bf_creatures(watcher, my_seat)
        opp_creas, opp_other_bf, opp_open_cols, opp_open_total = self._build_bf_creatures(watcher, opp_seat)

        my_lands_total = sum(1 for c, _ in my_other_bf if c.is_land)
        my_bf_names = {c.card.name_en.lower() for c in my_creas} | {c.name_en.lower() for c, _ in my_other_bf}

        # Format open mana string like "UUURR (5)"
        def fmt_mana(cols: Dict[str, int], tot: int) -> str:
            s = "".join(c * cols[c] for c in "WUBRG" if cols[c] > 0)
            return f"{s} ({tot})" if s else f"{tot}"

        # --- MODULE 1: OPENING HAND / MULLIGAN ANALYZER ---
        if turn_n == 1 and my_lands_total == 0 and 5 <= len(my_hand) <= 7:
            hand_lands = [c for c in my_hand if c.is_land]
            hand_spells = [c for c in my_hand if not c.is_land]
            avail_c: Set[str] = set()
            for l in hand_lands:
                avail_c.update(self._land_mana_colors(l))
            uncastable = [s for s in hand_spells if s.off_color_pips_for(list(avail_c)) > 0]
            early = [s for s in hand_spells if s.cmc <= 2 and s.off_color_pips_for(list(avail_c)) == 0]
            t3 = [s for s in hand_spells if s.cmc == 3 and s.off_color_pips_for(list(avail_c)) == 0]

            score = 50
            m_tips: List[str] = []
            if len(hand_lands) in (3, 4):
                score += 28
            elif len(hand_lands) == 2:
                score += 16 if early else 4
            elif len(hand_lands) <= 1:
                score -= 42
                m_tips.append(f"Solo {len(hand_lands)} terra su {len(my_hand)} carte: rischio altissimo di inchiodarti!")
            else:
                score -= 32
                m_tips.append(f"{len(hand_lands)} terre su {len(my_hand)} carte: troppe terre, poca azione!")

            if uncastable and len(hand_lands) >= 2:
                score -= 10 * len(uncastable)
                m_tips.append(f"Manca colore per {len(uncastable)} magie ({', '.join(s.name_en for s in uncastable[:2])})!")
            if early:
                score += min(20, 12 + len(early) * 4)
                m_tips.append(f"Ottima partenza: {len(early)} giocate castabili a costo 1–2 ({', '.join(s.name_en for s in early[:2])}).")
            elif t3:
                score += 4
                m_tips.append("Nessun drop a 1–2: mano un po' lenta, accettabile se sei on the draw.")
            else:
                score -= 15
                m_tips.append("Nessuna giocata nei primi 3 turni!")

            score = max(5, min(99, score))
            if score >= 70:
                headline, accent = f"🎓 MULLIGAN · ✅ KEEP SICURO ({score}/100)", "#34d399"
            elif score >= 52:
                headline, accent = f"🎓 MULLIGAN · 🟡 KEEP PRUDENTE ({score}/100)", "#fbbf24"
            else:
                headline, accent = f"🎓 MULLIGAN · 🔴 FAI MULLIGAN! ({score}/100)", "#f87171"

            return {
                "headline": headline,
                "accent": accent,
                "role": "MULLIGAN CHECK",
                "clock_line": f"Terre in mano: {len(hand_lands)}/{len(my_hand)} · Giocate T1–2: {len(early)}",
                "summary_tips": m_tips[:3],
                "combat_title": "🃏 VALUTAZIONE MANO INIZIALE",
                "combat_lines": [("🟢" if score >= 70 else ("🟡" if score >= 52 else "🔴"), t) for t in m_tips],
                "sequence_lines": [],
                "combo_lines": [],
                "radar_title": "📡 IN ATTESA DEL TURNO 1",
                "radar_lines": [],
                "outs_lines": [],
            }

        # --- MODULE 2: LETHAL, CRACKBACK & BEATDOWN ROLE ---
        my_ready = [c for c in my_creas if c.can_attack_now]
        my_blockers = [c for c in my_creas if c.can_block_now]
        opp_blockers = [c for c in opp_creas if c.can_block_now]
        opp_attacking = [c for c in opp_creas if c.attacking]

        opp_total_pwr = sum(c.effective_damage for c in opp_creas if c.power > 0)
        my_total_pwr = sum(c.effective_damage for c in my_creas if c.power > 0)
        opp_fly_pwr = sum(c.effective_damage for c in opp_creas if c.flying and c.power > 0)
        my_fly_pwr = sum(c.effective_damage for c in my_creas if c.flying and c.power > 0)

        # Direct castable burn & combat pumps in hand
        castable_burn = 0
        burn_names: List[str] = []
        mana_rem = my_open_total
        for c in sorted(my_hand, key=lambda x: (x.cmc, -self._direct_face_damage(x))):
            dmg = self._direct_face_damage(c)
            if dmg > 0 and self._can_pay_mana(c, mana_rem, my_open_cols):
                castable_burn += dmg
                mana_rem -= c.cmc
                burn_names.append(f"{c.name_en} ({dmg})")

        max_pump = 0
        pump_name = ""
        for c in my_hand:
            pmp = self._pump_power(c)
            if pmp > max_pump and self._can_pay_mana(c, my_open_total, my_open_cols):
                max_pump, pump_name = pmp, c.name_en

        # Conservative guaranteed unblocked combat damage
        opp_air_blk = sum(1 for b in opp_blockers if b.flying or b.reach)
        my_fly_dmgs = sorted([c.effective_damage for c in my_ready if c.flying], reverse=True)
        my_gnd_dmgs = sorted([c.effective_damage for c in my_ready if not c.flying], reverse=True)
        unblk_air = sum(my_fly_dmgs[opp_air_blk:]) if opp_air_blk < len(my_fly_dmgs) else 0
        rem_blk = max(0, len(opp_blockers) - min(len(my_fly_dmgs), opp_air_blk))
        unblk_gnd = sum(my_gnd_dmgs[rem_blk:]) if rem_blk < len(my_gnd_dmgs) else 0
        guaranteed_combat = unblk_air + unblk_gnd
        has_unblocked = (unblk_air + unblk_gnd) > 0

        # Clock calculation
        my_clock = max(1, (opp_life + max(1, my_total_pwr) - 1) // max(1, my_total_pwr)) if my_total_pwr > 0 else 99
        opp_clock = max(1, (my_life + max(1, opp_total_pwr) - 1) // max(1, opp_total_pwr)) if opp_total_pwr > 0 else 99

        if opp_life > 0 and castable_burn >= opp_life:
            role = "🏆 LETALE DI SPARO"
            headline, accent = "🎓 PROF · 🏆 VINCI ORA DI SPARO!", "#f5c542"
        elif is_my_turn and opp_life > 0 and my_ready and (guaranteed_combat + castable_burn + (max_pump if has_unblocked else 0)) >= opp_life:
            role = "🏆 LETALE SUL BOARD"
            headline, accent = "🎓 PROF · 🏆 HAI LETALE ADESSO!", "#f5c542"
        elif opp_total_pwr >= my_life and my_life > 0 and opp_creas:
            role = "🛡️ SOPRAVVIVENZA"
            headline, accent = ("🎓 PROF · ⚠️ PERICOLO CONTRATTACCO!" if is_my_turn else "🎓 PROF · 🛡️ DIFESA CRITICA!"), "#f87171"
        elif my_clock < opp_clock and my_total_pwr >= 4:
            role = "🔥 AGGRO (BEATDOWN)"
            headline, accent = "🎓 PROF · 🔥 SEI L'AGGRESSORE — SPINGI!", "#34d399"
        elif opp_clock < my_clock and opp_total_pwr >= 4:
            role = "🛡️ DIFESA / STABILIZZA"
            headline, accent = "🎓 PROF · 🛡️ STABILIZZA IL BOARD", "#fbbf24"
        else:
            role = "⚖️ CONTROLLO / VALORE"
            headline, accent = "🎓 PROF · ⚖️ GIOCA PER VALORE", "#38bdf8"

        c_my = f"{my_clock}t" if my_clock < 99 else "—"
        c_opp = f"{opp_clock}t" if opp_clock < 99 else "—"
        clock_line = (
            f"Ruolo: {role} · Clock Tu {c_my} / Opp {c_opp} · "
            f"Mana: Tu {fmt_mana(my_open_cols, my_open_total)} | Opp {fmt_mana(opp_open_cols, opp_open_total)}"
        )

        # --- MODULE 3: CARD-BY-CARD COMBAT SIMULATOR ---
        combat_lines: List[Tuple[str, str]] = []
        if is_my_turn:
            combat_title = f"⚔️ SIMULATORE ATTACCHI ({len(my_ready)} pronte vs {len(opp_blockers)} bloccanti)"
            if castable_burn >= opp_life and opp_life > 0:
                combat_lines.append(("🏆", f"LETALE IMMEDIATO: lancia {' + '.join(burn_names)} in faccia ({castable_burn} danni su {opp_life})!"))
            elif my_ready and (guaranteed_combat + castable_burn + (max_pump if has_unblocked else 0)) >= opp_life and opp_life > 0:
                extra = []
                if castable_burn:
                    extra.append(f"{' + '.join(burn_names)}")
                if max_pump and has_unblocked and (guaranteed_combat + castable_burn) < opp_life:
                    extra.append(f"+{max_pump} con {pump_name}")
                ex_s = (" + " + " ".join(extra)) if extra else ""
                combat_lines.append(("🏆", f"ATTACCA CON TUTTI: almeno {guaranteed_combat} danni garantiti{ex_s} su {opp_life} vite = GG!"))
            if my_ready:
                combat_lines.extend(self._eval_attackers(my_ready, opp_blockers, opp_life, my_life, opp_total_pwr))
            else:
                combat_lines.append(("⚪", "Nessuna creatura pronta ad attaccare in questo turno."))
        else:
            # Opponent's turn: simulate exact blocks on active attackers (or projected board if pre-combat!)
            if opp_attacking:
                combat_title = f"🛡️ PIANO BLOCCHI LIVE ({len(opp_attacking)} attaccanti · {sum(a.effective_damage for a in opp_attacking)} danni)"
                unblk, bl_plans = self._eval_blocks(opp_attacking, my_blockers, my_life)
                combat_lines.append(("📊", f"Con questo piano incassi {unblk} danni → resti a {max(0, my_life - unblk)} vite."))
                combat_lines.extend(bl_plans)
            else:
                opp_ready = [c for c in opp_creas if c.can_attack_now]
                combat_title = f"🛡️ PREVISIONE DIFESA ({len(opp_ready)} minacce opp · {sum(a.effective_damage for a in opp_ready)} danni)"
                if opp_ready:
                    unblk, bl_plans = self._eval_blocks(opp_ready, my_blockers, my_life)
                    combat_lines.extend(bl_plans[:4])
                else:
                    combat_lines.append(("🟢", "Avversario senza creature pronte ad attaccare questo turno."))

        # --- MODULE 4: PLAY SEQUENCE & LIVE COMBO DETECTOR ---
        sequence_lines: List[str] = []
        combo_lines: List[str] = []

        hand_lands = [c for c in my_hand if c.is_land]
        playable_spells = [c for c in my_hand if not c.is_land and self._can_pay_mana(c, my_open_total, my_open_cols)]
        playable_noncrea = [c for c in playable_spells if not c.is_creature]
        playable_inst_rem = [c for c in playable_spells if "Instant" in c.types and self.scorer.is_removal(c)]

        # Detect active synergies on board + hand + graveyard!
        if "gray and adira, forever joined" in my_bf_names and playable_noncrea and is_my_turn:
            best_copy = max(my_creas, key=lambda c: c.power + (4 if "enters" in c.card.text_en.lower() else 0), default=None)
            tgt = best_copy.card.name_en if best_copy else "la tua miglior creatura"
            combo_lines.append(f"🔥 COMBO Gray & Adira: lancia {playable_noncrea[0].name_en} in Main 1 PRIMA del combat → copi {tgt} con Rapidità!")

        if "sickbay" in my_bf_names and is_my_turn:
            lifegain_lands = [l for l in hand_lands if "gain 1 life" in l.text_en.lower()]
            crea_hand = [c for c in playable_spells if c.is_creature]
            if lifegain_lands:
                combo_lines.append(f"🔥 COMBO Sickbay: cala {lifegain_lands[0].name_en} PRIMA del combat (+1 vita = +1/+1 extra)!")
            if crea_hand:
                combo_lines.append(f"🔥 COMBO Sickbay: gioca {crea_hand[0].name_en} in Main 1 PRIMA del combat (+1/+1 extra da Sickbay)!")

        if "vash, freelance archaeologist" in my_bf_names and my_gy:
            gy_movers = [c.name_en for c in playable_spells if "from a graveyard" in c.text_en.lower() or "from your graveyard" in c.text_en.lower()]
            if any(c.card.name_en == "Cybernetic Specialist" and not c.tapped for c in my_creas):
                gy_movers.append("Cybernetic Specialist ({1}, {T})")
            if gy_movers:
                combo_lines.append(f"🔥 COMBO Vash: usa {gy_movers[0]} → peschi 1 carta extra!")

        if any("landfall" in c.card.text_en.lower() for c in my_creas) and hand_lands and is_my_turn:
            combo_lines.append(f"🔥 LANDFALL attivo: gioca {hand_lands[0].name_en} PRIMA del combat per +1/+1 / 1 danno!")

        # Remind about playable cards in YOUR graveyard!
        gy_activatable = []
        seen_gy: Set[str] = set()
        for gc in my_gy:
            gt = gc.text_en.lower()
            if gc.name_en in seen_gy:
                continue
            if "beam me up" in gt or "cast this card from your graveyard" in gt or "exile this card from your graveyard" in gt:
                seen_gy.add(gc.name_en)
                gy_activatable.append(gc.name_en)
        if gy_activatable:
            combo_lines.append(f"🪦 Cimitero giocabile: {', '.join(gy_activatable[:3])} (non dimenticarlo!)")

        # Play sequence recommendations
        if is_my_turn:
            max_cmc_hand = max((c.cmc for c in my_hand if not c.is_land), default=0)
            if hand_lands:
                if my_lands_total >= 6 and max_cmc_hand <= my_lands_total and not any("landfall" in c.card.text_en.lower() for c in my_creas):
                    sequence_lines.append(f"💡 Hai già {my_lands_total} terre: TIENI {hand_lands[0].name_en} in mano per bluffare una rimozione!")
                else:
                    sequence_lines.append(f"1) Gioca terra: {hand_lands[0].name_en} (vai a {my_open_total + 1} mana).")
            if playable_spells:
                # Recommend pre-combat vs post-combat
                pre = [c for c in playable_spells if self.scorer.is_removal(c) or c.is_creature and ("haste" in c.text_en.lower() or "enters" in c.text_en.lower() and "return target" in c.text_en.lower())]
                post = [c for c in playable_spells if c not in pre and "Instant" not in c.types]
                if pre and phase == "Phase_Main1":
                    sequence_lines.append(f"2) Main 1 (prima del combat): valuta {', '.join(c.name_en for c in pre[:2])}.")
                if post and phase == "Phase_Main1" and not combo_lines:
                    sequence_lines.append(f"3) Main 2 (dopo il combat): gioca {', '.join(c.name_en for c in post[:2])} per non dare info prima dei blocchi.")
                if playable_inst_rem:
                    sequence_lines.append(f"⚡ Instant open: puoi tenere mana aperto per {playable_inst_rem[0].name_en} nel turno avversario!")
            elif not hand_lands:
                sequence_lines.append("Mano vuota o senza giocate castabili ora: gestisci al meglio combattimento e abilità in campo.")

        # --- MODULE 5: OPPONENT INTERACTION RADAR (TRK INSTANTS & FLASH) ---
        radar_lines: List[str] = []
        if opp_hand_cnt == 0:
            radar_title = "📡 RADAR AVVERSARIO · ✅ 0 CARTE IN MANO"
            radar_lines.append("Zero carte in mano: NIENTE counter, NIENTE combat trick! Blocchi e rimozioni sicuri al 100%.")
        elif opp_open_total == 0:
            radar_title = f"📡 RADAR AVVERSARIO · ✅ TAPPATO OUT ({opp_hand_cnt} carte)"
            radar_lines.append(f"Ha {opp_hand_cnt} carte ma 0 mana aperto: via libera questo turno!")
        else:
            radar_title = f"📡 RADAR AVVERSARIO · ⚠️ {opp_hand_cnt} carte · {fmt_mana(opp_open_cols, opp_open_total)} aperto"
            for col, min_tot, min_pips, cname, desc in TRK_INSTANT_RADAR:
                if opp_open_total >= min_tot and opp_open_cols.get(col, 0) >= min_pips:
                    radar_lines.append(f"[{col}] {cname} — {desc}")
            if not radar_lines:
                radar_lines.append(f"Mana aperto basso ({opp_open_total}): pochi trick possibili.")

        # --- MODULE 6: NAMED DECK OUTS & MILL RACE ---
        outs_lines: List[str] = []
        if rem_total > 0 and rem_deck:
            burn_outs = [(self.db.get(g).name_en, cnt, self._direct_face_damage(self.db.get(g))) for g, cnt in rem_deck.items() if self._direct_face_damage(self.db.get(g)) > 0]
            rem_outs = [(self.db.get(g).name_en, cnt) for g, cnt in rem_deck.items() if self.scorer.is_removal(self.db.get(g))]
            bomb_outs = []
            for g, cnt in rem_deck.items():
                c = self.db.get(g)
                if not c.is_land and self.scorer._deck_card_power(c, self.scorer.stats.lookup(c), False) >= 74.0:
                    bomb_outs.append((c.name_en, cnt))

            if burn_outs and opp_life <= 9:
                b_cnt = sum(x[1] for x in burn_outs)
                outs_lines.append(f"🔥 Spari diretti ({b_cnt} · {b_cnt/rem_total*100:.1f}%): " + ", ".join(f"{cnt}× {nm} ({d} dmg)" for nm, cnt, d in burn_outs[:3]))
            if rem_outs:
                r_cnt = sum(x[1] for x in rem_outs)
                outs_lines.append(f"🎯 Rimozioni ({r_cnt} · {r_cnt/rem_total*100:.1f}%): " + ", ".join(f"{cnt}× {nm}" for nm, cnt in rem_outs[:4]))
            if bomb_outs:
                bm_cnt = sum(x[1] for x in bomb_outs)
                outs_lines.append(f"💎 Bombe nel mazzo ({bm_cnt} · {bm_cnt/rem_total*100:.1f}%): " + ", ".join(f"{cnt}× {nm}" for nm, cnt in bomb_outs[:4]))

        if opp_lib_cnt > 0 and my_lib_cnt > 0 and min(opp_lib_cnt, my_lib_cnt) <= 15:
            diff_txt = "a tuo favore!" if opp_lib_cnt < my_lib_cnt else ("in parità" if opp_lib_cnt == my_lib_cnt else "occhio, hai meno carte!")
            outs_lines.append(f"📚 Gara grimorio: Tu {my_lib_cnt} vs Opp {opp_lib_cnt} ({diff_txt})")

        # Build concise 3-line summary for compact MATCH tab banner
        summary_tips: List[str] = []
        if combat_lines:
            summary_tips.append(f"{combat_lines[0][0]} {combat_lines[0][1]}")
        if combo_lines:
            summary_tips.append(combo_lines[0])
        elif opp_hand_cnt == 0 and turn_n >= 3:
            summary_tips.append("✅ Avversario a 0 carte in mano: niente trick/counter!")
        elif opp_fly_pwr >= 3 and any(c.can_block_now and (c.flying or c.reach) for c in my_creas):
            summary_tips.append(f"🏹 Tieni stappato Reach/Volare per fermare i {opp_fly_pwr} danni volanti!")
        elif radar_lines and opp_hand_cnt > 0 and opp_open_total >= 2:
            summary_tips.append(f"⚠️ Radar ({opp_hand_cnt} carte, {fmt_mana(opp_open_cols, opp_open_total)}): {radar_lines[0]}")
        if sequence_lines and len(summary_tips) < 3:
            summary_tips.append(sequence_lines[0])
        if outs_lines and len(summary_tips) < 3:
            summary_tips.append(outs_lines[0])

        return {
            "headline": headline,
            "accent": accent,
            "role": role,
            "clock_line": clock_line,
            "summary_tips": summary_tips[:3],
            "combat_title": combat_title,
            "combat_lines": combat_lines[:6],
            "sequence_lines": sequence_lines[:4],
            "combo_lines": combo_lines[:4],
            "radar_title": radar_title,
            "radar_lines": radar_lines[:5],
            "outs_lines": outs_lines[:4],
        }


# ---------------------------------------------------------------------------
# Dark-Themed Timed ToolTip (550ms show delay, 5.5s auto-hide, screen-clamped)
# ---------------------------------------------------------------------------

class ToolTip:
    _active_instance: Optional["ToolTip"] = None

    def __init__(
        self,
        widget: tk.Widget,
        text: str,
        delay_ms: int = 550,
        timeout_ms: int = 5500,
    ) -> None:
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.timeout_ms = timeout_ms
        self._after_show: Optional[str] = None
        self._after_hide: Optional[str] = None
        self._tip_win: Optional[tk.Toplevel] = None
        self._bind_widget(widget)

    def _bind_widget(self, w: tk.Widget) -> None:
        w.bind("<Enter>", self._on_enter, add="+")
        w.bind("<Leave>", self._on_leave, add="+")
        w.bind("<ButtonPress>", self._on_leave, add="+")
        w.bind("<Destroy>", self._on_leave, add="+")

    def attach_children(self) -> None:
        """Bind hover events on child widgets too (useful for multi-label clickable rows)."""
        def _walk(w: tk.Widget) -> None:
            for ch in w.winfo_children():
                self._bind_widget(ch)
                _walk(ch)
        _walk(self.widget)

    def _cancel_timers(self) -> None:
        if self._after_show:
            try:
                self.widget.after_cancel(self._after_show)
            except Exception:
                pass
            self._after_show = None
        if self._after_hide:
            try:
                self.widget.after_cancel(self._after_hide)
            except Exception:
                pass
            self._after_hide = None

    def _on_enter(self, _event=None) -> None:
        self._cancel_timers()
        if self._tip_win is not None:
            return
        try:
            self._after_show = self.widget.after(self.delay_ms, self._show)
        except Exception:
            pass

    def _on_leave(self, _event=None) -> None:
        self._cancel_timers()
        self.hide()

    def _show(self) -> None:
        self._after_show = None
        try:
            if not self.widget.winfo_exists():
                return
            # Hide any other open tooltip first
            if ToolTip._active_instance and ToolTip._active_instance is not self:
                ToolTip._active_instance.hide()

            tw = tk.Toplevel(self.widget)
            tw.wm_overrideredirect(True)
            tw.attributes("-topmost", True)
            tw.configure(bg="#f5c542", padx=1, pady=1)

            lbl = tk.Label(
                tw,
                text=self.text,
                bg="#1a2030",
                fg="#f1f5f9",
                font=("Segoe UI", 8),
                justify="left",
                wraplength=270,
                padx=8,
                pady=5,
            )
            lbl.pack()

            tw.update_idletasks()
            tw_w = tw.winfo_reqwidth()
            tw_h = tw.winfo_reqheight()
            scr_w = tw.winfo_screenwidth()
            scr_h = tw.winfo_screenheight()

            px = self.widget.winfo_pointerx() + 12
            py = self.widget.winfo_pointery() + 18
            if px + tw_w > scr_w - 8:
                px = max(8, scr_w - tw_w - 8)
            if py + tw_h > scr_h - 8:
                py = max(8, self.widget.winfo_pointery() - tw_h - 10)
            tw.wm_geometry(f"+{px}+{py}")

            self._tip_win = tw
            ToolTip._active_instance = self
            self._after_hide = self.widget.after(self.timeout_ms, self.hide)
        except Exception:
            self.hide()

    def hide(self) -> None:
        self._cancel_timers()
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except Exception:
                pass
            self._tip_win = None
        if ToolTip._active_instance is self:
            ToolTip._active_instance = None

    @classmethod
    def hide_active(cls) -> None:
        if cls._active_instance is not None:
            cls._active_instance.hide()


# ---------------------------------------------------------------------------
# ez-pick Overlay GUI (Always-On-Top Strategic HUD + Auto-Arena Standby)
# ---------------------------------------------------------------------------

class EzPickApp:
    def __init__(self, auto_watch_arena: bool = False) -> None:
        self.auto_watch_arena = auto_watch_arena
        self._window_visible = True
        self._manually_hidden = False
        self._mtga_was_running = is_mtga_running()
        self._mtga_absent_streak = 0
        self._save_cfg_after: Optional[str] = None
        self.cfg = load_user_config()

        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} — MTGA Draft Overlay")
        self.root.configure(bg="#0f1117")
        self.root.geometry(f"{self.cfg['w']}x{self.cfg['h']}+{self.cfg['x']}+{self.cfg['y']}")
        self.root.minsize(385, 500)
        self.root.maxsize(540, 920)
        self.root.attributes("-topmost", bool(self.cfg.get("pinned", True)))
        self.root.attributes("-alpha", max(0.60, min(1.0, float(self.cfg.get("alpha", 94)) / 100.0)))
        disable_window_maximize(self.root)
        # Guard against F11 / OS zoom shortcuts + persist window position/size
        self.root.bind("<F11>", lambda e: "break")
        self.root.bind("<Configure>", self._on_window_configure)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        if self.auto_watch_arena and not self._mtga_was_running:
            self.root.withdraw()
            self._window_visible = False

        self.pinned = tk.BooleanVar(value=bool(self.cfg.get("pinned", True)))
        self.omni_mode = tk.BooleanVar(value=False)
        self.italian_names = tk.BooleanVar(value=bool(self.cfg.get("italian_names", False)))
        self.show_prof = tk.BooleanVar(value=bool(self.cfg.get("show_prof", True)))
        self.autostart_var = tk.BooleanVar(value=is_autostart_enabled())
        saved_mode = str(self.cfg.get("view_mode", "AUTO"))
        self.view_mode = tk.StringVar(value=saved_mode if saved_mode in ("AUTO", "DRAFT", "POOL", "MAZZO", "MATCH", "PROF") else "AUTO")
        saved_sort = str(self.cfg.get("sort_mode", "MANA_COLOR"))
        self.sort_mode = tk.StringVar(value=saved_sort if saved_sort in ("MANA_COLOR", "COLOR_MANA") else "MANA_COLOR")
        self.locked_colors: List[str] = []

        # Pack 1 Table Signals accumulator (keyed by pick_num so re-renders never double count)
        self.p1_signals_by_pick: Dict[int, Dict[str, float]] = {}
        self.p1_signal_best_card: Dict[str, Tuple[str, float, int]] = {}
        self._last_signal_draft_key: str = ""

        self.db = CardDatabase()
        self.stats = SeventeenLandsClient()
        self.scorer = DraftScorer(self.db, self.stats)
        self.professor = MatchProfessor(self.db, self.scorer)
        self.watcher = LogWatcher(LOG_PATH)

        # Global Show/Hide Hotkeys (Ctrl+Shift+X and F9 — works even when Arena is focused!)
        self.hotkeys = GlobalHotkeyListener(on_toggle=lambda: self.root.after(0, self.toggle_visibility))
        self.hotkeys.start()

        self.current_scored: List[ScoredPick] = []
        self.current_pool: Dict[str, Any] = {}
        self.color_btns: Dict[str, tk.Button] = {}

        self._build_ui()

        self.stats.load_set_async("TRK", callback=lambda: self.root.after(0, self.refresh_ui))
        self.watcher.poll()
        # Never show stale match data if MTGA isn't even running right now
        if not is_mtga_running():
            self.watcher.clear_match_state()
        self.refresh_ui()
        self.root.after(150, self._tick)
        self.root.after(1500, self._check_arena_presence)

    def toggle_visibility(self) -> None:
        """Triggered globally by Ctrl+Shift+X or F9 (even while playing MTG Arena!)."""
        if self._window_visible:
            ToolTip.hide_active()
            self.root.withdraw()
            self._window_visible = False
            self._manually_hidden = True
        else:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", self.pinned.get())
            self._window_visible = True
            self._manually_hidden = False
            self.refresh_ui()

    def _check_arena_presence(self) -> None:
        running = is_mtga_running()
        if running:
            self._mtga_absent_streak = 0
            if not self._mtga_was_running:
                self._manually_hidden = False
                if not self.db.cards:
                    self.db = CardDatabase()
                    self.scorer = DraftScorer(self.db, self.stats)
                    self.professor = MatchProfessor(self.db, self.scorer)
                if self.auto_watch_arena and not self._window_visible:
                    self.root.deiconify()
                    self.root.lift()
                    self.root.attributes("-topmost", self.pinned.get())
                    self._window_visible = True
                self.refresh_ui()
            self._mtga_was_running = True
        else:
            self._mtga_absent_streak += 1
            if self._mtga_absent_streak >= 3 and self._mtga_was_running:
                self._mtga_was_running = False
                self._manually_hidden = False
                self.watcher.clear_match_state()
                if self.auto_watch_arena and self._window_visible:
                    self.root.withdraw()
                    self._window_visible = False
                else:
                    self.refresh_ui()
        self.root.after(2000, self._check_arena_presence)

    def _build_ui(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Dark.Vertical.TScrollbar",
            background="#262b38", troughcolor="#0f1117",
            bordercolor="#0f1117", arrowcolor="#9ca3af",
        )

        # --- Top Brand Bar ---
        top = tk.Frame(self.root, bg="#161925", pady=5, padx=8)
        top.pack(fill="x")

        tk.Label(
            top, text=f"⚡ {APP_NAME} v{APP_VERSION}", bg="#161925", fg="#f5c542",
            font=("Segoe UI", 10, "bold")
        ).pack(side="left")

        self.lbl_status = tk.Label(
            top, text="Avvio...", bg="#161925", fg="#94a3b8",
            font=("Segoe UI", 8)
        )
        self.lbl_status.pack(side="left", padx=(6, 0))

        top_tips = {
            "PIN": "Sempre in primo piano: mantiene ez-pick sopra MTG Arena. Usa Ctrl+Shift+X o F9 per mostrare/nascondere l'app al volo!",
            "OMNI": "Modalità Omniscience Draft: magie dalla mano gratis (premia peschini, counter e bombe enormi; terre voto F).",
            "IT": "Lingua carte: alterna nomi e testi tra Italiano e Inglese dal database locale di Arena.",
            "PROF": "Modalità Professore (Coach live in partita): rileva letale, pericolo contrattacco, mulligan, stallo, bluff terra e 0 carte avversario.",
            "AUTO-ARENA": "Avvio automatico con Arena: parte in silenzio con Windows, appare appena apri MTGA e si nasconde quando lo chiudi.",
        }
        for txt, var, col, cmd in (
            ("PIN", self.pinned, "#2563eb", self._toggle_pin),
            ("PROF", self.show_prof, "#d97706", self._on_prof_toggle),
            ("OMNI", self.omni_mode, "#9333ea", self.refresh_ui),
            ("IT", self.italian_names, "#0f766e", self._on_lang_toggle),
            ("AUTO-ARENA", self.autostart_var, "#16a34a", self._toggle_autostart),
        ):
            cb = tk.Checkbutton(
                top, text=txt, variable=var, command=cmd,
                bg="#161925", fg="#e2e8f0", selectcolor=col,
                activebackground="#161925", activeforeground="#ffffff",
                font=("Segoe UI", 7, "bold"), indicatoron=False, padx=5, pady=2, bd=0, cursor="hand2"
            )
            cb.pack(side="right", padx=2)
            ToolTip(cb, top_tips[txt])

        # --- Nav Tabs + Opacity ---
        nav = tk.Frame(self.root, bg="#12151f", pady=4, padx=8)
        nav.pack(fill="x")
        nav_tips = {
            "AUTO": "Modalità automatica: passa da sola tra DRAFT (quando apri una bustina) e MATCH (quando inizi una partita).",
            "DRAFT": "Classifica live della bustina attuale: combina dati 17Lands, colori del mazzo, curva di mana e sinergie.",
            "POOL": "Tutte le carte che hai già scelto nel draft attuale, ordinate per costo con conteggio creature e rimozioni.",
            "MAZZO": "Auto-Deckbuilder da 40 carte: calcola le 23 magie migliori + 17 terre base proporzionate + i tagli sideboard.",
            "MATCH": "Tracker partita in tempo reale: box rapido del Professore, tua mano, grimorio rimasto (% pescata) e campo.",
            "PROF": "🎓 Dashboard completa del Professore: simulatore attacchi/blocchi carta-per-carta, combo live, radar trick avversario e outs nominali!",
        }
        for label, val in (("AUTO", "AUTO"), ("DRAFT", "DRAFT"), ("POOL", "POOL"), ("MAZZO", "MAZZO"), ("MATCH", "MATCH"), ("🎓PROF", "PROF")):
            rb = tk.Radiobutton(
                nav, text=label, value=val, variable=self.view_mode,
                command=self._on_view_change, indicatoron=False,
                bg="#1e2333", fg="#fbbf24" if val == "PROF" else "#cbd5e1",
                selectcolor="#d97706" if val == "PROF" else "#2563eb",
                activebackground="#2a3147", activeforeground="#ffffff",
                font=("Segoe UI", 8, "bold"), padx=6, pady=2, bd=0, cursor="hand2"
            )
            rb.pack(side="left", padx=(0, 3))
            ToolTip(rb, nav_tips[val])

        self.alpha_scale = tk.Scale(
            nav, from_=60, to=100, orient="horizontal", length=60,
            showvalue=False, bg="#12151f", troughcolor="#262b38",
            highlightthickness=0, sliderrelief="flat", cursor="hand2",
            command=self._on_alpha_change
        )
        self.alpha_scale.set(int(self.cfg.get("alpha", 94)))
        self.alpha_scale.pack(side="right")
        ToolTip(self.alpha_scale, "Opacità finestra: trascina per rendere l'overlay più trasparente (60%) o solido (100%).")

        # --- Strategy Lock Bar ---
        strat = tk.Frame(self.root, bg="#141824", pady=4, padx=8)
        strat.pack(fill="x")
        tk.Label(
            strat, text="STRATEGIA:", bg="#141824", fg="#94a3b8",
            font=("Segoe UI", 7, "bold")
        ).pack(side="left", padx=(0, 5))

        self.btn_auto_col = tk.Button(
            strat, text="AUTO", command=self._clear_color_lock,
            bg="#2563eb", fg="#ffffff", font=("Segoe UI", 7, "bold"),
            bd=0, padx=6, pady=1, cursor="hand2"
        )
        self.btn_auto_col.pack(side="left", padx=(0, 4))
        ToolTip(self.btn_auto_col, "Strategia colori automatica: sceglie i tuoi 2 colori migliori e l'archetipo in base al pool già draftato.")

        for c in "WUBRG":
            b = tk.Button(
                strat, text=c, command=lambda col=c: self._toggle_color_lock(col),
                bg="#1e2333", fg="#94a3b8", font=("Segoe UI", 8, "bold"),
                width=2, bd=0, pady=1, cursor="hand2"
            )
            b.pack(side="left", padx=1)
            self.color_btns[c] = b
            ToolTip(b, f"Blocca/sblocca {COLOR_ITALIAN[c]} ({c}) nella strategia (max 2 colori): ricalcola subito tutti i pick su quel piano.")

        btn_clear = tk.Button(
            strat, text="🧹", command=self._manual_clear,
            bg="#262c3d", fg="#f87171", activebackground="#334155",
            activeforeground="#ffffff", font=("Segoe UI", 8, "bold"), bd=0, padx=5, pady=1, cursor="hand2"
        )
        btn_clear.pack(side="right", padx=(3, 0))
        ToolTip(btn_clear, "Pulisci tutto: azzera subito dati di match, simulazione test e blocchi colore.")

        btn_test = tk.Button(
            strat, text="🧪 Test", command=self._simulate_trk_pack,
            bg="#262c3d", fg="#93c5fd", activebackground="#334155",
            activeforeground="#ffffff", font=("Segoe UI", 7, "bold"), bd=0, padx=6, pady=2, cursor="hand2"
        )
        btn_test.pack(side="right", padx=(3, 0))
        ToolTip(btn_test, "Simula una bustina di Star Trek (TRK) a costo zero per testare classifica e strategia prima di entrare in draft.")

        self.btn_sim_pick = tk.Button(
            strat, text="▶ Pick #1", command=self._simulate_take_top,
            bg="#1e3a2f", fg="#34d399", activebackground="#14532d",
            activeforeground="#ffffff", font=("Segoe UI", 7, "bold"), bd=0, padx=6, pady=2, cursor="hand2"
        )
        ToolTip(self.btn_sim_pick, "Modalità Test: simula di scegliere la carta #1 e passa alla bustina successiva per vedere evolvere la strategia.")

        # --- Headline + Strategic Plan Banner ---
        self.header_frame = tk.Frame(self.root, bg="#181c29", pady=5, padx=10)
        self.header_frame.pack(fill="x", pady=(1, 0))

        self.lbl_headline = tk.Label(
            self.header_frame, text=f"{APP_NAME} in attesa di MTGA...", bg="#181c29", fg="#f8fafc",
            font=("Segoe UI", 10, "bold"), anchor="w"
        )
        self.lbl_headline.pack(fill="x")

        self.lbl_strategy = tk.Label(
            self.header_frame, text="", bg="#181c29", fg="#fbbf24",
            font=("Segoe UI", 8, "bold"), anchor="w", justify="left", wraplength=425
        )
        self.lbl_strategy.pack(fill="x", pady=(2, 0))

        self.lbl_signals = tk.Label(
            self.header_frame, text="", bg="#102530", fg="#38bdf8",
            font=("Segoe UI", 8, "bold"), anchor="w", justify="left", wraplength=415, padx=6, pady=2
        )
        # Packed dynamically only when table signals are detected!

        self.lbl_sub = tk.Label(
            self.header_frame, text="", bg="#181c29", fg="#94a3b8",
            font=("Segoe UI", 8), anchor="w"
        )
        self.lbl_sub.pack(fill="x", pady=(1, 0))

        # --- Scrollable Main Body ---
        body_wrap = tk.Frame(self.root, bg="#0f1117")
        body_wrap.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(body_wrap, bg="#0f1117", highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(
            body_wrap, orient="vertical", command=self.canvas.yview,
            style="Dark.Vertical.TScrollbar"
        )
        self.list_frame = tk.Frame(self.canvas, bg="#0f1117")
        self.list_frame.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self._canvas_win = self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfig(self._canvas_win, width=e.width),
        )
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.bind_all(
            "<MouseWheel>",
            lambda e: (ToolTip.hide_active(), self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")),
        )

        # --- Card Inspector Footer ---
        self.footer = tk.Frame(self.root, bg="#161925", pady=6, padx=10)
        self.footer.pack(fill="x", side="bottom")

        self.lbl_insp_title = tk.Label(
            self.footer, text="Clicca una carta per testo e dettagli",
            bg="#161925", fg="#f5c542", font=("Segoe UI", 9, "bold"), anchor="w"
        )
        self.lbl_insp_title.pack(fill="x")

        self.lbl_insp_meta = tk.Label(
            self.footer, text="", bg="#161925", fg="#93c5fd",
            font=("Segoe UI", 8), anchor="w"
        )
        self.lbl_insp_meta.pack(fill="x")

        self.lbl_insp_text = tk.Label(
            self.footer, text="", bg="#161925", fg="#cbd5e1",
            font=("Segoe UI", 8), anchor="w", justify="left", wraplength=425
        )
        self.lbl_insp_text.pack(fill="x", pady=(2, 0))

        self.lbl_17l = tk.Label(
            self.footer, text=self.stats.status_text, bg="#161925", fg="#64748b",
            font=("Segoe UI", 7), anchor="w"
        )
        self.lbl_17l.pack(fill="x", pady=(4, 0))

    def _persist_config_now(self) -> None:
        self._save_cfg_after = None
        try:
            if self._window_visible and self.root.state() == "normal":
                self.cfg["x"] = self.root.winfo_x()
                self.cfg["y"] = self.root.winfo_y()
                self.cfg["w"] = self.root.winfo_width()
                self.cfg["h"] = self.root.winfo_height()
            self.cfg["alpha"] = int(self.alpha_scale.get())
            self.cfg["italian_names"] = bool(self.italian_names.get())
            self.cfg["pinned"] = bool(self.pinned.get())
            self.cfg["view_mode"] = str(self.view_mode.get())
            self.cfg["sort_mode"] = str(self.sort_mode.get())
            self.cfg["show_prof"] = bool(self.show_prof.get())
            save_user_config(self.cfg)
        except Exception:
            pass

    def _schedule_config_save(self) -> None:
        if self._save_cfg_after:
            try:
                self.root.after_cancel(self._save_cfg_after)
            except Exception:
                pass
        self._save_cfg_after = self.root.after(450, self._persist_config_now)

    def _on_window_configure(self, event=None) -> None:
        try:
            if self.root.state() == "zoomed":
                self.root.state("normal")
                return
            if event is not None and event.widget is self.root and self._window_visible:
                self._schedule_config_save()
        except Exception:
            pass

    def _on_close(self) -> None:
        self._persist_config_now()
        self.hotkeys.stop()
        self.root.destroy()

    def _on_prof_toggle(self) -> None:
        self._persist_config_now()
        self.refresh_ui()

    def _on_alpha_change(self, val: str) -> None:
        self.root.attributes("-alpha", float(val) / 100.0)
        self._schedule_config_save()

    def _on_lang_toggle(self) -> None:
        self._persist_config_now()
        self.refresh_ui()

    def _on_view_change(self) -> None:
        self._persist_config_now()
        self.refresh_ui()

    def _manual_clear(self) -> None:
        self.watcher.clear_match_state()
        self.watcher.clear_draft_state()
        self.locked_colors.clear()
        self.p1_signals_by_pick.clear()
        self.p1_signal_best_card.clear()
        self._update_color_btn_styles()
        self.view_mode.set("AUTO")
        self._persist_config_now()
        self.refresh_ui()

    def _toggle_pin(self) -> None:
        self.root.attributes("-topmost", self.pinned.get())
        self._persist_config_now()

    def _toggle_autostart(self) -> None:
        desired = self.autostart_var.get()
        ok = set_autostart(desired)
        if not ok:
            self.autostart_var.set(is_autostart_enabled())
        msg = "Avvio automatico con MTGA ATTIVO!" if self.autostart_var.get() else "Avvio automatico con MTGA disattivato."
        self.lbl_17l.config(text=f"{msg}  |  {self.stats.status_text}")

    def _clear_color_lock(self) -> None:
        self.locked_colors.clear()
        self._update_color_btn_styles()
        self.refresh_ui()

    def _toggle_color_lock(self, col: str) -> None:
        if col in self.locked_colors:
            self.locked_colors.remove(col)
        else:
            if len(self.locked_colors) >= 2:
                self.locked_colors.pop(0)
            self.locked_colors.append(col)
        self._update_color_btn_styles()
        self.refresh_ui()

    def _update_color_btn_styles(self) -> None:
        if not self.locked_colors:
            self.btn_auto_col.config(bg="#2563eb", fg="#ffffff")
        else:
            self.btn_auto_col.config(bg="#1e2333", fg="#94a3b8")
        for c, b in self.color_btns.items():
            if c in self.locked_colors:
                b.config(bg=MANA_BG[c], fg=MANA_FG[c])
            else:
                b.config(bg="#1e2333", fg="#94a3b8")

    def _make_random_trk_pack(self, size: int = 14) -> List[int]:
        trk_by_r: Dict[str, List[int]] = {"R": [], "U": [], "C": []}
        for c in self.db.cards.values():
            if c.expansion == "TRK" and c.rarity in trk_by_r and not c.is_land:
                trk_by_r[c.rarity].append(c.grp_id)
        pack: List[int] = []
        r_n = 1 if size >= 12 else 0
        u_n = min(3, max(0, size - 8))
        c_n = max(1, size - r_n - u_n)
        if r_n and trk_by_r["R"]:
            pack.extend(random.sample(trk_by_r["R"], min(r_n, len(trk_by_r["R"]))))
        if u_n and trk_by_r["U"]:
            pack.extend(random.sample(trk_by_r["U"], min(u_n, len(trk_by_r["U"]))))
        if trk_by_r["C"]:
            pack.extend(random.sample(trk_by_r["C"], min(c_n, len(trk_by_r["C"]))))
        return pack

    def _simulate_trk_pack(self) -> None:
        self.watcher.is_test_mode = True
        self.watcher.draft_event = "TEST_TRK_QuickDraft"
        self.watcher.draft_pack_num = 1
        self.watcher.draft_pick_num = 1
        self.watcher.draft_picked = []
        self.p1_signals_by_pick.clear()
        self.p1_signal_best_card.clear()
        self.watcher.draft_pack = self._make_random_trk_pack(14)
        self.view_mode.set("DRAFT")
        self.refresh_ui()

    def _simulate_take_top(self) -> None:
        if not self.watcher.is_test_mode or not self.current_scored:
            return
        self.watcher.draft_picked.append(self.current_scored[0].card.grp_id)
        next_pick = self.watcher.draft_pick_num + 1
        next_pack = self.watcher.draft_pack_num
        if next_pick > 14:
            next_pick = 1
            next_pack += 1
        if next_pack > 3:
            self.view_mode.set("MAZZO")
            self.refresh_ui()
            return
        self.watcher.draft_pack_num = next_pack
        self.watcher.draft_pick_num = next_pick
        self.watcher.draft_pack = self._make_random_trk_pack(15 - next_pick)
        self.refresh_ui()

    def _tick(self) -> None:
        try:
            if self._window_visible and self.watcher.poll():
                if self.watcher.is_omni_event and not self.omni_mode.get():
                    self.omni_mode.set(True)
                if self.watcher._draft_completed and self.view_mode.get() in ("AUTO", "DRAFT"):
                    self.view_mode.set("MAZZO")
                self.refresh_ui()
        except Exception:
            pass
        self.root.after(150 if self._window_visible else 1000, self._tick)

    def _clear_list(self) -> None:
        ToolTip.hide_active()
        for w in self.list_frame.winfo_children():
            w.destroy()

    def _card_display_name(self, c: CardInfo) -> str:
        return c.name_it if self.italian_names.get() else c.name_en

    def _copy_card_name(self, c: CardInfo) -> str:
        name = self._card_display_name(c)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(name)
            self.root.update_idletasks()
            self.lbl_17l.config(text=f"📋 Copiato negli appunti: {name}  |  {self.stats.status_text}", fg="#34d399")
            self.root.after(2200, lambda: self.lbl_17l.config(text=self.stats.status_text, fg="#64748b"))
        except Exception:
            pass
        return name

    def _inspect_card(self, c: CardInfo) -> None:
        name = self._copy_card_name(c)
        pt = f" [{c.pt_str}]" if c.pt_str else ""
        self.lbl_insp_title.config(text=f"📋 {name}  {c.mana_cost}{pt}")
        tline = " ".join(c.types) + (f" — {' '.join(c.subtypes)}" if c.subtypes else "")
        r = self.stats.lookup(c)
        extra = []
        if r and r.gih_wr is not None:
            extra.append(f"17L GIH {r.gih_wr*100:.1f}%")
        if r and r.alsa is not None:
            extra.append(f"ALSA {r.alsa:.2f}")
        meta = tline + ("  |  " + " · ".join(extra) if extra else "")
        self.lbl_insp_meta.config(text=meta)
        txt = c.text_it if self.italian_names.get() else c.text_en
        self.lbl_insp_text.config(text=txt[:340] if txt else "(Nessun testo abilità)")

    def _bind_card_row(self, row: tk.Frame, c: CardInfo) -> None:
        row.configure(cursor="hand2")
        def _bind_all(w: tk.Widget):
            w.bind("<Button-1>", lambda e, card=c: self._inspect_card(card))
            for ch in w.winfo_children():
                _bind_all(ch)
        _bind_all(row)
        tline = " ".join(c.types) + (f" — {' '.join(c.subtypes)}" if c.subtypes else "")
        tip = f"{self._card_display_name(c)} {c.mana_cost}\n{tline}\nClicca: copia nome negli appunti + mostra testo."
        ToolTip(row, tip, delay_ms=650, timeout_ms=5000).attach_children()

    def _inspect_pick(self, sp: ScoredPick, copy_name: bool = True) -> None:
        c = sp.card
        name = self._copy_card_name(c) if copy_name else self._card_display_name(c)
        pt = f" [{c.pt_str}]" if c.pt_str else ""
        prefix = "📋 " if copy_name else ""
        self.lbl_insp_title.config(
            text=f"{prefix}{name}  {c.mana_cost}{pt}  —  {sp.grade} ({sp.total_score:.0f})"
        )
        parts = [f"Base {sp.base_score:.0f}"]
        if sp.color_bonus:
            parts.append(f"Colore {sp.color_bonus:+.0f}")
        if sp.curve_bonus:
            parts.append(f"Mazzo/Curva {sp.curve_bonus:+.0f}")
        if sp.synergy_bonus:
            parts.append(f"Sinergia {sp.synergy_bonus:+.0f}")
        if sp.rating:
            if sp.rating.gih_wr is not None:
                parts.append(f"17L GIH {sp.rating.gih_wr*100:.1f}%")
            if sp.rating.alsa is not None:
                parts.append(f"ALSA {sp.rating.alsa:.2f}")
            if sp.rating.pick_rate is not None:
                parts.append(f"Pick% {sp.rating.pick_rate*100:.0f}%")
        tline = " ".join(c.types) + (f" — {' '.join(c.subtypes)}" if c.subtypes else "")
        self.lbl_insp_meta.config(text=f"{tline}  |  " + " · ".join(parts))
        txt = c.text_it if self.italian_names.get() else c.text_en
        self.lbl_insp_text.config(text=txt[:340] if txt else "(Nessun testo abilità)")

    def _export_state(self) -> None:
        try:
            payload: Dict[str, Any] = {
                "app": APP_NAME,
                "timestamp": time.strftime("%H:%M:%S"),
                "mode": self.watcher.active_mode,
                "is_test": self.watcher.is_test_mode,
                "draft_event": self.watcher.draft_event,
                "pack_num": self.watcher.draft_pack_num,
                "pick_num": self.watcher.draft_pick_num,
                "omni": self.omni_mode.get(),
                "locked_colors": self.locked_colors,
                "pack_ranked": [
                    {
                        "name": sp.card.name_en,
                        "name_it": sp.card.name_it,
                        "mana": sp.card.mana_cost,
                        "rarity": sp.card.rarity,
                        "grade": sp.grade,
                        "score": round(sp.total_score, 1),
                        "base": round(sp.base_score, 1),
                        "color_bonus": round(sp.color_bonus, 1),
                        "curve_bonus": round(sp.curve_bonus, 1),
                        "synergy_bonus": round(sp.synergy_bonus, 1),
                        "source": sp.source_tag,
                        "reasons": sp.reasons,
                        "text": sp.card.text_en,
                    }
                    for sp in self.current_scored
                ],
                "pool": {
                    "count": len(self.watcher.draft_picked),
                    "playables": self.current_pool.get("playables", 0),
                    "top_colors": self.current_pool.get("top_colors", []),
                    "archetype": self.current_pool.get("archetype", ""),
                    "phase": self.current_pool.get("phase_label", ""),
                    "needs": self.current_pool.get("needs", []),
                    "curve": self.current_pool.get("curve", {}),
                    "creatures": self.current_pool.get("creatures", 0),
                    "removal": self.current_pool.get("removal", 0),
                    "cards": [self.db.get(g).name_en for g in self.watcher.draft_picked],
                },
            }
            with open(STATE_EXPORT_PATH, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def refresh_ui(self) -> None:
        self.lbl_17l.config(text=f"{self.stats.status_text}  ·  Ctrl+Shift+X / F9 nascondi")
        log_ok = "Log OK" if self.watcher.detailed_logs is not False else "⚠ Attiva Log Dettagliati!"
        self.lbl_status.config(
            text=f"{log_ok} · DB {len(self.db.cards)}",
            fg="#34d399" if self.watcher.detailed_logs is not False else "#f87171",
        )

        if self.watcher.is_test_mode:
            self.btn_sim_pick.pack(side="right", padx=(3, 0))
        else:
            self.btn_sim_pick.pack_forget()

        mode = self.view_mode.get()
        if mode == "AUTO":
            mode = self.watcher.active_mode if self.watcher.active_mode in ("DRAFT", "MATCH") else "DRAFT"

        if self.watcher.draft_pack:
            exp = self.db.get(self.watcher.draft_pack[0]).expansion
            if exp and exp not in self.stats.loaded_sets:
                self.stats.load_set_async(exp, callback=lambda: self.root.after(0, self.refresh_ui))

        if mode == "DRAFT":
            self._render_draft()
        elif mode == "POOL":
            self._render_pool()
        elif mode == "MAZZO":
            self._render_deck()
        elif mode == "PROF":
            self._render_professor()
        else:
            self._render_match()

    def _hide_signals_bar(self) -> None:
        if self.lbl_signals.winfo_ismapped():
            self.lbl_signals.pack_forget()

    def _render_draft(self) -> None:
        self._clear_list()
        pack = self.watcher.draft_pack
        picked = self.watcher.draft_picked

        if not pack:
            self._hide_signals_bar()
            self.lbl_headline.config(text=f"🎯 {APP_NAME} pronto per il Draft!")
            self.lbl_strategy.config(text="Appena apri Pack 1 su MTGA apparirà qui in <30ms (nessun draft attivo ora).")
            self.lbl_sub.config(text="Usa '🧪 Test' per simulare un draft o 'MATCH' per vedere la partita live.")
            return

        pnum = self.watcher.draft_pack_num or 1
        knum = self.watcher.draft_pick_num or 1
        draft_key = f"{self.watcher.draft_event}|{self.watcher._draft_id}|{self.watcher.is_test_mode}"
        if draft_key != self._last_signal_draft_key or (pnum == 1 and knum == 1):
            self._last_signal_draft_key = draft_key
            self.p1_signals_by_pick.clear()
            self.p1_signal_best_card.clear()

        # Accumulate Pack 1 Picks 4-10 open-color table signals
        if not self.omni_mode.get() and pnum == 1 and 4 <= knum <= 10:
            cur_sig, cur_best, _ = self.scorer.detect_pack_signals(pack, pnum, knum, omni=False)
            self.p1_signals_by_pick[knum] = cur_sig
            for col, info in cur_best.items():
                prev = self.p1_signal_best_card.get(col)
                if prev is None or (info[1] > 0 and (prev[1] == 0 or info[1] < prev[1])):
                    self.p1_signal_best_card[col] = info

        total_signals: Dict[str, float] = {c: 0.0 for c in "WUBRG"}
        for sig_map in self.p1_signals_by_pick.values():
            for col, val in sig_map.items():
                total_signals[col] += val

        scored, pool = self.scorer.score_pack(
            pack, picked, pnum, knum,
            omni=self.omni_mode.get(),
            locked_colors=self.locked_colors or None,
            table_signals=total_signals,
        )
        self.current_scored = scored
        self.current_pool = pool
        self._export_state()

        test_prefix = "🧪 [TEST] " if self.watcher.is_test_mode else ""
        omni_tag = " [OMNISCIENCE]" if self.omni_mode.get() else ""
        self.lbl_headline.config(
            text=f"{test_prefix}Pack {pnum} · Pick {knum} ({len(pack)} carte){omni_tag}"
        )

        cols_str = "".join(pool["top_colors"]) if pool["top_colors"] else "Aperto"
        arch = f" {pool['archetype']}" if pool["archetype"] else ""
        needs_str = " · SERVE: " + ", ".join(pool["needs"]) if pool["needs"] else ""
        self.lbl_strategy.config(
            text=f"🧭 {pool['phase_label']} | {cols_str}{arch}{needs_str}"
        )

        # Show Table Signals Banner during Pack 1 (P4+) and early Pack 2
        sig_ranked = [(col, val) for col, val in sorted(total_signals.items(), key=lambda kv: kv[1], reverse=True) if val >= 1.5]
        if sig_ranked and not self.omni_mode.get() and pnum <= 2:
            sig_parts = []
            for col, val in sig_ranked[:2]:
                best = self.p1_signal_best_card.get(col)
                if best and best[1] > 0:
                    sig_parts.append(f"{COLOR_ITALIAN[col]} aperto! ({best[0]}, ALSA {best[1]:.1f} al P1P{best[2]})")
                elif best:
                    sig_parts.append(f"{COLOR_ITALIAN[col]} aperto! ({best[0]} al P1P{best[2]})")
                else:
                    sig_parts.append(f"{COLOR_ITALIAN[col]} aperto")
            self.lbl_signals.config(text="📡 SEGNALI TAVOLO: " + " · ".join(sig_parts))
            if not self.lbl_signals.winfo_ismapped():
                self.lbl_signals.pack(fill="x", pady=(3, 1), before=self.lbl_sub)
        else:
            self._hide_signals_bar()

        c = pool["curve"]
        self.lbl_sub.config(
            text=f"Giocabili: {pool['playables']}/23 (Pool {pool['count']}) · Cr:{pool['creatures']}/{pool['target_creatures']} · Rim:{pool['removal']} · Fix:{pool['fixing']} · Curva 1:{c[1]} 2:{c[2]} 3:{c[3]} 4:{c[4]} 5+:{c[5]}"
        )

        for idx, sp in enumerate(scored):
            card = sp.card
            if idx == 0:
                row_bg, border_col, rank_fg = "#1f2b1e", "#f5c542", "#f5c542"
            elif idx in (1, 2):
                row_bg, border_col, rank_fg = "#172329", "#34d399", "#34d399"
            else:
                row_bg = "#151823" if idx % 2 == 0 else "#12151f"
                border_col, rank_fg = "#1e2333", "#64748b"

            row = tk.Frame(
                self.list_frame, bg=row_bg, highlightbackground=border_col,
                highlightthickness=1 if idx < 3 else 0, pady=4, padx=6, cursor="hand2"
            )
            row.pack(fill="x", padx=6, pady=2)

            left = tk.Frame(row, bg=row_bg)
            left.pack(side="left", fill="y")
            tk.Label(left, text=f"#{idx+1}", bg=row_bg, fg=rank_fg, font=("Segoe UI", 9, "bold"), width=3, anchor="w").pack(side="left")

            grade_bg = "#f5c542" if sp.total_score >= 81 else ("#10b981" if sp.total_score >= 65 else ("#3b82f6" if sp.total_score >= 54 else "#475569"))
            grade_fg = "#0f1117" if sp.total_score >= 65 else "#f8fafc"
            tk.Label(left, text=sp.grade, bg=grade_bg, fg=grade_fg, font=("Segoe UI", 9, "bold"), width=3, pady=1).pack(side="left", padx=(0, 5))

            ck = card.color_key
            tk.Label(left, text=card.color_str[:2], bg=MANA_BG[ck], fg=MANA_FG[ck], font=("Segoe UI", 7, "bold"), width=3, pady=1).pack(side="left", padx=(0, 6))

            mid = tk.Frame(row, bg=row_bg)
            mid.pack(side="left", fill="x", expand=True)

            name_line = tk.Frame(mid, bg=row_bg)
            name_line.pack(fill="x")
            tk.Label(name_line, text=card.rarity, bg=row_bg, fg=RARITY_COLOR.get(card.rarity, "#cbd5e1"), font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 4))
            tk.Label(
                name_line, text=self._card_display_name(card), bg=row_bg,
                fg="#ffffff" if idx < 3 else "#e2e8f0",
                font=("Segoe UI", 9, "bold" if idx < 3 else "normal"), anchor="w"
            ).pack(side="left")
            if sp.role_badge:
                tk.Label(
                    name_line, text=sp.role_badge, bg="#2563eb", fg="#ffffff",
                    font=("Segoe UI", 6, "bold"), padx=3
                ).pack(side="left", padx=(5, 0))

            reason_txt = " · ".join(sp.reasons) if sp.reasons else card.mana_cost
            tk.Label(mid, text=reason_txt, bg=row_bg, fg="#94a3b8", font=("Segoe UI", 7), anchor="w").pack(fill="x")

            right = tk.Frame(row, bg=row_bg)
            right.pack(side="right")
            tk.Label(right, text=card.mana_cost, bg=row_bg, fg="#cbd5e1", font=("Segoe UI", 8), anchor="e").pack(anchor="e")
            delta = sp.color_bonus + sp.curve_bonus + sp.synergy_bonus
            d_txt = f" ({delta:+.0f})" if abs(delta) >= 1 else ""
            tk.Label(
                right, text=f"{sp.total_score:.0f}{d_txt} {sp.source_tag}",
                bg=row_bg, fg=rank_fg if idx < 3 else "#64748b",
                font=("Segoe UI", 7, "bold"), anchor="e"
            ).pack(anchor="e")

            def _bind_all(widget, pick_obj=sp):
                widget.bind("<Button-1>", lambda e, p=pick_obj: self._inspect_pick(p))
                for ch in widget.winfo_children():
                    _bind_all(ch, pick_obj)

            _bind_all(row, sp)
            bd_parts = [f"Base {sp.base_score:.0f}"]
            if sp.color_bonus:
                bd_parts.append(f"Col {sp.color_bonus:+.0f}")
            if sp.curve_bonus:
                bd_parts.append(f"Mazzo {sp.curve_bonus:+.0f}")
            if sp.synergy_bonus:
                bd_parts.append(f"Sin {sp.synergy_bonus:+.0f}")
            tip_txt = f"{self._card_display_name(card)} ({sp.grade} · {sp.total_score:.0f})\n" + " · ".join(bd_parts) + "\nClicca: copia nome negli appunti + mostra testo."
            ToolTip(row, tip_txt, delay_ms=650, timeout_ms=5000).attach_children()

        if scored:
            self._inspect_pick(scored[0], copy_name=False)

    def _toggle_sort_mode(self) -> None:
        self.sort_mode.set("COLOR_MANA" if self.sort_mode.get() == "MANA_COLOR" else "MANA_COLOR")
        self._persist_config_now()
        self.refresh_ui()

    def _card_sort_key(self, c: CardInfo) -> Tuple:
        if self.sort_mode.get() == "COLOR_MANA":
            return (c.is_land, card_color_rank(c), c.cmc, c.name_en)
        # Default MANA_COLOR: Mana value ALWAYS fixed (1->6), grouped by Color inside each mana cost (like MTGA!)
        return (c.is_land, c.cmc, card_color_rank(c), c.name_en)

    def _render_sort_bar(self) -> None:
        bar = tk.Frame(self.list_frame, bg="#121722", pady=3, padx=8)
        bar.pack(fill="x", padx=6, pady=(4, 2))
        tk.Label(bar, text="ORDINE:", bg="#121722", fg="#94a3b8", font=("Segoe UI", 7, "bold")).pack(side="left", padx=(0, 6))
        for label, mode, tip in (
            ("Mana → Colore", "MANA_COLOR", "Ordine fisso per costo di mana (1→6) e raggruppato per colore dentro ogni costo (identico a MTG Arena)."),
            ("Colore → Mana", "COLOR_MANA", "Raggruppa tutte le carte per colore (W→U→B→R→G→Gold→Incolore) e poi in ordine di costo di mana (1→6)."),
        ):
            active = (self.sort_mode.get() == mode)
            btn = tk.Button(
                bar, text=label,
                command=lambda m=mode: (self.sort_mode.set(m), self._persist_config_now(), self.refresh_ui()),
                bg="#2563eb" if active else "#1e2333",
                fg="#ffffff" if active else "#94a3b8",
                activebackground="#3b82f6", activeforeground="#ffffff",
                font=("Segoe UI", 7, "bold"), bd=0, padx=7, pady=2, cursor="hand2"
            )
            btn.pack(side="left", padx=2)
            ToolTip(btn, tip)

    def _render_pool(self) -> None:
        self._clear_list()
        self._hide_signals_bar()
        picked = self.watcher.draft_picked
        pool = self.scorer.analyze_pool(picked, locked_colors=self.locked_colors or None)
        test_prefix = "🧪 [TEST] " if self.watcher.is_test_mode else ""
        self.lbl_headline.config(text=f"{test_prefix}📦 Pool Draftato — {len(picked)} carte")
        cols_str = "".join(pool["top_colors"]) if pool["top_colors"] else "Aperto"
        arch = f" · {pool['archetype']}" if pool["archetype"] else ""
        self.lbl_strategy.config(text=f"🧭 {cols_str}{arch} · Giocabili in colore: {pool['playables']}/23")
        self.lbl_sub.config(text=f"Creature: {pool['creatures']}/{pool['target_creatures']} | Non-creature: {pool['noncreatures']} | Rimozioni: {pool['removal']} | Fixing: {pool['fixing']}")

        if not picked:
            tk.Label(self.list_frame, text="Nessuna carta piccata finora.", bg="#0f1117", fg="#64748b", font=("Segoe UI", 9), pady=20).pack()
            return

        self._render_sort_bar()
        cards = [self.db.get(g) for g in picked]
        cards.sort(key=self._card_sort_key)
        counts: Dict[int, int] = {}
        ordered: List[CardInfo] = []
        for c in cards:
            if c.grp_id not in counts:
                ordered.append(c)
            counts[c.grp_id] = counts.get(c.grp_id, 0) + 1

        for c in ordered:
            row = tk.Frame(self.list_frame, bg="#151823", pady=3, padx=8)
            row.pack(fill="x", padx=6, pady=1)
            ck = c.color_key
            tk.Label(row, text=f"{counts[c.grp_id]}x", bg="#151823", fg="#f5c542", font=("Segoe UI", 8, "bold"), width=3).pack(side="left")
            tk.Label(row, text=c.color_str[:2], bg=MANA_BG[ck], fg=MANA_FG[ck], font=("Segoe UI", 7, "bold"), width=3).pack(side="left", padx=(0, 6))
            tk.Label(row, text=self._card_display_name(c), bg="#151823", fg="#e2e8f0", font=("Segoe UI", 9)).pack(side="left")
            tk.Label(row, text=c.mana_cost, bg="#151823", fg="#94a3b8", font=("Segoe UI", 8)).pack(side="right")
            self._bind_card_row(row, c)

    def _render_deck(self) -> None:
        self._clear_list()
        self._hide_signals_bar()
        picked = self.watcher.draft_picked
        if not picked:
            self.lbl_headline.config(text=f"🃏 {APP_NAME} Auto-Deckbuilder (40 carte)")
            self.lbl_strategy.config(text="Appena picchi carte nel draft, qui vedrai la lista ottimale da 40 carte + terre base!")
            self.lbl_sub.config(text="")
            return

        deck = self.scorer.build_40_card_deck(picked, locked_colors=self.locked_colors or None, omni=self.omni_mode.get())
        main = deck["main"]
        side = deck["side"]
        basics = deck["basics"]
        total_cards = len(main) + sum(basics.values())
        self.lbl_headline.config(text=f"🃏 Mazzo Consigliato ({total_cards} carte) — {''.join(deck['top_colors'])}")
        self.lbl_strategy.config(text=f"Archetipo: {deck['archetype'] or 'Midrange'} | Terre base: " + (", ".join(f"{cnt}× {BASIC_LAND_NAME[col]}" for col, cnt in basics.items()) or "0"))
        cr_n = deck.get("creatures", sum(1 for c in main if c.is_creature))
        sp_n = deck.get("noncreatures", sum(1 for c in main if not c.is_creature and not c.is_land))
        self.lbl_sub.config(text=f"Main: {cr_n} Creature · {sp_n} Magie + {sum(basics.values())} terre base | Tagli (Side): {len(side)}")

        self._render_sort_bar()

        def sec(title, fg):
            tk.Label(self.list_frame, text=title, bg="#181c29", fg=fg, font=("Segoe UI", 8, "bold"), anchor="w", padx=8, pady=3).pack(fill="x", pady=(6, 2))

        def group_sorted(card_list: List[CardInfo]) -> List[Tuple[CardInfo, int]]:
            sorted_c = sorted(card_list, key=self._card_sort_key)
            cnts: Dict[int, int] = {}
            out: List[CardInfo] = []
            for c in sorted_c:
                if c.grp_id not in cnts:
                    out.append(c)
                cnts[c.grp_id] = cnts.get(c.grp_id, 0) + 1
            return [(c, cnts[c.grp_id]) for c in out]

        sec(f"✅ MAINDECK ({len(main)})", "#34d399")
        for c, cnt in group_sorted(main):
            r = tk.Frame(self.list_frame, bg="#151823", pady=2, padx=8)
            r.pack(fill="x", padx=6, pady=1)
            ck = c.color_key
            tk.Label(r, text=f"{cnt}x", bg="#151823", fg="#f5c542" if cnt > 1 else "#64748b", font=("Segoe UI", 8, "bold"), width=3).pack(side="left")
            tk.Label(r, text=c.color_str[:2], bg=MANA_BG[ck], fg=MANA_FG[ck], font=("Segoe UI", 7, "bold"), width=3).pack(side="left", padx=(0, 6))
            tk.Label(r, text=self._card_display_name(c), bg="#151823", fg="#e2e8f0", font=("Segoe UI", 8)).pack(side="left")
            tk.Label(r, text=c.mana_cost, bg="#151823", fg="#94a3b8", font=("Segoe UI", 8)).pack(side="right")
            self._bind_card_row(r, c)

        if basics:
            sec(f"🌍 TERRE BASE ({sum(basics.values())})", "#fbbf24")
            for col, cnt in basics.items():
                r = tk.Frame(self.list_frame, bg="#151823", pady=2, padx=8)
                r.pack(fill="x", padx=6, pady=1)
                tk.Label(r, text=f"{cnt}x", bg="#151823", fg="#f5c542", font=("Segoe UI", 8, "bold"), width=3).pack(side="left")
                tk.Label(r, text=col, bg=MANA_BG[col], fg=MANA_FG[col], font=("Segoe UI", 7, "bold"), width=3).pack(side="left", padx=(0, 6))
                tk.Label(r, text=f"{BASIC_LAND_NAME[col]} ({COLOR_ITALIAN[col]})", bg="#151823", fg="#e2e8f0", font=("Segoe UI", 8)).pack(side="left")

        if side:
            sec(f"✂️ TAGLI / SIDEBOARD ({len(side)})", "#94a3b8")
            for c, cnt in group_sorted(side):
                r = tk.Frame(self.list_frame, bg="#12151f", pady=2, padx=8)
                r.pack(fill="x", padx=6, pady=1)
                ck = c.color_key
                tk.Label(r, text=f"{cnt}x", bg="#12151f", fg="#64748b", font=("Segoe UI", 8, "bold"), width=3).pack(side="left")
                tk.Label(r, text=c.color_str[:2], bg=MANA_BG[ck], fg=MANA_FG[ck], font=("Segoe UI", 7, "bold"), width=3).pack(side="left", padx=(0, 6))
                tk.Label(r, text=self._card_display_name(c), bg="#12151f", fg="#64748b", font=("Segoe UI", 8)).pack(side="left")
                tk.Label(r, text=c.mana_cost, bg="#12151f", fg="#475569", font=("Segoe UI", 8)).pack(side="right")
                self._bind_card_row(r, c)

    def _render_match(self) -> None:
        self._clear_list()
        self._hide_signals_bar()
        w = self.watcher
        if not w.match_active or not w.players:
            mtga_txt = "MTGA aperto" if is_mtga_running() else "MTGA chiuso"
            self.lbl_headline.config(text=f"⚔️ Nessuna partita in corso ({mtga_txt})")
            self.lbl_strategy.config(text="Deck Tracker pronto: appena inizia una partita mostra il tuo grimorio rimasto e le % di pescata.")
            self.lbl_sub.config(text="I log vecchi vengono puliti in automatico a fine partita.")
            return

        my_seat = w.my_seat
        opp_seat = 2 if my_seat == 1 else (1 if my_seat == 2 else None)
        my_name = w.players.get(my_seat, "Tu") if my_seat else "Tu"
        opp_name = w.players.get(opp_seat, "Avversario") if opp_seat else "Avversario"
        my_life = w.player_life.get(my_seat, "?") if my_seat else "?"
        opp_life = w.player_life.get(opp_seat, "?") if opp_seat else "?"
        turn_n = w.turn_info.get("turnNumber", "?")
        phase = str(w.turn_info.get("phase", "")).replace("Phase_", "")
        active_sid = w.turn_info.get("activePlayer")
        whose = "TUO TURNO" if active_sid == my_seat else ("TURNO OPP" if active_sid else "")

        self.lbl_headline.config(text=f"⚔️ {my_name} ({my_life}♥) vs {opp_name} ({opp_life}♥)")
        deck_tag = f" · {w.my_deck_name}" if w.my_deck_name else ""
        self.lbl_strategy.config(text=f"Turno {turn_n} · {phase} · {whose}{deck_tag}")

        # Remaining Deck + Live Next-Draw Probabilities
        rem_deck, rem_total = w.get_remaining_deck()
        lands_left = 0
        crea_left = 0
        rem_left = 0
        other_left = 0
        for gid, cnt in rem_deck.items():
            card = self.db.get(gid)
            if card.is_land:
                lands_left += cnt
            elif card.is_creature:
                crea_left += cnt
            else:
                other_left += cnt
            if self.scorer.is_removal(card):
                rem_left += cnt

        if rem_total > 0:
            p_land = lands_left / rem_total * 100.0
            p_crea = crea_left / rem_total * 100.0
            p_rem = rem_left / rem_total * 100.0
            self.lbl_sub.config(
                text=f"🎲 Prossima pescata ({rem_total} carte): Terra {p_land:.0f}% ({lands_left}) · Creatura {p_crea:.0f}% ({crea_left}) · Rimozione {p_rem:.0f}% ({rem_left})"
            )
        else:
            self.lbl_sub.config(text=f"Evento: {w.match_event or 'Match'}")

        my_hand: List[CardInfo] = []
        my_bf: List[Tuple[CardInfo, bool, str]] = []
        opp_bf: List[Tuple[CardInfo, bool, str]] = []
        lib_count = 0

        for z in w.zones.values():
            zt = z.get("type", "")
            owner = z.get("ownerSeatId")
            ids = z.get("objectInstanceIds", [])
            if zt == "ZoneType_Library" and owner == my_seat:
                lib_count = len(ids)
            elif zt == "ZoneType_Hand" and owner == my_seat:
                for oid in ids:
                    obj = w.objects.get(oid)
                    if obj and obj.get("grpId"):
                        my_hand.append(self.db.get(int(obj["grpId"])))
            elif zt == "ZoneType_Battlefield":
                for oid in ids:
                    obj = w.objects.get(oid)
                    if not obj or not obj.get("grpId"):
                        continue
                    c = self.db.get(int(obj["grpId"]))
                    tapped = bool(obj.get("isTapped"))
                    p_val = int(obj["power"].get("value", 0)) if "power" in obj else 0
                    th_val = int(obj["toughness"].get("value", 0)) if "toughness" in obj else 0
                    pt = f"{p_val}/{th_val}" if ("power" in obj and "toughness" in obj) else ""
                    if obj.get("controllerSeatId") == my_seat:
                        my_bf.append((c, tapped, pt))
                    else:
                        opp_bf.append((c, tapped, pt))

        # 🎓 Compact Live Match Professor Banner (click to open full 6-module 🎓PROF dashboard!)
        if self.show_prof.get():
            ana = self.professor.analyze(w, my_hand, rem_deck, rem_total or lib_count)
            prof_box = tk.Frame(
                self.list_frame, bg="#151b29", highlightbackground=ana["accent"],
                highlightthickness=1, pady=5, padx=8
            )
            prof_box.pack(fill="x", padx=6, pady=(5, 3))
            hdr = tk.Frame(prof_box, bg="#151b29")
            hdr.pack(fill="x")
            tk.Label(
                hdr, text=ana["headline"], bg="#151b29", fg=ana["accent"],
                font=("Segoe UI", 8, "bold"), anchor="w"
            ).pack(side="left")
            btn_full = tk.Button(
                hdr, text="Dettagli 🎓", command=lambda: (self.view_mode.set("PROF"), self._on_view_change()),
                bg="#262f45", fg="#fbbf24", activebackground="#334155", activeforeground="#ffffff",
                font=("Segoe UI", 7, "bold"), bd=0, padx=6, pady=1, cursor="hand2"
            )
            btn_full.pack(side="right")
            ToolTip(btn_full, "Apri la dashboard completa del Professore: simulatore attacchi/blocchi, combo live, radar avversario e outs!")
            for t_line in ana["summary_tips"]:
                tk.Label(
                    prof_box, text=f"• {t_line}", bg="#151b29", fg="#e2e8f0",
                    font=("Segoe UI", 8), anchor="w", justify="left", wraplength=410
                ).pack(fill="x", pady=(1, 0))

        def section(title: str, fg: str = "#93c5fd"):
            tk.Label(self.list_frame, text=title, bg="#181c29", fg=fg, font=("Segoe UI", 8, "bold"), anchor="w", padx=8, pady=3).pack(fill="x", pady=(6, 2))

        def card_row(c: CardInfo, suffix: str = "", prefix: str = ""):
            r = tk.Frame(self.list_frame, bg="#151823", pady=2, padx=8)
            r.pack(fill="x", padx=6, pady=1)
            if prefix:
                tk.Label(r, text=prefix, bg="#151823", fg="#f5c542", font=("Segoe UI", 8, "bold"), width=3).pack(side="left")
            ck = c.color_key
            tk.Label(r, text=c.color_str[:2], bg=MANA_BG[ck], fg=MANA_FG[ck], font=("Segoe UI", 7, "bold"), width=3).pack(side="left", padx=(0, 6))
            tk.Label(r, text=self._card_display_name(c), bg="#151823", fg="#e2e8f0", font=("Segoe UI", 8)).pack(side="left")
            tk.Label(r, text=suffix or c.mana_cost, bg="#151823", fg="#94a3b8", font=("Segoe UI", 8)).pack(side="right")
            self._bind_card_row(r, c)

        def group_bf(items: List[Tuple[CardInfo, bool, str]]) -> List[Tuple[CardInfo, int, int, str]]:
            grouped: Dict[Tuple[str, str], List[Any]] = {}
            for c, tap, pt in items:
                key = (c.name_en, pt)
                if key not in grouped:
                    grouped[key] = [c, 0, 0, pt]
                grouped[key][1] += 1
                if tap:
                    grouped[key][2] += 1
            return [(v[0], v[1], v[2], v[3]) for v in grouped.values()]

        # Visual Draw Probability Pill Strip right at top of Match tab
        if rem_total > 0:
            prob_bar = tk.Frame(self.list_frame, bg="#121722", pady=4, padx=6)
            prob_bar.pack(fill="x", padx=6, pady=(5, 2))
            for label, cnt, fg_col, tip in (
                (f"🌍 Terra {lands_left/rem_total*100:.0f}%", lands_left, "#fbbf24", f"{lands_left} terre rimaste su {rem_total} carte nel grimorio."),
                (f"⚔️ Cr {crea_left/rem_total*100:.0f}%", crea_left, "#34d399", f"{crea_left} creature rimaste su {rem_total} carte nel grimorio."),
                (f"🎯 Rim {rem_left/rem_total*100:.0f}%", rem_left, "#f87171", f"{rem_left} rimozioni rimaste su {rem_total} carte nel grimorio."),
                (f"✨ Altro {other_left/rem_total*100:.0f}%", other_left, "#93c5fd", f"{other_left} magie non-creatura rimaste nel grimorio."),
            ):
                pill = tk.Label(prob_bar, text=label, bg="#1b2233", fg=fg_col, font=("Segoe UI", 7, "bold"), padx=6, pady=2)
                pill.pack(side="left", padx=2)
                ToolTip(pill, tip)

        section(f"✋ TUA MANO ({len(my_hand)}) — Grimorio: {lib_count or rem_total}", "#34d399")
        for c in my_hand:
            card_row(c)

        if rem_deck:
            section(f"📚 GRIMORIO RIMASTO ({rem_total} carte · % prossima pescata)", "#38bdf8")
            rem_items = [(self.db.get(gid), cnt) for gid, cnt in rem_deck.items()]
            rem_items.sort(key=lambda x: self._card_sort_key(x[0]))
            for c, cnt in rem_items:
                pct = cnt / rem_total * 100.0
                card_row(c, f"{pct:4.1f}%  {c.mana_cost}".strip(), prefix=f"{cnt}x")

        section(f"🛡️ TUO CAMPO ({len(my_bf)})", "#60a5fa")
        for c, cnt, tap_cnt, pt in group_bf(my_bf):
            tap_str = f" [{tap_cnt} TAP]" if tap_cnt else ""
            card_row(c, f"{pt}{tap_str}".strip() or c.mana_cost, prefix=f"{cnt}x" if cnt > 1 else "")

        section(f"💀 CAMPO AVVERSARIO ({len(opp_bf)})", "#f87171")
        for c, cnt, tap_cnt, pt in group_bf(opp_bf):
            tap_str = f" [{tap_cnt} TAP]" if tap_cnt else ""
            card_row(c, f"{pt}{tap_str}".strip() or c.mana_cost, prefix=f"{cnt}x" if cnt > 1 else "")

        section(f"👁️ CARTE AVVERSARIO VISTE ({sum(w.opp_seen_grpids.values())})", "#fbbf24")
        for gid, cnt in sorted(w.opp_seen_grpids.items(), key=lambda kv: kv[1], reverse=True):
            c = self.db.get(gid)
            card_row(c, f"{cnt}x  {c.mana_cost}")

    def _render_professor(self) -> None:
        """Full 6-module hyper-detailed live tactical coach dashboard."""
        self._clear_list()
        self._hide_signals_bar()
        w = self.watcher
        if not w.match_active or not w.players:
            mtga_txt = "MTGA aperto" if is_mtga_running() else "MTGA chiuso"
            self.lbl_headline.config(text=f"🎓 Professore in attesa di un Match ({mtga_txt})")
            self.lbl_strategy.config(text="Appena inizi una partita si attivano tutti e 6 i moduli tattici live (<3ms):")
            self.lbl_sub.config(text="Mulligan · Simulatore Attacchi/Blocchi · Combo Live · Radar Trick Opp · Outs Nominali · Clock")
            return

        my_seat = w.my_seat
        opp_seat = 2 if my_seat == 1 else (1 if my_seat == 2 else None)
        my_name = w.players.get(my_seat, "Tu") if my_seat else "Tu"
        opp_name = w.players.get(opp_seat, "Avversario") if opp_seat else "Avversario"
        my_life = w.player_life.get(my_seat, "?") if my_seat else "?"
        opp_life = w.player_life.get(opp_seat, "?") if opp_seat else "?"
        turn_n = w.turn_info.get("turnNumber", "?")
        phase = str(w.turn_info.get("phase", "")).replace("Phase_", "")
        whose = "TUO TURNO" if w.turn_info.get("activePlayer") == my_seat else "TURNO OPP"

        my_hand: List[CardInfo] = []
        lib_count = 0
        for z in w.zones.values():
            zt = z.get("type", "")
            owner = z.get("ownerSeatId")
            ids = z.get("objectInstanceIds", [])
            if zt == "ZoneType_Library" and owner == my_seat:
                lib_count = len(ids)
            elif zt == "ZoneType_Hand" and owner == my_seat:
                for oid in ids:
                    obj = w.objects.get(oid)
                    if obj and obj.get("grpId"):
                        my_hand.append(self.db.get(int(obj["grpId"])))

        rem_deck, rem_total = w.get_remaining_deck()
        ana = self.professor.analyze(w, my_hand, rem_deck, rem_total or lib_count)

        self.lbl_headline.config(text=f"{ana['headline']}  ({my_life}♥ vs {opp_life}♥)")
        self.lbl_strategy.config(text=ana["clock_line"])
        self.lbl_sub.config(text=f"Turno {turn_n} · {phase} · {whose} · {my_name} vs {opp_name}")

        def module_box(title: str, border_col: str, lines: List[Tuple[str, str]]):
            if not lines:
                return
            box = tk.Frame(
                self.list_frame, bg="#141926", highlightbackground=border_col,
                highlightthickness=1, pady=5, padx=8
            )
            box.pack(fill="x", padx=6, pady=4)
            tk.Label(
                box, text=title, bg="#141926", fg=border_col,
                font=("Segoe UI", 8, "bold"), anchor="w"
            ).pack(fill="x", pady=(0, 3))
            for icon, txt in lines:
                row = tk.Frame(box, bg="#141926")
                row.pack(fill="x", pady=1)
                if icon:
                    tk.Label(row, text=icon, bg="#141926", fg="#f8fafc", font=("Segoe UI", 8), width=2, anchor="nw").pack(side="left")
                tk.Label(
                    row, text=txt, bg="#141926", fg="#e2e8f0",
                    font=("Segoe UI", 8), anchor="w", justify="left", wraplength=395
                ).pack(side="left", fill="x", expand=True)

        # 1) Combat Simulator (Attacks or Blocks card-by-card)
        module_box(ana["combat_title"], ana["accent"], ana["combat_lines"])

        # 2) Live Combos & Board Synergies
        if ana["combo_lines"]:
            module_box("🔥 COMBO & SINERGIE ATTIVE ADESSO", "#f5c542", [("", t) for t in ana["combo_lines"]])

        # 3) Play Sequence (Step-by-step turn plan)
        if ana["sequence_lines"]:
            module_box("🎯 PIANO DEL TURNO (SEQUENZA OTTIMALE)", "#34d399", [("▸", t) for t in ana["sequence_lines"]])

        # 4) Opponent Instant/Flash Radar
        if ana["radar_lines"]:
            r_col = "#34d399" if "✅" in ana["radar_title"] else "#f87171"
            module_box(ana["radar_title"], r_col, [("•", t) for t in ana["radar_lines"]])

        # 5) Named Deck Outs & Mill Race
        if ana["outs_lines"]:
            module_box("🧮 OUTS RIMASTI NEL GRIMORIO (PER NOME)", "#38bdf8", [("", t) for t in ana["outs_lines"]])

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    try:
        auto_mode = "--auto" in sys.argv
        if not acquire_single_instance_mutex():
            sys.exit(0)
        app = EzPickApp(auto_watch_arena=auto_mode)
        app.run()
    except Exception:
        try:
            err_path = os.path.join(DATA_DIR, "ez_pick_error.log")
            with open(err_path, "a", encoding="utf-8") as f:
                f.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
