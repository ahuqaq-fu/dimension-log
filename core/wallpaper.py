"""Windows 桌面壁纸裁剪毛玻璃与 Wallpaper Engine 实时联动模块。"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageStat

from core.config import ConfigManager
from core.logger import get_logger

_log = get_logger("wallpaper")


SPI_GETDESKWALLPAPER = 0x0073
SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDWININICHANGE = 0x02


def get_windows_desktop_wallpaper() -> Optional[Path]:
    """获取当前 Windows 桌面壁纸文件路径（含 TranscodedWallpaper 兜底）。"""
    if sys.platform == "win32":
        try:
            buf = ctypes.create_unicode_buffer(520)
            ok = ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, 520, buf, 0)
            if ok and buf.value:
                p = Path(buf.value)
                if p.exists() and p.is_file():
                    return p
        except Exception:
            pass

        # Win10/11 缓存路径兜底
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            transcoded = Path(appdata) / "Microsoft" / "Windows" / "Themes" / "TranscodedWallpaper"
            if transcoded.exists() and transcoded.is_file():
                return transcoded
    return None


def set_windows_desktop_wallpaper(image_path: str | Path) -> bool:
    """设置 Windows 静态桌面壁纸。"""
    if sys.platform != "win32":
        return False
    p = Path(image_path).resolve()
    if not p.exists():
        return False
    try:
        res = ctypes.windll.user32.SystemParametersInfoW(
            SPI_SETDESKWALLPAPER,
            0,
            str(p),
            SPIF_UPDATEINIFILE | SPIF_SENDWININICHANGE,
        )
        return bool(res)
    except Exception:
        return False


def _fit_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """模拟 Windows 壁纸“填充 (Fill)”模式：等比缩放并居中裁剪到屏幕分辨率。"""
    src_w, src_h = img.size
    if src_w <= 0 or src_h <= 0:
        return Image.new("RGB", (max(1, target_w), max(1, target_h)), (14, 18, 30))

    scale = max(target_w / src_w, target_h / src_h)
    new_w = max(1, int(round(src_w * scale)))
    new_h = max(1, int(round(src_h * scale)))
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    left = max(0, (new_w - target_w) // 2)
    top = max(0, (new_h - target_h) // 2)
    return resized.crop((left, top, left + target_w, top + target_h))


def _create_fallback_wallpaper(width: int, height: int) -> Image.Image:
    """当系统未设置壁纸或读取失败时，生成高质量次元星夜渐变底图。"""
    w, h = max(320, width), max(240, height)
    img = Image.new("RGB", (w, h), (10, 14, 26))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        ratio = y / max(1, h - 1)
        r = int(12 + 24 * ratio)
        g = int(18 + 20 * (1 - abs(ratio - 0.5) * 2))
        b = int(38 + 44 * (1 - ratio * 0.6))
        draw.line([(0, y), (w, y)], fill=(r, g, b))
    return img


def trim_process_memory() -> None:
    """提示 Windows 回收闲置工作集内存页（大屏隐藏到托盘时调用，显著压低常驻内存）。"""
    if sys.platform != "win32":
        return
    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
    except Exception:
        pass


class WallpaperManager:
    """负责壁纸轻量化毛玻璃缓存及 Wallpaper Engine 实时联动。"""

    def __init__(self, config: ConfigManager) -> None:
        self.config = config
        self._cached_source_key: Optional[Tuple[str, int, int, int, int]] = None
        self._cached_blurred_img: Optional[Image.Image] = None
        self._cached_flyout_key: Optional[Tuple[str, int, int, int, int, int]] = None
        self._cached_flyout_img: Optional[Image.Image] = None
        self._cached_we_detect: Optional[Tuple[str, str]] = None
        self._cached_we_cfg_stat: Optional[Tuple[str, int, int]] = None
        self._cached_we_live_info: Dict[str, Any] = {}
        self._last_poll_signature: Optional[Tuple[str, int, str, int]] = None

    # ------------------------------------------------------------------
    # Wallpaper Engine 自动扫描与联动
    # ------------------------------------------------------------------
    def detect_wallpaper_engine(self, force: bool = False) -> Tuple[str, str]:
        """自动检测本机 Wallpaper Engine 可执行文件与创意工坊目录 (431960)。"""
        cfg_exe = str(self.config.get("we_exe_path") or "").strip()
        cfg_ws = str(self.config.get("we_workshop_dir") or "").strip()

        if not force and self._cached_we_detect is not None:
            ce, cw = self._cached_we_detect
            if (not cfg_exe or cfg_exe == ce) and (not cfg_ws or cfg_ws == cw):
                if (not ce or Path(ce).exists()) and (not cw or Path(cw).exists()):
                    return ce, cw

        exe_found = cfg_exe if (cfg_exe and Path(cfg_exe).exists()) else ""
        ws_found = cfg_ws if (cfg_ws and Path(cfg_ws).exists()) else ""

        steam_roots: List[Path] = []
        for drive in ("C", "D", "E", "F", "G"):
            for sub in (
                "SteamLibrary",
                "Steam",
                "Program Files (x86)/Steam",
                "Program Files/Steam",
                "Games/Steam",
                "Games/SteamLibrary",
            ):
                candidate = Path(f"{drive}:/{sub}")
                if candidate.exists():
                    steam_roots.append(candidate)

        # 读取 Steam libraryfolders.vdf 发现更多自定义库路径
        for root in list(steam_roots):
            vdf = root / "steamapps" / "libraryfolders.vdf"
            if vdf.exists():
                try:
                    text = vdf.read_text(encoding="utf-8", errors="ignore")
                    for line in text.splitlines():
                        if '"path"' in line:
                            parts = line.split('"')
                            if len(parts) >= 4:
                                lib_p = Path(parts[3].replace("\\\\", "\\"))
                                if lib_p.exists() and lib_p not in steam_roots:
                                    steam_roots.append(lib_p)
                except Exception:
                    pass

        for root in steam_roots:
            if not exe_found:
                for exe_name in ("wallpaper64.exe", "wallpaper32.exe"):
                    cand_exe = root / "steamapps" / "common" / "wallpaper_engine" / exe_name
                    if cand_exe.exists():
                        exe_found = str(cand_exe)
                        break
            if not ws_found:
                cand_ws = root / "steamapps" / "workshop" / "content" / "431960"
                if cand_ws.exists():
                    ws_found = str(cand_ws)

        self._cached_we_detect = (exe_found, ws_found)
        return exe_found, ws_found

    def get_we_config_path(self) -> Optional[Path]:
        """定位 Wallpaper Engine 的 config.json 路径。"""
        exe_path, _ = self.detect_wallpaper_engine()
        if exe_path:
            cfg_p = Path(exe_path).parent / "config.json"
            if cfg_p.exists() and cfg_p.is_file():
                return cfg_p
        return None

    @staticmethod
    def is_wallpaper_engine_running() -> bool:
        """零子进程检测 Wallpaper Engine (wallpaper64.exe / wallpaper32.exe) 是否正在运行。"""
        if sys.platform != "win32":
            return False
        try:
            TH32CS_SNAPPROCESS = 0x00000002

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", ctypes.c_uint32),
                    ("cntUsage", ctypes.c_uint32),
                    ("th32ProcessID", ctypes.c_uint32),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", ctypes.c_uint32),
                    ("cntThreads", ctypes.c_uint32),
                    ("th32ParentProcessID", ctypes.c_uint32),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", ctypes.c_uint32),
                    ("szExeFile", ctypes.c_wchar * 260),
                ]

            k32 = ctypes.windll.kernel32
            k32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
            k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
            k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32FirstW.restype = ctypes.c_int
            k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32NextW.restype = ctypes.c_int
            k32.CloseHandle.argtypes = [ctypes.c_void_p]

            snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if not snap or snap == ctypes.c_void_p(-1).value:
                return False
            try:
                entry = PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                if k32.Process32FirstW(snap, ctypes.byref(entry)):
                    while True:
                        exe_name = entry.szExeFile.lower()
                        if exe_name in ("wallpaper64.exe", "wallpaper32.exe"):
                            return True
                        if not k32.Process32NextW(snap, ctypes.byref(entry)):
                            break
            finally:
                k32.CloseHandle(snap)
        except Exception:
            pass
        return False

    @staticmethod
    def _resolve_image_from_we_file(raw_file: str) -> Tuple[str, Optional[Path]]:
        """从 Wallpaper Engine 正在播放的 file 路径解析出壁纸标题与可渲染图片路径。"""
        if not raw_file:
            return "", None
        img_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
        p = Path(raw_file)
        if p.exists() and p.is_file() and p.suffix.lower() in img_exts:
            return p.stem, p

        folder = p.parent if p.suffix else p
        if not folder.exists() or not folder.is_dir():
            return "", None

        title = folder.name
        proj_file = folder / "project.json"
        if proj_file.exists():
            try:
                meta = json.loads(proj_file.read_text(encoding="utf-8", errors="ignore"))
                title = str(meta.get("title") or title).strip()
                prev_name = str(meta.get("preview") or "").strip()
                if prev_name:
                    cand = folder / prev_name
                    if cand.exists() and cand.is_file():
                        return title, cand
            except Exception:
                pass

        for name in ("preview.jpg", "preview.png", "preview.webp", "preview.gif"):
            cand = folder / name
            if cand.exists() and cand.is_file():
                return title, cand

        try:
            for item in sorted(folder.iterdir()):
                if item.is_file() and item.suffix.lower() in img_exts:
                    return title, item
        except Exception:
            pass

        return title, None

    def get_live_we_wallpaper_info(self) -> Dict[str, Any]:
        """实时读取 Wallpaper Engine config.json 中当前激活的壁纸信息（带 stat 缓存）。"""
        cfg_path = self.get_we_config_path()
        if not cfg_path:
            return {}
        try:
            st = cfg_path.stat()
            stat_key = (str(cfg_path), int(st.st_mtime_ns), int(st.st_size))
        except Exception:
            return self._cached_we_live_info

        if self._cached_we_cfg_stat == stat_key and self._cached_we_live_info:
            return self._cached_we_live_info

        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            # WE 正在写入 config.json 时保留上一次成功结果，避免界面闪烁
            return self._cached_we_live_info

        if not isinstance(data, dict):
            return self._cached_we_live_info

        # 定位当前 Windows 用户的配置段
        username = (os.environ.get("USERNAME") or "").strip()
        user_section: Optional[Dict[str, Any]] = None
        if username and isinstance(data.get(username), dict):
            cand = data[username]
            if isinstance((cand.get("general") or {}).get("wallpaperconfig"), dict):
                user_section = cand
        if user_section is None and username:
            low_u = username.lower()
            for k, v in data.items():
                if k.lower() == low_u and isinstance(v, dict):
                    if isinstance((v.get("general") or {}).get("wallpaperconfig"), dict):
                        user_section = v
                        break
        if user_section is None:
            for v in data.values():
                if isinstance(v, dict):
                    wc = (v.get("general") or {}).get("wallpaperconfig")
                    if isinstance(wc, dict) and isinstance(wc.get("selectedwallpapers"), dict):
                        user_section = v
                        break

        if not user_section:
            return self._cached_we_live_info

        sel = ((user_section.get("general") or {}).get("wallpaperconfig") or {}).get("selectedwallpapers") or {}
        if not isinstance(sel, dict):
            return self._cached_we_live_info

        # 优先主显示器 Monitor0，其次取任意有效显示器配置
        chosen_entry: Optional[Dict[str, Any]] = None
        if isinstance(sel.get("Monitor0"), dict):
            chosen_entry = sel["Monitor0"]
        else:
            for v in sel.values():
                if isinstance(v, dict) and (v.get("file") or v.get("playlist")):
                    chosen_entry = v
                    break

        raw_file = ""
        if chosen_entry:
            raw_file = str(chosen_entry.get("file") or "").strip()
            if not raw_file and isinstance(chosen_entry.get("playlist"), dict):
                items = chosen_entry["playlist"].get("items") or []
                if items and isinstance(items[0], str):
                    raw_file = items[0].strip()

        title, preview_path = self._resolve_image_from_we_file(raw_file)
        info = {
            "title": title,
            "file": raw_file,
            "preview_path": preview_path,
            "config_path": str(cfg_path),
        }
        self._cached_we_cfg_stat = stat_key
        self._cached_we_live_info = info
        return info

    def resolve_we_wallpaper_path(self) -> Optional[Path]:
        """解析当前 Wallpaper Engine 正在使用的壁纸图片（优先实时读取 WE config.json）。"""
        live = self.get_live_we_wallpaper_info()
        live_p = live.get("preview_path")
        if isinstance(live_p, Path) and live_p.exists() and live_p.is_file():
            return live_p
        wp = Path(str(self.config.get("we_current_wallpaper_preview") or ""))
        if wp.exists() and wp.is_file():
            return wp
        return get_windows_desktop_wallpaper()

    def scan_we_wallpapers(self, max_items: int = 120) -> List[Dict[str, Any]]:
        """扫描 Wallpaper Engine 创意工坊壁纸与内置预设壁纸。"""
        exe_path, ws_dir = self.detect_wallpaper_engine()
        search_roots: List[Path] = []
        if ws_dir and Path(ws_dir).exists():
            search_roots.append(Path(ws_dir))
        if exe_path and Path(exe_path).exists():
            projects_dir = Path(exe_path).parent / "projects" / "defaultprojects"
            if projects_dir.exists():
                search_roots.append(projects_dir)

        items: List[Dict[str, Any]] = []
        seen_projects = set()

        for root in search_roots:
            try:
                for folder in sorted(root.iterdir()):
                    if not folder.is_dir():
                        continue
                    proj_file = folder / "project.json"
                    if not proj_file.exists():
                        continue
                    proj_key = str(proj_file.resolve())
                    if proj_key in seen_projects:
                        continue
                    seen_projects.add(proj_key)
                    try:
                        meta = json.loads(proj_file.read_text(encoding="utf-8", errors="ignore"))
                    except Exception:
                        meta = {}
                    title = str(meta.get("title") or folder.name).strip()
                    w_type = str(meta.get("type") or "scene")
                    preview_name = str(meta.get("preview") or "preview.jpg")
                    preview_path = folder / preview_name
                    if not preview_path.exists():
                        for fallback_name in ("preview.jpg", "preview.png", "preview.gif"):
                            cand = folder / fallback_name
                            if cand.exists():
                                preview_path = cand
                                break
                    items.append(
                        {
                            "id": folder.name,
                            "title": title,
                            "type": w_type,
                            "project_json": str(proj_file),
                            "preview_path": str(preview_path) if preview_path.exists() else "",
                        }
                    )
                    if len(items) >= max_items:
                        return items
            except Exception:
                continue

        return items

    def apply_we_wallpaper(self, project_json: str, preview_path: str = "") -> Tuple[bool, str]:
        """调用 Wallpaper Engine CLI 切换桌面动态壁纸，并同步更新应用衔接背景。"""
        exe_path, _ = self.detect_wallpaper_engine()
        if not exe_path or not Path(exe_path).exists():
            return False, "未找到 wallpaper64.exe / wallpaper32.exe，请先在设置中指定路径。"
        proj = Path(project_json)
        if not proj.exists():
            return False, f"壁纸项目文件不存在: {project_json}"

        try:
            subprocess.Popen(
                [exe_path, "-control", "openWallpaper", "-file", str(proj)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.config.set("wallpaper_mode", "wallpaper_engine", autosave=False)
            self.config.set("we_current_wallpaper_project", str(proj), autosave=False)
            self.config.set("we_current_wallpaper_preview", preview_path, autosave=True)
            self.invalidate_cache()
            return True, "已通过 Wallpaper Engine 切换壁纸并同步衔接背景"
        except Exception as exc:
            return False, f"调用 Wallpaper Engine 失败: {exc}"

    def set_custom_wallpaper(self, image_path: str, sync_desktop: Optional[bool] = None) -> Tuple[bool, str]:
        """设置用户自定义壁纸，并按配置可选同步更新 Windows 桌面壁纸。"""
        p = Path(image_path)
        if not p.exists():
            return False, "所选壁纸文件不存在"
        should_sync = self.config.get("wallpaper_sync_desktop", True) if sync_desktop is None else sync_desktop
        self.config.set("wallpaper_mode", "custom", autosave=False)
        self.config.set("custom_wallpaper_path", str(p), autosave=True)
        self.invalidate_cache()
        if should_sync:
            ok = set_windows_desktop_wallpaper(p)
            if ok:
                return True, "已更换应用衔接壁纸，并同步更新 Windows 桌面壁纸"
            return True, "已更换应用衔接壁纸（系统壁纸同步未生效）"
        return True, "已更换应用衔接壁纸"

    def use_system_wallpaper(self) -> None:
        self.config.set("wallpaper_mode", "system", autosave=True)
        self.invalidate_cache()

    # ------------------------------------------------------------------
    # 壁纸加载与窗口坐标级无缝裁剪毛玻璃渲染
    # ------------------------------------------------------------------
    def invalidate_cache(self) -> None:
        self._cached_source_key = None
        self._cached_blurred_img = None
        self._cached_flyout_key = None
        self._cached_flyout_img = None
        self._cached_we_cfg_stat = None

    def release_dashboard_cache(self) -> None:
        """大屏隐藏后释放毛玻璃壁纸缓存，降低后台常驻内存占用。"""
        self._cached_source_key = None
        self._cached_blurred_img = None

    @staticmethod
    def _open_wallpaper_rgb(src_path: Path) -> Optional[Image.Image]:
        """安全加载壁纸图片（兼容动态 GIF，自动跳过过暗淡入首帧）。"""
        try:
            with Image.open(src_path) as opened:
                n_frames = int(getattr(opened, "n_frames", 1) or 1)
                opened.seek(0)
                img = opened.convert("RGB")
                if n_frames > 1:
                    # 若动态图首帧几乎全黑，改取中段代表帧
                    sample = img.resize((32, 32))
                    means = ImageStat.Stat(sample).mean
                    avg_luma = sum(means[:3]) / max(1, len(means[:3]))
                    if avg_luma < 14.0:
                        opened.seek(n_frames // 2)
                        img = opened.convert("RGB")
                return img
        except Exception:
            return None

    def resolve_active_wallpaper_path(self) -> Optional[Path]:
        """解析大屏当前应使用的壁纸文件：支持实时跟随 Wallpaper Engine、系统桌面或自定义图片。"""
        mode = str(self.config.get("wallpaper_mode") or "wallpaper_engine")
        if mode == "custom":
            cp = Path(str(self.config.get("custom_wallpaper_path") or ""))
            if cp.exists() and cp.is_file():
                return cp
        elif mode == "wallpaper_engine":
            return self.resolve_we_wallpaper_path()
        else:
            # system（跟随系统）：若本机正在运行 Wallpaper Engine，自动优先跟随 WE 当前壁纸
            if self.is_wallpaper_engine_running():
                live = self.get_live_we_wallpaper_info()
                live_p = live.get("preview_path")
                if isinstance(live_p, Path) and live_p.exists() and live_p.is_file():
                    return live_p
        return get_windows_desktop_wallpaper()

    def resolve_flyout_wallpaper_path(self) -> Optional[Path]:
        """解析托盘浮窗当前应使用的壁纸文件。"""
        mode = str(self.config.get("flyout_wallpaper_mode") or "wallpaper_engine")
        if mode == "solid":
            return None
        if mode == "custom":
            custom_p = Path(str(self.config.get("flyout_custom_wallpaper_path") or ""))
            if custom_p.exists() and custom_p.is_file():
                return custom_p
        if mode == "wallpaper_engine":
            return self.resolve_we_wallpaper_path()
        return self.resolve_active_wallpaper_path()

    def poll_wallpaper_changed(self) -> bool:
        """轻量检测 Wallpaper Engine 或系统壁纸是否切换，若变化则清空缓存返回 True。"""
        dash_p = self.resolve_active_wallpaper_path()
        fly_p = self.resolve_flyout_wallpaper_path()
        try:
            d_mt = int(dash_p.stat().st_mtime) if (dash_p and dash_p.exists()) else 0
        except Exception:
            d_mt = 0
        try:
            f_mt = int(fly_p.stat().st_mtime) if (fly_p and fly_p.exists()) else 0
        except Exception:
            f_mt = 0
        sig = (str(dash_p or ""), d_mt, str(fly_p or ""), f_mt)
        if self._last_poll_signature is None:
            self._last_poll_signature = sig
            return False
        if sig != self._last_poll_signature:
            self._last_poll_signature = sig
            self._cached_source_key = None
            self._cached_blurred_img = None
            self._cached_flyout_key = None
            self._cached_flyout_img = None
            _log.info("检测到壁纸已切换，自动刷新大屏与托盘: %s", dash_p.name if dash_p else "fallback")
            return True
        return False

    def _ensure_blurred_desktop(self, screen_w: int, screen_h: int) -> Tuple[Image.Image, float]:
        """以半分辨率（0.5×）生成并缓存单份模糊桌面底图，内存降低约 85%、模糊快 4 倍。"""
        src_path = self.resolve_active_wallpaper_path()
        blur_radius = max(0, min(40, int(self.config.get("wallpaper_blur_radius", 18))))
        scale = 0.5 if blur_radius >= 4 else 1.0
        scaled_w = max(160, int(round(screen_w * scale)))
        scaled_h = max(120, int(round(screen_h * scale)))
        mtime = int(src_path.stat().st_mtime) if (src_path and src_path.exists()) else 0
        cache_key = (str(src_path or "fallback"), mtime, scaled_w, scaled_h, blur_radius)

        if self._cached_source_key == cache_key and self._cached_blurred_img is not None:
            return self._cached_blurred_img, scale

        base_img: Optional[Image.Image] = None
        if src_path and src_path.exists():
            base_img = self._open_wallpaper_rgb(src_path)
        if base_img is None:
            base_img = _create_fallback_wallpaper(scaled_w, scaled_h)

        fitted = _fit_cover(base_img, scaled_w, scaled_h)
        if blur_radius > 0:
            blurred = fitted.filter(ImageFilter.GaussianBlur(radius=blur_radius * scale))
        else:
            blurred = fitted
        blurred = ImageEnhance.Color(blurred).enhance(1.12)

        self._cached_source_key = cache_key
        self._cached_blurred_img = blurred
        return blurred, scale

    def render_window_backdrop(
        self,
        win_x: int,
        win_y: int,
        win_w: int,
        win_h: int,
        screen_x: int,
        screen_y: int,
        screen_w: int,
        screen_h: int,
    ) -> Image.Image:
        """按窗口在屏幕上的实时坐标裁剪轻量化毛玻璃背景（由 Qt 平滑缩放绘制）。"""
        win_w = max(1, int(win_w))
        win_h = max(1, int(win_h))
        screen_w = max(1, int(screen_w))
        screen_h = max(1, int(screen_h))

        blurred_screen, scale = self._ensure_blurred_desktop(screen_w, screen_h)
        bw, bh = blurred_screen.size

        rel_x = int(round((win_x - screen_x) * scale))
        rel_y = int(round((win_y - screen_y) * scale))
        out_w = max(1, int(round(win_w * scale)))
        out_h = max(1, int(round(win_h * scale)))

        crop_l = max(0, min(bw - 1, rel_x))
        crop_t = max(0, min(bh - 1, rel_y))
        crop_r = max(crop_l + 1, min(bw, rel_x + out_w))
        crop_b = max(crop_t + 1, min(bh, rel_y + out_h))

        region = blurred_screen.crop((crop_l, crop_t, crop_r, crop_b))
        if region.size != (out_w, out_h):
            canvas = Image.new("RGB", (out_w, out_h), (14, 18, 30))
            canvas.paste(region, (max(0, -rel_x), max(0, -rel_y)))
            region = canvas

        alpha = max(40, min(235, int(self.config.get("wallpaper_overlay_alpha", 150))))
        overlay = Image.new("RGBA", region.size, (11, 16, 28, alpha))
        return Image.alpha_composite(region.convert("RGBA"), overlay)

    def _render_fitted_flyout(
        self,
        img_path: Path,
        win_w: int,
        win_h: int,
        blur_r: int,
        alpha: int,
    ) -> Optional[Image.Image]:
        """将壁纸居中等比铺满托盘浮窗并施加毛玻璃效果（带缓存）。"""
        try:
            mtime = int(img_path.stat().st_mtime)
        except Exception:
            mtime = 0
        ckey = (str(img_path), mtime, win_w, win_h, blur_r, alpha)
        if self._cached_flyout_key == ckey and self._cached_flyout_img is not None:
            return self._cached_flyout_img
        base = self._open_wallpaper_rgb(img_path)
        if base is None:
            return None
        fitted = _fit_cover(base, win_w, win_h)
        if blur_r > 0:
            fitted = fitted.filter(ImageFilter.GaussianBlur(radius=blur_r))
        fitted = ImageEnhance.Color(fitted).enhance(1.12)
        overlay = Image.new("RGBA", (win_w, win_h), (12, 16, 28, alpha))
        result = Image.alpha_composite(fitted.convert("RGBA"), overlay)
        self._cached_flyout_key = ckey
        self._cached_flyout_img = result
        return result

    def render_flyout_backdrop(
        self,
        win_x: int,
        win_y: int,
        win_w: int,
        win_h: int,
        screen_x: int,
        screen_y: int,
        screen_w: int,
        screen_h: int,
    ) -> Optional[Image.Image]:
        """渲染托盘悬停浮窗的壁纸毛玻璃背景。"""
        mode = str(self.config.get("flyout_wallpaper_mode") or "wallpaper_engine")
        if mode == "solid":
            return None

        win_w = max(1, int(win_w))
        win_h = max(1, int(win_h))
        blur_r = max(0, min(36, int(self.config.get("flyout_blur_radius", 12))))
        alpha = max(40, min(230, int(self.config.get("flyout_overlay_alpha", 132))))

        target_path: Optional[Path] = None
        if mode == "custom":
            custom_p = Path(str(self.config.get("flyout_custom_wallpaper_path") or ""))
            if custom_p.exists() and custom_p.is_file():
                target_path = custom_p
        elif mode == "wallpaper_engine":
            target_path = self.resolve_we_wallpaper_path()
        else:
            target_path = self.resolve_active_wallpaper_path()

        if target_path and target_path.exists() and target_path.is_file():
            res = self._render_fitted_flyout(target_path, win_w, win_h, blur_r, alpha)
            if res is not None:
                return res

        return self.render_window_backdrop(win_x, win_y, win_w, win_h, screen_x, screen_y, screen_w, screen_h)
