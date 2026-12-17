# -*- coding: utf-8 -*-
"""
video2doc_long.py —— 长视频（1~2 小时）→ Word 文档，全程离线

针对长视频的三个硬问题，分别给出解法：

 问题1：帧数爆炸            -> 帧数预算制。给定时长和目标帧数，反算抽帧间隔，
                              无论视频多长，总帧数都收敛在预算内
 问题2：笔记太多塞不进上下文 -> 分层汇总(map-reduce)。组笔记 -> 章节稿 -> 最终文档，
                              只要还超过阈值就继续往上压一层，直到装得下
 问题3：跑几小时怕中断       -> 断点续跑。每组的产出即时落盘，中断后重跑自动跳过已完成部分

附带加速手段：
 - OCR 快通道(--mode ocr)：PPT/课件类视频文字密度高时，不跑视觉模型，
   纯 OCR 文本走文本模型，速度提升 5~10 倍，且文字摘得更全
 - 自动音轨检测：有音轨就顺带 ASR（白捡的信息），没有就纯视觉

用法：
  python video2doc_long.py --video D:/long.mp4 --out D:/long.docx --vlm qwen3-vl:8b
"""
from __future__ import annotations

import argparse
import gc
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def _bootstrap_venv() -> None:
    """当前解释器没有项目依赖时，自动改用脚本同目录 .venv 里的 python 重跑一次。

    背景：直接敲 `python video2doc_long.py ...` 时，用的是系统 Python，
    而依赖都装在 .venv 里，会报 ModuleNotFoundError: No module named ...
    """
    if os.environ.get("_V2D_REEXEC"):
        return
    if getattr(sys, "frozen", False):
        return
    try:                                   # 依赖齐了就什么都不做
        import docx                        # noqa: F401
        import ollama                      # noqa: F401
        return
    except Exception:                      # noqa: BLE001
        pass
    venv_py = Path(__file__).resolve().parent / ".venv" / "Scripts" / "python.exe"
    if not venv_py.is_file():
        print("[boot] 当前 python 缺少依赖（docx / ollama），且未找到 .venv。")
        print(f"       请改用：{Path(__file__).with_name('.venv')}\\Scripts\\python.exe"
              " video2doc_long.py ...")
        sys.stdout.flush()
        return
    print(f"[boot] 当前 python 缺少依赖，自动切换到：{venv_py}")
    sys.stdout.flush()
    sys.stderr.flush()
    # 用子进程而不是 os.execve：后者在 Windows 上会跟新 Python 的 DLL 撞出访问冲突
    rc = subprocess.run([str(venv_py), str(Path(__file__).resolve())]
                        + [str(a) for a in sys.argv[1:]]).returncode
    sys.exit(rc)


_bootstrap_venv()


def _resource_root() -> Path:
    """只读资源根目录：打包后为 PyInstaller 解包目录，开发模式为脚本所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def _prepare_bundled_bin() -> None:
    """打包模式下把随包附带的 ffmpeg 目录加入 PATH，保证 ffmpeg / ffprobe 可直接调用。"""
    if not getattr(sys, "frozen", False):
        return
    candidates = [Path(getattr(sys, "_MEIPASS", "")) / "bin",
                  Path(sys.executable).resolve().parent / "bin"]
    for cand in candidates:
        try:
            if (cand / "ffmpeg.exe").is_file() or (cand / "ffmpeg").is_file():
                os.environ["PATH"] = str(cand) + os.pathsep + os.environ.get("PATH", "")
                return
        except OSError:
            continue


_prepare_bundled_bin()


# ---------------- 基础工具 ----------------

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="ignore", **kw)


def has(binary: str) -> bool:
    return shutil.which(binary) is not None


def fmt_ts(sec: float) -> str:
    sec = max(0.0, float(sec))
    h, m = divmod(int(sec), 3600)
    m, s = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def get_duration(video: Path) -> float:
    if has("ffprobe"):
        r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(video)])
        try:
            return float(r.stdout.strip())
        except ValueError:
            pass
    r = run(["ffmpeg", "-i", str(video)])
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.?\d*)", r.stderr)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return 0.0


# ---------------- 音轨 ----------------

def extract_audio(video: Path, wav: Path) -> bool:
    r = run(["ffmpeg", "-y", "-i", str(video), "-vn",
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
    if r.returncode != 0 or not wav.exists() or wav.stat().st_size < 1024:
        return False
    return True


def prepare_whisper(model_size: str, root: Path) -> str:
    """确保 Whisper 权重在本地就绪，返回本地路径。

    权重不在 pip 包里，首次使用需从 HuggingFace 下载。国内直连常超时，
    因此官方源失败后自动切换到国内镜像 hf-mirror.com 重试。
    权重落在 models/ 目录，跟着整个文件夹走，之后完全离线可用。
    """
    from faster_whisper.utils import download_model

    local = root / f"faster-whisper-{model_size}"
    if (local / "model.bin").exists():
        print(f"[asr] 本地权重已就绪：{local}")
        return str(local)

    local.mkdir(parents=True, exist_ok=True)
    print(f"[asr] 首次使用，下载 Whisper {model_size} 权重（medium 约 1.5GB，耐心等）...")
    # 新版 huggingface_hub 默认走 Xet CDN（cas-server.xethub.hf.co），镜像站不支持会报 401，先关掉
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    try:
        p = download_model(model_size, output_dir=str(local))
    except Exception as e:      # noqa: BLE001
        print(f"[asr] 官方源连不上（{type(e).__name__}），改用国内镜像 hf-mirror.com ...")
        os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
        p = download_model(model_size, output_dir=str(local))
    print(f"[asr] 权重下载完成：{p}")
    return str(p)


def ensure_av_compat():
    """修补 PyAV 与 faster-whisper 的参数不匹配问题。

    faster-whisper 在 audio.py 里用 av.open(..., metadata_errors="ignore")，
    该参数 PyAV 13 引入、19 移除。装到 av>=19 会报
    "open() got an unexpected keyword argument 'metadata_errors'"。
    这里做一层兜底：检测到不支持就自动剥掉该参数。
    """
    try:
        import av
        import tempfile
    except Exception:      # noqa: BLE001
        return
    if getattr(av.open, "_v2d_patched", False):
        return

    supported, tmp = True, None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            tmp = f.name
        try:
            av.open(tmp, metadata_errors="ignore").close()
        except TypeError as e:
            # 参数绑定发生在真正打开文件之前，所以这里能干净地区分
            if "metadata_errors" in str(e):
                supported = False
        except Exception:
            supported = True      # 其它异常说明参数已被接受
    except Exception:             # noqa: BLE001
        return
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if supported:
        return

    orig = av.open

    def open_compat(*a, **kw):
        kw.pop("metadata_errors", None)
        return orig(*a, **kw)

    open_compat._v2d_patched = True
    av.open = open_compat
    print("[info] 检测到 PyAV 与 faster-whisper 不兼容，已启用兼容补丁"
          "（建议执行 pip install \"av<19\" 彻底修复）")


def transcribe(wav: Path, model_path: str, lang: str):
    from faster_whisper import WhisperModel
    ensure_av_compat()
    attempts = [("cuda", "int8"), ("cuda", "float16"), ("cpu", "int8")]
    last = None
    for device, ctype in attempts:
        try:
            print(f"[asr] device={device} compute={ctype}")
            m = WhisperModel(model_path, device=device, compute_type=ctype)
            segs, info = m.transcribe(str(wav), language=lang, vad_filter=True,
                                      vad_parameters=dict(min_silence_duration_ms=500),
                                      beam_size=5)
            out = [(float(s.start), float(s.end), s.text.strip()) for s in segs if s.text.strip()]
            del m
            gc.collect()
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
            print(f"[asr] 完成 {len(out)} 条，语言={info.language}")
            return out
        except Exception as e:      # noqa: BLE001
            last = e
            print(f"[asr] {device}/{ctype} 失败：{e}")
            gc.collect()
    raise RuntimeError(f"语音转写失败：{last}")


# ---------------- 抽帧 ----------------

def timed_frames(video: Path, out_dir: Path, interval: float, width: int, prefix: str = "t_"):
    out_dir.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-i", str(video),
         "-vf", f"fps=1/{interval},scale={width}:-1",
         "-q:v", "4", str(out_dir / f"{prefix}%06d.jpg")])
    files = sorted(out_dir.glob(f"{prefix}*.jpg"))
    return [(f, i * interval) for i, f in enumerate(files)]


def scene_frames(video: Path, out_dir: Path, threshold: float, width: int):
    """只在画面实质变化时抓帧。

    注意：ffmpeg 7 起用 -fps_mode 取代 -vsync，ffmpeg 9 已彻底移除 -vsync。
    写死 -vsync 会让整条命令直接失败、静默产出 0 张帧，这里自动兼容两种写法。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    vf = f"select='gt(scene,{threshold})',showinfo,scale={width}:-1"
    r = None
    for extra in (["-fps_mode", "vfr"], ["-vsync", "vfr"], []):
        r = run(["ffmpeg", "-y", "-i", str(video), "-vf", vf]
                + extra + ["-q:v", "4", str(out_dir / "s_%06d.jpg")])
        if r.returncode == 0:
            break
    times = [float(x) for x in re.findall(r"pts_time:(\d+\.?\d*)", (r.stderr or ""))]
    files = sorted(out_dir.glob("s_*.jpg"))
    n = min(len(files), len(times))
    if n == 0 and files:
        # showinfo 没解析到时间戳就退化成等间距估算，避免整批帧被丢掉
        return [(f, i * 1.0) for i, f in enumerate(files)]
    return [(f, times[i]) for i, f in enumerate(files[:n])]


def dhash(path: Path, size: int = 8):
    from PIL import Image
    import numpy as np
    im = Image.open(path).convert("L").resize((size + 1, size))
    a = np.asarray(im, dtype=np.float32)
    return (a[:, 1:] > a[:, :-1]).flatten()


def dedup(items, max_dist: int = 6):
    import numpy as np
    kept, last = [], None
    for p, ts in items:
        try:
            h = dhash(p)
        except Exception:      # noqa: BLE001
            continue
        if last is not None and int(np.count_nonzero(h != last)) <= max_dist:
            continue
        kept.append((p, ts))
        last = h
    return kept


def _load_ocr():
    try:
        from rapidocr_onnxruntime import RapidOCR
        return RapidOCR()
    except Exception:      # noqa: BLE001
        return None


# ---------------- 模型调用 ----------------

GROUP_PROMPT = """下面是视频第 {idx}/{total} 段的素材，时间段 {start}–{end}。

{sources}

请输出这一段的内容笔记，要求：
1. 先用一句话概括本段讲什么；
2. 再列 3-6 条要点，重点保留：画面文字里的标题与正文、语音里的核心观点、出现的数字/结论/操作步骤；
3. 说明这段内容相对前一段推进了什么；
4. 素材里没有的信息不要编造，看不清的写"无法辨认"；
5. 「画面文字」是 OCR 全文，可信度高于你的看图判断，两者冲突时以文字为准。

只输出笔记正文。"""


COMPRESS_PROMPT = """下面是视频第 {level} 层压缩任务：把第 {idx}/{total} 批（共 {n} 段）笔记合并成一份紧凑的章节稿。

【待合并笔记】
{notes}

要求：
1. 输出 Markdown，开头用二级标题概括这批内容的主题，并标注时间范围；
2. 保留所有关键事实：数据、结论、专有名词、操作步骤、重要文字原文；
3. 去掉重复表述和客套话，合并同类项；
4. 控制在 900 字以内，宁可密一点也不要丢关键信息。

只输出章节稿正文。"""


FINAL_PROMPT = """你是文档撰写助手。下面是长视频分层压缩后的全部章节稿（视频总时长 {duration}）。

【章节稿】
{notes}

请整理成一份结构完整的中文文档，严格用 Markdown 输出：
1. 一级标题：文档主题（一句话概括整个视频）
2. 200 字以内的内容摘要
3. 若干二级标题，按时间顺序或逻辑关系组织章节，每章下用三级标题或要点列表展开
4. 保留出现过的文字原文、数据、结论、步骤、专有名词
5. 若内容具有操作演示性质，整理出可执行的步骤清单
6. 结尾加"关键结论"小节，列 5 条左右
7. 不要写"根据视频内容"这类元叙述，不要编造章节稿中没有的信息

只输出 Markdown 正文。"""


# ---------------- 题库模板的提示词（--template quiz） ----------------

QUIZ_GROUP_PROMPT = """下面是视频第 {idx}/{total} 段的素材，时间段 {start}–{end}。
这是一个题目讲解类视频，请把本段出现的所有题目逐条整理出来。

{sources}

输出格式（严格照抄，每题一个块，块之间空一行）：

[第1题(单选)]
题目: 题干原文
选项A: 选项内容
选项B: 选项内容
选项C: 选项内容
选项D: 选项内容
答案: A
解析: 讲解要点

规则：
1. 题型判定，**素材里出现的字样优先级最高**：
   - 画面题头写了「多选题」「多选」「（多选）」→ 一律多选，不要因为它只有 4 个选项就写成单选；
   - 画面题头写了「判断题」「单选」→ 按它写；
   - 选项前是方框 □ / ☐ → 多选；是圆圈 ○ / ● → 单选；
   - 都没有明确字样时：选项只有"正确/错误""对/错""是/否"→ 判断；
     题干出现"哪些""至少两项""以下说法错误的是（多选）"→ 多选；其余 → 单选。
2. 选项按实际数量写。判断、多选常常只有 A、B 两项或多到 E、F，不要硬凑四个。
3. **编号照抄画面原始题号**，不要重新编号！
   画面/OCR 里题头写「第37题」「37.」「37、」就原样输出为 [第37题(...)]。
   只有当素材里完全看不出编号时，才按本段出现顺序临时编号（第1题、第2题……）。
   编号必须真实，禁止为了让序号好看而改动——编号是用来核对有没有漏题的，改了就再也查不出来。
4. **同一道题在素材里反复出现（同一画面被多帧采样）时，只输出一次**，不要因为看到十遍就写十遍；
   同一道题跨多个画面也只算一题。
5. 「答案」「解析」只有素材里明确出现才写，没有就整行省略，绝对不要猜。
6. 看不清就写"无法辨认"，不要编造。OCR 文字的可信度高于你的看图判断，冲突时以文字为准。
7. 不要输出任何前言、总结、说明文字，只输出题块。本段一道题都没有就输出"（本段无题目）"。

只输出题块。"""


QUIZ_COMPRESS_PROMPT = """下面是第 {level} 层合并任务：把第 {idx}/{total} 批（共 {n} 段）题目笔记合并成一份。

【待合并笔记】
{notes}

要求：
1. 保留所有题目块，格式一字不改（[第N题(...)] / 题目: / 选项X: / 答案: / 解析:）。
2. 题干重复的题只保留一条；同一题的解析可以互补合并。
3. 不要改写题干和选项的原文，不要自行归纳成段落。
4. **不要重新编号**，各段保留自己的原始编号（这才看得出来有没有漏题）。
5. 只输出合并后的题块，不要任何前言或总结。"""


QUIZ_FINAL_PROMPT = """下面是题目讲解视频整理出来的全部题目笔记（视频总时长 {duration}）。

【题目笔记】
{notes}

请输出最终题库：
1. 只输出题块，不要标题、摘要、目录、结语，不要任何说明性文字。
2. **保留笔记里的原始题号，严禁重新编号**：笔记写第37题就必须是第37题。
   原始编号之间的空缺说明那道题没抓到，**它是漏题的唯一线索，绝对不允许补位顺延**。
3. 每题严格用下面的格式，块之间空一行：

[第1题(单选)]
题目: ...
选项A: ...
选项B: ...

4. 完全相同的题只保留一次（题干一致就是同一题，即使选项顺序不同）。
5. 题型照抄笔记里的，**不要自己重判**：笔记写多选就是多选，不要改成单选。
6. 题干和选项保持原文，不要改写、不要补全你没有看到的内容。
7. 素材没给答案的题，就不要写"答案:"这一行。

只输出题块。"""


# ---------------- 题库后处理：题干去重 + 题型修正 + 连续编号 ----------------

_QUIZ_HEAD = re.compile(r"\[\s*第\s*(\d+)\s*题\s*[（(]?\s*([^）)\]]*?)\s*[）)]?\s*\]")
_NORM_DROP = re.compile(r"[\s，。、；：？！（）()【】\[\]{}“”\"'‘’,.;:?!\-—_~·]")


def _norm(s: str) -> str:
    return _NORM_DROP.sub("", s or "")


def _norm_map(s: str):
    """归一化文本 + 每个字符在原串中的下标，用于把定位结果映射回原文。"""
    out, pos = [], []
    for i, ch in enumerate(s or ""):
        if _NORM_DROP.match(ch):
            continue
        out.append(ch)
        pos.append(i)
    return "".join(out), pos


def _norm_type(t: str) -> str:
    t = _norm(t)
    if "判断" in t:
        return "判断"
    if "多选" in t or "多項" in t:
        return "多选"
    if "单选" in t:
        return "单选"
    return t or "单选"


def dedupe_quiz(md: str, source_text: str = ""):
    """题库后处理（模型靠不住的地方用代码兜）。

    1. 去重：**同一题号**最可靠，其次才是题干相似度；题干太短不足以区分，
       必须同号才合并——否则两道题干雷同的判断题会被误并成一题；
    2. 题型以素材原文为准：题干前紧邻处出现「多选题/多选」或选项用方框 □ → 多选；
       出现「判断题/判断」→ 判断。模型判错的在这里纠正；
    3. **保留原始题号，不重排**。编号之间的空缺就是漏题，重排会把它抹平；
    4. 统计断号，返回缺失题号列表。
    返回 (新文本, 合并的重复题数, 修正的题型数, 缺失题号列表)。
    """
    import difflib

    lines = md.splitlines()
    blocks, cur = [], None
    for ln in lines:
        m = _QUIZ_HEAD.match(ln.strip())
        if m:
            if cur:
                blocks.append(cur)
            cur = {"num": int(m.group(1)), "type": _norm_type(m.group(2)), "body": []}
        elif cur is not None:
            cur["body"].append(ln)
    if cur:
        blocks.append(cur)
    if not blocks:
        return md, 0, 0, []

    src = source_text or ""
    nsrc, nmap = _norm_map(src) if src else ("", [])

    kept, sigs = [], []
    merged = fixed = 0
    for b in blocks:
        qline = next((l for l in b["body"]
                      if _norm(l).startswith("题目") or _norm(l).startswith("题干")),
                     b["body"][0] if b["body"] else "")
        sig = _norm(re.sub(r"^(题目|题干)[:：]", "", qline))[:60]

        dup = None
        reason = ""
        # ① 同一题号 → 同一题（试卷画面上印着号，这是最可靠的判据）
        if b["num"]:
            for i, k in enumerate(kept):
                if k["num"] == b["num"]:
                    dup, reason = i, "same-number"
                    break
        if dup is not None and reason == "same-number":
            # 同号但题干完全不像 → 多半是模型把两道题编了同一个号，别硬并
            o = sigs[dup]
            if sig and o and len(sig) >= 6 and len(o) >= 6:
                r = difflib.SequenceMatcher(None, o, sig).ratio()
                if r < 0.5 and not (o[:8] in sig or sig[:8] in o):
                    dup = None
        # ② 异号但题干逐字相同 → 也算同一题（模型把同一题编了两个号）。
        #    只差几个字的题干绝不合并——那是两道不同的题，吞了就是漏题
        if dup is None and sig:
            for i, s in enumerate(sigs):
                if s and s == sig:
                    dup, reason = i, "same-text"
                    break

        if dup is not None:
            merged += 1
            have = _norm("".join(kept[dup]["body"]))
            for l in b["body"]:
                if not l.strip():          # 跳过硬块之间的空行，别把空行也搬过去
                    continue
                k = _norm(l)
                if (k.startswith("答案") and "答案" not in have) or \
                   (k.startswith("解析") and "解析" not in have):
                    body = kept[dup]["body"]
                    # 插到最后一行有效内容之后，避免落在尾部空行后面
                    ins = max(i for i, x in enumerate(body) if x.strip()) + 1
                    body.insert(ins, l)
                    have += k
            continue

        # 题型以素材为准
        if nsrc and sig:
            j = -1
            for kl in (10, 8, 6, 5):
                j = nsrc.find(sig[:kl])
                if j >= 0:
                    break
            if j >= 0:
                oi = nmap[j]
                # 只认「紧挨着题干之前的那个题头」（第N题（多选题）这种），
                # 否则大范围回溯会吃到上一题的题型字样
                seg = src[max(0, oi - 60):oi]
                hits = list(re.finditer(r"第\s*\d+\s*题", seg))
                head_txt = seg[hits[-1].start():] if hits else ""
                probe = _norm(head_txt + src[oi:oi + 40])
                after = src[oi:oi + 260]                   # 题干之后的选项区域
                if "多选" in probe:
                    if b["type"] != "多选":
                        b["type"] = "多选"
                        fixed += 1
                elif "判断" in probe:
                    if b["type"] != "判断":
                        b["type"] = "判断"
                        fixed += 1
                # 只在题干「之后」找勾选框：往前找会误吃上一题的方框
                elif "□" in after or "☐" in after or "▢" in after:
                    if b["type"] != "多选":
                        b["type"] = "多选"
                        fixed += 1

        kept.append(b)
        sigs.append(sig)

    # 按原始题号升序输出，方便按序号核对
    order = sorted(range(len(kept)),
                   key=lambda i: (kept[i]["num"] if kept[i]["num"] else 10 ** 6, i))

    # 断号 = 漏题。只在编号分布合理时推断，避免模型自编序号造成误报
    nums = [b["num"] for b in kept if b["num"]]
    missing = []
    if len(nums) >= 3:
        lo, hi = min(nums), max(nums)
        have = set(nums)
        cand = [n for n in range(lo, hi + 1) if n not in have]
        # 缺得比有的还多，说明编号本来就不是连续编排的，不报警
        if cand and len(cand) <= len(have):
            missing = cand

    out = []
    for i in order:
        b = kept[i]
        out.append(f"[第{b['num']}题({b['type']})]")
        body = list(b["body"])
        while body and not body[0].strip():
            body.pop(0)
        while body and not body[-1].strip():
            body.pop()
        out.extend(body)
        out.append("")
    return "\n".join(out).rstrip() + "\n", merged, fixed, missing


_TOKEN_USAGE = {"prompt": 0, "completion": 0}


def _progress(percent: int, label: str, text: str = ""):
    """输出结构化总进度标记，供桌面端解析显示总进度条。"""
    percent = max(0, min(100, int(percent)))
    print(f"[progress] {percent}|{label}|{text}", flush=True)


def _report_tokens(r):
    """累计并打印 Ollama 返回的 token 用量（输入/输出）。"""
    try:
        p = int((r.get("prompt_eval_count") if hasattr(r, "get") else None) or 0)
        c = int((r.get("eval_count") if hasattr(r, "get") else None) or 0)
    except Exception:  # noqa: BLE001
        return
    if p == 0 and c == 0:
        return
    _TOKEN_USAGE["prompt"] += p
    _TOKEN_USAGE["completion"] += c
    print(f"[tokens] 本次 输入 {p} / 输出 {c}；累计 输入 {_TOKEN_USAGE['prompt']} / 输出 {_TOKEN_USAGE['completion']}",
          flush=True)


def _ollama_chat(model: str, messages: list, num_ctx: int, temperature: float, tries: int = 2):
    """调用 ollama.chat；本地推理进程偶发崩溃（llama-server terminated / 500 / 超时）时自动重试一次。"""
    import ollama
    last = None
    for i in range(1, tries + 1):
        try:
            r = ollama.chat(model=model, messages=messages,
                            options={"num_ctx": num_ctx, "temperature": temperature})
            _report_tokens(r)
            return r
        except Exception as e:  # noqa: BLE001
            last = e
            msg = str(e)
            low = msg.lower()
            retryable = ("llama-server" in low) or ("status code: 500" in low) or ("timed out" in low) or ("connection" in low)
            if i >= tries or not retryable:
                break
            tail = msg.strip().splitlines()[-1] if msg.strip() else type(e).__name__
            print(f"[warn] 本地模型调用失败（{tail[:140]}），2 秒后重试一次…", flush=True)
            time.sleep(2.0)
    print(f"[error] 本地 AI 模型调用失败：{last}")
    raise last


def ollama_vlm(model: str, prompt: str, images: list[Path], num_ctx: int) -> str:
    r = _ollama_chat(model,
                     [{"role": "user", "content": prompt,
                       "images": [str(p) for p in images]}],
                     num_ctx, 0.2)
    return r["message"]["content"].strip()


def ollama_text(model: str, prompt: str, num_ctx: int) -> str:
    r = _ollama_chat(model, [{"role": "user", "content": prompt}], num_ctx, 0.3)
    return r["message"]["content"].strip()


# ---------------- 分层汇总 ----------------

def hierarchical_reduce(notes: list[str], model: str, num_ctx: int,
                        max_items: int, chunk: int, duration: str,
                        compress_prompt: str = COMPRESS_PROMPT,
                        final_prompt: str = FINAL_PROMPT) -> str:
    """笔记太多就逐层压缩，直到能一次性装进上下文，再出最终成稿。"""
    cur, level = notes, 0
    while len(cur) > max_items:
        level += 1
        groups = [cur[i:i + chunk] for i in range(0, len(cur), chunk)]
        if len(groups) <= 1:
            break
        nxt = []
        for gi, g in enumerate(groups, 1):
            _progress(92, "分层压缩笔记", f"第 {level} 层 {gi}/{len(groups)} 批")
            prompt = compress_prompt.format(level=level, idx=gi, total=len(groups),
                                            n=len(g), notes="\n\n".join(g))
            nxt.append(ollama_text(model, prompt, num_ctx))
            print(f"      第 {level} 层 {gi}/{len(groups)} 批已合并")
        cur = nxt
        print(f"[reduce] 第 {level} 层压缩：{len(notes) if level==1 else '上层级'} -> {len(cur)} 份")
    _progress(95, "生成最终稿")
    return ollama_text(model, final_prompt.format(duration=duration,
                                                  notes="\n\n".join(cur)), num_ctx)


# ---------------- 漏检审计 ----------------

def audit_report(draft_md: str, ocr_tl, asr, notes, duration: float, out_path: Path,
                 quiz_stats=None):
    """回答"到底漏没漏"：时间轴空洞 + 未进入成稿的画面文字。"""
    L = ["# 漏检审计报告", "",
         "用于判断内容是否漏采。两条结论都要人工复核，别直接当定论：",
         "- **时间空洞**：该时间段既无画面文字也无语音，属于「可能真的漏了」",
         "- **未覆盖文字**：画面出现过但成稿里没找到，多数是改写归纳导致，少数是真漏",
         ""]

    slot = 60.0
    n = max(1, math.ceil(duration / slot))
    holes = []
    for i in range(n):
        a, b = i * slot, min((i + 1) * slot, duration)
        has_ocr = any(a <= t < b for t, _ in ocr_tl)
        has_asr = any(s < b and e > a for s, e, _ in asr)
        if not has_ocr and not has_asr:
            holes.append((a, b))

    L.append(f"## 1. 时间轴空洞（每格 {slot:.0f} 秒）")
    if not holes:
        L.append("无。全片每一格都有画面文字或语音覆盖。")
    else:
        L.append(f"共 {len(holes)} 格完全没有素材，重点复核这些位置：")
        for a, b in holes:
            L.append(f"- {fmt_ts(a)} – {fmt_ts(b)}")
    L.append("")

    flat = re.sub(r"\s+", "", draft_md)
    cand = {}
    for t, txt in ocr_tl:
        for line in txt.splitlines():
            s = line.strip()
            if 4 <= len(s) <= 40:
                cand.setdefault(s, t)
    miss = [(s, t) for s, t in cand.items() if re.sub(r"\s+", "", s) not in flat]
    miss.sort(key=lambda x: -len(x[0]))

    L.append("## 2. 未进入成稿的画面文字")
    if not cand:
        L.append("（未启用 OCR 或未识别到文字，跳过此项）")
    else:
        rate = 100 * (1 - len(miss) / len(cand))
        L.append(f"画面共 {len(cand)} 条独立文字行，{len(miss)} 条未出现在成稿中，"
                 f"字面覆盖率 {rate:.0f}%。")
        L.append("")
        L.append("按长度排序前 30 条（越长越可能是整句，优先复核）：")
        for s, t in miss[:30]:
            L.append(f"- [{fmt_ts(t)}] {s}")
    L.append("")

    L.append("## 3. 规模核对")
    L.append(f"- 视频时长：{fmt_ts(duration)}")
    L.append(f"- 段落笔记：{len(notes)} 段")
    L.append(f"- OCR 文字时间点：{len(ocr_tl)} 个")
    L.append(f"- 语音片段：{len(asr)} 条")
    L.append("")

    # ---- 4. 题号核对（题库视频专用：OCR 里发现「第N题」才启用） ----
    qnums = {}
    for t, txt in ocr_tl:
        for m in re.finditer(r"第\s*(\d+)\s*题", txt):
            qnums.setdefault(int(m.group(1)), t)
    L.append("## 4. 题号核对")
    if not qnums:
        L.append("（画面文字里没发现「第N题」字样，非题库视频，跳过）")
    else:
        lo, hi = min(qnums), max(qnums)
        gotnums = {int(x) for x in re.findall(r"\[\s*第\s*(\d+)\s*题", draft_md)}
        lost = sorted(n for n in qnums if n not in gotnums)
        L.append(f"- 画面里 OCR 到的题号：第{lo}题 ~ 第{hi}题，共 {len(qnums)} 个不同编号")
        L.append(f"- 成稿题目数：{len(gotnums)}（题号保持原始编号，可直接与上面逐号对照）")
        if lost:
            detail = "、".join(f"第{n}题({fmt_ts(qnums[n])})" for n in lost[:40])
            more = " ……" if len(lost) > 40 else ""
            L.append(f"- **画面出现过、但没进成稿的有 {len(lost)} 题：**")
            L.append(f"  {detail}{more}")
            L.append("- 按上面时间点去 frames/ 找对应帧确认内容。"
                     "若确实有题：调小 `--interval`（抽密一点）或调大 `--ocr-budget` 后重跑")
        else:
            L.append("- 画面里出现过的编号全部都在成稿中。"
                     "建议再随机抽 2~3 题对比题干文字，确认内容没被改写")
        extra = sorted(n for n in gotnums if not (lo <= n <= hi))
        if extra:
            L.append(f"- 成稿里有 {len(extra)} 个编号落在画面题号范围之外"
                     f"（{extra[:20]}）：可能是模型自定义编号或误识别，抽查确认")
    L.append("")

    if quiz_stats:
        merged, fixed, missing = quiz_stats
        L.append("## 5. 题库后处理记录")
        L.append(f"- 合并重复题：{merged} 道（同一题被多段采样，已只保留一份并补全答案/解析）")
        L.append(f"- 纠正题型：{fixed} 道（模型判错，已按素材里的「多选/判断」字样改回）")
        L.append("- 题号沿用视频里的原始编号，**没有重排**，所以断号就意味着漏题")
        if missing:
            hs = ", ".join(str(n) for n in missing[:40])
            more = " ……" if len(missing) > 40 else ""
            L.append("")
            L.append(f"### ⚠ 缺失题号（共 {len(missing)} 道）")
            L.append(f"第 {hs} 题{more}")
            L.append("")
            L.append("这些编号在视频里出现过，但没进成稿。常见原因：")
            L.append("1. 这几道题的画面停留时间太短，抽帧没覆盖到 → 调小 `--interval` 或调大 `--ocr-budget`")
            L.append("2. 分段边界正好把一题切成两半，两段都拼不完整 → 调大 `--num-ctx`")
            L.append("3. 画面是整屏答案/解析页，模型当噪声丢掉 → 检查该时间点的帧")
        else:
            L.append("- 未发现断号")
        L.append("")

    out_path.write_text("\n".join(L), encoding="utf-8")


# ---------------- Markdown -> docx ----------------

def md_to_docx(md: str, out_path: Path):
    from docx import Document
    from docx.shared import Pt
    from docx.oxml.ns import qn

    doc = Document()
    st = doc.styles["Normal"]
    st.font.name = "微软雅黑"
    st.font.size = Pt(10.5)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")

    for hs, size in (("Heading 1", 18), ("Heading 2", 14), ("Heading 3", 12)):
        s = doc.styles[hs]
        s.font.name = "微软雅黑"
        s.font.size = Pt(size)
        s.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")

    def add_runs(par, text):
        for part in re.split(r"(\*\*.+?\*\*)", text):
            if not part:
                continue
            if part.startswith("**") and part.endswith("**") and len(part) > 4:
                par.add_run(part[2:-2]).bold = True
            else:
                par.add_run(part)

    for raw in md.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("### "):
            add_runs(doc.add_heading(level=3), s[4:].strip())
        elif s.startswith("## "):
            add_runs(doc.add_heading(level=2), s[3:].strip())
        elif s.startswith("# "):
            add_runs(doc.add_heading(level=1), s[2:].strip())
        elif re.match(r"^\[第.+?\]$", s):
            # 题库模板的题头，加粗单独成段
            par = doc.add_paragraph()
            run_ = par.add_run(s)
            run_.bold = True
            run_.font.size = Pt(12)
        elif s.startswith("|"):
            doc.add_paragraph(s.strip("|").replace("|", " / "))
        elif re.match(r"^[-*+]\s+", s):
            add_runs(doc.add_paragraph(style="List Bullet"), re.sub(r"^[-*+]\s+", "", s))
        elif re.match(r"^\d+[.)]\s+", s):
            add_runs(doc.add_paragraph(style="List Number"), re.sub(r"^\d+[.)]\s+", "", s))
        elif re.match(r"^>\s?", s):
            add_runs(doc.add_paragraph(style="Intense Quote"), re.sub(r"^>\s?", "", s))
        else:
            add_runs(doc.add_paragraph(), s)

    doc.save(str(out_path))


# ---------------- 主流程 ----------------

def main():
    ap = argparse.ArgumentParser(description="长视频 → Word 文档（分层汇总 + 断点续跑）")
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", default="long_notes.docx")
    ap.add_argument("--vlm", default="qwen3-vl:8b")
    ap.add_argument("--llm", default="", help="压缩/成稿用模型，缺省同 --vlm")
    ap.add_argument("--mode", choices=["auto", "vision", "ocr", "asr"], default="auto",
                    help="auto=自动判断；vision=看图；ocr=纯文字快通道；asr=只靠语音")
    ap.add_argument("--template", choices=["general", "quiz"], default="general",
                    help="输出模板：general=普通文档；quiz=题库格式（题号/题目/选项）")
    ap.add_argument("--budget", type=int, default=240, help="视觉精选帧数预算，总帧数收敛到这个值")
    ap.add_argument("--interval", type=float, default=0, help="手动指定抽帧间隔秒，覆盖自动计算")
    ap.add_argument("--ocr-budget", type=int, default=600,
                    help="OCR 专用高密度帧预算；OCR 比视觉模型便宜得多，可以多抽")
    ap.add_argument("--dedup-dist", type=int, default=2,
                    help="去重汉明距离阈值，0=只丢完全相同的帧(最保险)，越大越激进")
    ap.add_argument("--audit", action="store_true", default=True,
                    help="生成漏检审计报告 audit.md（默认开启）")
    ap.add_argument("--group", type=int, default=8, help="每段喂几张图")
    ap.add_argument("--num-ctx", type=int, default=12288)
    ap.add_argument("--reduce-max", type=int, default=10, help="笔记超过这个数就启动分层压缩")
    ap.add_argument("--reduce-chunk", type=int, default=8, help="每层每批合并几条")
    ap.add_argument("--scene-th", type=float, default=0.25)
    ap.add_argument("--no-scene", action="store_true")
    ap.add_argument("--scene-only", action="store_true",
                    help="只在画面变化时抽帧，完全放弃定时抽帧。"
                         "PPT/录屏这类静态画面多的视频用它，帧数和段数都会大幅下降")
    ap.add_argument("--width", type=int, default=896, help="帧宽度，越小越省 token")
    ap.add_argument("--whisper", default="medium")
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--ocr", choices=["auto", "on", "off"], default="auto")
    ap.add_argument("--fresh", action="store_true", help="忽略断点缓存，全部重跑")
    ap.add_argument("--keep-frames", action="store_true")
    ap.add_argument("--workdir", default="")
    args = ap.parse_args()

    llm = args.llm or args.vlm
    video = Path(args.video).expanduser().resolve()
    if not video.exists():
        sys.exit(f"[error] 视频不存在：{video}")
    if not has("ffmpeg"):
        sys.exit("[error] 未找到 ffmpeg，请先安装并加入 PATH")

    work = Path(args.workdir).expanduser().resolve() if args.workdir else \
        Path(video.parent) / f"_v2dl_{video.stem}"
    work.mkdir(parents=True, exist_ok=True)
    fdir = work / "frames"

    duration = get_duration(video)
    print(f"[info] 视频：{video.name}   时长：{fmt_ts(duration)}")
    _progress(2, "准备中")

    # ---------- 1. 语音（有就白捡，没有就跳过） ----------
    asr = []
    wav = work / "audio.wav"
    if args.mode != "ocr":
        if extract_audio(video, wav):
            _progress(5, "语音转写")
            local_model = prepare_whisper(args.whisper, _resource_root() / "models")
            asr = transcribe(wav, local_model, args.lang)
            (work / "transcript.srt").write_text(
                "\n\n".join(f"{i+1}\n{fmt_ts(a)} --> {fmt_ts(b)}\n{t}"
                            for i, (a, b, t) in enumerate(asr)), encoding="utf-8")
            _progress(15, "语音转写完成")
        else:
            print("[info] 未检测到音轨，按无音频处理")
            _progress(15, "跳过语音转写")

    # ---------- 2. 抽帧：预算制 ----------
    if args.mode == "asr":
        items = []
        print("[info] asr 模式，跳过抽帧")
        _progress(25, "跳过抽帧")
    else:
        _progress(15, "抽取画面帧")
        if args.scene_only:
            # 只在画面实质变化时抓帧：静态长镜头不再重复采样
            print(f"[info] scene-only 模式：只在画面变化时抽帧（阈值 {args.scene_th}）")
            items = scene_frames(video, fdir, args.scene_th, args.width)
            print(f"[info] 场景切换帧 {len(items)} 张")
            if len(items) < 5:
                print(f"[warn] 场景检测只抓到 {len(items)} 张 —— 说明这个视频画面变化极小"
                      f"（白底试卷 / 文档翻页类常见），ffmpeg 的场景分数低于任何可用阈值，"
                      f"这条路对它不适用，自动补一层定时抽帧兜底")
                if args.interval > 0:
                    fb = args.interval
                else:
                    fb = max(2.0, duration / max(1, args.budget))
                print(f"[warn] 兜底密度：每 {fb:.1f} 秒 1 帧（约 {int(duration / fb)} 张）；"
                      f"想更稳可加 --interval 2")
                items += timed_frames(video, fdir, fb, args.width)
        else:
            interval = args.interval if args.interval > 0 else max(8.0, duration / max(1, args.budget))
            if args.interval <= 0:
                print(f"[info] 帧数预算 {args.budget} 张 -> 自动抽帧间隔 {interval:.1f}s")
            items = timed_frames(video, fdir, interval, args.width)
            print(f"[info] 定时抽帧 {len(items)} 张")
            if not args.no_scene:
                sf = scene_frames(video, fdir, args.scene_th, args.width)
                print(f"[info] 场景切换帧 {len(sf)} 张")
                items += sf
        items.sort(key=lambda x: x[1])
        before = len(items)
        items = dedup(items, args.dedup_dist)
        print(f"[info] 视觉帧去重（阈值 {args.dedup_dist}）：{before} -> {len(items)} 张")
        _progress(25, "抽帧完成")

    if not items and args.mode != "asr":
        sys.exit("[error] 没有抽到有效画面")

    # ---------- 2.5 OCR 专用高密度帧 ----------
    # OCR 走 CPU、比视觉模型便宜一到两个数量级，所以单独抽一套高密度帧专保文字覆盖。
    # 视觉模型只看精选的那 240 张，但文字来自这套高密度帧 —— 图漏了，字还在。
    ocr_items = []
    if args.ocr != "off" and args.mode != "asr" and items:
        # 关键：OCR 帧永远走独立的高密度采样，**不复用视觉帧**。
        # 曾经在 scene-only 下复用过，结果场景检测失效时（试卷类视频）连文字保险一起失效，
        # 整页文字静默丢失。OCR 跑 CPU、便宜一到两个数量级，这里不能省。
        oiv = max(1.0, duration / max(1, args.ocr_budget))
        print(f"[info] OCR 高密度抽帧：间隔 {oiv:.1f}s（预算 {args.ocr_budget} 帧，"
              f"只丢弃完全相同的帧）")
        _progress(26, "抽取 OCR 帧")
        ocr_items = dedup(timed_frames(video, fdir, oiv, args.width, "o_"), 0)
        print(f"[info] OCR 帧 {len(ocr_items)} 张（视觉帧 {len(items)} 张，两者独立）")

    # ---------- 3. OCR（高密度帧 + 全片文字时间轴） ----------
    ocr_text = {}          # Path -> 该帧文字
    ocr_tl = []            # [(秒, 文字)] 全片文字时间轴，分段与审计都依赖它
    engine = None
    if args.ocr != "off" and ocr_items:
        engine = _load_ocr()
        if engine is None:
            if args.ocr == "on":
                print("[warn] 未安装 rapidocr-onnxruntime，跳过；"
                      "执行 pip install rapidocr-onnxruntime 可启用")
        else:
            print(f"[info] OCR 逐帧识别中（CPU，共 {len(ocr_items)} 帧）...")
            _progress(30, "OCR 识别", f"0/{len(ocr_items)} 帧")
            t0 = time.time()
            for i, (p, ts) in enumerate(ocr_items):
                try:
                    res, _ = engine(str(p))
                    if res:
                        txt = "\n".join(r[1] for r in res if r[1]).strip()
                        if txt:
                            ocr_text[p] = txt
                            ocr_tl.append((ts, txt))
                except Exception as e:      # noqa: BLE001
                    print(f"[warn] OCR 失败 {p.name}: {e}")
                if (i + 1) % 50 == 0:
                    el = time.time() - t0
                    print(f"      {i+1}/{len(ocr_items)}（已用 {el:.0f}s，"
                          f"预计还需 {el/(i+1)*(len(ocr_items)-i-1):.0f}s）")
                if (i + 1) % 5 == 0 or i + 1 == len(ocr_items):
                    _progress(30 + int(30 * (i + 1) / max(1, len(ocr_items))),
                              "OCR 识别", f"{i+1}/{len(ocr_items)} 帧")
            print(f"[info] OCR 完成：{len(ocr_tl)}/{len(ocr_items)} 帧识别到文字，"
                  f"耗时 {time.time()-t0:.0f}s")
            _progress(60, "OCR 识别完成")
            (work / "ocr.txt").write_text(
                "\n\n".join(f"[{fmt_ts(t)}]\n{txt}" for t, txt in ocr_tl), encoding="utf-8")

    # ---------- 4. 决定模式 ----------
    mode = args.mode
    if mode == "auto":
        if ocr_tl:
            avg = sum(len(t) for _, t in ocr_tl) / max(1, len(ocr_tl))
            cover = len(ocr_tl) / max(1, len(ocr_items))
            if avg >= 40 and cover >= 0.6:
                mode = "ocr"
                print(f"[auto] 画面文字丰富（均值 {avg:.0f} 字/帧，覆盖 {cover:.0%}）-> 启用 OCR 快通道")
            else:
                mode = "vision"
                print(f"[auto] 画面文字偏少（均值 {avg:.0f} 字/帧）-> 走视觉理解")
        elif asr:
            mode = "asr"
            print("[auto] 无画面素材、有语音 -> 走纯语音")
        else:
            mode = "vision"
            print("[auto] 走视觉理解")
    print(f"[info] 采用模式：{mode}")

    # ---------- 5. 分段 ----------
    # 单段能装多少字，跟着 --num-ctx 走；超出会截断，等于真丢内容
    ocr_char_limit = max(4000, int(args.num_ctx * 0.56))
    if mode == "asr":
        seg_len = 180.0
        total = max(1, math.ceil(duration / seg_len))
        chunks = [(i * seg_len, min((i + 1) * seg_len, duration), []) for i in range(total)]
    elif mode == "ocr":
        # 文字快通道：按「文字总量」切段，与抽帧密度解耦。
        # 若沿用「按帧分组」，抽帧一密每段就会堆进上万字，被 seg_ocr[:6000] 截断、
        # 后半段内容静默丢失。这里按每段约 4200 字反算段数，保证不被截断。
        total_chars = sum(len(t) for _, t in ocr_tl) + sum(len(t) for _, _, t in asr)
        per_chunk = max(1500, int(ocr_char_limit * 0.6))
        nseg = max(1, math.ceil(total_chars / per_chunk))
        seg_len = max(45.0, duration / nseg)
        total = max(1, math.ceil(duration / seg_len))
        seg_len = duration / total
        chunks = [(i * seg_len, min((i + 1) * seg_len, duration), []) for i in range(total)]
    else:
        total = math.ceil(len(items) / args.group)
        chunks = []
        for gi in range(total):
            part = items[gi * args.group: (gi + 1) * args.group]
            chunks.append((part[0][1], part[-1][1], part))

    # 每段真实耗时要跑完才知道，这里只用经验值给个量级参考
    per = {"ocr": 200, "vision": 300, "asr": 120}.get(mode, 240)
    est = total * per
    print(f"[info] 共 {total} 段，粗略预计 {est // 60} 分——"
          f"仅供参考，跑完第一段后按真实速度自动校正")
    _progress(62, "模型整理笔记", f"共 {total} 段")

    prog_path = work / "progress.json"
    prog = {}
    if prog_path.exists() and not args.fresh:
        try:
            prog = json.loads(prog_path.read_text(encoding="utf-8"))
            print(f"[info] 发现断点缓存 {len(prog)} 条，自动续跑")
        except Exception:      # noqa: BLE001
            prog = {}

    if args.template == "quiz":
        group_prompt = QUIZ_GROUP_PROMPT
        comp_prompt, final_prompt = QUIZ_COMPRESS_PROMPT, QUIZ_FINAL_PROMPT
        print("[info] 输出模板：题库（[第N题(题型)] / 题目 / 选项）")
    else:
        group_prompt = GROUP_PROMPT
        comp_prompt, final_prompt = COMPRESS_PROMPT, FINAL_PROMPT

    notes, t0 = [], time.time()
    for gi, (ts0, ts1, part) in enumerate(chunks):
        # 模板也进缓存键：换模板后旧笔记会自动重跑，不会串味
        key = f"{args.template}|{mode}|{args.vlm}|{llm}|{gi}"
        if key in prog:
            notes.append(prog[key])
            print(f"[skip] 段 {gi+1}/{total} 已缓存")
            _progress(62 + int(28 * (gi + 1) / max(1, total)), "模型整理笔记",
                      f"已完成 {gi+1}/{total} 段（缓存）")
            continue
        _progress(62 + int(28 * gi / max(1, total)), "模型整理笔记",
                  f"正在处理第 {gi+1}/{total} 段")

        seg_asr = "\n".join(t for (a, b, t) in asr if a < ts1 and b > ts0)
        # 关键：本段文字取自「高密度 OCR 时间轴」，不是只看精选的那几张图。
        # 即便某张图抽漏了，只要那一秒被 OCR 扫到，文字就还在。
        seg_ocr = "\n".join(f"· [{fmt_ts(t)}] {txt}" for t, txt in ocr_tl if ts0 <= t < ts1)

        if mode == "ocr":
            LIMIT = ocr_char_limit
            if len(seg_ocr) > LIMIT:
                print(f"[warn] 段 {gi+1} OCR 文字 {len(seg_ocr)} 字超出单段上限 {LIMIT}，"
                      f"已截断——这是真丢内容，请调小 --ocr-budget 或加大 --reduce-chunk")
            blocks = [f"【时间段 {fmt_ts(ts0)}–{fmt_ts(ts1)}，本段未提供画面图，仅依据文字】",
                      "画面文字（本段 OCR 全文）：\n" + (seg_ocr[:LIMIT] or "（无）")]
            if seg_asr:
                blocks.append("语音转写：\n" + seg_asr[:1500])
            prompt = group_prompt.format(idx=gi + 1, total=total, start=fmt_ts(ts0),
                                         end=fmt_ts(ts1),
                                         sources="\n\n".join(blocks))
            note = ollama_text(llm, prompt, args.num_ctx)
        else:
            blocks = []
            if part:
                blocks.append("【画面采样点】" + "、".join(fmt_ts(ts) for _, ts in part))
                blocks.append("【本段画面文字（高密度 OCR 全文）】\n" + (seg_ocr[:ocr_char_limit] or "（无）"))
            if seg_asr:
                blocks.append("【本段语音转写】\n" + seg_asr[:2000])
            prompt = group_prompt.format(idx=gi + 1, total=total, start=fmt_ts(ts0),
                                         end=fmt_ts(ts1),
                                         sources="\n\n".join(blocks))
            note = ollama_vlm(args.vlm, prompt, [p for p, _ in part], args.num_ctx)

        head = f"### 第 {gi+1} 段 [{fmt_ts(ts0)}–{fmt_ts(ts1)}]"
        full = f"{head}\n{note}"
        notes.append(full)
        prog[key] = full
        prog_path.write_text(json.dumps(prog, ensure_ascii=False, indent=1), encoding="utf-8")
        el = time.time() - t0
        print(f"[run] 段 {gi+1}/{total} 完成（已用 {el/60:.1f} 分，预计剩余 "
              f"{(el/(gi+1))*(total-gi-1)/60:.1f} 分）")
        _progress(62 + int(28 * (gi + 1) / max(1, total)), "模型整理笔记",
                  f"已完成 {gi+1}/{total} 段")

    (work / "notes.md").write_text("\n\n".join(notes), encoding="utf-8")
    print(f"[info] {len(notes)} 段笔记完成，开始分层汇总...")
    _progress(90, "汇总生成文档")

    # ---------- 6. 分层汇总 ----------
    if len(notes) > args.reduce_max:
        print(f"[info] 笔记 {len(notes)} 条 > 阈值 {args.reduce_max}，启动分层压缩")
    md = hierarchical_reduce(notes, llm, args.num_ctx,
                             args.reduce_max, args.reduce_chunk, fmt_ts(duration),
                             compress_prompt=comp_prompt, final_prompt=final_prompt)
    md = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", md.strip(), flags=re.M).strip()
    _progress(97, "生成 Word 文档")

    # 题库模板：模型在"去重"和"题型判定"上不可靠，这里用代码兜住
    quiz_stats = None
    if args.template == "quiz":
        src_all = "\n".join(txt for _, txt in ocr_tl) + "\n" + \
                  "\n".join(t for _, _, t in asr)
        md, merged, fixed, missing = dedupe_quiz(md, src_all)
        quiz_stats = (merged, fixed, missing)
        print(f"[quiz] 后处理完成：合并重复题 {merged} 道、纠正题型 {fixed} 道，"
              f"题号保持视频原始编号")
        if merged:
            print("       重复题多来自「同一画面被多段采样」，现在只保留一份并补全答案/解析")
        if missing:
            hs = ", ".join(str(n) for n in missing[:30])
            more = " ……" if len(missing) > 30 else ""
            print(f"[warn] 【漏题】以下 {len(missing)} 道题没有进入成稿：第 {hs} 题{more}")
            print("       原因通常是这几题的画面没被抽到，或答题界面停留时间过短。"
                  "按上面的时间去 ocr.txt / frames 里核对，把 ocr-budget 调大后重跑。")

    (work / "draft.md").write_text(md, encoding="utf-8")

    if args.audit:
        apath = work / "audit.md"
        audit_report(md, ocr_tl, asr, notes, duration, apath, quiz_stats=quiz_stats)
        print(f"[audit] 漏检报告：{apath}")

    # ---------- 7. 输出 ----------
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    md_to_docx(md, out)
    _progress(100, "转换完成")

    if not args.keep_frames:
        shutil.rmtree(fdir, ignore_errors=True)
        if wav.exists():
            wav.unlink()

    print(f"\n[done] Word 已生成：{out}")
    print(f"[done] 中间产物：{work}")
    print("提示：想调整文风或格式，改脚本里的 FINAL_PROMPT 即可；")
    print("      重跑同一命令会自动跳过已完成段落。")


if __name__ == "__main__":
    main()
