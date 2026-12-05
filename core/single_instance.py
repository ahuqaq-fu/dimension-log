"""Windows 单实例互斥锁与已有实例窗口唤醒工具。"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Optional
from urllib.request import Request, urlopen


ERROR_ALREADY_EXISTS = 183


def _current_desktop_name() -> str:
    """获取当前线程所属 Windows 桌面名（通常为 Default），避免测试/隔离桌面误锁真实桌面。"""
    if sys.platform != "win32":
        return "default"
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.GetThreadDesktop.argtypes = [wintypes.DWORD]
        u32.GetThreadDesktop.restype = ctypes.c_void_p
        u32.GetUserObjectInformationW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        hdesk = u32.GetThreadDesktop(k32.GetCurrentThreadId())
        buf = ctypes.create_unicode_buffer(128)
        needed = wintypes.DWORD(0)
        if hdesk and u32.GetUserObjectInformationW(hdesk, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
            raw = buf.value.strip()
            if raw:
                return "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in raw)
    except Exception:
        pass
    return "Default"


class SingleInstanceGuard:
    """基于 Windows 命名 Mutex 的单实例锁，防止重复启动多开进程。"""

    def __init__(self, mutex_name: Optional[str] = None) -> None:
        self.mutex_name = mutex_name or f"Local\\DimensionLog_SingleInstance_{_current_desktop_name()}"
        self._handle: Optional[int] = None
        self.already_running: bool = False

    def acquire(self) -> bool:
        """尝试获取单实例锁。返回 True 表示当前是唯一主实例，False 表示已有实例在运行。"""
        if sys.platform != "win32":
            return True
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            k32.CreateMutexW.restype = wintypes.HANDLE
            ctypes.set_last_error(0)
            handle = k32.CreateMutexW(None, False, self.mutex_name)
            err = ctypes.get_last_error()
            if not handle:
                return True
            self._handle = int(handle)
            if err == ERROR_ALREADY_EXISTS:
                self.already_running = True
                return False
            return True
        except Exception:
            return True

    def release(self) -> None:
        if sys.platform == "win32" and self._handle:
            try:
                k32 = ctypes.windll.kernel32
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                k32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


def notify_existing_instance_wakeup(host: str = "127.0.0.1", port: int = 18765, api_secret: str = "") -> bool:
    """授权已有实例获取 Windows 前台焦点，并通知其立即唤起置顶主大屏。"""
    if sys.platform == "win32":
        try:
            # 将当前新启动进程的前台激活权限移交给已有实例，避免被 Windows 11 拦截置顶
            ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_uint32(0xFFFFFFFF))
        except Exception:
            pass
    url = f"http://{host}:{int(port)}/api/wakeup"
    headers = {"Content-Type": "application/json"}
    if api_secret:
        headers["X-DimensionLog-Token"] = api_secret
    try:
        req = Request(url, data=b"{}", headers=headers, method="POST")
        with urlopen(req, timeout=2.0) as resp:
            return resp.status == 200
    except Exception:
        return False
