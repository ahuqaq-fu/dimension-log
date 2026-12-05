"""基于 Win32 WH_KEYBOARD_LL 低级键盘钩子的全局热键监听（Win + 空格 / Alt + 空格）。"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Callable, Optional


WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012

VK_SPACE = 0x20
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_MENU = 0x12


if sys.platform == "win32":
    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class GlobalHotkeyListener:
    """在独立 Win32 消息循环线程中监听 Win+Space 或 Alt+Space 并拦截触发回调。"""

    def __init__(
        self,
        on_trigger: Callable[[], None],
        mode: str = "win_space",
    ) -> None:
        self.on_trigger = on_trigger
        self.mode = mode if mode in ("win_space", "alt_space") else "win_space"
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._running = False
        self._hook_handle = None
        self._hook_proc_ref = None
        self._lock = threading.Lock()
        self._ready_event = threading.Event()
        self._last_trigger_ts = 0.0
        self._win_down = False
        self._alt_down = False

    def set_mode(self, mode: str) -> None:
        if mode in ("win_space", "alt_space"):
            self.mode = mode

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._running:
                return True
            self._running = True
            self._ready_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="DimensionLog-HotkeyHook",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        with self._lock:
            self._running = False
            thread = self._thread
        # 等待钩子线程完成 thread_id 与句柄初始化后再发送 WM_QUIT，避免竞态残留
        if thread and thread.is_alive():
            self._ready_event.wait(timeout=0.5)
        if sys.platform == "win32":
            tid = self._thread_id
            if tid:
                for _ in range(3):
                    try:
                        if ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0):
                            break
                    except Exception:
                        break
                    time.sleep(0.05)
        if thread and thread.is_alive():
            thread.join(timeout=1.5)
        with self._lock:
            if sys.platform == "win32" and self._hook_handle:
                try:
                    ctypes.windll.user32.UnhookWindowsHookEx(self._hook_handle)
                except Exception:
                    pass
                self._hook_handle = None
            self._thread = None
            self._thread_id = None

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            HOOKPROC,
            wintypes.HINSTANCE,
            wintypes.DWORD,
        ]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK

        user32.CallNextHookEx.argtypes = [
            wintypes.HHOOK,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t

        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL

        self._thread_id = kernel32.GetCurrentThreadId()

        def low_level_proc(nCode: int, wParam: int, lParam: int) -> int:
            if nCode >= 0 and lParam:
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = kb.vkCode

                is_down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                is_up = wParam in (WM_KEYUP, WM_SYSKEYUP)

                if vk in (VK_LWIN, VK_RWIN):
                    if is_down:
                        self._win_down = True
                    elif is_up:
                        self._win_down = False
                elif vk in (VK_LMENU, VK_RMENU, VK_MENU):
                    if is_down:
                        self._alt_down = True
                    elif is_up:
                        self._alt_down = False
                elif vk == VK_SPACE and is_down:
                    # 结合 GetAsyncKeyState 双重确认，避免挂起/切屏导致状态漂移
                    win_pressed = self._win_down or bool(
                        (user32.GetAsyncKeyState(VK_LWIN) & 0x8000)
                        or (user32.GetAsyncKeyState(VK_RWIN) & 0x8000)
                    )
                    alt_pressed = self._alt_down or bool(
                        (user32.GetAsyncKeyState(VK_LMENU) & 0x8000)
                        or (user32.GetAsyncKeyState(VK_RMENU) & 0x8000)
                    )

                    matched = (
                        (self.mode == "win_space" and win_pressed and not alt_pressed)
                        or (self.mode == "alt_space" and alt_pressed and not win_pressed)
                    )
                    if matched:
                        now = time.monotonic()
                        if now - self._last_trigger_ts > 0.25:
                            self._last_trigger_ts = now
                            try:
                                self.on_trigger()
                            except Exception:
                                pass
                        # 返回非零拦截，避免弹出系统输入法切换或窗口系统菜单
                        return 1

            return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)

        self._hook_proc_ref = HOOKPROC(low_level_proc)
        handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc_ref, None, 0)
        with self._lock:
            self._hook_handle = handle
        self._ready_event.set()
        if not handle:
            self._running = False
            return

        msg = wintypes.MSG()
        try:
            while self._running:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            with self._lock:
                if self._hook_handle:
                    user32.UnhookWindowsHookEx(self._hook_handle)
                    self._hook_handle = None
            self._running = False
