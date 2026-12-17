@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo 未找到 .venv 虚拟环境，请先运行 setup.bat 安装环境。
    pause
    exit /b 1
)

if not exist "app\desktop_app.py" (
    echo 未找到 app\desktop_app.py，请确认本脚本放在项目根目录。
    pause
    exit /b 1
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "app\desktop_app.py"
) else (
    start "" ".venv\Scripts\python.exe" "app\desktop_app.py"
)
exit /b 0
