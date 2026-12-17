@echo off
cd /d "%~dp0"
set "PATH=%~dp0bin;%PATH%"

echo ============================================
echo   环境安装  -  只需运行一次
echo ============================================
echo.

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo [1/3] 未检测到 ffmpeg，尝试自动安装...
    winget install Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    echo       若自动安装失败：下载 ffmpeg.exe 放进本目录的 bin 文件夹即可
    echo       https://www.gyan.dev/ffmpeg/builds/
    echo.
) else (
    echo [1/3] ffmpeg 已就绪
)

echo [2/3] 创建虚拟环境 .venv ...
python -m venv .venv
if errorlevel 1 (
    echo       失败：请先安装 Python 3.10 以上版本并勾选 Add to PATH
    pause
    exit /b
)

echo.
echo [3/3] 安装依赖包（首次较慢，约几分钟）...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo       部分包安装失败。若报错的是 faster-whisper，
    echo       可改装兼容版：pip install openai-whisper
    pause
    exit /b
)

echo.
echo ============================================
echo   安装完成
echo ============================================
echo.
echo   最后一步：确认模型已就绪
echo      ollama list
echo   若列表里没有 qwen3-vl:8b，执行：
echo      ollama pull qwen3-vl:8b
echo.
pause
