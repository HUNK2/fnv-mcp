/* fnv_window action=border / borderless / hotkey (2026-11-28): a title bar on the windowed game, and a key that frees
 * or recaptures the mouse without alt-tab.
 *
 * Research from the decomp (fnv_decomp):
 *  - WinMain creates the window with style 0x10000000 (WS_VISIBLE alone, so an overlapped window with a plain
 *    caption and no system menu or buttons; src/fallout/misc/main.cpp, the CreateWindowExA call). Seen live
 *    2026-11-28 in the windowed Dev profile: style 0x14C00000. OSGlobals is at 0x011DEA0C, window handle at +0x08.
 *  - Each time the game window becomes active or inactive in windowed mode, the main loop reads the current style,
 *    calls AdjustWindowRectEx on {0, 0, width, height} and calls SetWindowPos at that rect. That moves the window to
 *    the screen origin, and with a border the title bar would end up above the screen.
 *    border mode therefore drops that one move: in WM_WINDOWPOSCHANGING, a position equal to the AdjustWindowRectEx
 *    origin gets SWP_NOMOVE.
 *  - The window procedure (0x0086A0A0) passes WM_NCHITTEST and WM_SYSCOMMAND to DefWindowProc and shows the cursor
 *    outside the client area, so the title bar drags and its buttons work.
 *  - Mouse: OSInputGlobals 0x011F35CC, IDirectInputDevice8* at +0x30 (vtable Acquire 7, Unacquire 8,
 *    SetCooperativeLevel 13), as fnv_window release_mouse uses.
 *
 * The window procedure is subclassed (GWL_WNDPROC) and not hooked at its entry, because the nopause module hooks
 * that entry. Exit puts the procedure and the style back. */
#include <windows.h>
#include "fnvmcp_module.h"

#define OS_GLOBALS 0x011DEA0Cu
#define INPUT_GLOBALS 0x011F35CCu

typedef LONG(WINAPI *GetWindowLongA_t)(HWND, int);
typedef LONG(WINAPI *SetWindowLongA_t)(HWND, int, LONG);
typedef LRESULT(WINAPI *CallWindowProcA_t)(WNDPROC, HWND, UINT, WPARAM, LPARAM);
typedef BOOL(WINAPI *AdjustWindowRectEx_t)(LPRECT, DWORD, BOOL, DWORD);
typedef BOOL(WINAPI *SetWindowPos_t)(HWND, HWND, int, int, int, int, UINT);
typedef BOOL(WINAPI *GetClientRect_t)(HWND, LPRECT);
typedef BOOL(WINAPI *ClientToScreen_t)(HWND, LPPOINT);
typedef BOOL(WINAPI *ClipCursor_t)(const RECT *);
typedef int(WINAPI *ShowCursor_t)(BOOL);
typedef SHORT(WINAPI *GetAsyncKeyState_t)(int);
typedef HWND(WINAPI *GetForegroundWindow_t)(void);

static struct {
    GetWindowLongA_t GetWindowLongA;
    SetWindowLongA_t SetWindowLongA;
    CallWindowProcA_t CallWindowProcA;
    AdjustWindowRectEx_t AdjustWindowRectEx;
    SetWindowPos_t SetWindowPos;
    GetClientRect_t GetClientRect;
    ClientToScreen_t ClientToScreen;
    ClipCursor_t ClipCursor;
    ShowCursor_t ShowCursor;
    GetAsyncKeyState_t GetAsyncKeyState;
    GetForegroundWindow_t GetForegroundWindow;
} U;

static const FnvmcpApi *A;
static HWND g_hwnd;
static WNDPROC g_orig_proc;
static LONG g_orig_style;
static int g_border;        /* 1 while the title bar is on */
static int g_kept;          /* game moves to the screen origin that border mode dropped */
static int g_key = VK_F11;  /* 0 = no hotkey */
static int g_ctrl = 1, g_shift = 0, g_alt = 0;
static int g_was_down;
static int g_free;          /* 1 after the hotkey freed the mouse */
static int g_presses;

#define BORDER_BITS (WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX)

static int resolve(void) {
    HMODULE u = GetModuleHandleA("user32.dll");
    if (!u) return 0;
#define R(n) if (!(U.n = (n##_t)(void *)GetProcAddress(u, #n))) return 0
    R(GetWindowLongA); R(SetWindowLongA); R(CallWindowProcA); R(AdjustWindowRectEx); R(SetWindowPos);
    R(GetClientRect); R(ClientToScreen); R(ClipCursor); R(ShowCursor); R(GetAsyncKeyState); R(GetForegroundWindow);
#undef R
    return 1;
}

static HWND game_window(void) {
    uint32_t os = 0, hwnd = 0;
    if (!A->read(OS_GLOBALS, &os, 4) || !os) return 0;
    if (!A->read(os + 8, &hwnd, 4)) return 0;
    return (HWND)(uintptr_t)hwnd;
}

static LRESULT CALLBACK subclass_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_WINDOWPOSCHANGING && g_border && lp) {
        WINDOWPOS *pos = (WINDOWPOS *)lp;
        if (!(pos->flags & SWP_NOMOVE)) {
            RECT r = {0, 0, 0, 0};
            U.AdjustWindowRectEx(&r, (DWORD)U.GetWindowLongA(hwnd, GWL_STYLE), FALSE, 0);
            if (pos->x == r.left && pos->y == r.top) {   /* the main loop's focus-change move (see top) */
                pos->flags |= SWP_NOMOVE;
                g_kept++;
            }
        }
    }
    return U.CallWindowProcA(g_orig_proc, hwnd, msg, wp, lp);
}

/* Place the window so its client area stays where it is under the given style. */
static void restyle(LONG style) {
    RECT client, r;
    POINT origin = {0, 0};
    U.GetClientRect(g_hwnd, &client);
    U.ClientToScreen(g_hwnd, &origin);
    U.SetWindowLongA(g_hwnd, GWL_STYLE, style);
    r.left = origin.x; r.top = origin.y;
    r.right = origin.x + (client.right - client.left);
    r.bottom = origin.y + (client.bottom - client.top);
    U.AdjustWindowRectEx(&r, (DWORD)style, FALSE, 0);
    U.SetWindowPos(g_hwnd, 0, r.left, r.top, r.right - r.left, r.bottom - r.top,
                   SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW);
}

/* 1 = title bar on, 0 = back to the game's own style. Returns the window style now. */
FNVMCP_EXPORT int fnvmcp_window_border(int on) {
    if (!g_hwnd) return 0;
    if (on && !g_border) {
        LONG style = (g_orig_style & ~WS_POPUP) | WS_OVERLAPPED | BORDER_BITS;
        g_border = 1;
        restyle(style);
        A->log("window: title bar on (style 0x%08lX)", style);
    } else if (!on && g_border) {
        g_border = 0;
        restyle(g_orig_style);
        A->log("window: title bar off (style 0x%08lX)", g_orig_style);
    }
    return (int)U.GetWindowLongA(g_hwnd, GWL_STYLE);
}

/* Free (1) or recapture (0) the mouse: DirectInput non-exclusive + foreground, so the game reads the mouse only while
 * it is the active window, and the cursor is not clipped. Returns the SetCooperativeLevel HRESULT, or -1. */
static int set_mouse_free(int free_it) {
    uint32_t ig = 0, dev = 0, vt = 0, fn[3];
    if (!A->read(INPUT_GLOBALS, &ig, 4) || !ig || !A->read(ig + 0x30, &dev, 4) || !dev) return -1;
    if (!A->read(dev, &vt, 4) || !A->read(vt + 4 * 7, &fn[0], 4) || !A->read(vt + 4 * 8, &fn[1], 4) ||
        !A->read(vt + 4 * 13, &fn[2], 4))
        return -1;
    typedef HRESULT(WINAPI * Simple)(void *);
    typedef HRESULT(WINAPI * Coop)(void *, HWND, DWORD);
    ((Simple)(uintptr_t)fn[1])((void *)(uintptr_t)dev);
    HRESULT hr = ((Coop)(uintptr_t)fn[2])((void *)(uintptr_t)dev, g_hwnd,
                                         free_it ? (2u | 4u) /* NONEXCLUSIVE|FOREGROUND */ : (1u | 4u));
    ((Simple)(uintptr_t)fn[0])((void *)(uintptr_t)dev);
    if (free_it) {
        U.ClipCursor(NULL);
        while (U.ShowCursor(TRUE) < 0) {
        }
    }
    g_free = free_it;
    A->log("window: mouse %s (SetCooperativeLevel 0x%08lX)", free_it ? "freed" : "captured", (unsigned long)hr);
    return (int)hr;
}

FNVMCP_EXPORT int fnvmcp_window_mouse(int free_it) { return set_mouse_free(free_it); }

/* vk 0 turns the hotkey off. mods: 1 Ctrl, 2 Shift, 4 Alt. */
FNVMCP_EXPORT int fnvmcp_window_hotkey(int vk, int mods) {
    g_key = vk & 0xFF;
    g_ctrl = (mods & 1) != 0; g_shift = (mods & 2) != 0; g_alt = (mods & 4) != 0;
    g_was_down = 0;
    A->log("window: hotkey vk 0x%02X mods %d", g_key, mods & 7);
    return g_key;
}

/* Bits: 1 title bar on, 2 mouse freed by this module; then the hotkey (vk << 8, mods << 16). */
FNVMCP_EXPORT int fnvmcp_window_state(void) {
    return g_border | (g_free << 1) | (g_key << 8) | ((g_ctrl | g_shift << 1 | g_alt << 2) << 16);
}
FNVMCP_EXPORT int fnvmcp_window_presses(void) { return g_presses; }
FNVMCP_EXPORT int fnvmcp_window_kept(void) { return g_kept; }

static int down(int vk) { return (U.GetAsyncKeyState(vk) & 0x8000) != 0; }

static void on_frame(uint32_t frame, void *user) {
    (void)frame; (void)user;
    if (!g_key || U.GetForegroundWindow() != g_hwnd) { g_was_down = 0; return; }
    int now = down(g_key) && down(VK_CONTROL) == g_ctrl && down(VK_SHIFT) == g_shift && down(VK_MENU) == g_alt;
    if (now && !g_was_down) {
        g_presses++;
        set_mouse_free(!g_free);
    }
    g_was_down = now;
}

FNVMCP_EXPORT int fnvmcp_module_init(const FnvmcpApi *api) {
    A = api;
    if (!resolve()) { A->log("window: user32 functions not found"); return 1; }
    g_hwnd = game_window();
    if (!g_hwnd) { A->log("window: no game window (OSGlobals 0x011DEA0C +8)"); return 2; }
    g_orig_style = U.GetWindowLongA(g_hwnd, GWL_STYLE);
    g_orig_proc = (WNDPROC)(uintptr_t)U.SetWindowLongA(g_hwnd, GWL_WNDPROC, (LONG)(uintptr_t)subclass_proc);
    if (!g_orig_proc) { A->log("window: could not subclass the window procedure"); return 3; }
    if (A->on_frame(on_frame, 0) < 0) A->log("window: no frame callback, so no hotkey");
    A->log("window: loaded (style 0x%08lX, hotkey Ctrl+F11)", g_orig_style);
    return 0;
}

FNVMCP_EXPORT void fnvmcp_module_exit(void) {
    if (!g_hwnd) return;
    if (g_border) fnvmcp_window_border(0);
    if (g_free) set_mouse_free(0);
    if ((WNDPROC)(uintptr_t)U.GetWindowLongA(g_hwnd, GWL_WNDPROC) == subclass_proc)
        U.SetWindowLongA(g_hwnd, GWL_WNDPROC, (LONG)(uintptr_t)g_orig_proc);
    else
        A->log("window: another window procedure was put in after this one; not restoring (the game may crash "
               "if this DLL is unloaded)");
}
