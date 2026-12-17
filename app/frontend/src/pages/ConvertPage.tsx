import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { HugeiconsIcon } from "@hugeicons/react";
import {
  Delete02Icon,
  File01Icon,
  FolderOpenIcon,
  PlayIcon,
  StopIcon,
  Upload02Icon,
} from "@hugeicons/core-free-icons";

import { apiCall } from "../api";
import {
  baseName,
  defaultOut,
  formatSize,
  isVideoPath,
  type ParamState,
} from "../params";
import { GlassBadge } from "../leibox/components/liquid-glass/glass-badge";
import { GlassStep } from "../GlassStep";
import { GlassButton } from "../leibox/components/liquid-glass/glass-button";
import { GlassCard } from "../leibox/components/liquid-glass/glass-card";
import { GlassInput } from "../leibox/components/liquid-glass/glass-input";
import { toast } from "../leibox/components/liquid-glass/glass-toast";
import { SpinnerIcon } from "../SpinnerIcon";
import FailureNotice, { type FailureInfo } from "../FailureNotice";

type VideoSel = { name: string; size: number; path: string };
type StatusTone = "idle" | "run" | "ok" | "err";
type ProgressInfo = { percent: number; label: string; text?: string; done?: boolean };
type TokenInfo = { prompt: number; completion: number; total: number };

function fmtElapsed(sec: number): string {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(r)}` : `${pad(m)}:${pad(r)}`;
}

type Props = {
  bridgeOk: boolean;
  params: ParamState;
  onActivate: () => void;
  /** 其他任务（如本地 AI 教程下载/安装）运行中：禁止修改视频与参数、禁止开始新任务 */
  locked?: boolean;
  /** 向 App 上报转换任务占用状态（运行中或正在启动），用于全局锁定相关配置 */
  onRunningChange?: (busy: boolean) => void;
};

function SectionTitle({ step, title, right }: { step: string; title: string; right?: ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      <GlassStep label={step} />
      <div className="min-w-0 flex-1">
        <h2 className="text-base leading-6 font-bold text-neutral-900">{title}</h2>
      </div>
      {right}
    </div>
  );
}

export default function ConvertPage({ bridgeOk, params, onActivate, locked = false, onRunningChange }: Props) {
  const [video, setVideo] = useState<VideoSel | null>(null);
  const [out, setOut] = useState("");

  const [running, setRunning] = useState(false);
  const [busyStart, setBusyStart] = useState(false);
  const [status, setStatus] = useState<{ text: string; tone: StatusTone }>({ text: "就绪", tone: "idle" });
  const [logText, setLogText] = useState("");
  const [logPath, setLogPath] = useState("");
  const [lastOut, setLastOut] = useState("");
  const [lastOutExists, setLastOutExists] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [failure, setFailure] = useState<FailureInfo | null>(null);
  const [progress, setProgress] = useState<ProgressInfo | null>(null);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [etaSec, setEtaSec] = useState<number | null>(null);
  const [tokens, setTokens] = useState<TokenInfo | null>(null);
  const etaRef = useRef<{ eta: number | null; lastElapsed: number; lastPercent: number }>({
    eta: null,
    lastElapsed: 0,
    lastPercent: 0,
  });

  const runningRef = useRef(false);
  const busyRef = useRef(false);
  const lockedRef = useRef(false);
  lockedRef.current = Boolean(locked);
  const failureRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<VideoSel | null>(null);
  videoRef.current = video;
  const outRef = useRef("");
  outRef.current = out;
  const lastOutRef = useRef("");
  lastOutRef.current = lastOut;
  const cursorRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const logRef = useRef<HTMLPreElement>(null);

  const setRunningBoth = useCallback((v: boolean) => {
    runningRef.current = v;
    setRunning(v);
  }, []);

  // 上报任务占用状态给 App（用于锁定参数设置与教程页的删除操作）
  useEffect(() => {
    onRunningChange?.(running || busyStart);
  }, [running, busyStart, onRunningChange]);

  useEffect(() => {
    return () => {
      onRunningChange?.(false);
    };
  }, [onRunningChange]);

  const applyRunMeta = useCallback((r: any) => {
    const hasProgress = Boolean(r && r.progress && typeof r.progress === "object");
    const nextPercent = hasProgress ? Math.max(0, Math.min(100, Number(r.progress.percent) || 0)) : null;
    if (hasProgress && nextPercent !== null) {
      setProgress({
        percent: nextPercent,
        label: String(r.progress.label || ""),
        text: r.progress.text ? String(r.progress.text) : "",
        done: Boolean(r.progress.done),
      });
    }
    const nextElapsed = r && typeof r.elapsed_sec === "number" ? Math.max(0, Number(r.elapsed_sec) || 0) : null;
    if (nextElapsed !== null) {
      setElapsedSec(nextElapsed);
    }
    if (r && r.tokens && typeof r.tokens === "object") {
      const p = Number(r.tokens.prompt) || 0;
      const c = Number(r.tokens.completion) || 0;
      setTokens({ prompt: p, completion: c, total: Number(r.tokens.total) || p + c });
    }

    // 预计剩余时间：按「已用时间 / 已完成进度」线性外推，并用时间常数平滑，避免进度跳变时数字乱跳。
    // 进度过低（准备/语音转写早期）时百分比权重不准，先显示「正在估算剩余时间…」。
    const active = Boolean(r && r.running !== false);
    if (!active || nextPercent === null || nextElapsed === null || nextPercent >= 100 || nextPercent < 15 || nextElapsed < 3) {
      etaRef.current = { eta: null, lastElapsed: nextElapsed ?? 0, lastPercent: nextPercent ?? 0 };
      setEtaSec((prev) => (prev === null ? prev : null));
      return;
    }
    const prev = etaRef.current;
    const raw = (nextElapsed * (100 - nextPercent)) / nextPercent;
    let eta: number;
    if (prev.eta === null || nextPercent < prev.lastPercent || nextElapsed < prev.lastElapsed) {
      eta = raw;
    } else {
      const dt = Math.max(0.05, nextElapsed - prev.lastElapsed);
      const alpha = 1 - Math.exp(-dt / 6);
      eta = prev.eta + (raw - prev.eta) * alpha;
    }
    etaRef.current = { eta, lastElapsed: nextElapsed, lastPercent: nextPercent };
    // 取整到 5 秒，减少末位数字抖动
    const rounded = Math.max(5, Math.round(eta / 5) * 5);
    setEtaSec((prevSec) => (prevSec === rounded ? prevSec : rounded));
  }, []);

  /* ---------------- 任务结束处理 / 轮询 ---------------- */
  const finishJob = useCallback((r: any) => {
    applyRunMeta(r);
    if (r.out) {
      lastOutRef.current = r.out;
      setLastOut(r.out);
    }
    setLastOutExists(!!r.output_exists);
    if (r.stopped) {
      setFailure(null);
      setStatus({ text: "已停止", tone: "idle" });
      setLogText((prev) => prev + "\n[stop] 已停止。\n");
    } else if (r.returncode === 0 && r.output_exists) {
      setFailure(null);
      if (!r.progress) setProgress({ percent: 100, label: "转换完成", text: "", done: true });
      setStatus({ text: "完成", tone: "ok" });
      setLogText((prev) => prev + "\n✅ 完成！文档已生成：\n" + (r.out || "") + "\n");
      toast.success("转换完成，文档已生成");
    } else {
      const fail: FailureInfo =
        r.failure && r.failure.reason
          ? r.failure
          : {
              reason: "转换未成功完成，未能生成 Word 文档",
              suggestion: "请确认视频、模型与 Ollama 服务正常后重试；若仍失败，可点击「复制失败信息」查看详细报错。",
              detail: "退出码：" + r.returncode,
            };
      setFailure(fail);
      setStatus({ text: "失败", tone: "err" });
      setLogText((prev) => prev + "\n❌ 转换失败：" + fail.reason + "\n");
      toast.error("转换失败", { description: fail.reason });
      window.setTimeout(() => {
        failureRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }, 80);
    }
    runningRef.current = false;
    setRunning(false);
  }, [applyRunMeta]);

  const startPolling = useCallback(() => {
    if (timerRef.current) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    const tick = async () => {
      timerRef.current = null;
      let r: any = null;
      try {
        r = await apiCall("poll_job", cursorRef.current);
      } catch {
        r = null;
      }
      if (r && r.ok) {
        applyRunMeta(r);
        if (Array.isArray(r.lines) && r.lines.length) {
          const chunk = (r.lines as string[]).join("\n") + "\n";
          setLogText((prev) => prev + chunk);
        }
        if (typeof r.total === "number") cursorRef.current = r.total;
        if (r.out) {
          lastOutRef.current = r.out;
          setLastOut(r.out);
        }
        if (r.log_path) setLogPath(r.log_path);
        if (r.running) {
          if (!runningRef.current) {
            runningRef.current = true;
            setRunning(true);
          }
          setStatus((prev) => (prev.text === "运行中…" && prev.tone === "run" ? prev : { text: "运行中…", tone: "run" }));
        } else if (r.done && r.returncode !== null) {
          finishJob(r);
          return;
        }
      }
      if (runningRef.current) {
        timerRef.current = window.setTimeout(tick, 350);
      }
    };
    timerRef.current = window.setTimeout(tick, 350);
  }, [applyRunMeta, finishJob]);

  /* ---------------- 挂载：恢复上次任务状态 / 注册拖放回调 / 拖拽提示 ---------------- */
  useEffect(() => {
    let alive = true;
    if (bridgeOk) {
      (async () => {
        try {
          const r = await apiCall("poll_job", 0);
          if (!alive || !r || !r.ok) return;
          if (Array.isArray(r.lines) && r.lines.length) setLogText(r.lines.join("\n") + "\n");
          if (typeof r.total === "number") cursorRef.current = r.total;
          if (r.log_path) setLogPath(r.log_path);
          if (r.running) {
            applyRunMeta(r);
            runningRef.current = true;
            setRunning(true);
            if (r.out) {
              lastOutRef.current = r.out;
              setLastOut(r.out);
            }
            setStatus({ text: "运行中…", tone: "run" });
            startPolling();
          } else if (r.returncode !== null) {
            finishJob(r);
          }
        } catch {
          /* ignore */
        }
      })();
    }
    return () => {
      alive = false;
      if (timerRef.current) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 后端 DOM drop 钩子会调用 window.v2dWorkbench.onFilesDropped(paths)
  const dropRef = useRef<(paths: string[]) => void>(() => {});
  dropRef.current = (paths: string[]) => {
    onActivate();
    if (!Array.isArray(paths) || !paths.length) return;
    const vids = paths.filter((p) => isVideoPath(p));
    if (!vids.length) {
      toast.error("请拖入视频文件（MP4 / MKV / AVI / MOV / FLV / WEBM / M4V / TS）");
      setLogText((prev) => prev + "[warn] 拖入的不是常见视频文件：" + paths.join(" , ") + "\n");
      return;
    }
    if (runningRef.current || busyRef.current) {
      toast.error("任务运行中，暂不能更换视频");
      return;
    }
    if (lockedRef.current) {
      toast.error("本地 AI 任务运行中，暂不能更换视频");
      return;
    }
    setVideoInfo({ name: baseName(vids[0]), path: vids[0] });
    if (vids.length > 1) toast("一次只处理一个视频，已选择第一个");
  };
  useEffect(() => {
    const w = window as any;
    w.v2dWorkbench = {
      onFilesDropped: (paths: string[]) => dropRef.current(paths),
      open: () => onActivate(),
      close: () => {},
    };
  }, [onActivate]);

  // 拖入文件时的提示遮罩（真实路径由后端 DOM drop 钩子回传）
  useEffect(() => {
    let depth = 0;
    const hasFiles = (e: DragEvent) => {
      const t = e.dataTransfer && e.dataTransfer.types;
      if (!t) return false;
      for (let i = 0; i < t.length; i++) if (t[i] === "Files") return true;
      return false;
    };
    const onEnter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth++;
      setDragOver(true);
    };
    const onOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) {
        try {
          e.dataTransfer.dropEffect = "copy";
        } catch {
          /* ignore */
        }
      }
    };
    const onLeave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth = Math.max(0, depth - 1);
      if (depth === 0) setDragOver(false);
    };
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth = 0;
      setDragOver(false);
    };
    window.addEventListener("dragenter", onEnter);
    window.addEventListener("dragover", onOver);
    window.addEventListener("dragleave", onLeave);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragenter", onEnter);
      window.removeEventListener("dragover", onOver);
      window.removeEventListener("dragleave", onLeave);
      window.removeEventListener("drop", onDrop);
    };
  }, []);

  // 日志自动滚动到底部
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [logText]);

  /* ---------------- 视频与输出路径 ---------------- */
  const setVideoInfo = useCallback((info: { name?: string; size?: number; path: string }) => {
    if (runningRef.current || busyRef.current) {
      toast.error("任务运行中，暂不能更换视频");
      return;
    }
    if (lockedRef.current) {
      toast.error("本地 AI 任务运行中，暂不能更换视频");
      return;
    }
    if (!isVideoPath(info.path)) {
      const nm = info.name || baseName(info.path);
      toast.error("不是常见视频格式：" + nm);
      setLogText((prev) => prev + "[warn] 不是常见视频格式：" + info.path + "\n");
      return;
    }
    const prev = videoRef.current;
    const prevDefault = prev && prev.path ? defaultOut(prev.path) : "";
    const next: VideoSel = {
      name: info.name || baseName(info.path),
      size: Number(info.size) || 0,
      path: info.path,
    };
    videoRef.current = next;
    setVideo(next);
    const cur = outRef.current.trim();
    if (!cur || cur === prevDefault) {
      const d = defaultOut(info.path);
      outRef.current = d;
      setOut(d);
    }
  }, []);

  const pickVideo = useCallback(async () => {
    if (runningRef.current || busyRef.current) {
      toast.error("任务运行中，暂不能更换视频");
      return;
    }
    if (lockedRef.current) {
      toast.error("本地 AI 任务运行中，暂不能更换视频");
      return;
    }
    try {
      const info = await apiCall<{ name: string; size: number; path: string } | null>("choose_video");
      if (info && info.path) setVideoInfo(info);
    } catch (e: any) {
      toast.error("选择视频失败：" + String(e?.message || e));
    }
  }, [setVideoInfo]);

  const clearVideo = useCallback(() => {
    if (runningRef.current || busyRef.current) return;
    if (lockedRef.current) {
      toast.error("本地 AI 任务运行中，暂不能修改视频与输出路径");
      return;
    }
    const prev = videoRef.current;
    if (prev && outRef.current.trim() === defaultOut(prev.path)) {
      outRef.current = "";
      setOut("");
    }
    videoRef.current = null;
    setVideo(null);
  }, []);

  const browseOutput = useCallback(async () => {
    if (runningRef.current || busyRef.current) return;
    if (lockedRef.current) {
      toast.error("本地 AI 任务运行中，暂不能修改视频与输出路径");
      return;
    }
    const cur = outRef.current.trim();
    const v = videoRef.current;
    const defName = v && v.path ? baseName(defaultOut(v.path)) : "video_整理.docx";
    try {
      const res = await apiCall<{ ok: boolean; path?: string; error?: string }>("choose_output", cur, defName);
      if (res && res.ok && res.path) {
        outRef.current = res.path;
        setOut(res.path);
      } else if (res && res.error) {
        toast.error(res.error);
      }
    } catch (e: any) {
      toast.error("选择输出路径失败：" + String(e?.message || e));
    }
  }, []);

  /* ---------------- 运行 / 停止 / 打开 ---------------- */
  const handleRun = useCallback(async () => {
    if (runningRef.current || busyRef.current) return;
    if (lockedRef.current) {
      toast.error("本地 AI 任务运行中，请等待完成后再运行转换");
      return;
    }
    const v = videoRef.current;
    if (!v || !v.path) {
      toast.error("请先拖入或选择视频文件");
      return;
    }
    busyRef.current = true;
    setBusyStart(true);
    setFailure(null);
    setProgress(null);
    setElapsedSec(0);
    setEtaSec(null);
    etaRef.current = { eta: null, lastElapsed: 0, lastPercent: 0 };
    setTokens(null);
    setStatus({ text: "正在启动…", tone: "run" });
    const payload = {
      video: v.path,
      out: outRef.current.trim() || defaultOut(v.path),
      template: params.template,
      mode: params.mode,
      vlm: params.vlm,
      llm: params.llm,
      interval: params.interval,
      dedup_dist: params.dedup_dist,
      ocr_budget: params.ocr_budget,
      budget: params.budget,
      scene_th: params.scene_th,
      width: params.width,
      num_ctx: params.num_ctx,
      scene_only: params.scene_only,
      keep_frames: params.keep_frames,
      fresh: params.fresh,
    };
    let res: any = null;
    try {
      res = await apiCall("start_convert", payload);
    } catch (e: any) {
      res = { ok: false, error: String(e?.message || e) };
    }
    busyRef.current = false;
    setBusyStart(false);
    if (!res || !res.ok) {
      setRunningBoth(false);
      const fail: FailureInfo =
        res && res.failure && res.failure.reason
          ? res.failure
          : {
              reason: (res && res.error) || "无法启动转换任务",
              suggestion: "请确认视频文件、模型与 Ollama 服务正常后重试。",
              detail: (res && (res.detail || res.error)) || "start_convert failed",
            };
      setFailure(fail);
      setStatus({ text: "启动失败", tone: "err" });
      setLogText((prev) => prev + "[error] " + fail.reason + "\n");
      toast.error("无法开始转换", { description: fail.reason });
      window.setTimeout(() => {
        failureRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }, 80);
      return;
    }
    setFailure(null);
    setRunningBoth(true);
    cursorRef.current = 0;
    const outPath = res.out || payload.out;
    lastOutRef.current = outPath;
    setLastOut(outPath);
    setLastOutExists(false);
    setLogPath(res.log_path || "");
    setLogText("命令：" + (res.cmd || "") + "\n完整运行日志同时保存到：" + (res.log_path || "") + "\n\n");
    setStatus({ text: "运行中…", tone: "run" });
    startPolling();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params, startPolling, setRunningBoth]);

  const handleStop = useCallback(async () => {
    if (!runningRef.current) return;
    setStatus({ text: "正在停止…", tone: "run" });
    try {
      const res = await apiCall<{ ok: boolean; error?: string }>("stop_job");
      if (res && !res.ok && res.error) toast.error(res.error);
    } catch (e: any) {
      toast.error("停止失败：" + String(e?.message || e));
    }
    if (!timerRef.current) startPolling();
  }, [startPolling]);

  const openResult = useCallback(async (kind: "doc" | "folder") => {
    const path = lastOutRef.current || outRef.current.trim();
    if (!path) {
      toast.error("还没有可打开的文档");
      return;
    }
    try {
      const res = await apiCall<{ ok: boolean; error?: string }>("open_output", path, kind);
      if (!res || !res.ok) toast.error((res && res.error) || "打开失败");
    } catch (e: any) {
      toast.error("打开失败：" + String(e?.message || e));
    }
  }, []);

  const busyUI = running || busyStart || locked;

  /* ---------------- 渲染 ---------------- */
  return (
    <div className="flex flex-col gap-6 pb-2">
      {dragOver && (
        <div className="pointer-events-none fixed inset-0 z-[70] flex items-center justify-center bg-sky-500/10 p-8 backdrop-blur-[2px]">
          <GlassCard className="px-8 py-6 text-center">
            <div className="text-base leading-6 font-bold text-neutral-900">松开鼠标导入视频</div>
            <div className="mt-2 text-xs leading-5 text-neutral-500">支持 MP4 / MKV / AVI / MOV / FLV / WEBM / M4V / TS</div>
          </GlassCard>
        </div>
      )}

      {/* 1. 选择视频 */}
      <GlassCard className="flex flex-col gap-4 rounded-[26px] p-6">
        <SectionTitle step="1" title="选择视频" />
        <div
          role="button"
          tabIndex={0}
          aria-label="选择视频文件"
          className={
            "v2d-drop flex flex-col items-center justify-center gap-2 rounded-[22px] px-4 py-6 text-center " +
            (busyUI ? "cursor-not-allowed opacity-70" : "cursor-pointer")
          }
          onClick={pickVideo}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              pickVideo();
            }
          }}
        >
          <span className="flex size-11 items-center justify-center rounded-full bg-white/75 text-neutral-900 shadow-sm">
            <HugeiconsIcon icon={Upload02Icon} className="size-5" />
          </span>
          <span className="text-sm leading-5 font-semibold text-neutral-900">
            {video ? "点击更换视频文件（也可以重新拖入）" : "把视频拖到窗口任意位置，或点击这里选择文件"}
          </span>
          <span className="text-xs leading-5 text-neutral-500">支持 MP4 / MKV / AVI / MOV / FLV / WEBM / M4V / TS</span>
        </div>

        {video && (
          <div className="flex items-center gap-3 rounded-2xl bg-white/55 px-4 py-3">
            <span className="v2d-primary flex size-8 shrink-0 items-center justify-center rounded-full">
              <HugeiconsIcon icon={PlayIcon} className="size-3.5" />
            </span>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[13px] leading-5 font-semibold text-neutral-900">{video.name}</div>
              <div className="truncate text-xs leading-5 text-neutral-500" title={video.path}>
                {formatSize(video.size) ? formatSize(video.size) + " · " : ""}
                {video.path}
              </div>
            </div>
            <GlassButton size="sm" pull={false} disabled={busyUI} onClick={clearVideo}>
              清除
            </GlassButton>
          </div>
        )}

        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-end px-1">
            <span className="text-xs leading-5 font-semibold text-neutral-700">输出路径</span>
          </div>
          <div className="flex items-center gap-2">
            <GlassInput
              size="md"
              className="min-w-0 flex-1"
              value={out}
              onValueChange={(v) => setOut(String(v ?? ""))}
              placeholder="选择视频后自动生成保存路径"
              clearLabel="清除"
              clearable
              disabled={busyUI}
            />
            <GlassButton size="md" pull={false} disabled={busyUI} onClick={browseOutput}>
              浏览…
            </GlassButton>
          </div>
        </div>
      </GlassCard>

      {/* 运行控制 */}
      <GlassCard className="rounded-[24px] px-6 py-4">
        <div className="flex flex-wrap items-center gap-3">
          <GlassButton
            material="tinted"
            className="v2d-primary"
            icon={
              busyUI ? (
                <SpinnerIcon className="size-4" />
              ) : (
                <HugeiconsIcon icon={PlayIcon} className="size-4" />
              )
            }
            iconPosition="start"
            disabled={busyUI}
            onClick={handleRun}
          >
            {running ? "运行中…" : busyStart ? "启动中…" : "运行"}
          </GlassButton>
          <GlassButton
            material="tinted"
            className="bg-red-600 text-white"
            icon={<HugeiconsIcon icon={StopIcon} className="size-4" />}
            iconPosition="start"
            disabled={!running}
            onClick={handleStop}
          >
            停止
          </GlassButton>
          <GlassButton
            pull={false}
            icon={<HugeiconsIcon icon={File01Icon} className="size-4" />}
            iconPosition="start"
            disabled={busyUI || !lastOutExists}
            onClick={() => {
              void openResult("doc");
            }}
          >
            打开文档
          </GlassButton>
          <GlassButton
            pull={false}
            icon={<HugeiconsIcon icon={FolderOpenIcon} className="size-4" />}
            iconPosition="start"
            disabled={busyUI || !lastOut}
            onClick={() => {
              void openResult("folder");
            }}
          >
            打开输出文件夹
          </GlassButton>
          <span className="ml-auto inline-flex items-center">
            <GlassBadge
              className={
                "v2d-chip " +
                (status.tone === "run"
                  ? "v2d-chip-run"
                  : status.tone === "ok"
                    ? "v2d-chip-ok"
                    : status.tone === "err"
                      ? "v2d-chip-err"
                      : "v2d-chip-idle")
              }
              dotColor="#ffffff"
              animated={false}
            >
              {status.text}
            </GlassBadge>
          </span>
        </div>
        {locked && !running ? (
          <p className="mt-3 text-xs leading-5 text-amber-700 dark:text-amber-300">
            本地 AI 任务运行中，视频、输出路径与相关配置已锁定；请等待任务结束或先到「本地 AI 教程」停止任务。
          </p>
        ) : null}
        {(running || busyStart || progress || elapsedSec > 0) && (
          <div className="mt-4 rounded-2xl border border-black/10 bg-white/55 p-4">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="text-sm leading-5 font-semibold text-neutral-800">
                {progress?.label || (busyStart ? "正在启动…" : running ? "正在准备…" : status.text)}
              </span>
              <span className="text-xs leading-5 font-semibold tabular-nums text-neutral-700">
                {Math.round(progress ? progress.percent : running ? 1 : 0)}%
              </span>
              {progress?.text ? (
                <span className="min-w-0 truncate text-xs leading-5 text-neutral-500" title={progress.text}>
                  {progress.text}
                </span>
              ) : null}
              <span className="min-w-0 flex-1" />
              <span className="text-xs leading-5 tabular-nums text-neutral-600">
                已用时 {fmtElapsed(elapsedSec)}
              </span>
              {running ? (
                <span
                  className="inline-flex items-center rounded-full bg-black/[0.05] px-2.5 py-0.5 text-xs leading-5 font-semibold tabular-nums"
                  style={{ color: "rgb(var(--v2d-accent-rgb))" }}
                  title="根据当前进度百分比与已用时间动态估算，仅供参考"
                >
                  {progress && progress.percent >= 100
                    ? "即将完成"
                    : etaSec !== null
                      ? `预计还需 ${fmtElapsed(etaSec)}`
                      : "正在估算剩余时间…"}
                </span>
              ) : null}
              {tokens && tokens.total > 0 ? (
                <span
                  className="text-xs leading-5 tabular-nums text-neutral-500"
                  title={`输入 ${tokens.prompt.toLocaleString()} / 输出 ${tokens.completion.toLocaleString()}`}
                >
                  Token：输入 {tokens.prompt.toLocaleString()} / 输出 {tokens.completion.toLocaleString()}（合计{" "}
                  {tokens.total.toLocaleString()}）
                </span>
              ) : null}
            </div>
            <div
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(progress ? progress.percent : running ? 1 : 0)}
              className="mt-3 h-2 w-full overflow-hidden rounded-full bg-black/[0.08]"
            >
              <div
                className="h-full rounded-full transition-[width] duration-300"
                style={{
                  width: `${Math.max(2, Math.min(100, progress ? progress.percent : running ? 1 : 0))}%`,
                  backgroundColor:
                    status.tone === "err"
                      ? "#e11d48"
                      : status.tone === "idle" && !running && !busyStart
                        ? "#9ca3af"
                        : "rgb(var(--v2d-accent-rgb))",
                }}
              />
            </div>
          </div>
        )}
      </GlassCard>

      {/* 失败原因（用户可读 + 可复制） */}
      {failure ? <FailureNotice cardRef={failureRef} className="scroll-mt-4" title="转换失败" failure={failure} /> : null}

      {/* 运行日志 */}
      <GlassCard className="rounded-[24px] p-6">
        <div className="flex items-center gap-4">
          <h3 className="shrink-0 text-base leading-6 font-bold text-neutral-900">运行日志</h3>
          {logPath ? (
            <span className="min-w-0 flex-1 truncate text-xs leading-5 text-neutral-400" title={logPath}>
              日志：{logPath}
            </span>
          ) : (
            <span className="min-w-0 flex-1" />
          )}
          <GlassButton
            size="sm"
            pull={false}
            icon={<HugeiconsIcon icon={Delete02Icon} className="size-3.5" />}
            iconPosition="start"
            onClick={() => setLogText("")}
          >
            清空
          </GlassButton>
        </div>
        <pre
          ref={logRef}
          className="v2d-log mt-4 h-52 overflow-auto rounded-2xl bg-black/[0.04] p-4 font-mono text-xs leading-[1.7] break-words whitespace-pre-wrap text-slate-700"
        >
          {logText ? logText : <span className="text-neutral-400">暂无日志。</span>}
        </pre>
      </GlassCard>
    </div>
  );
}
