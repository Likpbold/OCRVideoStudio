# OCRVideoStudio · 视频转文档 Video2Doc

本地离线的视频转 Word 桌面工具：**OCR 识屏 + faster-whisper 语音转写 + Ollama 视觉大模型整理笔记**，
把长视频课程、录屏、会议回放自动整理成结构化文档。界面为 PyWebView + React，打包后 Windows 双击即用，
不依赖任何云端 API。

## 功能

- **视频 → Word**：抽帧 / 语音 / OCR 多路信息汇总，分层压缩后生成结构化 `.docx`
- **三种模式**：`auto`（视觉 + 语音）、`ocr`（PPT / 课件类，纯 OCR 文本走文本模型，速度提升 5~10 倍）、`asr`（只转语音）
- **长视频友好**：帧数预算制（无论视频多长，总帧数收敛在预算内）、分层汇总、断点续跑（中断后重跑自动跳过已完成段落）
- **实时进度**：阶段、百分比、已用时、预计剩余时间、Token 统计
- **参数可调**：抽帧间隔、帧数预算、OCR 预算、去重阈值、上下文长度、场景阈值等，支持预设与自定义配置
- **完全离线**：本地模型 + 本地 ffmpeg，无任何联网调用（首次安装 WebView2 / 下载模型除外）

## 环境要求

| 项 | 说明 |
| --- | --- |
| 系统 | Windows 10 / 11 64 位 |
| Ollama | **唯一需要自行安装的部分**：https://ollama.com/download |
| Ollama 模型 | 视觉模型如 `ollama pull qwen3-vl:8b`；成稿模型可选（如 `qwen2.5:7b-instruct`） |
| WebView2 | Win11 自带；缺失时程序会自动联网安装 |
| Python / ffmpeg | **不需要**，Release 包已内置运行时、依赖、ffmpeg 与语音权重 |

## 下载与使用

1. 到 Releases 下载安装版或绿色版；
2. 安装版双击按向导下一步；绿色版解压后双击 `Video2Doc\Video2Doc.exe`（`exe` 必须和 `_internal` 同目录）；
3. 先启动 Ollama（软件内「参数设置 → 启动服务」也可以），确认状态为「Ollama 服务运行中」；
4. 把视频拖进窗口 → 选输出路径 → 点「运行」。

运行期文件：配置 `config.json`、日志 `logs\`，都在程序目录（目录不可写时写到 `%LOCALAPPDATA%\Video2Doc`）；
转换中间产物在视频同级目录 `_v2dl_视频名\`，断点续跑用，可删。

## 从源码运行

```
setup.bat                    :: 建 .venv 并安装依赖（仅首次）
一键运行_临时.bat             :: 启动桌面应用
```

或手动：

```
.venv\Scripts\python.exe app\desktop_app.py
```

改界面后需重新构建前端：

```
cd app\frontend
npm.cmd install
node build.mjs
```

## 打包

```
.venv\Scripts\pyinstaller.exe --noconfirm --clean --distpath dist --workpath build app\Video2Doc.spec
"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" app\Video2Doc.iss
```

完整流程与注意事项见 [`app/打包说明.md`](app/打包说明.md)。

## 目录结构

```
app/
  desktop_app.py        后端：本机 HTTP 服务 + PyWebView 窗口 + JS 桥接
  index.html            页面入口
  dist/                 前端构建产物（app.js / app.css）
  frontend/             React 19 + Tailwind 4 源码（src/pages、src/leibox 组件）
  Video2Doc.spec        PyInstaller 打包配置（onedir）
  Video2Doc.iss         Inno Setup 安装包脚本
  ChineseSimplified.isl 安装向导简体中文语言包
video2doc_long.py       转换主流程：抽帧 / ASR / OCR / 分层汇总 / 生成 docx
models/                 语音权重（不随仓库分发）
bin/                    随包 ffmpeg 与 WebView2 引导程序（不随仓库分发）
交接书.md               开发与交接说明（结构、接口、历史修复记录）
```

## 说明与限制

- 语音转写使用 faster-whisper `medium`（约 1.5 GB），长视频在 CPU 上转写较慢，有 NVIDIA 显卡会快很多；
- 需要自行准备 Ollama 模型，程序不内置任何 LLM/VLM 权重；
- 仓库不包含模型与二进制（见 `.gitignore`），完整运行环境请用 Release 包。

## 第三方组件

- 界面玻璃组件基于 [liquid-glass](https://github.com/bilalgursen/liquid-glass)（MIT，
  Copyright © 2026 Bilal Abdullah Gürşen），许可证见
  [`app/frontend/src/leibox/components/liquid-glass/LICENSE`](app/frontend/src/leibox/components/liquid-glass/LICENSE)。
