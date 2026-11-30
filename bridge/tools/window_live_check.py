"""fnv_window border / borderless / hotkey live check: the real tool against the running game, in-process.

    .venv/Scripts/python.exe tools/window_live_check.py --project projects/<file>.json [--monitor 2]

Run it in the app's Terminal panel (MO2 launches fail from a sandboxed shell), with no MCP client using the game's
pipe at the same time (the companion pipe has one instance). It launches the game (coc:GoodspringsSource) when none
runs. The dev profile must run windowed (bFull Screen=0). --monitor 2 moves the window to the second monitor first.

Checks:
  1. border: the title bar is on (WS_CAPTION in the window style), the module is loaded, the hotkey is ctrl+f11.
  2. The game window becoming active again does not move it to the screen origin (the module drops that move).
  3. A real Ctrl+F11 keypress (SendInput, the game in front) frees the mouse; a second one captures it again.
  4. action=hotkey: shift+f10 and off are set and read back; an unknown key is BAD_HOTKEY.
  5. borderless: the game's own style is back. Unloading the module keeps it and the game still answers.
Exit code 0 only when every check passed. A JSON summary is written to state/fnv/window-live-check."""
import argparse
import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE))
sys.path.insert(0, str(BRIDGE / 'tests'))

user32 = ctypes.WinDLL('user32', use_last_error=True)
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetForegroundWindow.restype = wintypes.HWND
WS_CAPTION = 0x00C00000
GWL_STYLE = -16
VK_CONTROL, VK_SHIFT, VK_MENU, VK_F11 = 0x11, 0x10, 0x12, 0x7A
KEYEVENTF_KEYUP = 2
MODULE = 'fnvmcp_window'


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [('ki', KEYBDINPUT), ('pad', ctypes.c_byte * 32)]
    _anonymous_ = ('u',)
    _fields_ = [('type', wintypes.DWORD), ('u', _U)]


def key(vk, up=False):
    inp = INPUT(type=1)
    inp.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), KEYEVENTF_KEYUP if up else 0, 0, 0)
    return inp


def send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def press_ctrl_f11():
    """Ctrl down, F11 down, held over several frames, then both up."""
    sent = send(key(VK_CONTROL), key(VK_F11))
    time.sleep(0.25)
    sent += send(key(VK_F11, True), key(VK_CONTROL, True))
    return sent


def game_hwnd():
    from fnv_mcp.fnv_game import game_processes
    pids = {pid for pid, _ in game_processes()}
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value in pids and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):
            found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else None


def rect(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def style(hwnd):
    return user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF


def to_front(hwnd):
    """Bring the game in front: a tap of Alt lets a background process set the foreground window."""
    for _ in range(5):
        send(key(VK_MENU), key(VK_MENU, True))
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.4)
        if user32.GetForegroundWindow() == hwnd:
            return True
    return False


def away_from(hwnd):
    """Make some other top-level window the foreground one (the shell's tray), so the game loses focus."""
    other = user32.FindWindowW('Shell_TrayWnd', None)
    if other:
        send(key(VK_MENU), key(VK_MENU, True))
        user32.SetForegroundWindow(other)
        time.sleep(0.5)
    return user32.GetForegroundWindow() != hwnd


def clip_is_free():
    r = wintypes.RECT()
    user32.GetClipCursor(ctypes.byref(r))
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    return [r.left, r.top, r.right, r.bottom] == [vx, vy, vx + vw, vy + vh]


class Check:
    def __init__(self, session):
        self.s = session
        self.results = []

    def call(self, tool, args=None, timeout=600):
        r = self.s.call(tool, args or {}, timeout)
        r.pop('_size', None)
        return r

    def ok(self, tool, args=None, timeout=600):
        r = self.call(tool, args, timeout)
        if not r.get('ok'):
            raise RuntimeError('%s %s failed: %s' % (tool, json.dumps(args)[:200], json.dumps(r.get('error'))[:600]))
        return r.get('data') or {}

    def record(self, name, passed, **info):
        self.results.append(dict(name=name, passed=bool(passed), **info))
        print('%s  %s  %s' % ('PASS' if passed else 'FAIL', name, json.dumps(info, default=str)[:500]), flush=True)

    def native(self, export):
        d = self.ok('fnv_native', {'action': 'call', 'name': MODULE, 'export': export, 'args': []})
        return d.get('value')

    def module_state(self):
        return (self.ok('fnv_window', {'action': 'status'}).get('state') or {}).get('windowModule')


def ensure_game(c, start, monitor):
    from fnv_mcp.fnv_game import game_processes
    if not game_processes():
        print('launching the game (%s)' % start, flush=True)
        ln = c.call('fnv_game', {'action': 'launch', 'start': start}, timeout=900)
        if not ln.get('ok'):
            raise RuntimeError('launch failed: %s' % json.dumps(ln.get('error'))[:600])
    st = c.ok('fnv_status')
    hwnd = None
    for _ in range(60):
        hwnd = game_hwnd()
        if hwnd:
            break
        time.sleep(1)
    if not hwnd:
        raise RuntimeError('no game window')
    if monitor == 2:
        # the second monitor of the dev PC: portrait 1440x2560 at (-1440, -632); centre the window on it
        r = rect(hwnd)
        w, h = r[2] - r[0], r[3] - r[1]
        user32.SetWindowPos(hwnd, 0, -1440 + (1440 - w) // 2, -632 + (2560 - h) // 2, 0, 0, 0x1 | 0x4 | 0x10)
    c.call('fnv_window', {'action': 'unpause'})
    return hwnd, st


def run(c, hwnd):
    before = c.module_state()
    if before and before.get('mouseFreedByHotkey'):     # left free by an earlier run
        c.ok('fnv_native', {'action': 'call', 'name': MODULE, 'export': 'fnvmcp_window_mouse', 'args': [0]})
    if before and before.get('titleBar'):       # left on by an earlier run
        c.ok('fnv_window', {'action': 'borderless'})
    own_style = style(hwnd)
    c.record('status before', True, windowModule=before, style='0x%08X' % own_style)

    # 1. border
    d = c.ok('fnv_window', {'action': 'border'})
    win = d.get('window') or {}
    now = style(hwnd)
    c.record('border: title bar on', win.get('titleBar') and (now & WS_CAPTION) == WS_CAPTION
             and win.get('hotkey') == 'ctrl+f11', window=win, style='0x%08X' % now, module=d.get('module'))
    c.call('fnv_window', {'action': 'unpause'})

    # 2. activation keeps the window where it is
    if away_from(hwnd):
        where = rect(hwnd)
        kept_before = c.native('fnvmcp_window_kept')
        front = to_front(hwnd)
        time.sleep(1.0)
        after = rect(hwnd)
        kept = c.native('fnvmcp_window_kept')
        c.record('activation does not move the window', front and after == where,
                 before=where, after=after, keptMoves=[kept_before, kept])
    else:
        c.record('activation does not move the window', False, error='could not move the focus away from the game')
    c.call('fnv_window', {'action': 'unpause'})

    # 3. the Ctrl+F11 keypress
    presses0 = c.native('fnvmcp_window_presses')
    if not to_front(hwnd):
        c.record('Ctrl+F11 frees the mouse', False, error='the game window is not in front')
        c.record('Ctrl+F11 again captures it', False, error='the game window is not in front')
    else:
        sent = press_ctrl_f11()
        time.sleep(1.0)
        presses1 = c.native('fnvmcp_window_presses')
        st1 = c.module_state()
        free1 = clip_is_free()
        c.record('Ctrl+F11 frees the mouse', presses1 == presses0 + 1 and st1.get('mouseFreedByHotkey') and free1,
                 sent=sent, presses=[presses0, presses1], state=st1, cursorUnclipped=free1)
        to_front(hwnd)
        press_ctrl_f11()
        time.sleep(1.0)
        presses2 = c.native('fnvmcp_window_presses')
        st2 = c.module_state()
        c.record('Ctrl+F11 again captures it', presses2 == presses1 + 1 and not st2.get('mouseFreedByHotkey'),
                 presses=[presses1, presses2], state=st2)
    c.call('fnv_window', {'action': 'unpause'})

    # 4. setting the key
    got = []
    for text, want in (('shift+f10', 'shift+f10'), ('off', 'off'), ('ctrl+f11', 'ctrl+f11')):
        w = c.ok('fnv_window', {'action': 'hotkey', 'hotkey': text}).get('window') or {}
        got.append((text, w.get('hotkey')))
    bad = c.call('fnv_window', {'action': 'hotkey', 'hotkey': 'hyper+x'})
    c.record('hotkey set and read back', all(a == b for a, b in got)
             and (bad.get('error') or {}).get('code') == 'BAD_HOTKEY', got=got, bad=bad.get('error'))

    # 5. borderless, then unload
    d = c.ok('fnv_window', {'action': 'borderless'})
    now = style(hwnd)
    c.record('borderless: the game\'s own style', not (d.get('window') or {}).get('titleBar') and now == own_style,
             style='0x%08X' % now, own='0x%08X' % own_style)
    c.ok('fnv_native', {'action': 'unload', 'name': MODULE})
    after = c.module_state()
    alive = c.ok('fnv_status')
    c.record('unload: style kept, game answers', after is None and style(hwnd) == own_style and bool(alive),
             windowModule=after, style='0x%08X' % style(hwnd))
    c.call('fnv_window', {'action': 'unpause'})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--project', required=True)
    ap.add_argument('--start', default='coc:GoodspringsSource')
    ap.add_argument('--monitor', type=int, default=1)
    a = ap.parse_args()
    from fnv_mcp import fnv_link
    from fnv_mcp.config import Project
    from fnv_mcp.fnv_game import game_processes
    if game_processes():
        probe = fnv_link.EngineLink(getattr(Project.load(a.project).fnv, 'engine_pipe', None))
        try:
            probe.connect(wait=60)
        except fnv_link.LinkError as e:
            print("cannot attach to the game's pipe (%s): stop the other client, then run again" % e)
            return 2
        finally:
            probe.close()
    from live.base import Session
    session = Session(a.project, engine_control='full')
    out = Path(session.project.state_dir) / 'fnv' / 'window-live-check'
    out.mkdir(parents=True, exist_ok=True)
    c = Check(session)
    try:
        hwnd, _ = ensure_game(c, a.start, a.monitor)
        run(c, hwnd)
    except Exception as e:  # noqa: BLE001 - a crash in the run is a failed check
        c.record('run', False, error=str(e)[:800])
    finally:
        try:
            if ((c.call('fnv_window', {'action': 'status'}).get('data') or {}).get('state') or {}).get('windowModule'):
                c.call('fnv_window', {'action': 'borderless'})
        except Exception:  # noqa: BLE001 - no game, nothing to undo
            pass
    (out / 'summary.json').write_text(json.dumps(c.results, indent=1, default=str), encoding='utf-8')
    failed = [r['name'] for r in c.results if not r['passed']]
    print('\nwindow live check: %d passed, %d failed%s' % (len(c.results) - len(failed), len(failed),
                                                          (': ' + '; '.join(failed)) if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
