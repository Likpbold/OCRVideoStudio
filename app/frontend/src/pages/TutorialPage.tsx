import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { HugeiconsIcon } from "@hugeicons/react";
import {
  Alert02Icon,
  Copy01Icon,
  Delete02Icon,
  Download01Icon,
  FolderOpenIcon,
  PlayIcon,
  RefreshIcon,
  StopIcon,
  Tick02Icon,
} from "@hugeicons/core-free-icons";

import { apiCall, bridgeReady } from "../api";
import { formatSize } from "../params";
import { GlassButton } from "../leibox/components/liquid-glass/glass-button";
import { GlassCard } from "../leibox/components/liquid-glass/glass-card";
import {
  GlassDialog,
  GlassDialogClose,
  GlassDialogContent,
  GlassDialogDescription,
  GlassDialogFooter,
  GlassDialogTitle,
} from "../leibox/components/liquid-glass/glass-dialog";
import { toast } from "../leibox/components/liquid-glass/glass-toast";
import { GlassStep } from "../GlassStep";
import { SpinnerIcon } from "../SpinnerIcon";
import FailureNotice, { type FailureInfo } from "../FailureNotice";

type InstallerInfo = {
  running: boolean;
  done: boolean;
  ok: boolean;
  error: string;
  failure?: FailureInfo | null;
  path: string;
  exists: boolean;
  size: number;
  downloaded: number;
  total: number;
  percent: number;
};

type JobInfo = {
  running: boolean;
  done: boolean;
  cmd: string;
  returncode: number | null;
  error: string;
};

type TutorialInfo = {
  ok: boolean;
  installed: boolean;
  exe: string;
  running: boolean;
  local: boolean;
  url: string;
  downloads_dir: string;
  models_dir: string;
  models_exists: boolean;
  models?: string[];
  installer: InstallerInfo;
  job: JobInfo;
};

type JobPoll = {
  ok: boolean;
  running: boolean;
  done: boolean;
  cmd: string;
  lines: string[];
  total: number;
  reset: boolean;
  progress?: { percent: number; label?: string; text?: string; done?: boolean } | null;
  failure?: FailureInfo | null;
  returncode: number | null;
  error: string;
};

type RemoveResult = {
  ok: boolean;
  removed: string[];
  failed: string[];
  stopped: boolean;
};

type TutorialPageProps = {
  /** 视频转换任务运行中：禁止修改本地 AI 配置（安装/下载/删除等） */
  locked?: boolean;
  /** 向 App 上报本地 AI 任务占用状态 */
  onBusyChange?: (busy: boolean) => void;
};

function readFailure(raw: any, fallbackReason: string, fallbackSuggestion: string, fallbackDetail?: string): FailureInfo {
  if (raw && typeof raw === "object" && raw.reason) {
    return {
      reason: String(raw.reason),
      suggestion: raw.suggestion ? String(raw.suggestion) : fallbackSuggestion,
      detail: raw.detail ? String(raw.detail) : fallbackDetail || "",
    };
  }
  return { reason: fallbackReason, suggestion: fallbackSuggestion, detail: fallbackDetail || "" };
}

function matchActive(cmd: string, jobCmd: string) {
  if (!jobCmd) return false;
  if (cmd.startsWith("winget install")) return jobCmd.startsWith("winget install");
  return jobCmd === cmd;
}

function normalizeModelName(name: string) {
  const s = String(name || "").trim();
  return s.includes(":") ? s : s + ":latest";
}

function hasModel(models: string[], model: string) {
  const want = normalizeModelName(model);
  return models.some((m) => normalizeModelName(m) === want);
}

type CommandBlockProps = {
  cmd: string;
  runLabel?: string;
  jobCmd: string;
  running: boolean;
  onRun: (cmd: string) => void;
  pulled?: boolean;
  deleting?: boolean;
  onDelete?: () => void;
  /** 任务运行中/被其他任务锁定：禁止启动新命令与删除模型 */
  locked?: boolean;
};

function CommandBlock({
  cmd,
  runLabel = "一键运行",
  jobCmd,
  running,
  onRun,
  pulled = false,
  deleting = false,
  onDelete,
  locked = false,
}: CommandBlockProps) {
  const [copied, setCopied] = useState(false);
  const active = running && matchActive(cmd, jobCmd);

  async function copy() {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(cmd);
      } else {
        const ta = document.createElement("textarea");
        ta.value = cmd;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.append(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1400);
    } catch {
      toast.error("复制失败", { description: "请手动选择文本" });
    }
  }

  const activeNow = running && active;
  const isPull = cmd.startsWith("ollama pull ");
  return (
    <div className="mt-2 flex items-center gap-2">
      <pre className="code min-w-0 flex-1">
        <code>{cmd}</code>
      </pre>
      <GlassButton
        size="sm"
        material="tinted"
        className={`v2d-primary shrink-0 ${activeNow ? "opacity-80" : ""}`}
        pull={false}
        disabled={running || pulled || locked}
        icon={
          activeNow ? (
            <SpinnerIcon />
          ) : (
            <HugeiconsIcon icon={pulled ? Tick02Icon : PlayIcon} className="size-3.5" />
          )
        }
        iconPosition="start"
        onClick={() => onRun(cmd)}
      >
        {activeNow ? (isPull ? "下载中…" : "运行中…") : pulled ? "已下载" : runLabel}
      </GlassButton>
      {onDelete && pulled && (
        <GlassButton
          size="sm"
          pull={false}
          className="shrink-0"
          disabled={deleting || running || locked}
          icon={deleting ? <SpinnerIcon /> : <HugeiconsIcon icon={Delete02Icon} className="size-3.5" />}
          iconPosition="start"
          onClick={onDelete}
        >
          {deleting ? "删除中…" : "删除模型"}
        </GlassButton>
      )}
      <GlassButton
        size="sm"
        pull={false}
        className="shrink-0"
        icon={<HugeiconsIcon icon={copied ? Tick02Icon : Copy01Icon} className="size-3.5" />}
        iconPosition="start"
        onClick={copy}
      >
        {copied ? "已复制" : "复制"}
      </GlassButton>
    </div>
  );
}

function Badge({ tone, children }: { tone: "ok" | "run" | "off" | "err"; children: ReactNode }) {
  const cls =
    tone === "ok"
      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
      : tone === "run"
        ? "bg-sky-500/15 text-sky-700 dark:text-sky-300"
        : tone === "err"
          ? "bg-rose-500/15 text-rose-600 dark:text-rose-300"
          : "bg-black/[0.06] text-neutral-500";
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs leading-none font-semibold ${cls}`}>
      {children}
    </span>
  );
}

export default function TutorialPage({ locked = false, onBusyChange }: TutorialPageProps) {
  const [info, setInfo] = useState<TutorialInfo | null>(null);
  const [logText, setLogText] = useState("");
  const [jobRunning, setJobRunning] = useState(false);
  const [jobCmd, setJobCmd] = useState("");
  const [jobResult, setJobResult] = useState<"ok" | "err" | null>(null);
  const [jobFailure, setJobFailure] = useState<FailureInfo | null>(null);
  const [dlFailure, setDlFailure] = useState<FailureInfo | null>(null);
  const [opFailure, setOpFailure] = useState<FailureInfo | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [dlNotice, setDlNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const [jobProgress, setJobProgress] = useState<{ percent: number; label?: string; text?: string } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null);
  const [deletingModel, setDeletingModel] = useState<string | null>(null);

  const cursorRef = useRef(0);
  const prevJobRunningRef = useRef(false);
  const prevDlRunningRef = useRef(false);
  const logRef = useRef<HTMLPreElement | null>(null);
  const logCardRef = useRef<HTMLDivElement | null>(null);
  const failureRef = useRef<HTMLDivElement | null>(null);

  const scrollToLog = useCallback(() => {
    window.requestAnimationFrame(() => {
      logCardRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }, []);

  const refreshInfo = useCallback(async () => {
    if (!bridgeReady()) return;
    let r: TutorialInfo | null = null;
    try {
      r = await apiCall<TutorialInfo>("tutorial_info");
    } catch {
      r = null;
    }
    if (!r || !r.ok) return;
    setInfo(r);
    const dl = r.installer;
    const prevRunning = prevDlRunningRef.current;
    prevDlRunningRef.current = Boolean(dl && dl.running);
    if (prevRunning && dl && !dl.running) {
      if (dl.ok) {
        setDlFailure(null);
        toast.success("安装包下载完成", { description: dl.path });
        setDlNotice({ tone: "ok", text: "安装包下载完成：" + dl.path });
      } else if (dl.error && dl.error !== "已取消下载") {
        const fail = readFailure(
          dl.failure,
          "安装包下载失败",
          "请检查网络连接后重试；也可以到 Ollama 官网手动下载 OllamaSetup.exe。",
          dl.error,
        );
        setDlNotice(null);
        setDlFailure(fail);
        toast.error("安装包下载失败", { description: fail.reason });
      }
    } else if (dl && !dl.running) {
      // 刷新页面/重新进入时恢复上次失败原因
      if (dl.ok) {
        setDlFailure(null);
      } else if (dl.failure && dl.failure.reason) {
        setDlFailure((prev) => prev || readFailure(dl.failure, "安装包下载失败", ""));
      }
    }
  }, []);

  /* 轮询：教程任务日志（350ms）+ 本机状态与下载进度（1500ms） */
  useEffect(() => {
    let alive = true;
    let jobTimer = 0;
    let infoTimer = 0;
    if (!bridgeReady()) return;

    const tickJob = async () => {
      if (!alive) return;
      try {
        const r = await apiCall<JobPoll>("tutorial_job", cursorRef.current);
        if (alive && r && r.ok) {
          const lines = Array.isArray(r.lines) ? r.lines : [];
          if (r.reset) {
            cursorRef.current = typeof r.total === "number" ? r.total : 0;
            setLogText(lines.join("\n"));
          } else if (lines.length) {
            if (typeof r.total === "number") cursorRef.current = r.total;
            else cursorRef.current += lines.length;
            setLogText((prev) => prev + (prev ? "\n" : "") + lines.join("\n"));
          } else if (typeof r.total === "number") {
            cursorRef.current = r.total;
          }
          setJobRunning(Boolean(r.running));
          setJobCmd(r.cmd || "");
          setJobProgress(
            r.progress
              ? {
                  percent: Math.max(0, Math.min(100, Number(r.progress.percent) || 0)),
                  label: r.progress.label,
                  text: r.progress.text,
                }
              : null,
          );
          const was = prevJobRunningRef.current;
          prevJobRunningRef.current = Boolean(r.running);
          if (was && !r.running) {
            const cmdText = r.cmd || "";
            const stopped = r.error === "已停止";
            if (stopped) {
              // 用户主动停止，不算失败
              setJobResult(null);
              setJobFailure(null);
            } else {
              setJobResult(r.returncode === 0 ? "ok" : "err");
              if (r.returncode === 0) {
                setJobFailure(null);
                if (cmdText.startsWith("ollama pull ")) {
                  toast.success("模型下载完成", { description: cmdText.slice("ollama pull ".length) + " 已就绪" });
                } else if (cmdText.startsWith("winget install")) {
                  toast.success("Ollama 安装完成");
                } else {
                  toast.success("命令执行完成", { description: cmdText || undefined });
                }
              } else {
                const fail = readFailure(
                  r.failure,
                  r.error && r.error !== "命令执行失败，退出码 " + r.returncode
                    ? r.error
                    : "命令未能成功完成",
                  "请检查网络连接、磁盘空间与 Ollama 状态后重试；若仍失败，可点击「复制失败信息」查看详细报错。",
                  r.error ? r.error + (r.returncode !== null ? "\n退出码：" + r.returncode : "") : "退出码：" + r.returncode,
                );
                setJobFailure(fail);
                if (cmdText.startsWith("ollama pull ")) {
                  toast.error("模型下载失败", { description: fail.reason });
                } else if (cmdText.startsWith("winget install")) {
                  toast.error("Ollama 安装失败", { description: fail.reason });
                } else {
                  toast.error("命令执行失败", { description: fail.reason });
                }
              }
            }
            void refreshInfo();
          }
        }
      } catch {
        /* ignore */
      }
      if (alive) jobTimer = window.setTimeout(tickJob, 350);
    };

    const tickInfo = async () => {
      if (!alive) return;
      await refreshInfo();
      if (alive) infoTimer = window.setTimeout(tickInfo, 1500);
    };

    void tickJob();
    void tickInfo();
    return () => {
      alive = false;
      window.clearTimeout(jobTimer);
      window.clearTimeout(infoTimer);
    };
  }, [refreshInfo]);

  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [logText]);

  async function runCmd(cmd: string) {
    if (!bridgeReady()) {
      toast.error("桌面桥接不可用，请通过桌面程序打开");
      return;
    }
    if (jobRunning) {
      toast.error("已有命令正在运行，请等待完成或先点击停止");
      return;
    }
    if (locked) {
      toast.error("视频转换任务运行中，暂不能修改本地 AI 配置");
      return;
    }
    if (dlRunning) {
      toast.error("安装包下载中，请等待完成或先取消下载");
      return;
    }
    if (removing || deletingModel) {
      toast.error("删除操作进行中，请稍后重试");
      return;
    }
    try {
      const res = await apiCall<{ ok: boolean; error?: string }>("tutorial_run", cmd);
      if (!res || !res.ok) {
        toast.error((res && res.error) || "启动失败");
        return;
      }
      cursorRef.current = 0;
      setLogText("");
      setJobCmd(cmd);
      setJobProgress(null);
      setJobRunning(true);
      setJobResult(null);
      setJobFailure(null);
      setOpFailure(null);
      prevJobRunningRef.current = true;
      scrollToLog();
    } catch (e: any) {
      toast.error("启动失败：" + String(e?.message || e));
    }
  }

  async function stopCmd() {
    try {
      await apiCall("tutorial_stop");
    } catch (e: any) {
      toast.error("停止失败：" + String(e?.message || e));
    }
  }

  async function startDownload() {
    if (!bridgeReady()) {
      toast.error("桌面桥接不可用，请通过桌面程序打开");
      return;
    }
    if (locked) {
      toast.error("视频转换任务运行中，暂不能下载安装包");
      return;
    }
    if (jobRunning) {
      toast.error("已有命令正在运行，请等待完成后再下载安装包");
      return;
    }
    if (removing || deletingModel) {
      toast.error("删除操作进行中，请稍后重试");
      return;
    }
    try {
      const res = await apiCall<{ ok: boolean; error?: string; path?: string }>("tutorial_download_start");
      if (!res || !res.ok) {
        toast.error((res && res.error) || "启动下载失败");
        return;
      }
      prevDlRunningRef.current = true;
      setDlNotice(null);
      setDlFailure(null);
      setOpFailure(null);
      toast.success("开始下载安装包", { description: res.path || undefined });
      scrollToLog();
      void refreshInfo();
    } catch (e: any) {
      toast.error("启动下载失败：" + String(e?.message || e));
    }
  }

  async function cancelDownload() {
    try {
      await apiCall("tutorial_download_cancel");
    } catch (e: any) {
      toast.error("取消下载失败：" + String(e?.message || e));
    }
  }

  async function runInstaller() {
    if (locked || jobRunning || dlRunning || removing || Boolean(deletingModel)) {
      toast.error("任务运行中，暂不能运行安装程序");
      return;
    }
    try {
      const res = await apiCall<{ ok: boolean; error?: string }>("tutorial_run_installer");
      if (!res || !res.ok) {
        toast.error((res && res.error) || "启动安装包失败");
        return;
      }
      toast.success("已启动安装程序", { description: "按安装向导完成安装即可" });
    } catch (e: any) {
      toast.error("启动安装包失败：" + String(e?.message || e));
    }
  }

  async function openFolder(path: string) {
    try {
      const res = await apiCall<{ ok: boolean; error?: string }>("open_output", path, "folder");
      if (!res || !res.ok) toast.error((res && res.error) || "打开失败");
    } catch (e: any) {
      toast.error("打开失败：" + String(e?.message || e));
    }
  }

  async function removeAll() {
    if (removing) return;
    if (locked || jobRunning || dlRunning || Boolean(deletingModel)) {
      toast.error("任务运行中，暂不能删除本地 AI 内容");
      setConfirmOpen(false);
      return;
    }
    setRemoving(true);
    setOpFailure(null);
    try {
      const res = await apiCall<RemoveResult & { error?: string }>("ollama_remove_all");
      const removed = res?.removed || [];
      const failed = res?.failed || [];
      if (res && res.ok) {
        toast.success("已删除本地 AI 全部内容", {
          description: removed.length ? `共清理 ${removed.length} 项` : "本机原本没有可清理的内容",
        });
      } else if (failed.length) {
        const fail: FailureInfo = {
          reason: "部分内容未能删除",
          suggestion: "请关闭占用这些文件的程序（如 Ollama、资源管理器或已打开的安装包）后重试。",
          detail: failed.join("\n"),
        };
        setOpFailure(fail);
        toast.error("部分内容未能删除", { description: failed[0] });
      } else {
        const fail: FailureInfo = {
          reason: "删除本地 AI 内容失败",
          suggestion: "请确认 Ollama 已停止、相关文件未被占用后重试。",
          detail: (res && res.error) || "ollama_remove_all failed",
        };
        setOpFailure(fail);
        toast.error("删除失败", { description: fail.reason });
      }
      cursorRef.current = 0;
      setLogText("");
    } catch (e: any) {
      const detail = String(e?.message || e);
      const fail: FailureInfo = {
        reason: "删除本地 AI 内容失败",
        suggestion: "请确认 Ollama 已停止、相关文件未被占用后重试。",
        detail,
      };
      setOpFailure(fail);
      toast.error("删除失败", { description: fail.reason });
    } finally {
      setRemoving(false);
      setConfirmOpen(false);
      void refreshInfo();
    }
  }

  async function deleteModel(model: string) {
    if (deletingModel) return;
    if (!bridgeReady()) {
      toast.error("桌面桥接不可用，请通过桌面程序打开");
      return;
    }
    if (locked || jobRunning || dlRunning || removing) {
      toast.error("任务运行中，暂不能删除模型");
      setDeleteTarget(null);
      return;
    }
    setDeletingModel(model);
    setOpFailure(null);
    try {
      const res = await apiCall<{ ok: boolean; error?: string; failure?: FailureInfo; removed?: string }>(
        "tutorial_delete_model",
        model,
      );
      if (!res || !res.ok) {
        const fail = readFailure(
          res && res.failure,
          (res && res.error) || "删除模型失败",
          "请确认 Ollama 服务正在运行、该模型未被占用后重试。",
          (res && res.error) || "tutorial_delete_model failed",
        );
        setOpFailure(fail);
        toast.error("删除模型失败", { description: fail.reason });
      } else {
        toast.success("模型已删除", { description: res.removed || model });
      }
    } catch (e: any) {
      const detail = String(e?.message || e);
      const fail: FailureInfo = {
        reason: "删除模型失败",
        suggestion: "请确认 Ollama 服务正在运行后重试。",
        detail,
      };
      setOpFailure(fail);
      toast.error("删除模型失败", { description: fail.reason });
    } finally {
      setDeletingModel(null);
      setDeleteTarget(null);
      void refreshInfo();
    }
  }

  const installer = info?.installer;
  const dlRunning = Boolean(installer && installer.running);
  const installed = Boolean(info && info.installed);
  const serviceRunning = Boolean(info && info.running);
  const downloadedModels = Array.isArray(info?.models) ? info!.models! : [];
  const taskBusy = jobRunning || dlRunning || removing || Boolean(deletingModel);
  const cmdLocked = locked || dlRunning || removing || Boolean(deletingModel);
  const installerLocked = locked || jobRunning || dlRunning || removing || Boolean(deletingModel);

  // 上报本地 AI 任务占用状态给 App（用于锁定参数设置与转换页）
  useEffect(() => {
    onBusyChange?.(taskBusy);
  }, [taskBusy, onBusyChange]);

  useEffect(() => {
    return () => {
      onBusyChange?.(false);
    };
  }, [onBusyChange]);

  // 失败原因出现后滚动到日志卡片（内含失败原因卡片）
  useEffect(() => {
    if (!jobFailure) return;
    scrollToLog();
  }, [jobFailure, scrollToLog]);

  const steps: { no: number; title: string; body: ReactNode }[] = [
    {
      no: 1,
      title: "安装 Ollama",
      body: (
        <>
          <p className="text-sm leading-6 text-neutral-600">任选一种方式安装 Ollama（本地 AI 运行服务）：</p>
          <CommandBlock
            cmd="winget install --id Ollama.Ollama"
            jobCmd={jobCmd}
            running={jobRunning}
            onRun={runCmd}
            locked={cmdLocked}
          />
          <p className="mt-4 text-sm leading-6 text-neutral-500">
            或直接下载官方安装包到本机「下载」文件夹，下载后可一键运行安装：
          </p>
          <div className="mt-2 rounded-2xl border border-black/10 bg-white/55 p-4">
            {installer && dlRunning ? (
              <>
                <div className="flex flex-wrap items-center gap-3">
                  <GlassButton
                    size="sm"
                    material="tinted"
                    className="v2d-primary shrink-0"
                    pull={false}
                    disabled
                    icon={<SpinnerIcon />}
                    iconPosition="start"
                  >
                    正在下载安装包 {installer.percent}%
                  </GlassButton>
                  <span className="text-xs text-neutral-500">
                    {installer.total > 0
                      ? `${formatSize(installer.downloaded)} / ${formatSize(installer.total)} · ${installer.percent}%`
                      : `${formatSize(installer.downloaded)} · 正在连接…`}
                  </span>
                  <span className="min-w-0 flex-1" />
                  <GlassButton
                    size="sm"
                    pull={false}
                    icon={<HugeiconsIcon icon={StopIcon} className="size-3.5" />}
                    iconPosition="start"
                    onClick={cancelDownload}
                  >
                    取消下载
                  </GlassButton>
                </div>
                <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-black/[0.08]">
                  <div
                    className="h-full rounded-full transition-[width] duration-300"
                    style={{
                      width: `${Math.max(2, installer.percent)}%`,
                      backgroundColor: "rgb(var(--v2d-accent-rgb))",
                    }}
                  />
                </div>
                <p className="mt-2 truncate text-xs leading-5 text-neutral-400" title={installer.path}>
                  保存到：{installer.path}
                </p>
              </>
            ) : installer && installer.exists ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="ok">
                    <HugeiconsIcon icon={Tick02Icon} className="size-3.5" />
                    安装包已下载
                  </Badge>
                  <span className="text-xs text-neutral-500">{formatSize(installer.size)}</span>
                  <span className="min-w-0 flex-1" />
                  <GlassButton
                    size="sm"
                    material="tinted"
                    className="v2d-primary shrink-0"
                    pull={false}
                    disabled={installerLocked}
                    icon={<HugeiconsIcon icon={PlayIcon} className="size-3.5" />}
                    iconPosition="start"
                    onClick={runInstaller}
                  >
                    运行安装包
                  </GlassButton>
                  <GlassButton
                    size="sm"
                    pull={false}
                    className="shrink-0"
                    icon={<HugeiconsIcon icon={FolderOpenIcon} className="size-3.5" />}
                    iconPosition="start"
                    onClick={() => openFolder(installer.path)}
                  >
                    打开下载文件夹
                  </GlassButton>
                  <GlassButton
                    size="sm"
                    pull={false}
                    className="shrink-0"
                    disabled={installerLocked}
                    icon={<HugeiconsIcon icon={Download01Icon} className="size-3.5" />}
                    iconPosition="start"
                    onClick={startDownload}
                  >
                    重新下载
                  </GlassButton>
                </div>
                <p className="mt-2 truncate text-xs leading-5 text-neutral-400" title={installer.path}>
                  安装包位置：{installer.path}
                </p>
              </>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <GlassButton
                    size="sm"
                    material="tinted"
                    className="v2d-primary shrink-0"
                    pull={false}
                    disabled={locked || jobRunning || removing || Boolean(deletingModel)}
                    icon={<HugeiconsIcon icon={Download01Icon} className="size-3.5" />}
                    iconPosition="start"
                    onClick={startDownload}
                  >
                    一键下载安装包
                  </GlassButton>
                  <span className="text-xs leading-5 text-neutral-500">
                    直接下载 OllamaSetup.exe 到系统「下载」文件夹，无需打开网页
                  </span>
                </div>
                {installer && (
                  <p className="mt-2 truncate text-xs leading-5 text-neutral-400" title={installer.path}>
                    保存到：{installer.path}
                  </p>
                )}
              </>
            )}
            {dlNotice && dlNotice.tone === "ok" && (
              <p className="mt-3 flex items-center gap-1.5 text-xs leading-5 font-medium text-emerald-700 dark:text-emerald-300">
                <HugeiconsIcon icon={Tick02Icon} className="size-3.5 shrink-0" />
                <span className="min-w-0 break-all">{dlNotice.text}</span>
              </p>
            )}
            {dlFailure ? (
              <FailureNotice className="mt-3" title="安装包下载失败" failure={dlFailure} />
            ) : null}
          </div>
        </>
      ),
    },
    {
      no: 2,
      title: "拉取视觉模型（必装）",
      body: (
        <>
          <p className="text-sm leading-6 text-neutral-600">负责"看"视频画面、识别其中文字，约 6.1 GB：</p>
          <CommandBlock
            cmd="ollama pull qwen3-vl:8b"
            jobCmd={jobCmd}
            running={jobRunning}
            onRun={runCmd}
            locked={cmdLocked}
            pulled={hasModel(downloadedModels, "qwen3-vl:8b")}
            deleting={deletingModel === "qwen3-vl:8b"}
            onDelete={() => setDeleteTarget("qwen3-vl:8b")}
          />
          <p className="mt-3 text-sm leading-6 text-neutral-500">显存较小（&lt;8GB）可改用备选模型：</p>
          <CommandBlock
            cmd="ollama pull qwen2.5vl:7b"
            jobCmd={jobCmd}
            running={jobRunning}
            onRun={runCmd}
            locked={cmdLocked}
            pulled={hasModel(downloadedModels, "qwen2.5vl:7b")}
            deleting={deletingModel === "qwen2.5vl:7b"}
            onDelete={() => setDeleteTarget("qwen2.5vl:7b")}
          />
        </>
      ),
    },
    {
      no: 3,
      title: "拉取成稿模型（可选）",
      body: (
        <>
          <p className="text-sm leading-6 text-neutral-600">负责把逐段笔记汇总润色成 Word 文稿，约 4.7 GB：</p>
          <CommandBlock
            cmd="ollama pull qwen2.5:7b-instruct-q4_K_M"
            jobCmd={jobCmd}
            running={jobRunning}
            onRun={runCmd}
            locked={cmdLocked}
            pulled={hasModel(downloadedModels, "qwen2.5:7b-instruct-q4_K_M")}
            deleting={deletingModel === "qwen2.5:7b-instruct-q4_K_M"}
            onDelete={() => setDeleteTarget("qwen2.5:7b-instruct-q4_K_M")}
          />
          <p className="mt-3 text-sm leading-6 text-neutral-500">
            注意：8GB 显存无法同时加载视觉 + 成稿两个模型。显存紧张时可以只装视觉模型，整理成稿一步也交给它完成。
          </p>
        </>
      ),
    },
    {
      no: 4,
      title: "回到本程序选择模型",
      body: (
        <>
          <p className="text-sm leading-6 text-neutral-600">打开左侧「参数设置」页面：</p>
          <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm leading-6 text-neutral-700">
            <li>本机 Ollama 服务地址会自动检测，无需手动填写；</li>
            <li>点「开始环境自检」会自动列出你已下载的模型；</li>
            <li>在「视觉模型（VLM）」下拉里选择要使用的视觉模型。</li>
          </ol>
        </>
      ),
    },
  ];

  return (
    <div className="flex flex-col gap-6 pb-2">
      <GlassCard className="rounded-[26px] p-6">
        <h2 className="text-base leading-6 font-bold text-neutral-900">本地 AI 安装教程</h2>
        <p className="mt-2 text-sm leading-6 text-neutral-600">
          本程序<strong className="font-semibold">不内置任何 AI 模型</strong>。视频理解依赖本地的 Ollama 服务，按下面 4
          步装好即可，全程离线、数据不出本机。所有命令均可点击「一键运行」，无需手动输入。
        </p>
      </GlassCard>

      {/* 本机状态与一键清理 */}
      <GlassCard className="rounded-[26px] p-6">
        <div className="flex flex-wrap items-center gap-3">
          <h3 className="text-base leading-6 font-bold text-neutral-900">本机 Ollama 状态</h3>
          {info ? (
            installed ? (
              serviceRunning ? (
                <Badge tone="ok">已安装 · 服务运行中</Badge>
              ) : (
                <Badge tone="run">已安装 · 服务未运行</Badge>
              )
            ) : (
              <Badge tone="off">尚未安装</Badge>
            )
          ) : (
            <Badge tone="off">正在检测…</Badge>
          )}
          <span className="min-w-0 flex-1" />
          <GlassButton
            size="sm"
            pull={false}
            icon={<HugeiconsIcon icon={RefreshIcon} className="size-3.5" />}
            iconPosition="start"
            onClick={() => {
              void refreshInfo();
            }}
          >
            刷新状态
          </GlassButton>
          <GlassButton
            size="sm"
            material="tinted"
            className="shrink-0 bg-rose-600 text-white"
            pull={false}
            icon={<HugeiconsIcon icon={Delete02Icon} className="size-3.5" />}
            iconPosition="start"
            disabled={removing || jobRunning || dlRunning || locked || Boolean(deletingModel)}
            onClick={() => setConfirmOpen(true)}
          >
            {removing ? "正在删除…" : "删除本地 AI 全部内容"}
          </GlassButton>
        </div>
        <div className="mt-4 grid gap-2 text-xs leading-5 text-neutral-500">
          <p className="truncate" title={info?.exe || ""}>
            <span className="text-neutral-600">程序位置：</span>
            {info?.exe ? info.exe : "未检测到 Ollama 程序"}
          </p>
          <p className="truncate" title={info?.downloads_dir || ""}>
            <span className="text-neutral-600">下载目录：</span>
            {info?.downloads_dir || "—"}
            {installer
              ? installer.exists
                ? `（OllamaSetup.exe · ${formatSize(installer.size)}）`
                : dlRunning
                  ? `（正在下载 ${installer.percent}%）`
                  : "（未下载安装包）"
              : ""}
          </p>
          <p className="truncate" title={info?.models_dir || ""}>
            <span className="text-neutral-600">模型目录：</span>
            {info?.models_dir || "—"}
            {info ? (info.models_exists ? "（已存在）" : "（尚未创建）") : ""}
          </p>
        </div>
        <p className="mt-3 flex items-start gap-1.5 text-xs leading-5 text-neutral-500">
          <HugeiconsIcon icon={Alert02Icon} className="mt-0.5 size-3.5 shrink-0 text-amber-500" />
          「删除本地 AI 全部内容」会停止 Ollama 服务，并卸载程序、删除全部模型、配置与已下载的安装包。
        </p>
      </GlassCard>

      {steps.map((step) => (
        <GlassCard key={step.no} className="rounded-[26px] p-6">
          <div className="flex items-center gap-3">
            <GlassStep label={String(step.no)} />
            <h3 className="text-base leading-6 font-bold text-neutral-900">{step.title}</h3>
          </div>
          <div className="mt-4">{step.body}</div>
        </GlassCard>
      ))}

      {/* 执行日志 */}
      <div ref={logCardRef} className="scroll-mt-4">
      <GlassCard className="rounded-[24px] p-6">
        <div className="flex items-center gap-3">
          <h3 className="shrink-0 text-base leading-6 font-bold text-neutral-900">执行日志</h3>
          <span className="min-w-0 flex-1 truncate text-xs leading-5 text-neutral-400">
            {jobRunning
              ? `正在执行：${jobCmd}`
              : dlRunning
                ? `正在下载安装包 OllamaSetup.exe · ${installer?.percent ?? 0}%`
                : jobResult === "ok"
                  ? "命令执行成功"
                  : jobResult === "err"
                    ? jobFailure
                      ? "命令执行失败：" + jobFailure.reason
                      : "命令执行失败"
                    : dlFailure
                      ? "安装包下载失败："
                      : dlNotice && dlNotice.tone === "ok"
                      ? "安装包下载完成"
                      : logText
                        ? "命令已结束"
                        : "点击任意「一键运行」按钮后在此显示输出"}
          </span>
          {jobRunning && (
            <GlassButton
              size="sm"
              material="tinted"
              className="shrink-0 bg-rose-600 text-white"
              pull={false}
              icon={<HugeiconsIcon icon={StopIcon} className="size-3.5" />}
              iconPosition="start"
              onClick={stopCmd}
            >
              停止
            </GlassButton>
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
        {installer && dlRunning ? (
          <div className="mt-4 rounded-2xl border border-black/10 bg-white/55 p-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm font-semibold text-neutral-800">正在下载安装包 OllamaSetup.exe…</span>
              <span className="text-xs text-neutral-500">
                {installer.total > 0
                  ? `${formatSize(installer.downloaded)} / ${formatSize(installer.total)} · ${installer.percent}%`
                  : `${formatSize(installer.downloaded)} · 正在连接…`}
              </span>
              <span className="min-w-0 flex-1" />
              <GlassButton
                size="sm"
                pull={false}
                icon={<HugeiconsIcon icon={StopIcon} className="size-3.5" />}
                iconPosition="start"
                onClick={cancelDownload}
              >
                取消下载
              </GlassButton>
            </div>
            <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-black/[0.08]">
              <div
                className="h-full rounded-full transition-[width] duration-300"
                style={{
                  width: `${Math.max(2, Math.min(100, installer.percent))}%`,
                  backgroundColor: "rgb(var(--v2d-accent-rgb))",
                }}
              />
            </div>
            <p className="mt-2 truncate text-xs leading-5 text-neutral-400" title={installer.path}>
              保存到：{installer.path}
            </p>
          </div>
        ) : jobRunning && jobProgress ? (
          <div className="mt-4 rounded-2xl border border-black/10 bg-white/55 p-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-sm font-semibold text-neutral-800">
                正在下载 {jobProgress.label || "模型"}…
              </span>
              <span className="text-xs text-neutral-500">{jobProgress.percent}%</span>
            </div>
            <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-black/[0.08]">
              <div
                className="h-full rounded-full transition-[width] duration-300"
                style={{
                  width: `${Math.max(2, Math.min(100, jobProgress.percent))}%`,
                  backgroundColor: "rgb(var(--v2d-accent-rgb))",
                }}
              />
            </div>
            {jobProgress.text && (
              <p className="mt-2 truncate text-xs leading-5 text-neutral-400" title={jobProgress.text}>
                {jobProgress.text}
              </p>
            )}
          </div>
        ) : null}
        {jobRunning && (
          <p className="mt-3 text-xs leading-5 text-amber-700 dark:text-amber-300">
            任务运行中，相关配置已锁定；如需修改请等待完成或先点击「停止」。
          </p>
        )}
        {jobFailure ? (
          <FailureNotice
            cardRef={failureRef}
            className="mt-4 scroll-mt-4"
            title="命令执行失败"
            failure={jobFailure}
          />
        ) : null}
        {opFailure ? <FailureNotice className="mt-4" title="删除失败" failure={opFailure} /> : null}
        <pre
          ref={logRef}
          className="v2d-log mt-4 h-52 overflow-auto rounded-2xl bg-black/[0.04] p-4 font-mono text-xs leading-[1.7] break-words whitespace-pre-wrap text-slate-700"
        >
          {logText ? logText : <span className="text-neutral-400">暂无日志。</span>}
        </pre>
      </GlassCard>
      </div>

      <GlassCard className="rounded-[26px] p-6">
        <h3 className="text-base leading-6 font-bold text-neutral-900">常见问题</h3>
        <ul className="mt-4 list-disc space-y-2 pl-5 text-sm leading-6 text-neutral-700">
          <li>
            <strong>提示连接失败？</strong>确认 Ollama 已启动（任务栏有图标）；也可以直接在上方运行{" "}
            <code className="rounded bg-black/5 px-1">ollama serve</code>，或到「参数设置」页点「启动服务」。
          </li>
          <li>
            <strong>模型下载慢？</strong>模型文件较大，建议在网络良好时一次拉取；下载中断后重新点「一键运行」同一命令会自动续传。
          </li>
          <li>
            <strong>显存不足（CUDA out of memory）？</strong>运行{" "}
            <code className="rounded bg-black/5 px-1">ollama ps</code> 查看占用，用{" "}
            <code className="rounded bg-black/5 px-1">ollama stop &lt;模型名&gt;</code> 释放后再试。
          </li>
        </ul>
      </GlassCard>

      <GlassDialog
        open={confirmOpen}
        onOpenChange={(v: boolean) => {
          if (removing && !v) return;
          setConfirmOpen(v);
        }}
        alert
      >
        <GlassDialogContent>
          <GlassDialogTitle>删除本地 AI 全部内容？</GlassDialogTitle>
          <GlassDialogDescription>
            将停止 Ollama 服务，并卸载程序、删除全部已下载模型（~/.ollama 等目录）、配置与安装包 OllamaSetup.exe。此操作不可恢复。
          </GlassDialogDescription>
          <GlassDialogFooter>
            <GlassDialogClose variant="quiet" disabled={removing}>
              取消
            </GlassDialogClose>
            <GlassDialogClose
              variant="destructive"
              disabled={removing || jobRunning || dlRunning || locked || Boolean(deletingModel)}
              onClick={() => void removeAll()}
            >
              {removing ? "正在删除…" : "确认删除"}
            </GlassDialogClose>
          </GlassDialogFooter>
        </GlassDialogContent>
      </GlassDialog>

      <GlassDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(v: boolean) => {
          if (!v && deletingModel) return;
          if (!v) setDeleteTarget(null);
        }}
        alert
      >
        <GlassDialogContent>
          <GlassDialogTitle>删除模型 {deleteTarget}？</GlassDialogTitle>
          <GlassDialogDescription>
            将从本机 Ollama 删除该已下载模型及其模型文件，此操作不可恢复；如需使用可稍后重新下载。
          </GlassDialogDescription>
          <GlassDialogFooter>
            <GlassDialogClose variant="quiet" disabled={Boolean(deletingModel)}>
              取消
            </GlassDialogClose>
            <GlassDialogClose
              variant="destructive"
              disabled={Boolean(deletingModel)}
              onClick={() => {
                if (deleteTarget) void deleteModel(deleteTarget);
              }}
            >
              确认删除
            </GlassDialogClose>
          </GlassDialogFooter>
        </GlassDialogContent>
      </GlassDialog>
    </div>
  );
}
