# -*- coding: utf-8 -*-
"""Video2Doc 打包配置（PyInstaller onedir）。

在项目根目录执行：
    .venv\\Scripts\\pyinstaller.exe --noconfirm --clean --distpath dist --workpath build app\\Video2Doc.spec

产物：dist\\Video2Doc\\Video2Doc.exe（连同 _internal\\ 一起构成绿色版目录）。

为什么用 onedir 而不是 onefile：
模型权重约 1.5GB，onefile 每次启动都要把整个包解压到临时目录，既慢又占空间。
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve().parent          # 项目根目录
APP_SRC = ROOT / "app"

# ---- 随包资源：页面、前端产物、图标、Whisper 权重、ffmpeg、WebView2 引导程序 ----
datas = [
    (str(APP_SRC / "index.html"), "app"),
    (str(APP_SRC / "dist"), "app/dist"),
    (str(APP_SRC / "assets"), "app/assets"),
    (str(ROOT / "models"), "models"),
    # 只带可执行文件，不带 bin 目录里的说明文档
    (str(ROOT / "bin" / "ffmpeg.exe"), "bin"),
    (str(ROOT / "bin" / "ffprobe.exe"), "bin"),
    (str(ROOT / "bin" / "webview2"), "bin/webview2"),
]

# ---- 没有官方钩子的包，手动收集数据文件与动态库 ----
for pkg in ("faster_whisper", "rapidocr_onnxruntime", "ctranslate2"):
    datas += collect_data_files(pkg)
for pkg in ("ctranslate2", "tokenizers"):
    datas += collect_dynamic_libs(pkg)

# ---- 脚本里延迟导入的模块，必须显式声明 ----
hiddenimports = [
    "video2doc_long",
    "webview.platforms.edgechromium",
    "faster_whisper",
    "faster_whisper.utils",
    "ctranslate2",
    "rapidocr_onnxruntime",
    "onnxruntime",
    "ollama",
    "docx",
    "av",
    "numpy",
    "PIL",
    "cv2",
    "huggingface_hub",
    "tokenizers",
    "shapely",
    "httpx",
    "anyio",
    "pydantic",
]
hiddenimports += collect_submodules("faster_whisper")
hiddenimports += collect_submodules("rapidocr_onnxruntime")

a = Analysis(
    [str(APP_SRC / "desktop_app.py")],
    pathex=[str(ROOT), str(APP_SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest", "IPython", "notebook", "PyInstaller", "torch"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Video2Doc",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(APP_SRC / "assets" / "app_icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Video2Doc",
)
