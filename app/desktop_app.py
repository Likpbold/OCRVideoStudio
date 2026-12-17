# -*- coding: utf-8 -*-
"""视频转文档 · 桌面端启动器（pywebview）

用法：
    python desktop_app.py          # 直接运行（开发）
    pyinstaller ...                # 打包 exe（见 打包说明）

说明：
- 页面用 ES Modules 加载，file:// 协议下浏览器内核会拒绝，
  所以这里起一个本机回环 HTTP 服务来喂页面，窗口关闭后自动回收。
- Python 侧提供 js_api 桥：选文件、读写配置、测试 Ollama 连接。
- 本程序不内置任何 AI 模型；模型由用户自行通过 Ollama 下载。
"""

import codecs
import ctypes
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

import webview


class _Point(ctypes.Structure):
    """Win32 POINT，GetCursorPos 用。"""

    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _Rect),
        ("rcWork", _Rect),
        ("dwFlags", ctypes.c_ulong),
    ]


class _NcCalcSizeParams(ctypes.Structure):
    _fields_ = [("rgrc", _Rect * 3), ("lppos", ctypes.c_void_p)]


class _MinMaxInfo(ctypes.Structure):
    _fields_ = [
        ("ptReserved", ctypes.c_long * 2),
        ("ptMaxSize", ctypes.c_long * 2),
        ("ptMaxPosition", ctypes.c_long * 2),
        ("ptMinTrackSize", ctypes.c_long * 2),
        ("ptMaxTrackSize", ctypes.c_long * 2),
    ]


_user32 = ctypes.windll.user32
_user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long
try:
    _user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _user32.GetWindowLongPtrW.restype = ctypes.c_void_p
except AttributeError:
    pass
_user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
_user32.SetWindowLongW.restype = ctypes.c_long
try:
    _user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    _user32.SetWindowLongPtrW.restype = ctypes.c_void_p
except AttributeError:
    pass
_user32.SetWindowPos.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_uint,
]
_user32.SetWindowPos.restype = ctypes.c_int
_user32.IsZoomed.argtypes = [ctypes.c_void_p]
_user32.IsZoomed.restype = ctypes.c_int
_user32.GetCursorPos.argtypes = [ctypes.POINTER(_Point)]
_user32.GetCursorPos.restype = ctypes.c_int
_user32.ReleaseCapture.argtypes = []
_user32.ReleaseCapture.restype = ctypes.c_int
_user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t]
_user32.PostMessageW.restype = ctypes.c_int
_user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t]
_user32.SendMessageW.restype = ctypes.c_ssize_t
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
_user32.GetDoubleClickTime.argtypes = []
_user32.GetDoubleClickTime.restype = ctypes.c_uint
_user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
_user32.GetWindowRect.restype = ctypes.c_int
_user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
_user32.MonitorFromWindow.restype = ctypes.c_void_p
_user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MonitorInfo)]
_user32.GetMonitorInfoW.restype = ctypes.c_int
_user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
_user32.SetForegroundWindow.restype = ctypes.c_int
_user32.CallWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
_user32.CallWindowProcW.restype = ctypes.c_ssize_t

# Win32 消息与常量
WM_NCLBUTTONDOWN = 0x00A1  # 非客户区左键按下：交给系统进入原生移动/缩放循环
WM_NCCALCSIZE = 0x0083
WM_GETMINMAXINFO = 0x0024
GWL_STYLE = -16
GWLP_WNDPROC = -4
WS_MAXIMIZE = 0x01000000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_SYSMENU = 0x00080000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_FRAMECHANGED = 0x0020
SM_CXDOUBLECLK = 36  # 双击判定矩形的半宽/半高（系统设置）
SM_CYDOUBLECLK = 37

# 非客户区命中码（HT*，取值见 winuser.h）：
# HTCAPTION=2；HTLEFT=10、HTRIGHT=11、HTTOP=12、HTBOTTOM=15；
# 四角 HTTOPLEFT=13、HTTOPRIGHT=14、HTBOTTOMLEFT=16、HTBOTTOMRIGHT=17。
HT_CODES = {
    "move": 2,
    "w": 10,
    "e": 11,
    "n": 12,
    "s": 15,
    "nw": 13,
    "ne": 14,
    "sw": 16,
    "se": 17,
}

# ---- 无边框窗口 + Aero Snap ----
# 运行中的窗口本身是 FormBorderStyle=None（无 WS_THICKFRAME），Windows 不会给
# 它提供贴边分屏/贴顶最大化。这里在窗口显示后补上 WS_THICKFRAME，并子类化
# 窗口过程：
#   * WM_NCCALCSIZE 返回 0（必要时把客户区对齐到工作区/贴边槽位），保持无边框外观；
#   * WM_GETMINMAXINFO 把最大化矩形限制在当前显示器的工作区（不遮任务栏），
#     其余交回 WinForms 原过程以保留最小尺寸等约束；
#   * 其他消息原样转发给旧窗口过程。
_WNDPROC_TYPE = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t
)
_v2d_snap_hwnd = 0
_v2d_prev_wndproc = None
_v2d_wndproc_ref = None


def _window_monitor_info(hwnd):
    mon = _user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    if not mon:
        return None
    mi = _MonitorInfo()
    mi.cbSize = ctypes.sizeof(_MonitorInfo)
    if not _user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return None
    return mi


def _align_snapped_client(hwnd, rc):
    """最大化时把客户区对齐到显示器工作区（不遮任务栏）。

    普通窗口和贴边半屏保持 rc 不变：内容铺满整个窗口矩形，无系统边框。
    """
    if not _user32.IsZoomed(hwnd):
        return
    mi = _window_monitor_info(hwnd)
    if mi is None:
        return
    work = mi.rcWork
    rc.left, rc.top, rc.right, rc.bottom = work.left, work.top, work.right, work.bottom


def _v2d_wndproc(hwnd, msg, wparam, lparam):
    if msg == WM_NCCALCSIZE and wparam and lparam:
        try:
            params = ctypes.cast(ctypes.c_void_p(lparam), ctypes.POINTER(_NcCalcSizeParams)).contents
            rc = _Rect()
            rc.left = params.rgrc[0].left
            rc.top = params.rgrc[0].top
            rc.right = params.rgrc[0].right
            rc.bottom = params.rgrc[0].bottom
            _align_snapped_client(hwnd, rc)
            params.rgrc[0].left = rc.left
            params.rgrc[0].top = rc.top
            params.rgrc[0].right = rc.right
            params.rgrc[0].bottom = rc.bottom
        except Exception:  # noqa: BLE001
            pass
        return 0
    if msg == WM_GETMINMAXINFO and lparam:
        try:
            info = ctypes.cast(ctypes.c_void_p(lparam), ctypes.POINTER(_MinMaxInfo)).contents
            mi = _window_monitor_info(hwnd)
            if mi is not None:
                work = mi.rcWork
                info.ptMaxPosition[0] = work.left - mi.rcMonitor.left
                info.ptMaxPosition[1] = work.top - mi.rcMonitor.top
                info.ptMaxSize[0] = work.right - work.left
                info.ptMaxSize[1] = work.bottom - work.top
        except Exception:  # noqa: BLE001
            pass
        # 继续交给 WinForms 原窗口过程，保留 MinimumSize 等约束
    old = _v2d_prev_wndproc
    if old:
        try:
            return _user32.CallWindowProcW(old, hwnd, msg, wparam, lparam)
        except Exception:  # noqa: BLE001
            return 0
    return 0


def _install_window_snap(hwnd: int) -> bool:
    """补 WS_THICKFRAME 并子类化窗口过程；必须在窗口所属 UI 线程调用。"""
    global _v2d_snap_hwnd, _v2d_prev_wndproc, _v2d_wndproc_ref
    if os.name != "nt" or not hwnd:
        return False
    if _v2d_snap_hwnd == hwnd and _v2d_wndproc_ref is not None:
        return True
    get_long_ptr = getattr(_user32, "GetWindowLongPtrW", None)
    set_long_ptr = getattr(_user32, "SetWindowLongPtrW", None)
    if get_long_ptr is None or set_long_ptr is None:
        return False
    style = _user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF
    new_style = style | WS_THICKFRAME | WS_MINIMIZEBOX | WS_SYSMENU
    if new_style != style:
        # SetWindowLongW 第三参是有符号 32 位整数
        signed = new_style - 0x100000000 if new_style & 0x80000000 else new_style
        _user32.SetWindowLongW(hwnd, GWL_STYLE, signed)
    prev = get_long_ptr(hwnd, GWLP_WNDPROC)
    if not prev:
        return False
    cb = _WNDPROC_TYPE(_v2d_wndproc)
    _v2d_prev_wndproc = prev
    _v2d_wndproc_ref = cb  # 保活，防止回调被 GC
    _v2d_snap_hwnd = hwnd
    set_long_ptr(hwnd, GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p).value)
    _user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
    return True


def _dir_writable(path):
    """测试目录是否可写（用于选择打包版的配置/日志存放位置）。"""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / (".v2d_write_test_%d" % os.getpid())
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


if getattr(sys, "frozen", False):
    # PyInstaller 打包后：页面/模型/ffmpeg 等只读资源从解包目录读；配置与日志写可写目录
    APP_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
    ASSET_DIR = RESOURCE_DIR / "app"
    _fallback_data = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "Video2Doc"
    DATA_DIR = APP_DIR if _dir_writable(APP_DIR) else _fallback_data
else:
    APP_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = APP_DIR.parent
    ASSET_DIR = APP_DIR
    DATA_DIR = APP_DIR

CONFIG_PATH = DATA_DIR / "config.json"
LOG_DIR = DATA_DIR / "logs"
APP_ICON_PATH = ASSET_DIR / "assets" / "app_icon.ico"

DEFAULT_CONFIG = {
    "ollama_url": "http://localhost:11434",
    "vlm_model": "qwen3-vl:8b",
    "llm_model": "",
}

VIDEO_TYPES = (
    "视频文件 (*.mp4;*.mkv;*.avi;*.mov;*.flv;*.wmv;*.m4v;*.ts;*.webm)",
    "所有文件 (*.*)",
)
VIDEO_EXTS = (".mp4", ".mkv", ".avi", ".mov", ".flv", ".webm", ".m4v", ".ts", ".wmv")

# ---- 视频转换任务（调用 video2doc_long.py，与旧版 video2doc_gui.py 的 build_cmd 对齐）----

_convert_state = {
    "lock": threading.Lock(),
    "proc": None,
    "running": False,
    "done": True,
    "stopped": False,
    "returncode": None,
    "lines": [],
    "failure": None,
    "progress": None,
    "tokens": None,
    "started_at": None,
    "finished_at": None,
    "out": "",
    "log_path": "",
    "video": "",
}

_CONVERT_PROGRESS_RE = re.compile(r"^\[progress\]\s*(\d+)\|([^|]*)(?:\|(.*))?$")
_CONVERT_TOKENS_RE = re.compile(
    r"^\[tokens\].*?输入\s*(\d+)\s*/\s*输出\s*(\d+).*?累计\s*输入\s*(\d+)\s*/\s*输出\s*(\d+)"
)


def _parse_convert_line(line):
    """解析转换脚本输出的进度/Token 标记行；返回 (progress, tokens) 中命中的部分。"""
    text = str(line or "").strip()
    m = _CONVERT_PROGRESS_RE.match(text)
    if m:
        return {"percent": max(0, min(100, int(m.group(1)))),
                "label": (m.group(2) or "").strip(),
                "text": (m.group(3) or "").strip(),
                "done": False}
    mt = _CONVERT_TOKENS_RE.match(text)
    if mt:
        prompt = int(mt.group(3))
        completion = int(mt.group(4))
        return {"tokens": {"prompt": prompt, "completion": completion, "total": prompt + completion}}
    return None


def _to_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _candidate_project_dirs():
    """可能存放 video2doc_long.py 的目录：项目根、程序目录、当前工作目录。"""
    dirs = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        dirs.extend([exe_dir, exe_dir.parent])
    else:
        here = Path(__file__).resolve().parent
        dirs.extend([here.parent, here])
    dirs.append(Path.cwd())
    out, seen = [], set()
    for d in dirs:
        try:
            rd = d.resolve()
        except OSError:
            continue
        if rd not in seen:
            seen.add(rd)
            out.append(rd)
    return out


def _locate_ffmpeg():
    # 打包版优先用随程序附带的 ffmpeg/ffprobe（bin 目录）；开发模式也支持项目 bin 目录
    bundled = []
    if getattr(sys, "frozen", False):
        bundled.extend([RESOURCE_DIR / "bin", APP_DIR / "bin", ASSET_DIR / "bin"])
    else:
        here = Path(__file__).resolve().parent
        bundled.extend([here / "bin", here.parent / "bin"])
    for d in bundled:
        if (d / "ffmpeg.exe").is_file() or (d / "ffmpeg").is_file():
            return str(d)
    p = shutil.which("ffmpeg")
    if p:
        return os.path.dirname(p)
    base = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages")
    if os.path.isdir(base):
        import glob

        for d in os.listdir(base):
            for hit in glob.glob(os.path.join(base, d, "ffmpeg-*-full_build", "bin")):
                if os.path.isfile(os.path.join(hit, "ffmpeg.exe")):
                    return hit
    return None


def _find_convert_env():
    """返回 (python_exe, script_path, ffmpeg_dir)；找不到脚本/解释器时对应项为 None。

    打包（frozen）模式下转换脚本已内置到本 exe，通过 `--convert` 模式运行：
    此时返回 (当前 exe, None, ffmpeg_dir)。
    """
    ff_dir = _locate_ffmpeg()
    if getattr(sys, "frozen", False):
        return sys.executable, None, ff_dir
    script = None
    base = None
    for d in _candidate_project_dirs():
        cand = d / "video2doc_long.py"
        if cand.is_file():
            script = cand
            base = d
            break
    if script is None:
        return None, None, ff_dir

    py = None
    if base is not None:
        for cand in (
            base / ".venv" / "Scripts" / "python.exe",
            base / "venv" / "Scripts" / "python.exe",
            base / ".venv" / "bin" / "python",
            base / "venv" / "bin" / "python",
        ):
            if cand.is_file():
                py = str(cand)
                break
    if not py:
        py = sys.executable or None
    if not py:
        py = shutil.which("python") or shutil.which("python3")
    if py and not os.path.isfile(py):
        py = None
    return py, script, ff_dir


def _default_out_for(video_path):
    if not video_path:
        return ""
    base, _ = os.path.splitext(video_path)
    return base + "_整理.docx"


# ---- Ollama 自动检测 / 自动启动 ----
# 用户机器上装了 Ollama 但没开（或托盘服务启动超时）时，由程序自己找到
# ollama 可执行文件并静默拉起 `ollama serve`，再等它就绪。
# 覆盖：PATH、Windows 常见安装目录与卸载注册表项、macOS/Linux 常见路径；
# 也可用环境变量 V2D_OLLAMA_EXE 指定可执行文件路径。

_ollama_state = {"proc": None, "exe": None, "lock": threading.Lock(), "last_error": ""}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _is_local_ollama_url(base_url):
    """base_url 是否指向本机（只有本机 Ollama 才由程序自动启动）。"""
    try:
        host = (urlsplit(base_url).hostname or "").strip().lower()
    except ValueError:
        return False
    return host in _LOCAL_HOSTS or host.endswith(".localhost")


def _ollama_opener(base_url):
    """本机请求显式绕过系统代理，避免 HTTP_PROXY 干扰 localhost。"""
    if _is_local_ollama_url(base_url):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _probe_ollama(base_url, timeout=1.0):
    """快速探测 /api/tags 是否可用。"""
    try:
        opener = _ollama_opener(base_url)
        req = urllib.request.Request(base_url.rstrip("/") + "/api/tags")
        with opener.open(req, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except Exception:  # noqa: BLE001
        return False


def _fetch_ollama_models(base_url, timeout=2.0):
    """读取真实在线的 Ollama 模型名称列表；失败返回 None（与“在线但 0 个模型”区分）。"""
    try:
        opener = _ollama_opener(base_url)
        req = urllib.request.Request(base_url.rstrip("/") + "/api/tags")
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        out = []
        for m in data.get("models", []) if isinstance(data, dict) else []:
            if isinstance(m, dict):
                name = str(m.get("name") or "").strip()
                if name and name not in out:
                    out.append(name)
        return out
    except Exception:  # noqa: BLE001
        return None


def _disk_ollama_models(models_dir):
    """Ollama 服务未运行时，从 ~/.ollama/models/manifests 推断已下载的模型名。"""
    out = []
    root = os.path.join(str(models_dir or ""), "models", "manifests")
    if not root or not os.path.isdir(root):
        return out
    try:
        for cur, _dirs, files in os.walk(root):
            if not files:
                continue
            rel = os.path.relpath(cur, root).replace("\\", "/")
            parts = [p for p in rel.split("/") if p and p != "."]
            if len(parts) != 3:  # <host>/<namespace>/<model>/<tag 文件>
                continue
            _host, ns, name = parts
            base = name if ns == "library" else "%s/%s" % (ns, name)
            for tag in files:
                if not tag or tag.startswith("."):
                    continue
                full = "%s:%s" % (base, tag)
                if full not in out:
                    out.append(full)
    except Exception:  # noqa: BLE001
        return out
    return out


def _normalize_model_name(name):
    s = str(name or "").strip()
    return s if ":" in s else (s + ":latest" if s else "")


def _ollama_delete_model(base_url, model, timeout=60.0):
    """调用 Ollama /api/delete 删除单个已下载模型，返回 (ok, error)。"""
    url = base_url.rstrip("/") + "/api/delete"
    payload = json.dumps({"model": model}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="DELETE",
        headers={"Content-Type": "application/json"},
    )
    try:
        with _ollama_opener(base_url).open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            resp.read()
        if 200 <= status < 300:
            return True, ""
        return False, "删除失败（HTTP %s）" % status
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            raw = e.read().decode("utf-8", "replace")
            data = json.loads(raw)
            detail = str(data.get("error") or "") if isinstance(data, dict) else raw
        except Exception:  # noqa: BLE001
            detail = ""
        return False, "删除失败：%s" % (detail or str(e))
    except Exception as e:  # noqa: BLE001
        return False, "删除失败：%s" % e


def _normalize_ollama_host(raw):
    """把 OLLAMA_HOST（可能不带协议/端口，或写成 0.0.0.0）规范成可访问的本机地址。"""
    s = str(raw or "").strip().strip('"')
    if not s:
        return ""
    if "://" not in s:
        s = "http://" + s
    try:
        p = urlsplit(s)
        host = (p.hostname or "").strip()
        if host in ("0.0.0.0", "::", "*", ""):
            host = "127.0.0.1"
        port = p.port or 11434
        return f"{p.scheme or 'http'}://{host}:{port}"
    except ValueError:
        return ""


def _local_url_variants(base_url):
    """本机地址的等价写法（localhost ↔ 127.0.0.1 / [::1]），避免只在其中一个上监听时探测不到。"""
    variants = [base_url]
    if _is_local_ollama_url(base_url):
        try:
            p = urlsplit(base_url)
            host = (p.hostname or "").lower()
            port = p.port or 11434
            scheme = p.scheme or "http"
            v4 = f"{scheme}://127.0.0.1:{port}"
            v6 = f"{scheme}://[::1]:{port}"
            if host in ("localhost", "0.0.0.0"):
                variants = [v4, v6]
            elif host == "127.0.0.1":
                variants = [v4, v6]
            elif host == "::1":
                variants = [v6, v4]
        except ValueError:
            pass
    out = []
    seen = set()
    for v in variants:
        key = v.lower()
        if v and key not in seen:
            seen.add(key)
            out.append(v)
    return out


def _resolve_local_url(base_url, timeout=0.35):
    """并行探测本机地址的各等价写法，返回实际可用的 URL；都不可用返回空字符串。"""
    variants = _local_url_variants(base_url)
    if len(variants) <= 1:
        cand = variants[0] if variants else base_url
        return cand if _probe_ollama(cand, timeout=timeout) else ""
    done = threading.Event()
    state = {"url": ""}

    def _worker(cand):
        if _probe_ollama(cand, timeout=timeout):
            if not state["url"]:
                state["url"] = cand
            done.set()

    threads = [threading.Thread(target=_worker, args=(cand,), daemon=True) for cand in variants]
    for t in threads:
        t.start()
    while True:
        if state["url"]:
            return state["url"]
        if not any(t.is_alive() for t in threads):
            break
        done.wait(0.02)
    return state["url"]


def _probe_local_any(base_url, timeout=0.35):
    """探测本机地址或其等价写法是否可用（并行探测，避免串行等待超时叠加）。"""
    return bool(_resolve_local_url(base_url, timeout=timeout))


def _ollama_candidates(configured=None):
    """候选服务地址顺序：OLLAMA_HOST → 配置地址 → 127.0.0.1:11434 → localhost:11434。"""
    cfg = str(configured if configured is not None else DEFAULT_CONFIG["ollama_url"]).strip().rstrip("/")
    env_url = _normalize_ollama_host(os.environ.get("OLLAMA_HOST", ""))
    candidates = []
    if env_url:
        candidates.append(env_url)
    if cfg:
        candidates.append(cfg)
    candidates.extend(["http://127.0.0.1:11434", "http://localhost:11434"])
    ordered = []
    seen = set()
    for c in candidates:
        key = c.lower()
        if c and key not in seen:
            seen.add(key)
            ordered.append(c)
    return cfg, env_url, ordered


def _find_reachable_ollama_url(configured=None, timeout=0.35):
    """按候选顺序探测第一个真实可用的 Ollama 地址；都不通返回空字符串。"""
    _cfg, _env_url, ordered = _ollama_candidates(configured)
    local_checked = False
    for c in ordered:
        if _is_local_ollama_url(c):
            # 一次并行探测已覆盖 127.0.0.1 / [::1] 等本机写法，无需重复探测其它本机候选
            if local_checked:
                continue
            local_checked = True
            found = _resolve_local_url(c, timeout=timeout)
            if found:
                return found
        elif _probe_ollama(c, timeout=timeout):
            return c
    return ""


def _detect_ollama_url(configured=None, probe=True):
    """自动检测 Ollama 服务地址：OLLAMA_HOST → 配置地址 → 127.0.0.1:11434 → localhost:11434。"""
    cfg = str(configured if configured is not None else DEFAULT_CONFIG["ollama_url"]).strip().rstrip("/")
    if probe:
        found = _find_reachable_ollama_url(configured=configured)
        if found:
            return found
    return cfg or _normalize_ollama_host(os.environ.get("OLLAMA_HOST", "")) or "http://localhost:11434"


def _find_ollama_from_registry():
    """Windows：从卸载信息里找自定义安装目录下的 ollama.exe。"""
    if os.name != "nt":
        return None
    try:
        import winreg
    except Exception:  # noqa: BLE001
        return None
    try:
        sub = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
        roots = (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, sub),
            (winreg.HKEY_CURRENT_USER, sub),
        )
        for root, path in roots:
            try:
                key = winreg.OpenKey(root, path)
            except OSError:
                continue
            try:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        with winreg.OpenKey(key, winreg.EnumKey(key, i)) as k:
                            try:
                                disp = str(winreg.QueryValueEx(k, "DisplayName")[0]).lower()
                            except OSError:
                                continue
                            if "ollama" not in disp:
                                continue
                            for value_name in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                try:
                                    raw = str(winreg.QueryValueEx(k, value_name)[0])
                                except OSError:
                                    continue
                                cand = raw.split(",")[0].strip().strip('"')
                                if os.path.isdir(cand):
                                    exe = os.path.join(cand, "ollama.exe")
                                    if os.path.isfile(exe):
                                        return exe
                                if cand.lower().endswith("ollama.exe") and os.path.isfile(cand):
                                    return cand
                    except OSError:
                        continue
            finally:
                try:
                    key.Close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001
        return None
    return None


def _find_ollama_exe():
    """在本机查找 ollama 可执行文件，找不到返回 None。"""
    override = os.environ.get("V2D_OLLAMA_EXE", "").strip().strip('"')
    if override and os.path.isfile(override):
        return override
    cached = _ollama_state.get("exe")
    if cached and os.path.isfile(cached):
        return cached

    found = shutil.which("ollama")
    if found and os.path.isfile(found):
        _ollama_state["exe"] = found
        return found

    candidates = []
    home = os.path.expanduser("~")
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        prog = os.environ.get("ProgramFiles", "")
        prog86 = os.environ.get("ProgramFiles(x86)", "")
        for base in (local, prog, prog86, home):
            if not base:
                continue
            candidates.extend(
                [
                    os.path.join(base, "Programs", "Ollama", "ollama.exe"),
                    os.path.join(base, "Ollama", "ollama.exe"),
                    os.path.join(base, "AppData", "Local", "Programs", "Ollama", "ollama.exe"),
                    os.path.join(base, "AppData", "Local", "Ollama", "ollama.exe"),
                ]
            )
    else:
        candidates.extend(
            [
                "/Applications/Ollama.app/Contents/Resources/ollama",
                os.path.join(home, "Applications", "Ollama.app", "Contents", "Resources", "ollama"),
                "/usr/local/bin/ollama",
                "/opt/homebrew/bin/ollama",
                "/usr/bin/ollama",
                os.path.join(home, ".local", "bin", "ollama"),
                "/snap/bin/ollama",
            ]
        )
    for cand in candidates:
        if cand and os.path.isfile(cand):
            _ollama_state["exe"] = cand
            return cand
    reg = _find_ollama_from_registry()
    if reg:
        _ollama_state["exe"] = reg
    return reg


def _spawn_ollama(exe):
    """静默启动 `ollama serve`（无控制台窗口、不阻塞当前进程）。"""
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = si
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen([exe, "serve"], **kwargs)


def _ensure_ollama_running(base_url, wait_seconds=30.0):
    """探测本机 Ollama；不可用时自动查找并启动，返回是否最终就绪。失败原因写入 _ollama_state["last_error"]。"""
    _ollama_state["last_error"] = ""
    if _probe_local_any(base_url, timeout=0.35):
        return True
    if not _is_local_ollama_url(base_url):
        _ollama_state["last_error"] = "当前配置的是远程 Ollama 地址，无需启动本机服务"
        return False
    proc = None
    with _ollama_state["lock"]:
        proc = _ollama_state.get("proc")
        if proc is None or proc.poll() is not None:
            exe = _find_ollama_exe()
            if not exe:
                _ollama_state["last_error"] = "未在本机检测到 ollama 可执行文件，请先安装 Ollama"
                return False
            try:
                proc = _spawn_ollama(exe)
                _ollama_state["proc"] = proc
                _ollama_state["exe"] = exe
            except Exception as e:  # noqa: BLE001 — 面向用户的错误信息，原样透出
                _ollama_state["last_error"] = "启动 Ollama 进程失败：%s" % e
                return False
    # 冷启动时 GPU 初始化可能要 10 秒以上，边等边探测
    deadline = time.monotonic() + max(1.0, wait_seconds)
    while time.monotonic() < deadline:
        if _probe_local_any(base_url, timeout=0.35):
            return True
        if proc is not None and proc.poll() is not None:
            # 进程已退出：可能是端口被其它程序占用，或已有 Ollama 实例但未响应
            with _ollama_state["lock"]:
                if _ollama_state.get("proc") is proc:
                    _ollama_state["proc"] = None
            _ollama_state["last_error"] = "Ollama 进程启动后立即退出：端口 11434 可能被其它程序占用，或已有 Ollama 实例未能响应"
            return False
        time.sleep(0.2)
    # 超时：若启动的进程仍未就绪，结束它以便下次重试重新拉起
    with _ollama_state["lock"]:
        if proc is not None and _ollama_state.get("proc") is proc:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
            _ollama_state["proc"] = None
    _ollama_state["last_error"] = "启动超时：已启动 Ollama 进程但服务迟迟未就绪，请稍后重试或检查 11434 端口占用"
    return False


# ---- 任务结束/失败反馈：Windows 原生通知 + 柔和提示音 ----

_NIM_ADD = 0
_NIM_MODIFY = 1
_NIM_DELETE = 2
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004
_NIF_INFO = 0x00000010
_NIIF_INFO = 0x00000001
_NIIF_ERROR = 0x00000003
_NIIF_NOSOUND = 0x00000010  # 气泡/Toast 不播放 Windows 系统提示音（由应用自定义柔和提示音代替）
_NOTIFY_UID = 0x5632444E


class _NotifyGuid(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NotifyIconDataW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("hWnd", ctypes.c_void_p),
        ("uID", ctypes.c_uint32),
        ("uFlags", ctypes.c_uint32),
        ("uCallbackMessage", ctypes.c_uint32),
        ("hIcon", ctypes.c_void_p),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.c_uint32),
        ("dwStateMask", ctypes.c_uint32),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeout", ctypes.c_uint32),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.c_uint32),
        ("guidItem", _NotifyGuid),
        ("hBalloonIcon", ctypes.c_void_p),
    ]


try:
    _shell32 = ctypes.windll.shell32
    _shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint32, ctypes.POINTER(_NotifyIconDataW)]
    _shell32.Shell_NotifyIconW.restype = ctypes.c_int
    _user32.LoadIconW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _user32.LoadIconW.restype = ctypes.c_void_p
except Exception:  # noqa: BLE001
    _shell32 = None

_notify_lock = threading.Lock()
_notify_hwnd = 0
_notify_icon_hwnd = 0
_notify_icon_added = False
_notify_seq = 0
_notify_sound_lock = threading.Lock()


def _set_notify_hwnd(hwnd):
    global _notify_hwnd
    try:
        _notify_hwnd = int(hwnd or 0)
    except Exception:  # noqa: BLE001
        _notify_hwnd = 0


def _notify_icon():
    try:
        return _user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
    except Exception:  # noqa: BLE001
        return None


def _notify_delete_locked():
    """在持有 _notify_lock 的前提下移除通知区图标。"""
    global _notify_icon_added, _notify_icon_hwnd
    if not _shell32 or not _notify_icon_added or not _notify_icon_hwnd:
        _notify_icon_added = False
        return
    try:
        nid = _NotifyIconDataW()
        nid.cbSize = ctypes.sizeof(_NotifyIconDataW)
        nid.hWnd = ctypes.c_void_p(_notify_icon_hwnd)
        nid.uID = _NOTIFY_UID
        _shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
    except Exception:  # noqa: BLE001
        pass
    _notify_icon_added = False
    _notify_icon_hwnd = 0


def _notify_cleanup_later(seq):
    time.sleep(12.0)
    try:
        with _notify_lock:
            if _notify_seq == seq:
                _notify_delete_locked()
    except Exception:  # noqa: BLE001
        pass


def _win_notify(title, message, ok=True):
    """弹出 Windows 原生右下角通知（Shell_NotifyIcon 气泡/Toast 通知）。"""
    if os.name != "nt" or not _shell32:
        return False
    title = str(title or "").replace("\r", " ").replace("\n", " ")[:63]
    message = str(message or "").replace("\r", " ").replace("\n", " ")[:255]
    if not title and not message:
        return False
    try:
        with _notify_lock:
            global _notify_icon_added, _notify_icon_hwnd, _notify_seq
            hwnd = _notify_hwnd
            if not hwnd:
                return False
            if _notify_icon_hwnd and _notify_icon_hwnd != hwnd:
                _notify_delete_locked()
            icon = _notify_icon()
            nid = _NotifyIconDataW()
            nid.cbSize = ctypes.sizeof(_NotifyIconDataW)
            nid.hWnd = ctypes.c_void_p(hwnd)
            nid.uID = _NOTIFY_UID
            nid.hIcon = ctypes.c_void_p(icon) if icon else None
            nid.szTip = "视频转文档"
            if not _notify_icon_added:
                nid.uFlags = _NIF_ICON | _NIF_TIP
                if not _shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)):
                    # 图标可能已存在（例如上一次未清理），尝试直接修改
                    pass
                _notify_icon_added = True
                _notify_icon_hwnd = hwnd
            nid2 = _NotifyIconDataW()
            nid2.cbSize = ctypes.sizeof(_NotifyIconDataW)
            nid2.hWnd = ctypes.c_void_p(hwnd)
            nid2.uID = _NOTIFY_UID
            nid2.uFlags = _NIF_INFO
            nid2.szInfoTitle = title
            nid2.szInfo = message
            nid2.dwInfoFlags = (_NIIF_INFO if ok else _NIIF_ERROR) | _NIIF_NOSOUND
            nid2.uTimeout = 10000
            if not _shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(nid2)):
                return False
            _notify_seq += 1
            seq = _notify_seq
        threading.Thread(target=_notify_cleanup_later, args=(seq,), daemon=True, name="v2d-notify-clean").start()
        return True
    except Exception:  # noqa: BLE001
        return False


def _notify_cleanup():
    try:
        with _notify_lock:
            _notify_delete_locked()
    except Exception:  # noqa: BLE001
        pass


def _notify_wav_path(ok):
    import tempfile

    name = "v2d_notify_success.wav" if ok else "v2d_notify_fail.wav"
    return os.path.join(tempfile.gettempdir(), name)


def _write_notify_wav(path, notes):
    """把若干柔和正弦音符合成轻柔提示音（低音量、慢起音、指数衰减），避免刺耳。"""
    import math
    import struct
    import wave

    rate = 44100
    total = max(start + dur for _freq, start, dur in notes)
    count = int(total * rate) + 1
    buf = [0.0] * count
    for freq, start, dur in notes:
        n0 = int(start * rate)
        n = int(dur * rate)
        for i in range(n):
            t = i / rate
            attack = 1.0 - math.exp(-t / 0.018)
            decay = math.exp(-t / (dur * 0.38))
            release = min(1.0, max(0.0, (dur - t) / 0.09))
            env = attack * decay * release
            tone = math.sin(2.0 * math.pi * freq * t) + 0.10 * math.sin(4.0 * math.pi * freq * t)
            idx = n0 + i
            if idx < count:
                buf[idx] += 0.20 * env * tone
    peak = max(1e-9, max(abs(v) for v in buf))
    scale = min(1.0, 0.26 / peak)
    frames = bytearray()
    for v in buf:
        s = max(-1.0, min(1.0, v * scale))
        frames += struct.pack("<h", int(s * 32767))
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))
    os.replace(tmp, path)


def _ensure_notify_sound(ok):
    path = _notify_wav_path(ok)
    with _notify_sound_lock:
        if os.path.isfile(path) and os.path.getsize(path) > 1000:
            return path
        if ok:
            # 上行三音 C5-E5-G5：轻柔和弦式提示成功
            notes = [(523.25, 0.0, 0.42), (659.25, 0.13, 0.42), (783.99, 0.26, 0.48)]
        else:
            # 下行两音 G4-E4：柔和提示失败，不刺耳
            notes = [(392.00, 0.0, 0.45), (329.63, 0.16, 0.52)]
        _write_notify_wav(path, notes)
    return path


def _play_notify_sound(ok=True):
    if os.name != "nt":
        return False
    try:
        import winsound

        path = _ensure_notify_sound(bool(ok))
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        return True
    except Exception:  # noqa: BLE001
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_OK if ok else winsound.MB_ICONHAND)
            return True
        except Exception:  # noqa: BLE001
            return False


def _notify_task_result(ok, title, message):
    """任务完成/失败统一反馈：仅播放应用自定义的柔和提示音（系统通知静音显示）。"""
    try:
        _play_notify_sound(bool(ok))
    except Exception:  # noqa: BLE001
        pass
    try:
        _win_notify(title, message, bool(ok))
    except Exception:  # noqa: BLE001
        pass


# ---- 本地 AI 教程：一键下载 / 一键运行 / 一键清理 ----

_WINGET_OLLAMA_CMD = (
    "winget install --id Ollama.Ollama -e --accept-package-agreements "
    "--accept-source-agreements --disable-interactivity"
)
_OLLAMA_MODELS = ("qwen3-vl:8b", "qwen2.5vl:7b", "qwen2.5:7b-instruct-q4_K_M")

_ollama_download_state = {
    "lock": threading.Lock(),
    "thread": None,
    "cancel": None,
    "running": False,
    "done": False,
    "ok": False,
    "error": "",
    "failure": None,
    "path": "",
    "downloaded": 0,
    "total": 0,
}

_tutorial_state = {
    "lock": threading.Lock(),
    "proc": None,
    "thread": None,
    "stop": None,
    "running": False,
    "done": True,
    "cmd": "",
    "lines": [],
    "progress": None,
    "failure": None,
    "returncode": None,
    "error": "",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_TUTORIAL_PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")


def _strip_ansi(text):
    return _ANSI_RE.sub("", str(text or ""))


def _mk_failure(reason, suggestion="", detail=""):
    return {
        "reason": str(reason or "操作未成功完成"),
        "suggestion": str(suggestion or ""),
        "detail": str(detail or ""),
    }


_FAILURE_RULES = [
    (r"视频不存在|no such file.*\.(mp4|mkv|avi|mov|flv|wmv|m4v|ts|webm)|video.*not found", "视频文件不存在或无法读取", "请重新选择视频文件后再运行。"),
    (r"未找到 ffmpeg|ffmpeg.*not found|ffmpeg.*(no such file|不存在)|找不到 ffmpeg", "未找到 ffmpeg 视频处理组件", "请确认程序目录完整或重新安装程序后重试。"),
    (r"没有抽到有效画面|抽帧失败|no frames", "无法从视频中抽取画面", "请确认视频文件完整可播放；也可在「参数设置」页调整抽帧参数后重试。"),
    (r"语音转写失败|ctranslate2|whisper.*(error|failed|异常|失败|not found|cannot|无法|missing)|faster[-_ ]whisper.*(error|failed|异常|失败|not found|cannot|无法|missing)", "语音转写失败", "请检查 models/faster-whisper-medium 是否完整，或在「参数设置」页改用 OCR 模式后重试。"),
    (r"out of memory|cuda.*memory|cudamalloc|显存不足|allocation failed|\boom\b", "显存不足，模型无法加载", "请关闭占用显卡的程序，或在「参数设置」页降低视觉帧预算/宽度，或改用较小的视觉模型后重试。"),
    (r"llama-server process has terminated|llama-server.*(terminated|exited|exit status)|exit status 5\b|status code:\s*500|internal server error", "本地 AI 推理进程异常退出", "请到「参数设置」页点击「停止服务」再点击「启动服务」重启 Ollama（或在任务栏退出 Ollama 后重新打开）后重试；若仍失败，请关闭占用显卡的程序后重试。"),
    (r"connection refused|failed to connect|connecterror|connection error|apiconnectionerror|cannot connect|无法连接|econnrefused", "无法连接本地 Ollama 服务", "请在「参数设置」页点「启动服务」，或在「本地 AI 教程」一键运行 ollama serve 后再试。"),
    (r"model .*not found|model .*does not exist|pull model manifest|找不到.*模型|模型不存在|unsupported model|不支持的模型", "找不到所需模型（可能尚未下载）", "请到「本地 AI 教程」下载所需模型，或在「参数设置」页重新选择已下载的模型。"),
    (r"disk full|no space left|not enough space|errno 28|磁盘空间不足", "磁盘空间不足", "请清理模型或输出所在磁盘的空间后重试。"),
    (r"permission denied|access is denied|winerror 5|拒绝访问|permissionerror", "没有写入权限或文件被占用", "请关闭已打开的输出文档，或更换输出路径后重试。"),
    (r"no module named|modulenotfounderror|importerror|缺少依赖|缺少.*(docx|ollama)", "运行环境缺少必要组件", "请重新运行 setup.bat 安装依赖，并确认使用项目 .venv 启动程序。"),
    (r"未找到 winget|winget.*(not recognized|找不到|不是内部或外部命令)", "未找到 winget 包管理器", "请改用「一键下载安装包」下载 OllamaSetup.exe 后运行安装。"),
    (r"未检测到可运行的 ollama|未能启动本机 ollama|ollama.*not installed|未检测到 ollama|未在本机检测到 ollama", "未检测到可用的 Ollama 服务", "请先安装 Ollama（可用「一键下载安装包」或 winget），安装完成后再重试。"),
    (r"timed out|timeout|超时", "操作超时", "请检查网络连接是否稳定后重试；模型下载中断后重新点击会自动续传。"),
    (r"\btls\b|\bssl\b|handshake|no such host|getaddrinfo|name or service not known|proxyerror|bad proxy|dns", "网络连接异常", "请检查网络连接或代理设置后重试。"),
    (r"http error 5\d\d|service unavailable|bad gateway|500 server", "下载服务器暂时不可用", "请稍后重试；若持续失败，可更换网络或到 Ollama 官网手动下载。"),
    (r"http error 4\d\d|\b403\b|\b404\b", "下载地址无效或资源不可用", "请检查网络后重试；也可到 Ollama 官网手动下载安装包。"),
    (r"already installed|已安装", "程序可能已经安装", "可先确认本机 Ollama 状态；如已安装可直接进入下载模型的步骤。"),
]


def _failure_detail(lines, returncode=None):
    arr = [str(x).strip() for x in (lines or []) if str(x).strip()]
    tb = next((i for i, x in enumerate(arr) if "Traceback (most recent call last)" in x), None)
    if tb is not None:
        picked = arr[tb: tb + 40]
    else:
        errs = [
            x
            for x in arr
            if re.search(r"(?i)\[error\]|traceback|error:|exception|failed|错误|失败|异常|无法|not found", x)
        ]
        picked = errs[-6:] if errs else arr[-8:]
    if len(picked) > 12:
        picked = picked[-12:]
    detail = "\n".join(picked).strip()
    if returncode is not None:
        detail = (detail + "\n" if detail else "") + "退出码：%s" % returncode
    return detail[:4000]


def _diagnose_failure(lines=None, returncode=None, kind="convert", out_exists=None):
    """把原始报错/日志翻译成用户可读的失败原因 + 处理建议 + 可复制的技术详情。"""
    text_lines = [str(x).strip() for x in (lines or []) if str(x).strip()]
    text = "\n".join(text_lines)
    # 优先在报错段（Traceback/错误行）里匹配，避免日志前面的正常输出（如 [asr] 权重路径）造成误判
    tb_idx = next((i for i, x in enumerate(text_lines) if "Traceback (most recent call last)" in x), None)
    if tb_idx is not None:
        focus_lines = text_lines[tb_idx:]
    else:
        err_lines = [
            x
            for x in text_lines
            if re.search(r"(?i)\[error\]|error:|exception|traceback|failed|失败|异常|无法|not found", x)
        ]
        focus_lines = err_lines[-8:] if err_lines else text_lines[-8:]
    focus_text = "\n".join(focus_lines)
    for scope in (focus_text, text):
        for pat, reason, suggestion in _FAILURE_RULES:
            if re.search(pat, scope, flags=re.I):
                return _mk_failure(reason, suggestion, _failure_detail(text_lines, returncode))
    if kind == "convert" and returncode == 0 and out_exists is False:
        reason = "转换已结束，但未生成 Word 文档"
        suggestion = "请检查输出路径是否可写，或关闭占用文件的 Word 后重试。"
    elif kind == "download":
        reason = "安装包下载失败"
        suggestion = "请检查网络连接后重试；也可以到 Ollama 官网手动下载 OllamaSetup.exe。"
    elif kind == "delete":
        reason = "删除模型失败"
        suggestion = "请确认 Ollama 服务正在运行、该模型未被占用后重试。"
    elif kind == "tutorial":
        reason = "操作未成功完成"
        suggestion = "请检查网络连接与磁盘空间后重试；若仍失败，可复制失败信息查看详细报错。"
    else:
        reason = "转换过程中出现异常，未能生成文档"
        suggestion = "请确认视频、模型与 Ollama 服务正常后重试；若仍失败，可复制失败信息查看详细报错。"
    # 后端已有的明确中文提示（非技术报错）直接作为原因
    m = re.search(r"\[error\]\s*([^\n]+)", text)
    if m:
        msg = m.group(1).strip()
        if re.search(r"[\u4e00-\u9fff]", msg) and not re.search(r"traceback|exception|error:|\berrno\b", msg, re.I):
            reason = msg
    return _mk_failure(reason, suggestion, _failure_detail(text_lines, returncode))


def _downloads_dir():
    """本机“下载”文件夹（优先读 Windows 已知文件夹，失败时退回 ~/Downloads）。"""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                val = str(winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
            val = os.path.expandvars(val).strip()
            if val:
                return val
        except Exception:  # noqa: BLE001
            pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


def _ollama_installer_path():
    return os.path.join(_downloads_dir(), "OllamaSetup.exe")


def _ollama_download_urls():
    env = os.environ.get("V2D_OLLAMA_SETUP_URL", "").strip()
    urls = []
    if env:
        urls.append(env)
    urls.append("https://ollama.com/download/OllamaSetup.exe")
    return urls


def _ollama_download_info():
    path = _ollama_installer_path()
    with _ollama_download_state["lock"]:
        st = dict(_ollama_download_state)
    exists = os.path.isfile(path)
    size = 0
    if exists:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
    running = bool(st.get("running"))
    downloaded = int(st.get("downloaded") or 0) if running else (size if exists else 0)
    total = int(st.get("total") or 0) if running else (size if exists else 0)
    percent = 0
    if total > 0:
        percent = max(0, min(100, int(downloaded * 100 / total)))
    elif exists and not running:
        percent = 100
    return {
        "running": running,
        "done": bool(st.get("done")),
        "ok": bool(st.get("ok")),
        "error": st.get("error") or "",
        "path": path,
        "exists": exists,
        "size": int(size),
        "downloaded": downloaded,
        "total": total,
        "percent": percent,
        "failure": st.get("failure"),
    }


def _ollama_download_worker(urls, path, part, cancel):
    ok = False
    error = ""
    last_err = None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Video2Doc/1.0",
            "Accept": "*/*",
        }
        for url in urls:
            if cancel.is_set():
                break
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=30) as resp:
                    total = 0
                    try:
                        total = int(resp.headers.get("Content-Length") or 0)
                    except Exception:  # noqa: BLE001
                        total = 0
                    with _ollama_download_state["lock"]:
                        _ollama_download_state["total"] = total
                        _ollama_download_state["downloaded"] = 0
                    with open(part, "wb") as fh:
                        while True:
                            if cancel.is_set():
                                break
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            fh.write(chunk)
                            with _ollama_download_state["lock"]:
                                _ollama_download_state["downloaded"] += len(chunk)
                if cancel.is_set():
                    break
                sz = os.path.getsize(part) if os.path.isfile(part) else 0
                if sz <= 0:
                    raise RuntimeError("下载内容为空")
                if total and sz != total:
                    raise RuntimeError("下载不完整（%s/%s 字节）" % (sz, total))
                os.replace(part, path)
                ok = True
                last_err = None
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
                try:
                    if os.path.isfile(part):
                        os.remove(part)
                except OSError:
                    pass
        if cancel.is_set():
            error = "已取消下载"
        elif not ok:
            error = "下载失败：%s" % (last_err if last_err else "未知错误")
    except Exception as e:  # noqa: BLE001
        error = "下载失败：%s" % e
    finally:
        if not ok:
            try:
                if os.path.isfile(part):
                    os.remove(part)
            except OSError:
                pass
        size = 0
        if ok:
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
        with _ollama_download_state["lock"]:
            _ollama_download_state["running"] = False
            _ollama_download_state["done"] = True
            _ollama_download_state["ok"] = ok
            _ollama_download_state["error"] = error
            _ollama_download_state["thread"] = None
            fail = None
            if ok:
                _ollama_download_state["downloaded"] = size
                _ollama_download_state["total"] = size
                _ollama_download_state["path"] = path
            elif not cancel.is_set() and error:
                fail = _diagnose_failure([error], 1, kind="download")
            _ollama_download_state["failure"] = fail
        # 下载完成/失败反馈（用户主动取消不提示）
        if ok:
            _notify_task_result(True, "Ollama 安装包下载成功", "已保存到：%s" % path)
        elif not cancel.is_set() and error:
            _notify_task_result(False, "Ollama 安装包下载失败", (fail or {}).get("reason") or "请检查网络后重试")


def _ollama_download_start():
    path = _ollama_installer_path()
    part = path + ".part"
    cancel = threading.Event()
    with _ollama_download_state["lock"]:
        if _ollama_download_state["running"]:
            return {"ok": False, "error": "安装包正在下载中", "path": path}
        _ollama_download_state.update(
            {
                "running": True,
                "done": False,
                "ok": False,
                "error": "",
                "failure": None,
                "path": path,
                "downloaded": 0,
                "total": 0,
                "cancel": cancel,
            }
        )
    t = threading.Thread(
        target=_ollama_download_worker,
        args=(_ollama_download_urls(), path, part, cancel),
        daemon=True,
        name="v2d-ollama-dl",
    )
    with _ollama_download_state["lock"]:
        _ollama_download_state["thread"] = t
    t.start()
    return {"ok": True, "path": path}


def _ollama_download_cancel():
    with _ollama_download_state["lock"]:
        cancel = _ollama_download_state.get("cancel")
        running = bool(_ollama_download_state["running"])
    if cancel is not None:
        cancel.set()
    return {"ok": True, "cancelling": running}


def _tutorial_log(line):
    text = str(line).rstrip("\r\n")
    if not text:
        return
    with _tutorial_state["lock"]:
        lines = _tutorial_state["lines"]
        if not lines or lines[-1] != text:
            lines.append(text)
        pr = _tutorial_state.get("progress")
        if isinstance(pr, dict):
            m = _TUTORIAL_PERCENT_RE.search(text)
            if m:
                try:
                    pct = max(0, min(100, int(float(m.group(1)))))
                except (TypeError, ValueError):
                    pct = None
                if pct is not None:
                    pr["percent"] = pct
                    pr["text"] = text[:180]


def _tutorial_reader(proc):
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    buf = ""
    try:
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            if isinstance(chunk, bytes):
                chunk = decoder.decode(chunk)
            buf += chunk
            parts = re.split(r"[\r\n]+", buf)
            buf = parts.pop() if parts else ""
            for part in parts:
                clean = _strip_ansi(part).strip()
                if clean:
                    _tutorial_log(clean)
        buf += decoder.decode(b"", final=True)
        clean = _strip_ansi(buf).strip()
        if clean:
            _tutorial_log(clean)
    except Exception as e:  # noqa: BLE001
        _tutorial_log("[error] 读取输出失败：%s" % e)


def _spawn_tutorial_process(argv, env=None):
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "env": env,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs["startupinfo"] = si
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(argv, **kwargs)


def _find_winget_exe():
    found = shutil.which("winget")
    if found and os.path.isfile(found):
        return found
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            cand = os.path.join(local, "Microsoft", "WindowsApps", "winget.exe")
            if os.path.isfile(cand):
                return cand
    return None


def _kill_ollama_processes():
    """结束本机 Ollama 服务/托盘进程，返回是否结束过任何进程。"""
    stopped = False
    with _ollama_state["lock"]:
        proc = _ollama_state.get("proc")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            stopped = True
        _ollama_state["proc"] = None
    if os.name == "nt":
        for image in ("ollama.exe", "ollama app.exe", "ollama_llama_server.exe"):
            try:
                r = subprocess.run(
                    ["taskkill", "/F", "/T", "/IM", image],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                )
                if r.returncode == 0:
                    stopped = True
            except Exception:  # noqa: BLE001
                pass
    else:
        try:
            r = subprocess.run(
                ["pkill", "-f", "ollama"],
                timeout=5,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if r.returncode == 0:
                stopped = True
        except Exception:  # noqa: BLE001
            pass
    return stopped


def _find_ollama_uninstall_entries():
    """Windows：返回卸载注册表里所有 Ollama 相关条目（字典列表）。"""
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:  # noqa: BLE001
        return []
    entries = []
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for root, path in roots:
        try:
            key = winreg.OpenKey(root, path)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(key)[0]
            for i in range(count):
                try:
                    with winreg.OpenKey(key, winreg.EnumKey(key, i)) as k:
                        try:
                            disp = str(winreg.QueryValueEx(k, "DisplayName")[0])
                        except OSError:
                            continue
                        if "ollama" not in disp.lower():
                            continue
                        vals = {"DisplayName": disp}
                        for name in ("UninstallString", "QuietUninstallString", "InstallLocation", "DisplayIcon"):
                            try:
                                vals[name] = str(winreg.QueryValueEx(k, name)[0])
                            except OSError:
                                pass
                        entries.append(vals)
                except OSError:
                    continue
        finally:
            try:
                key.Close()
            except Exception:  # noqa: BLE001
                pass
    return entries


def _split_windows_command(raw):
    """拆分 Windows 命令行（支持带引号路径与空格），返回 (exe, args 列表)。"""
    s = str(raw or "").strip()
    if not s:
        return "", []
    if s.startswith('"'):
        end = s.find('"', 1)
        if end < 0:
            exe = s.strip('"')
            rest = ""
        else:
            exe = s[1:end]
            rest = s[end + 1 :].strip()
    else:
        low = s.lower()
        idx = low.find(".exe")
        if idx >= 0:
            exe = s[: idx + 4].strip()
            rest = s[idx + 4 :].strip()
        else:
            parts = s.split(None, 1)
            exe = parts[0].strip('"')
            rest = parts[1].strip() if len(parts) > 1 else ""
    args = []
    if rest:
        try:
            import shlex

            args = shlex.split(rest, posix=False)
        except Exception:  # noqa: BLE001
            args = rest.split()
    args = [a.strip('"') for a in args if a and a.strip('"')]
    return exe.strip('"'), args


def _run_ollama_uninstaller(entry):
    raw = entry.get("QuietUninstallString") or entry.get("UninstallString") or ""
    exe, args = _split_windows_command(raw)
    if not exe:
        return False, "未找到卸载程序"
    exe = os.path.expandvars(exe)
    if not os.path.isfile(exe):
        return False, "卸载程序不存在：%s" % exe
    name = os.path.basename(exe).lower()
    low_args = [a.lower() for a in args]
    final_args = list(args)
    if name.startswith("msiexec"):
        if "/qn" not in low_args and "/quiet" not in low_args:
            final_args += ["/qn", "/norestart"]
    elif not entry.get("QuietUninstallString"):
        if "unins" in name:
            if "/verysilent" not in low_args:
                final_args += ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
        elif "uninstall" in name or "uninst" in name:
            if "/s" not in low_args:
                final_args += ["/S"]
    try:
        r = subprocess.run(
            [exe] + final_args,
            timeout=120,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0,
        )
        if r.returncode in (0, 1641, 3010):
            return True, ""
        return False, "卸载程序退出码 %s" % r.returncode
    except subprocess.TimeoutExpired:
        return False, "卸载超时"
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _remove_file_force(path):
    try:
        if os.path.isfile(path):
            os.remove(path)
            return True, ""
        return False, ""
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _remove_dir_tree(path):
    if not os.path.isdir(path):
        return False, ""
    try:
        shutil.rmtree(path)
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _remove_dir_retry(path, attempts=4, delay=1.0):
    last = ""
    for _ in range(max(1, attempts)):
        if not os.path.isdir(path):
            return True, ""
        ok, msg = _remove_dir_tree(path)
        if ok:
            return True, ""
        last = msg
        time.sleep(delay)
    return (False, last) if os.path.isdir(path) else (True, "")


def _convert_reader(proc, log_path):
    """后台读取 video2doc_long.py 的 stdout，按行写入共享状态与磁盘日志。"""
    log_fh = None
    try:
        log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        log_fh = None
    try:
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            parsed = _parse_convert_line(line)
            with _convert_state["lock"]:
                _convert_state["lines"].append(line)
                if parsed:
                    if "percent" in parsed:
                        _convert_state["progress"] = parsed
                    elif "tokens" in parsed:
                        _convert_state["tokens"] = parsed["tokens"]
            if log_fh is not None:
                try:
                    log_fh.write(raw)
                except Exception:  # noqa: BLE001
                    pass
    except Exception as e:  # noqa: BLE001
        with _convert_state["lock"]:
            _convert_state["lines"].append(f"[error] 读取日志失败：{e}")
    finally:
        try:
            proc.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            rc = proc.wait()
        except Exception:  # noqa: BLE001
            rc = -1
        with _convert_state["lock"]:
            _convert_state["running"] = False
            _convert_state["done"] = True
            _convert_state["returncode"] = rc
            _convert_state["finished_at"] = time.time()
            stopped = bool(_convert_state.get("stopped"))
            out = str(_convert_state.get("out") or "")
            video = str(_convert_state.get("video") or "")
            out_exists = bool(out and os.path.isfile(out))
            fail = None
            if not stopped and not (rc == 0 and out_exists):
                fail = _diagnose_failure(
                    list(_convert_state.get("lines") or []), rc, kind="convert", out_exists=out_exists
                )
            _convert_state["failure"] = fail
            pg = _convert_state.get("progress")
            if rc == 0 and out_exists and not stopped:
                new_pg = dict(pg) if isinstance(pg, dict) else {"percent": 100, "label": "转换完成", "text": ""}
                new_pg.update({"percent": 100, "label": "转换完成", "done": True})
                _convert_state["progress"] = new_pg
            elif isinstance(pg, dict):
                new_pg = dict(pg)
                new_pg["done"] = True
                _convert_state["progress"] = new_pg
        if log_fh is not None:
            try:
                log_fh.write("\n[log] 进程结束。\n")
                log_fh.flush()
                log_fh.close()
            except Exception:  # noqa: BLE001
                pass
        # 转换结束反馈（用户主动停止不提示）
        if not stopped:
            video_name = os.path.basename(video) if video else "转换任务"
            if rc == 0 and out_exists:
                _notify_task_result(True, "视频转换成功", "已生成 Word 文档：%s" % os.path.basename(out))
            else:
                reason = (fail or {}).get("reason") or ("未生成输出文档" if rc == 0 else ("退出码 %s" % rc))
                _notify_task_result(False, "视频转换失败", "%s：%s" % (video_name, reason))


class ConfigApi:
    """暴露给前端 window.pywebview.api 的接口。"""

    def __init__(self):
        # 必须用私有名：pywebview 生成 JS API 时会递归遍历 js_api 的所有公开属性，
        # 若这里叫 window，它会从后台线程钻进 WinForms/WebView2 对象做跨线程 COM 调用，
        # 轻则满屏 AccessibilityObject 报错，重则卡死 UI 线程（窗口「未响应」）。
        self._window = None
        # 窗口操作串行化：js_api 每次调用都在独立线程里跑，
        # 并发的窗口更新会读到过期状态。
        self._win_lock = threading.Lock()
        # 标题栏双击检测（系统双击时间/矩形）：原生移动循环会接管并吃掉 mouseup，
        # 页面收不到 click/dblclick，只能在后端按同一套系统阈值还原双击最大化。
        self._last_drag_click = (0.0, 0, 0)

    # ---- 文件选择 ----
    def choose_video(self):
        try:
            paths = self._window.create_file_dialog(
                webview.FileDialog.OPEN,
                allow_multiple=False,
                file_types=VIDEO_TYPES,
            )
        except Exception:
            return None
        if not paths:
            return None
        path = paths[0] if isinstance(paths, (list, tuple)) else paths
        p = Path(path)
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        return {"name": p.name, "size": size, "path": str(p)}

    # ---- 配置读写 ----
    def load_config(self):
        cfg = dict(DEFAULT_CONFIG)
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for key in DEFAULT_CONFIG:
                    if key in saved:
                        cfg[key] = saved[key]
        except (OSError, ValueError):
            pass
        cfg["_config_path"] = str(CONFIG_PATH)
        return cfg

    def save_config(self, cfg):
        if not isinstance(cfg, dict):
            return {"ok": False, "error": "配置格式错误"}
        clean = {}
        for key in DEFAULT_CONFIG:
            value = cfg.get(key, DEFAULT_CONFIG[key])
            clean[key] = str(value).strip() if isinstance(value, str) else value
        try:
            CONFIG_PATH.write_text(
                json.dumps(clean, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(CONFIG_PATH)}

    # ---- Ollama 连通性测试（在 Python 侧做，避免 WebView 跨域限制）----
    def test_ollama(self, url=None):
        base = (url or self._configured_ollama_url()).strip().rstrip("/")
        if not base:
            return {"ok": False, "error": "地址为空"}
        # 本机地址：并行探测 localhost/127.0.0.1/[::1]，并使用实际可达的回环地址，避免 localhost 双地址回退等待
        if _is_local_ollama_url(base):
            found = _resolve_local_url(base, timeout=0.5)
            if not found:
                if not _find_ollama_exe():
                    msg = "未在本机检测到 ollama 可执行文件，请先安装 Ollama"
                else:
                    msg = "Ollama 服务未运行，请到「参数设置」页点击「启动服务」"
                return {"ok": False, "error": msg, "url": base}
            base = found
        try:
            req = urllib.request.Request(base + "/api/tags")
            with _ollama_opener(base).open(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            models = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
            return {"ok": True, "models": models, "url": base}
        except Exception as e:  # noqa: BLE001 — 面向用户的错误信息，原样透出
            return {"ok": False, "error": str(e), "url": base}

    # ---- Ollama 服务状态 / 启动 / 停止 ----
    def _configured_ollama_url(self):
        cfg = self.load_config()
        return str(cfg.get("ollama_url") or DEFAULT_CONFIG["ollama_url"]).strip().rstrip("/")

    def _ollama_base(self):
        return _detect_ollama_url(configured=self._configured_ollama_url(), probe=True)

    def ollama_status(self):
        configured = self._configured_ollama_url()
        found = _find_reachable_ollama_url(configured=configured)
        base = found or configured
        running = bool(found)
        exe = _ollama_state.get("exe") or _find_ollama_exe() or ""
        models = _fetch_ollama_models(found) if running else None
        if running and models is None:
            running = False
        return {
            "ok": True,
            "running": bool(running),
            "local": _is_local_ollama_url(base),
            # 只返回真实可用的服务地址：未连接时为空，不用配置默认值冒充
            "url": found if running else "",
            "configured": configured,
            "exe": str(exe),
            "models": models if running and models is not None else [],
        }

    def start_ollama(self):
        base = self._configured_ollama_url()
        if not _is_local_ollama_url(base):
            return {
                "ok": False,
                "running": _probe_ollama(base),
                "error": "当前配置的是远程 Ollama 地址，无需启动本机服务",
            }
        ok = _ensure_ollama_running(base, wait_seconds=30.0)
        if not ok:
            return {
                "ok": False,
                "running": _probe_local_any(base, timeout=0.35),
                "url": "",
                "error": _ollama_state.get("last_error") or "未能启动本机 Ollama 服务",
            }
        return {
            "ok": True,
            "running": True,
            "url": _detect_ollama_url(configured=base, probe=True),
            "error": "",
        }

    def stop_ollama(self):
        base = self._configured_ollama_url()
        if not _is_local_ollama_url(base):
            return {"ok": False, "running": _probe_ollama(base), "error": "当前配置的是远程 Ollama 地址，无法停止远端服务"}
        stopped_any = _kill_ollama_processes()
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and _probe_local_any(base, timeout=0.3):
            time.sleep(0.2)
        running = _probe_local_any(base, timeout=0.3)
        if running:
            return {"ok": False, "running": True, "error": "Ollama 服务仍在运行，未能停止（可能由系统服务或其它进程托管）"}
        return {"ok": True, "running": False, "stopped": stopped_any or True}

    # ---- 本地 AI 教程：一键下载 / 一键运行命令 / 一键清理 ----
    def tutorial_info(self):
        try:
            cfg = self.load_config()
        except Exception:  # noqa: BLE001
            cfg = {}
        configured = str(cfg.get("ollama_url") or DEFAULT_CONFIG["ollama_url"]).strip().rstrip("/")
        exe = _ollama_state.get("exe") or _find_ollama_exe() or ""
        local = _is_local_ollama_url(configured)
        running = False
        actual_url = ""
        if local:
            if _probe_local_any(configured, timeout=0.25):
                running = True
                actual_url = _detect_ollama_url(configured=configured, probe=True)
        else:
            if _probe_ollama(configured, timeout=0.5):
                running = True
                actual_url = configured
        downloads = _downloads_dir()
        models_dir = os.path.join(os.path.expanduser("~"), ".ollama")
        models = []
        if running:
            fetched = _fetch_ollama_models(actual_url or configured, timeout=1.5)
            models = fetched if fetched is not None else _disk_ollama_models(models_dir)
        else:
            models = _disk_ollama_models(models_dir)
        with _tutorial_state["lock"]:
            job = {
                "running": bool(_tutorial_state["running"]),
                "done": bool(_tutorial_state["done"]),
                "cmd": _tutorial_state.get("cmd", ""),
                "returncode": _tutorial_state.get("returncode"),
                "error": _tutorial_state.get("error", ""),
            }
        return {
            "ok": True,
            "installed": bool(exe),
            "exe": str(exe),
            "running": bool(running),
            "local": local,
            "url": actual_url,
            "downloads_dir": downloads,
            "models_dir": models_dir,
            "models_exists": os.path.isdir(models_dir),
            "models": models,
            "installer": _ollama_download_info(),
            "job": job,
        }

    def tutorial_delete_model(self, model=""):
        """删除单个已下载的 Ollama 模型（仅允许删除本机确实存在的模型）。"""
        def _bail(reason, suggestion="请刷新状态后重试。", detail=""):
            f = _mk_failure(reason, suggestion, detail or reason)
            return {"ok": False, "error": reason, "failure": f}

        name = str(model or "").strip()
        if not name:
            return _bail("未选择要删除的模型", "请刷新状态后重新操作。")
        if len(name) > 200 or any(ch in name for ch in ("\r", "\n", "\x00")):
            return _bail("模型名不合法", "请从本机已下载模型列表中选择后再操作。")
        base = self._ollama_base()
        local = _is_local_ollama_url(base)
        if local:
            if not _probe_local_any(base) and not _ensure_ollama_running(base, wait_seconds=35.0):
                return _bail("未检测到可用的 Ollama 服务", "请先启动 Ollama 服务后再删除模型。", "ensure_ollama_running failed")
            try:
                base = _detect_ollama_url(configured=base, probe=True)
            except Exception:  # noqa: BLE001
                pass
        elif not _probe_ollama(base):
            return _bail("Ollama 服务未连接", "请先启动 Ollama 服务后再删除模型。", "probe failed")
        local_models = None
        for _ in range(4):
            local_models = _fetch_ollama_models(base, timeout=3.0)
            if local_models is not None:
                break
            time.sleep(0.4)
        if local_models is None:
            return _bail("无法读取本机模型列表", "请确认 Ollama 服务正在运行后重试。", "fetch /api/tags failed")
        target = ""
        want = _normalize_model_name(name)
        for m in local_models:
            if m == name or _normalize_model_name(m) == want:
                target = m
                break
        if not target:
            return _bail("未找到已下载的模型：%s" % name, "请刷新状态后再试。")
        ok_del, err = _ollama_delete_model(base, target)
        if not ok_del:
            fail = _diagnose_failure([err or "删除模型失败"], 1, kind="delete")
            return {"ok": False, "error": fail["reason"], "failure": fail}
        remaining = _fetch_ollama_models(base, timeout=3.0)
        if remaining is None:
            remaining = [m for m in local_models if m != target]
        return {"ok": True, "removed": target, "models": remaining}

    def tutorial_download_start(self):
        return _ollama_download_start()

    def tutorial_download_cancel(self):
        return _ollama_download_cancel()

    def tutorial_run_installer(self):
        path = _ollama_installer_path()
        if not os.path.isfile(path):
            return {"ok": False, "error": "安装包尚未下载，请先点击「一键下载安装包」"}
        try:
            if hasattr(os, "startfile"):
                os.startfile(path)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
            return {"ok": True, "path": path}
        except Exception as e:  # noqa: BLE001
            return {
                "ok": False,
                "error": "无法启动安装程序，请手动打开下载文件夹运行安装包",
                "detail": str(e),
            }

    def tutorial_run(self, cmd=""):
        """一键运行教程里的命令（仅允许白名单内的安装/拉取/查看命令）。"""
        cmd = str(cmd or "").strip()
        argv = None
        kind = ""
        model = ""
        cmd_display = cmd
        if cmd in ("winget install --id Ollama.Ollama", _WINGET_OLLAMA_CMD):
            winget = _find_winget_exe()
            if not winget:
                return {"ok": False, "error": "未找到 winget，请使用「一键下载安装包」下载后运行安装包"}
            argv = [
                winget,
                "install",
                "--id",
                "Ollama.Ollama",
                "-e",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--disable-interactivity",
            ]
            kind = "winget"
            cmd_display = _WINGET_OLLAMA_CMD
        elif cmd == "ollama serve":
            kind = "serve"
        elif cmd == "ollama ps":
            exe = _find_ollama_exe()
            if not exe:
                return {"ok": False, "error": "未检测到 Ollama，请先安装（一键下载安装包或运行 winget 命令）"}
            argv = [exe, "ps"]
            kind = "ollama"
        elif cmd.startswith("ollama pull "):
            model = cmd[len("ollama pull ") :].strip()
            if model not in _OLLAMA_MODELS:
                return {"ok": False, "error": "不支持的模型拉取命令"}
            exe = _find_ollama_exe()
            if not exe:
                return {"ok": False, "error": "未检测到 Ollama，请先安装（一键下载安装包或运行 winget 命令）"}
            argv = [exe, "pull", model]
            kind = "pull"
        else:
            return {"ok": False, "error": "该命令不在教程允许的一键运行列表中"}

        stop_evt = threading.Event()

        def _run():
            rc = -1
            try:
                if kind == "serve":
                    base = self._ollama_base()
                    _tutorial_log("正在启动本机 Ollama 服务…")
                    if _ensure_ollama_running(base, wait_seconds=25.0):
                        url = _detect_ollama_url(configured=base, probe=True)
                        _tutorial_log("Ollama 服务已就绪：%s" % url)
                        rc = 0
                    else:
                        _tutorial_log("[error] 未能启动本机 Ollama 服务：未检测到可执行文件或启动超时")
                        rc = 1
                else:
                    env = os.environ.copy()
                    if kind in ("pull", "ollama"):
                        base = self._ollama_base()
                        env["OLLAMA_HOST"] = base
                        if kind == "pull":
                            _tutorial_log("检查本机 Ollama 服务…")
                            if not _ensure_ollama_running(base, wait_seconds=35.0):
                                _tutorial_log("[error] 未检测到可运行的 Ollama 服务，请先安装 Ollama")
                                rc = 1
                                return
                            if stop_evt.is_set():
                                rc = 1
                                return
                            _tutorial_log("Ollama 服务已就绪，开始执行：%s" % cmd_display)
                    proc = _spawn_tutorial_process(argv, env=env)
                    with _tutorial_state["lock"]:
                        _tutorial_state["proc"] = proc
                    if stop_evt.is_set():
                        try:
                            proc.kill()
                        except Exception:  # noqa: BLE001
                            pass
                    _tutorial_reader(proc)
                    rc = proc.wait()
                    _tutorial_log("命令结束，退出码 %s" % rc)
                    if rc == 0 and kind == "winget":
                        exe_now = _find_ollama_exe()
                        if exe_now:
                            _tutorial_log("已检测到 Ollama：%s" % exe_now)
                            _tutorial_log("可继续运行下面的「拉取视觉模型」等命令完成安装。")
            except Exception as e:  # noqa: BLE001
                _tutorial_log("[error] %s" % e)
                rc = 1
            finally:
                with _tutorial_state["lock"]:
                    st = _tutorial_state
                    if stop_evt.is_set():
                        st["error"] = "已停止"
                    elif rc != 0 and not st.get("error"):
                        st["error"] = "命令执行失败，退出码 %s" % rc
                    st["returncode"] = rc
                    st["running"] = False
                    st["done"] = True
                    st["proc"] = None
                    if isinstance(st.get("progress"), dict):
                        if rc == 0:
                            st["progress"]["percent"] = 100
                        st["progress"]["done"] = True
                    fail = None
                    if not stop_evt.is_set() and rc != 0:
                        fail = _diagnose_failure(list(st.get("lines") or []), rc, kind="tutorial")
                    st["failure"] = fail
                # 命令完成/失败反馈（用户主动停止不提示）
                if not stop_evt.is_set():
                    fail_reason = (fail or {}).get("reason") or ("命令执行失败，退出码 %s" % rc)
                    if kind == "winget":
                        if rc == 0:
                            _notify_task_result(True, "Ollama 安装成功", "Ollama 已安装完成，可继续下载模型")
                        else:
                            _notify_task_result(False, "Ollama 安装失败", fail_reason)
                    elif kind == "pull":
                        if rc == 0:
                            _notify_task_result(True, "模型下载成功", "模型 %s 已下载完成" % model)
                        else:
                            _notify_task_result(False, "模型下载失败", "模型 %s 下载失败：%s" % (model, fail_reason))
                    elif kind == "serve":
                        if rc == 0:
                            _notify_task_result(True, "Ollama 服务启动成功", "本机 Ollama 服务已就绪")
                        else:
                            _notify_task_result(False, "Ollama 服务启动失败", fail_reason)
                    else:
                        if rc == 0:
                            _notify_task_result(True, "命令执行成功", cmd_display)
                        else:
                            _notify_task_result(False, "命令执行失败", fail_reason)

        with _tutorial_state["lock"]:
            if _tutorial_state["running"]:
                return {"ok": False, "error": "已有命令正在运行，请等待完成或先点击停止"}
            _tutorial_state.update(
                {
                    "running": True,
                    "done": False,
                    "cmd": cmd_display,
                    "lines": [],
                    "progress": {"percent": 0, "label": "模型 %s" % model, "text": ""} if kind == "pull" else None,
                    "failure": None,
                    "returncode": None,
                    "error": "",
                    "stop": stop_evt,
                    "proc": None,
                }
            )
            t = threading.Thread(target=_run, daemon=True, name="v2d-tutorial")
            _tutorial_state["thread"] = t
        t.start()
        return {"ok": True, "cmd": cmd_display}

    def tutorial_job(self, cursor=0):
        try:
            cur = int(cursor)
        except (TypeError, ValueError):
            cur = 0
        with _tutorial_state["lock"]:
            lines = list(_tutorial_state["lines"])
            total = len(lines)
            reset = False
            pr = _tutorial_state.get("progress")
            progress = dict(pr) if isinstance(pr, dict) else None
            if cur < 0 or cur > total:
                cur = 0
                reset = True
            return {
                "ok": True,
                "running": bool(_tutorial_state["running"]),
                "done": bool(_tutorial_state["done"]),
                "cmd": _tutorial_state.get("cmd", ""),
                "lines": lines[cur:],
                "total": total,
                "reset": reset,
                "progress": progress,
                "failure": _tutorial_state.get("failure"),
                "returncode": _tutorial_state.get("returncode"),
                "error": _tutorial_state.get("error", ""),
            }

    def tutorial_stop(self):
        with _tutorial_state["lock"]:
            ev = _tutorial_state.get("stop")
            proc = _tutorial_state.get("proc")
        if ev is not None:
            ev.set()
        if proc is not None and proc.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=8,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                    )
                except Exception:  # noqa: BLE001
                    try:
                        proc.terminate()
                    except Exception:  # noqa: BLE001
                        pass
            else:
                try:
                    proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
        return {"ok": True}

    def ollama_remove_all(self):
        """停止服务并删除本机 Ollama 程序、模型/配置、已下载安装包等全部本地 AI 内容。"""
        removed = []
        failed = []
        # 1) 停止正在运行的教程命令与下载
        try:
            self.tutorial_stop()
        except Exception:  # noqa: BLE001
            pass
        with _ollama_download_state["lock"]:
            cancel = _ollama_download_state.get("cancel")
            dl_thread = _ollama_download_state.get("thread")
        if cancel is not None:
            cancel.set()
        if dl_thread is not None and dl_thread.is_alive():
            try:
                dl_thread.join(timeout=5.0)
            except Exception:  # noqa: BLE001
                pass
        # 2) 结束 Ollama 进程
        stopped = _kill_ollama_processes()
        time.sleep(0.5)
        # 3) 卸载已安装的 Ollama 程序
        program_dirs = []
        if os.name == "nt":
            entries = _find_ollama_uninstall_entries()
            uninstalled = False
            for entry in entries:
                ok_u, msg = _run_ollama_uninstaller(entry)
                if ok_u:
                    uninstalled = True
                elif msg:
                    failed.append("卸载 Ollama 程序失败：%s" % msg)
                for key in ("InstallLocation",):
                    d = str(entry.get(key) or "").strip().strip('"')
                    if d:
                        program_dirs.append(d)
                for key in ("DisplayIcon", "UninstallString", "QuietUninstallString"):
                    raw = str(entry.get(key) or "")
                    exe, _ = _split_windows_command(raw.split(",")[0])
                    if exe.lower().endswith(".exe"):
                        d = os.path.dirname(exe)
                        if d:
                            program_dirs.append(d)
            if uninstalled:
                removed.append("已卸载 Ollama 程序")
                time.sleep(1.2)
            local = os.environ.get("LOCALAPPDATA", "")
            if local:
                program_dirs.extend(
                    [
                        os.path.join(local, "Programs", "Ollama"),
                        os.path.join(local, "Ollama"),
                    ]
                )
            for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
                if base:
                    p = os.path.join(base, "Ollama")
                    if os.path.isdir(p):
                        program_dirs.append(p)
            appdata = os.environ.get("APPDATA", "")
            if appdata:
                p = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Ollama")
                if os.path.isdir(p):
                    program_dirs.append(p)
            seen = set()
            for d in program_dirs:
                try:
                    nd = os.path.normcase(os.path.abspath(os.path.expandvars(d)))
                except Exception:  # noqa: BLE001
                    continue
                if nd in seen:
                    continue
                seen.add(nd)
                if "ollama" not in os.path.basename(os.path.normpath(nd)).lower():
                    continue
                if not os.path.isdir(nd):
                    continue
                ok_r, msg = _remove_dir_retry(nd, attempts=4, delay=1.0)
                if ok_r:
                    removed.append("程序目录：%s" % nd)
                else:
                    failed.append("删除目录失败：%s（%s）" % (nd, msg))
        else:
            for d in ("/Applications/Ollama.app", os.path.expanduser("~/Applications/Ollama.app")):
                if os.path.isdir(d):
                    ok_r, msg = _remove_dir_retry(d)
                    if ok_r:
                        removed.append("程序：%s" % d)
                    else:
                        failed.append("删除失败：%s（%s）" % (d, msg))
            for exe in ("/usr/local/bin/ollama", "/opt/homebrew/bin/ollama", "/usr/bin/ollama", os.path.expanduser("~/.local/bin/ollama")):
                if os.path.isfile(exe) or os.path.islink(exe):
                    try:
                        os.remove(exe)
                        removed.append("程序：%s" % exe)
                    except Exception as e:  # noqa: BLE001
                        failed.append("删除失败：%s（%s）" % (exe, e))
        # 4) 删除模型与配置目录（~/.ollama 等）
        model_dirs = [os.path.join(os.path.expanduser("~"), ".ollama")]
        if os.name == "nt":
            local = os.environ.get("LOCALAPPDATA", "")
            if local:
                model_dirs.append(os.path.join(local, "Ollama"))
        for d in model_dirs:
            if os.path.isdir(d):
                ok_r, msg = _remove_dir_retry(d)
                if ok_r:
                    removed.append("模型与配置：%s" % d)
                else:
                    failed.append("删除失败：%s（%s）" % (d, msg))
        # 5) 删除下载的安装包与未完成分片
        for p in (_ollama_installer_path(), _ollama_installer_path() + ".part"):
            if os.path.isfile(p):
                ok_r, msg = _remove_file_force(p)
                if ok_r:
                    removed.append("安装包：%s" % p)
                else:
                    failed.append("删除安装包失败：%s（%s）" % (p, msg))
        # 6) 清理缓存状态
        _ollama_state["exe"] = None
        with _tutorial_state["lock"]:
            _tutorial_state.update(
                {
                    "running": False,
                    "done": True,
                    "cmd": "",
                    "lines": [],
                    "progress": None,
                    "failure": None,
                    "returncode": None,
                    "error": "",
                    "stop": None,
                    "proc": None,
                    "thread": None,
                }
            )
        with _ollama_download_state["lock"]:
            _ollama_download_state.update(
                {
                    "running": False,
                    "done": False,
                    "ok": False,
                    "error": "",
                    "failure": None,
                    "path": "",
                    "downloaded": 0,
                    "total": 0,
                    "thread": None,
                    "cancel": None,
                }
            )
        return {
            "ok": len(failed) == 0,
            "removed": removed,
            "failed": failed,
            "stopped": bool(stopped),
        }

    # ---- 视频转换任务（video2doc_long.py）----
    def choose_output(self, current="", default_name="video_整理.docx"):
        """保存对话框选择输出 docx 路径，返回 {"ok": True, "path": ...} 或 {"ok": False}。"""
        try:
            cur = str(current or "").strip()
            directory = os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else ""
            fname = os.path.basename(cur) if cur else (str(default_name or "video_整理.docx"))
            paths = self._window.create_file_dialog(
                webview.FileDialog.SAVE,
                directory=directory,
                save_filename=fname,
                file_types=("Word 文档 (*.docx)",),
            )
            if not paths:
                return {"ok": False}
            path = paths[0] if isinstance(paths, (list, tuple)) else paths
            path = str(path or "").strip()
            if not path:
                return {"ok": False}
            if not path.lower().endswith(".docx"):
                path += ".docx"
            return {"ok": True, "path": path}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def poll_job(self, since=0):
        """返回转换任务增量日志与状态。since 为已读取的日志行数。"""
        try:
            since = max(0, int(since))
        except (TypeError, ValueError):
            since = 0
        with _convert_state["lock"]:
            lines = _convert_state["lines"]
            total = len(lines)
            new_lines = lines[since:] if since < total else []
            out = _convert_state["out"]
            started = _convert_state.get("started_at")
            finished = _convert_state.get("finished_at")
            elapsed = 0.0
            if started:
                end = finished if finished else time.time()
                elapsed = max(0.0, float(end) - float(started))
            pg = _convert_state.get("progress")
            tk = _convert_state.get("tokens")
            return {
                "ok": True,
                "running": bool(_convert_state["running"]),
                "done": bool(_convert_state["done"]),
                "stopped": bool(_convert_state["stopped"]),
                "returncode": _convert_state["returncode"],
                "lines": new_lines,
                "total": total,
                "out": out,
                "log_path": _convert_state["log_path"],
                "output_exists": bool(out and os.path.isfile(out)),
                "failure": _convert_state.get("failure"),
                "progress": dict(pg) if isinstance(pg, dict) else None,
                "tokens": dict(tk) if isinstance(tk, dict) else None,
                "elapsed_sec": round(elapsed, 1),
            }

    def start_convert(self, params=None):
        """启动 video2doc_long.py 转换任务（参数与旧版 GUI 对齐）。"""
        p = params if isinstance(params, dict) else {}
        video = str(p.get("video") or "").strip()
        if not video or not os.path.isfile(video):
            fail = _mk_failure("视频文件不存在或无法读取", "请重新拖入或选择视频文件后再运行。", "video invalid: %s" % video)
            return {"ok": False, "error": fail["reason"], "failure": fail}
        out = str(p.get("out") or "").strip() or _default_out_for(video)
        if not out.lower().endswith(".docx"):
            out += ".docx"

        frozen_convert = bool(getattr(sys, "frozen", False))
        py_exe, script, ff_dir = _find_convert_env()
        if not frozen_convert and script is None:
            fail = _mk_failure("未找到转换脚本", "请确认程序放在项目目录中完整运行，不要单独移动启动器。", "video2doc_long.py not found")
            return {"ok": False, "error": fail["reason"], "failure": fail}
        if not py_exe:
            fail = _mk_failure("未找到可用的 Python 运行环境", "请确认项目 .venv 完整或重新安装程序后重试。", "python interpreter not found")
            return {"ok": False, "error": fail["reason"], "failure": fail}

        # 转换前必须由用户手动启动 Ollama：未运行则直接给出中文原因，绝不自动拉起 Ollama
        ollama_base = self._ollama_base()
        ollama_local = _is_local_ollama_url(ollama_base)
        ollama_ready = _probe_local_any(ollama_base, timeout=0.5) if ollama_local else _probe_ollama(ollama_base, timeout=1.0)
        if not ollama_ready:
            if ollama_local:
                reason = "Ollama 服务未运行"
                suggestion = "请先到「参数设置」页点击「启动服务」，等状态显示「Ollama 服务运行中」后再运行转换；转换不会自动启动 Ollama。"
            else:
                reason = "无法连接到 Ollama 服务"
                suggestion = "请检查「参数设置」中的 Ollama 服务地址与网络连接后重试。"
            fail = _mk_failure(reason, suggestion, "ollama not reachable: %s" % (ollama_base or "http://localhost:11434"))
            return {"ok": False, "error": fail["reason"], "failure": fail}

        template = str(p.get("template") or "quiz").strip()
        if template not in ("quiz", "general"):
            template = "general"
        mode = str(p.get("mode") or "auto").strip()
        if mode not in ("auto", "vision", "ocr", "asr"):
            mode = "auto"
        vlm = str(p.get("vlm") or DEFAULT_CONFIG["vlm_model"]).strip() or DEFAULT_CONFIG["vlm_model"]
        llm = str(p.get("llm") or "").strip()
        if llm in ("同VLM", "同 VLM", "same"):
            llm = ""
        interval = max(0.0, _to_float(p.get("interval"), 0.0))
        dedup_dist = int(max(0, min(50, _to_float(p.get("dedup_dist"), 2))))
        ocr_budget = int(max(1, min(20000, _to_float(p.get("ocr_budget"), 600))))
        budget = int(max(1, min(20000, _to_float(p.get("budget"), 240))))
        scene_th = max(0.0, min(1.0, _to_float(p.get("scene_th"), 0.25)))
        width = int(max(160, min(4096, _to_float(p.get("width"), 896))))
        num_ctx = int(max(512, min(131072, _to_float(p.get("num_ctx"), 12288))))
        scene_only = bool(p.get("scene_only"))
        keep_frames = bool(p.get("keep_frames"))
        fresh = bool(p.get("fresh"))

        if frozen_convert:
            # 打包模式：重新启动本 exe 的 --convert 隐藏模式运行内置转换脚本
            cmd = [py_exe, "--convert"]
        else:
            cmd = [py_exe, "-u", str(script)]
        cmd += [
            "--video", video,
            "--out", out,
            "--template", template,
            "--mode", mode,
            "--vlm", vlm,
        ]
        if llm and llm != vlm:
            cmd += ["--llm", llm]
        if interval > 0:
            cmd += ["--interval", str(interval)]
        cmd += [
            "--dedup-dist", str(dedup_dist),
            "--ocr-budget", str(ocr_budget),
            "--budget", str(budget),
            "--scene-th", str(scene_th),
            "--width", str(width),
            "--num-ctx", str(num_ctx),
        ]
        if scene_only:
            cmd.append("--scene-only")
        if keep_frames:
            cmd.append("--keep-frames")
        if fresh:
            cmd.append("--fresh")
        cmd.append("--audit")

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if ff_dir:
            env["PATH"] = ff_dir + os.pathsep + env.get("PATH", "")
        env.setdefault("OLLAMA_HOST", self._ollama_base() or "http://127.0.0.1:11434")

        if frozen_convert:
            log_dir = LOG_DIR
        else:
            log_dir = script.parent
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            log_dir = Path(os.environ.get("TEMP") or str(Path.home()))
        log_path = str(log_dir / f"run_{time.strftime('%Y%m%d_%H%M%S')}.log")
        work_cwd = str(DATA_DIR if frozen_convert else script.parent)
        try:
            Path(work_cwd).mkdir(parents=True, exist_ok=True)
        except OSError:
            work_cwd = str(Path(os.environ.get("TEMP") or str(Path.home())))

        with _convert_state["lock"]:
            old = _convert_state.get("proc")
            if _convert_state["running"] or (old is not None and old.poll() is None):
                fail = _mk_failure("已有转换任务在运行", "请先停止当前任务或等待完成后再开始新的转换。", "job already running")
                return {"ok": False, "error": fail["reason"], "failure": fail}
            _convert_state.update(
                {
                    "proc": None,
                    "running": True,
                    "done": False,
                    "stopped": False,
                    "returncode": None,
                    "lines": [],
                    "failure": None,
                    "progress": None,
                    "tokens": None,
                    "started_at": time.time(),
                    "finished_at": None,
                    "out": out,
                    "log_path": log_path,
                    "video": video,
                }
            )
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=work_cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0,
            )
        except Exception as e:  # noqa: BLE001
            fail = _mk_failure("无法启动转换程序", "请确认程序目录完整，关闭安全软件的拦截后重试。", str(e))
            with _convert_state["lock"]:
                _convert_state["running"] = False
                _convert_state["done"] = True
                _convert_state["returncode"] = -1
                _convert_state["failure"] = fail
                _convert_state["finished_at"] = time.time()
                _convert_state["lines"].append("[error] %s" % fail["reason"])
            return {"ok": False, "error": fail["reason"], "failure": fail, "detail": str(e)}

        with _convert_state["lock"]:
            _convert_state["proc"] = proc
        threading.Thread(
            target=_convert_reader, args=(proc, log_path), daemon=True, name="v2d-convert"
        ).start()
        return {
            "ok": True,
            "out": out,
            "log_path": log_path,
            "cmd": " ".join(cmd),
            "pid": proc.pid,
        }

    def stop_job(self):
        with _convert_state["lock"]:
            proc = _convert_state.get("proc")
            if not _convert_state["running"] or proc is None or proc.poll() is not None:
                return {"ok": False, "error": "当前没有正在运行的任务"}
            _convert_state["stopped"] = True
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                )
            else:
                proc.terminate()
        except Exception:  # noqa: BLE001
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True}

    def open_output(self, path="", kind="doc"):
        """打开生成的文档（kind="doc"）或其所在文件夹（kind="folder"）。"""
        target = str(path or "").strip()
        if not target:
            return {"ok": False, "error": "没有可打开的文件"}
        if kind == "folder":
            target = os.path.dirname(target)
        if not os.path.exists(target):
            return {"ok": False, "error": "路径不存在"}
        try:
            if hasattr(os, "startfile"):
                os.startfile(target)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ---- 外部链接 ----
    def open_external(self, url):
        try:
            import webbrowser
            webbrowser.open(url)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ---- 无边框窗口控制（供页面自绘标题栏调用）----

    def win_minimize(self):
        try:
            self._window.minimize()
        except Exception:  # noqa: BLE001
            pass

    def win_maximize_toggle(self):
        try:
            hwnd = self._form_hwnd()
            style = _user32.GetWindowLongW(hwnd, GWL_STYLE)
            is_max = bool(style & WS_MAXIMIZE)
            if is_max:
                self._window.restore()
            else:
                self._window.maximize()
            return {"maximized": not is_max}
        except Exception:  # noqa: BLE001
            return {"maximized": False}

    def win_close(self):
        try:
            self._window.destroy()
        except Exception:  # noqa: BLE001
            pass

    # ---- 无边框窗口原生拖拽 / 缩放 ----
    # 页面按下标题栏或八向边缘时只发一次请求，这里把光标换算成 HT 命中码，
    # 向窗口投递 WM_NCLBUTTONDOWN，随后完全由 Windows 自己的非客户区
    # 移动/缩放循环接管：贴边吸附、跨屏 DPI、最小尺寸都由系统处理，
    # 脚本不参与逐帧移动，因此没有拖影、没有鼠标事件往返开销。

    def _form_hwnd(self) -> int:
        return int(self._window.native.Handle.ToInt32())

    def win_native_drag(self, kind="move"):
        """kind: move | n | s | w | e | nw | ne | sw | se。未知值直接忽略。"""
        ht = HT_CODES.get(str(kind))
        if ht is None:
            return {"ok": False}
        try:
            hwnd = self._form_hwnd()
            native = self._window.native
            if not hwnd or native is None:
                return {"ok": False}
            # 当前光标位置，按 WM_NCLBUTTONDOWN 的 lParam 格式打包（屏幕坐标）
            pt = _Point()
            _user32.GetCursorPos(ctypes.byref(pt))
            lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
            if not self._win_lock.acquire(blocking=False):
                return {"ok": False}  # 已有一次拖动/缩放在进行
            double_click = False
            try:
                if ht == HT_CODES["move"]:
                    now = time.monotonic()
                    t0, x0, y0 = self._last_drag_click
                    dbl_time = _user32.GetDoubleClickTime() / 1000.0
                    cx = max(4, _user32.GetSystemMetrics(SM_CXDOUBLECLK))
                    cy = max(4, _user32.GetSystemMetrics(SM_CYDOUBLECLK))
                    if (
                        t0
                        and now - t0 <= dbl_time
                        and abs(pt.x - x0) <= cx
                        and abs(pt.y - y0) <= cy
                    ):
                        # 双击标题栏：切换最大化/还原（与系统标题栏行为一致）
                        self._last_drag_click = (0.0, 0, 0)
                        double_click = True
                    else:
                        self._last_drag_click = (now, pt.x, pt.y)
                if not double_click:
                    state = {}

                    def _run():
                        # 必须在窗口 UI 线程内执行：跨线程 PostMessage 投递
                        # WM_NCLBUTTONDOWN 时 DefWindowProc 不会启动模态移动/缩放循环。
                        try:
                            style = _user32.GetWindowLongW(hwnd, GWL_STYLE) or 0
                            if style & WS_MAXIMIZE and ht != HT_CODES["move"]:
                                state["ok"] = False
                                return  # 最大化状态没有可缩放的边缘
                            if ht == HT_CODES["move"]:
                                # 先确保窗口在前台，否则系统移动循环可能立即退出（表现为拖不动）
                                try:
                                    _user32.SetForegroundWindow(hwnd)
                                except Exception:  # noqa: BLE001
                                    pass
                            before = _Rect()
                            _user32.GetWindowRect(hwnd, ctypes.byref(before))
                            # 释放 UI 线程上的鼠标捕获，避免与 WebView2 子窗口抢捕获
                            _user32.ReleaseCapture()
                            # SendMessage 在本线程内同步派发：系统接管后进入自己的
                            # 模态移动/缩放循环，直到用户松开鼠标才返回
                            _user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, ht, lparam)
                            after = _Rect()
                            _user32.GetWindowRect(hwnd, ctypes.byref(after))
                            if (
                                before.left != after.left
                                or before.top != after.top
                                or before.right != after.right
                                or before.bottom != after.bottom
                            ):
                                # 真正移动/缩放过，不再把下一次按下误判成双击
                                self._last_drag_click = (0.0, 0, 0)
                            state["ok"] = True
                        except Exception as e:  # noqa: BLE001
                            state["err"] = str(e)

                    from System import Func, Type

                    native.Invoke(Func[Type](_run))
                    ok = bool(state.get("ok"))
            finally:
                self._win_lock.release()
            if double_click:
                res = self.win_maximize_toggle()
                return {"ok": True, "double": True, "maximized": res.get("maximized")}
            return {"ok": ok}
        except Exception:  # noqa: BLE001
            return {"ok": False}


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    """静态文件服务：静默日志（--noconsole 打包时 stderr 无处可去）。"""

    def log_message(self, fmt, *args):  # noqa: D102
        pass


def start_server():
    """在 127.0.0.1 随机端口起一个静态服务，返回 (server, port)。"""
    handler = partial(_QuietHandler, directory=str(ASSET_DIR))
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    httpd.allow_reuse_address = True
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True, name="v2d-http").start()
    return httpd, port


def _patch_webview2_args():
    """给 WebView2 追加启动参数。

    部分机器上 WebView2 的渲染进程沙箱起不来（浏览器进程正常、渲染进程
    秒退 RenderProcessGone），表现就是窗口能打开但整片纯色、没有界面。
    这种环境必须加 --no-sandbox 才能出图；页面只加载本机 127.0.0.1 的
    自带资源，关闭渲染进程沙箱影响可控。可用环境变量 V2D_WEBVIEW_ARGS
    覆盖（置空则不追加任何参数）。
    """
    extra = os.environ.get("V2D_WEBVIEW_ARGS", "--no-sandbox").strip()
    if not extra:
        return
    try:
        import webview.platforms.edgechromium as ec
    except Exception:  # noqa: BLE001
        return
    orig = ec.CoreWebView2CreationProperties
    if getattr(orig, "_v2d_patched", False):
        return

    class _Props(orig):  # noqa: N801 — pythonnet 子类，名字随原类
        _v2d_patched = True

        def __setattr__(self, name, value):
            if name == "AdditionalBrowserArguments":
                value = f"{value} {extra}".strip() if value else extra
            super().__setattr__(name, value)

    ec.CoreWebView2CreationProperties = _Props


_WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def _webview2_installed():
    """检测本机是否已安装 WebView2 Runtime（注册表 + 安装目录双重判断）。"""
    if os.name != "nt":
        return True
    try:
        import winreg
    except ImportError:
        return True
    for root, sub in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\%s" % _WEBVIEW2_GUID),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\%s" % _WEBVIEW2_GUID),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\%s" % _WEBVIEW2_GUID),
    ):
        try:
            with winreg.OpenKey(root, sub) as key:
                pv, _ = winreg.QueryValueEx(key, "pv")
                if str(pv).strip() and str(pv).strip() != "0.0.0.0":
                    return True
        except OSError:
            continue
    for d in (r"%ProgramFiles(x86)%\Microsoft\EdgeWebView\Application",
              r"%ProgramFiles%\Microsoft\EdgeWebView\Application"):
        try:
            p = Path(os.path.expandvars(d))
            if p.is_dir() and any(p.iterdir()):
                return True
        except OSError:
            continue
    return False


def _msgbox(text, title, flags):
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except Exception:  # noqa: BLE001
        pass


def _ensure_webview2():
    """缺 WebView2 时自动静默安装随包附带的官方引导程序（需联网下载运行时）。"""
    if os.name != "nt" or _webview2_installed():
        return
    setup = None
    for cand in (RESOURCE_DIR / "bin" / "webview2" / "MicrosoftEdgeWebView2Setup.exe",
                 APP_DIR / "bin" / "webview2" / "MicrosoftEdgeWebView2Setup.exe"):
        if cand.is_file():
            setup = cand
            break
    if setup is None:
        return
    _msgbox(
        "检测到本机缺少 Microsoft Edge WebView2 运行时（界面渲染组件）。\n\n"
        "程序将自动下载并安装，需要联网，约 1~3 分钟；\n安装完成后会自动打开主窗口。",
        "视频转文档 · 正在准备运行环境",
        0x40,
    )
    try:
        subprocess.run(
            [str(setup), "/silent", "/install"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=900,
        )
    except Exception:  # noqa: BLE001
        pass
    if not _webview2_installed():
        _msgbox(
            "WebView2 运行时安装未完成，界面无法启动。\n\n"
            "请确认已联网后重新打开本程序，或手动安装 Microsoft Edge WebView2 Runtime：\n"
            "https://developer.microsoft.com/microsoft-edge/webview2/",
            "视频转文档 · 需要 WebView2",
            0x10,
        )


def main():
    _ensure_webview2()
    _patch_webview2_args()
    api = ConfigApi()
    httpd, port = start_server()

    window = webview.create_window(
        title="视频转文档 · Video2Doc",
        url=f"http://127.0.0.1:{port}/index.html",
        js_api=api,
        width=1120,
        height=780,
        min_size=(920, 620),
        background_color="#eef1f6",
        text_select=False,
        # 无边框：去掉系统标题栏/边框，标题栏与窗口按钮由页面自绘
        frameless=True,
        easy_drag=False,
    )
    api._window = window

    def on_closed():
        # 窗口关闭时结束仍在运行的转换子进程，避免后台残留
        try:
            with _convert_state["lock"]:
                proc = _convert_state.get("proc")
                running = _convert_state["running"]
            if running and proc is not None and proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=8,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                    )
                else:
                    proc.terminate()
        except Exception:  # noqa: BLE001
            pass
        httpd.shutdown()
        httpd.server_close()
        _notify_cleanup()

    window.events.closed += on_closed

    # 窗口显示后给无边框窗口补上系统边框样式并子类化窗口过程，支持 Windows 贴边分屏/贴顶最大化。
    # shown 事件在独立线程触发，这里 Invoke 回 UI 线程执行 Win32 窗口操作。
    def _install_native_frame():
        try:
            if os.name != "nt":
                return
            native = getattr(window, "native", None)
            if native is None:
                return
            from System import Func, Type

            def _apply():
                try:
                    hwnd = api._form_hwnd()
                    _set_notify_hwnd(hwnd)
                    _install_window_snap(hwnd)
                except Exception:  # noqa: BLE001
                    pass

            native.Invoke(Func[Type](_apply))
        except Exception:  # noqa: BLE001
            pass

    window.events.shown += _install_native_frame

    # 拖放文件：注册到 window.dom.document 的 drop 事件，WebView2 会附带真实文件路径
    # （file["pywebviewFullPath"]），再转交给工作台 JS。
    def _install_dom_drop():
        def on_drop(e):
            try:
                files = []
                if isinstance(e, dict):
                    dt = e.get("dataTransfer") or {}
                    files = dt.get("files") or []
                paths = []
                for f in files:
                    if isinstance(f, dict):
                        fp = f.get("pywebviewFullPath")
                        if fp:
                            paths.append(str(fp))
                if paths:
                    payload = json.dumps(paths, ensure_ascii=False)
                    window.evaluate_js(
                        "window.v2dWorkbench && window.v2dWorkbench.onFilesDropped(%s)" % payload
                    )
            except Exception:  # noqa: BLE001
                pass

        try:
            window.dom.document.events.drop += on_drop
        except Exception:  # noqa: BLE001
            pass

    window.events.loaded += _install_dom_drop

    # 不再自动启动 Ollama：启动软件时只检测状态，由用户到「参数设置」页手动点击「启动服务」
    icon_arg = str(APP_ICON_PATH) if APP_ICON_PATH.is_file() else None
    webview.start(debug=os.environ.get("V2D_DEBUG") == "1", icon=icon_arg)
    httpd.shutdown()
    httpd.server_close()


def _ensure_std_streams():
    """打包成无控制台 exe 后，子进程模式仍保证 stdout/stderr 可写并统一 UTF-8。"""
    for name, fd in (("stdout", 1), ("stderr", 2)):
        stream = getattr(sys, name, None)
        if stream is None:
            try:
                stream = open(fd, "w", encoding="utf-8", errors="replace", buffering=1)
            except Exception:  # noqa: BLE001
                try:
                    stream = open(os.devnull, "w", encoding="utf-8")
                except Exception:  # noqa: BLE001
                    stream = None
            setattr(sys, name, stream)
        else:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def _run_embedded_convert():
    """打包模式下的转换子进程入口（Video2Doc.exe --convert ...）。"""
    _ensure_std_streams()
    import video2doc_long

    sys.argv = [sys.argv[0]] + sys.argv[2:]
    video2doc_long.main()


if __name__ == "__main__":
    if getattr(sys, "frozen", False) and len(sys.argv) > 1 and sys.argv[1] == "--convert":
        _run_embedded_convert()
    else:
        main()