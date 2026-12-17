import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { HugeiconsIcon } from "@hugeicons/react";
import {
  BookOpen01Icon,
  Cancel01Icon,
  InformationCircleIcon,
  MinusSignIcon,
  Settings02Icon,
  SlidersHorizontalIcon,
  SquareIcon,
  Video01Icon,
} from "@hugeicons/core-free-icons";

import { apiCall, bridgeReady, nativeDrag, waitForBridge, type SelfCheckState, type ServiceInfo } from "./api";
import { DEFAULT_CONFIG, fetchConfig, testOllama, type AppConfig } from "./bridge";
import {
  DEFAULT_VLM,
  LLM_SAME,
  PRESETS,
  defaultParams,
  loadSavedParamConfigs,
  loadStoredParamState,
  sanitizeParams,
  saveSavedParamConfigs,
  saveStoredParamState,
  type ParamState,
  type PresetName,
  type SavedParamConfig,
} from "./params";
import { loadMode, loadTheme, saveMode, saveTheme, themeDef, type ThemeColorKey, type ThemeMode } from "./theme";
import { GlassButton } from "./leibox/components/liquid-glass/glass-button";
import { GlassCard } from "./leibox/components/liquid-glass/glass-card";
import { GlassTabs } from "./leibox/components/liquid-glass/glass-tabs";
import { GlassToaster, toast } from "./leibox/components/liquid-glass/glass-toast";
import ConvertPage from "./pages/ConvertPage";
import ParamDocsPage from "./pages/ParamDocsPage";
import ParamSettingsPage from "./pages/ParamSettingsPage";
import SettingsPage from "./pages/SettingsPage";
import TutorialPage from "./pages/TutorialPage";

type PageKey = "convert" | "params" | "docs" | "tutorial" | "settings";

const PAGE_META: Record<PageKey, { title: string; sub: string }> = {
  convert: { title: "视频转换", sub: "导入视频并生成结构化 Word 文档" },
  params: { title: "参数设置", sub: "本地 AI 服务启停与转换参数调整" },
  docs: { title: "参数说明", sub: "所有参数的作用、取值范围与调节建议" },
  tutorial: { title: "本地 AI 教程", sub: "四步安装 Ollama 与模型，全程离线、数据不出本机" },
  settings: { title: "设置", sub: "版本说明、主题色与深色模式" },
};

const NAV_ITEMS: { value: PageKey; label: string; icon: ReactNode }[] = [
  { value: "convert", label: "视频转换", icon: <HugeiconsIcon icon={Video01Icon} className="size-4" /> },
  { value: "params", label: "参数设置", icon: <HugeiconsIcon icon={SlidersHorizontalIcon} className="size-4" /> },
  { value: "docs", label: "参数说明", icon: <HugeiconsIcon icon={InformationCircleIcon} className="size-4" /> },
  { value: "tutorial", label: "本地 AI 教程", icon: <HugeiconsIcon icon={BookOpen01Icon} className="size-4" /> },
  { value: "settings", label: "设置", icon: <HugeiconsIcon icon={Settings02Icon} className="size-4" /> },
];

const EDGES: { kind: string; cls: string }[] = [
  { kind: "n", cls: "top-0 right-1.5 left-1.5 h-1.5 cursor-ns-resize" },
  { kind: "s", cls: "right-1.5 bottom-0 left-1.5 h-1.5 cursor-ns-resize" },
  { kind: "w", cls: "top-1.5 bottom-1.5 left-0 w-1.5 cursor-ew-resize" },
  { kind: "e", cls: "top-1.5 right-0 bottom-1.5 w-1.5 cursor-ew-resize" },
  { kind: "nw", cls: "top-0 left-0 size-1.5 cursor-nwse-resize" },
  { kind: "ne", cls: "top-0 right-0 size-1.5 cursor-nesw-resize" },
  { kind: "sw", cls: "bottom-0 left-0 size-1.5 cursor-nesw-resize" },
  { kind: "se", cls: "right-0 bottom-0 size-1.5 cursor-nwse-resize" },
];

function windowAction(name: string) {
  try {
    const p = apiCall(name);
    if (p && typeof p.catch === "function") p.catch(() => {});
  } catch {
    /* ignore */
  }
}

function EdgeHandles() {
  return (
    <>
      {EDGES.map((e) => (
        <div
          key={e.kind}
          data-native-drag={e.kind}
          aria-hidden
          className={`fixed z-50 touch-none select-none ${e.cls}`}
        />
      ))}
    </>
  );
}

/** 四周 24px 留白区的拖拽热区（不遮挡内容与滚动条，边缘 6px 仍由 EdgeHandles 负责缩放） */
function DragFrame() {
  return (
    <>
      <div data-native-drag="move" aria-hidden className="v2d-drag fixed top-0 right-0 left-0 z-20 h-6" />
      <div data-native-drag="move" aria-hidden className="v2d-drag fixed top-0 bottom-0 left-0 z-20 w-6" />
      <div data-native-drag="move" aria-hidden className="v2d-drag fixed top-0 right-0 bottom-0 z-20 w-6" />
      <div data-native-drag="move" aria-hidden className="v2d-drag fixed right-0 bottom-0 left-0 z-20 h-6" />
    </>
  );
}

export default function App() {
  const [page, setPage] = useState<PageKey>("convert");
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [bridgeOk, setBridgeOk] = useState(false);
  const [service, setService] = useState<ServiceInfo | null>(null);
  const [svcBusy, setSvcBusy] = useState<"start" | "stop" | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [selfcheck, setSelfcheck] = useState<SelfCheckState>({ state: "idle" });
  const [theme, setTheme] = useState<ThemeColorKey>(() => loadTheme());
  const [mode, setMode] = useState<ThemeMode>(() => loadMode());
  const [storedInit] = useState(() => loadStoredParamState());
  const [preset, setPreset] = useState<PresetName>(() => storedInit?.preset ?? "quiz");
  const [params, setParams] = useState<ParamState>(() => storedInit?.params ?? defaultParams());
  const [savedConfigs, setSavedConfigs] = useState<SavedParamConfig[]>(() => loadSavedParamConfigs());
  // 任务占用状态：转换任务 / 本地 AI 教程任务（安装、拉取模型、下载安装包、删除模型等）运行期间锁定相关配置
  const [convertBusy, setConvertBusy] = useState(false);
  const [tutorialBusy, setTutorialBusy] = useState(false);
  const configLocked = convertBusy || tutorialBusy;
  const configLockedRef = useRef(false);
  configLockedRef.current = configLocked;

  /* ---------------- 主题色 / 深色模式 ---------------- */
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    saveTheme(theme);
  }, [theme]);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", mode === "dark");
    saveMode(mode);
  }, [mode]);

  /* ---------------- 参数改动自动记住（下次打开沿用上一次的值） ---------------- */
  useEffect(() => {
    saveStoredParamState(preset, params);
  }, [preset, params]);

  useEffect(() => {
    saveSavedParamConfigs(savedConfigs);
  }, [savedConfigs]);

  /* ---------------- 配置模型变化时同步参数里的默认模型（保留用户上次保存的选择） ---------------- */
  const skipConfigModelSyncRef = useRef(!!storedInit);
  useEffect(() => {
    if (!config) return;
    if (skipConfigModelSyncRef.current) {
      skipConfigModelSyncRef.current = false;
      return;
    }
    setParams((p) => ({
      ...p,
      vlm: config.vlm_model || DEFAULT_VLM,
      llm: config.llm_model || LLM_SAME,
    }));
  }, [config?.vlm_model, config?.llm_model]);

  /* ---------------- 模型列表来自真实 Ollama：已选模型不在已下载列表时自动改用已下载模型 ---------------- */
  useEffect(() => {
    if (!config || !models.length) return;
    if (configLocked) return;
    setParams((p) => {
      let next = p;
      if (!models.includes(next.vlm)) {
        const fallback = models.includes(config.vlm_model)
          ? config.vlm_model
          : models.includes(DEFAULT_VLM)
            ? DEFAULT_VLM
            : models[0];
        next = { ...next, vlm: fallback };
      }
      if (next.llm && next.llm !== LLM_SAME && !models.includes(next.llm)) {
        next = { ...next, llm: LLM_SAME };
      }
      return next === p ? p : next;
    });
  }, [models, config, configLocked, params.vlm, params.llm]);

  /* ---------------- 转换参数（视频转换页与参数设置页共享） ---------------- */
  const setParam = useCallback(<K extends keyof ParamState>(key: K, value: ParamState[K]) => {
    if (configLockedRef.current) return;
    setParams((p) => ({ ...p, [key]: value }));
  }, []);

  const applyPreset = useCallback((name: PresetName) => {
    if (configLockedRef.current) return;
    setPreset(name);
    setParams((p) => ({ ...p, ...(PRESETS[name] || PRESETS.quiz) }));
  }, []);

  const resetParams = useCallback(() => {
    if (configLockedRef.current) {
      toast.error("任务运行中，相关配置已锁定");
      return;
    }
    setPreset("quiz");
    setParams(defaultParams(config || undefined));
    toast("参数已重置为默认值");
  }, [config]);

  /* ---------------- 用户自定义参数配置（命名 + 说明，可多套） ---------------- */
  const saveNamedConfig = useCallback(
    (name: string, desc: string): boolean => {
      if (configLockedRef.current) {
        toast.error("任务运行中，相关配置已锁定");
        return false;
      }
      const trimmed = name.trim();
      if (!trimmed) {
        toast.error("请先填写配置名称");
        return false;
      }
      const existing = savedConfigs.find((c) => c.name === trimmed);
      const item: SavedParamConfig = {
        id: existing ? existing.id : "cfg_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 7),
        name: trimmed,
        desc: desc.trim(),
        preset,
        params: sanitizeParams(params),
        updatedAt: Date.now(),
      };
      setSavedConfigs((list) => {
        const idx = list.findIndex((c) => c.name === trimmed);
        if (idx >= 0) {
          const next = list.slice();
          next[idx] = { ...item, id: list[idx].id };
          return next;
        }
        return [item, ...list];
      });
      toast.success(existing ? "参数配置「" + trimmed + "」已更新" : "参数配置「" + trimmed + "」已保存");
      return true;
    },
    [params, preset, savedConfigs],
  );

  const applySavedConfig = useCallback((cfg: SavedParamConfig) => {
    if (configLockedRef.current) return;
    setPreset(cfg.preset === "general" ? "general" : "quiz");
    setParams(sanitizeParams(cfg.params));
    toast("已应用参数配置「" + cfg.name + "」");
  }, []);

  const deleteSavedConfig = useCallback((id: string) => {
    if (configLockedRef.current) return;
    setSavedConfigs((list) => list.filter((c) => c.id !== id));
    toast("参数配置已删除");
  }, []);

  const cfgUrlRef = useRef(DEFAULT_CONFIG.ollama_url);
  cfgUrlRef.current = (config?.ollama_url || DEFAULT_CONFIG.ollama_url).trim();
  const svcBusyRef = useRef<"start" | "stop" | null>(null);

  /* ---------------- 标题栏 / 边缘拖拽（交给后端 Windows 原生拖拽） ---------------- */
  useEffect(() => {
    const onDown = (e: PointerEvent) => {
      if (e.button !== 0) return;
      const t = e.target as HTMLElement | null;
      if (!t || !t.closest) return;
      if (
        t.closest(
          'button, a, input, select, textarea, [role="tab"], [role="slider"], [role="switch"], [role="checkbox"], [role="radio"], [role="combobox"], [role="option"], [data-no-drag]',
        )
      ) {
        return;
      }
      const region = t.closest("[data-native-drag]") as HTMLElement | null;
      if (!region) return;
      e.preventDefault();
      nativeDrag(region.getAttribute("data-native-drag") || "move");
    };
    // 捕获阶段监听，避免被局部组件对 pointerdown 的处理吞掉
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, []);

  /* ---------------- 服务状态 / 模型自检 ---------------- */
  const refreshService = useCallback(async () => {
    if (!bridgeReady()) return;
    try {
      const st = await apiCall<any>("ollama_status");
      if (!st || !st.ok) return;
      const running = Boolean(st.running);
      const nextSvc: ServiceInfo = {
        running,
        local: st.local !== false,
        // 未连接时不显示任何虚构地址
        url: running ? String(st.url || "") : "",
        exe: st.exe || "",
      };
      setService((prev) =>
        prev &&
        prev.running === nextSvc.running &&
        prev.local === nextSvc.local &&
        prev.url === nextSvc.url &&
        prev.exe === nextSvc.exe
          ? prev
          : nextSvc,
      );
      if (Array.isArray(st.models)) {
        const list: string[] = st.models.map((x: any) => String(x || "").trim()).filter(Boolean);
        setModels((prev) => (prev.length === list.length && prev.every((m, i) => m === list[i]) ? prev : list));
        setSelfcheck((prev) => {
          if (running) {
            if (prev.state === "err") return { state: "ok", count: list.length, message: "Ollama 在线 · 发现 " + list.length + " 个模型" };
            if (prev.state === "ok" && prev.count !== list.length) {
              return { ...prev, count: list.length, message: "Ollama 在线 · 发现 " + list.length + " 个模型" };
            }
            return prev;
          }
          if (prev.state === "ok") return { state: "err", message: "Ollama 服务未运行" };
          return prev;
        });
      } else if (!running) {
        setModels((prev) => (prev.length ? [] : prev));
        setSelfcheck((prev) => (prev.state === "ok" ? { state: "err", message: "Ollama 服务未运行" } : prev));
      }
    } catch {
      /* ignore */
    }
  }, []);

  const refreshModels = useCallback(
    async (manual = false) => {
      if (!bridgeReady()) {
        if (manual) toast.error("桌面桥接不可用，无法测试 Ollama");
        return;
      }
      const url = (cfgUrlRef.current || DEFAULT_CONFIG.ollama_url).trim();
      setSelfcheck((prev) => ({ ...prev, state: "checking" }));
      setModelsLoading(true);
      try {
        const res = await testOllama(url);
        if (res && res.ok) {
          const list = Array.isArray(res.models) ? res.models.filter(Boolean) : [];
          setModels(list);
          setSelfcheck({ state: "ok", count: list.length, message: "Ollama 在线 · 发现 " + list.length + " 个模型" });
          if (res.url) {
            setService((prev) => ({
              running: true,
              local: prev?.local !== false,
              url: res.url,
              exe: prev?.exe || "",
            }));
          }
          if (manual) toast.success("连接成功 · 发现 " + list.length + " 个模型");
        } else {
          const msg = (res && res.error) || "未连接到 Ollama";
          const down = msg.includes("Ollama 服务未运行");
          setSelfcheck({ state: "err", message: down ? "Ollama 服务未运行" : msg });
          setModels((prev) => (prev.length ? [] : prev));
          setService((prev) => (prev && (prev.running || prev.url) ? { ...prev, running: false, url: "" } : prev));
          if (manual) {
            toast.error(down ? "Ollama 服务未运行" : "未连接到 Ollama", {
              description: down ? "请先点击「启动服务」，待状态变为「Ollama 服务运行中」后再进行环境自检" : msg,
            });
          }
        }
      } catch (e: any) {
        const msg = String(e?.message || e);
        setSelfcheck({ state: "err", message: msg });
        setModels((prev) => (prev.length ? [] : prev));
        setService((prev) => (prev && (prev.running || prev.url) ? { ...prev, running: false, url: "" } : prev));
        if (manual) toast.error("环境自检失败", { description: msg });
      } finally {
        setModelsLoading(false);
        void refreshService();
      }
    },
    [refreshService],
  );

  const onStartService = useCallback(async () => {
    if (configLockedRef.current) {
      toast.error("任务运行中，暂不能启停 Ollama 服务");
      return;
    }
    if (svcBusyRef.current) return;
    svcBusyRef.current = "start";
    setSvcBusy("start");
    try {
      const res = await apiCall<any>("start_ollama");
      if (res && res.ok) {
        toast.success("Ollama 服务已启动");
        await refreshService();
        await refreshModels(false);
      } else {
        toast.error("启动失败", { description: (res && res.error) || "未能启动本机 Ollama 服务" });
      }
    } catch (e: any) {
      toast.error("启动失败", { description: String(e?.message || e) });
    } finally {
      svcBusyRef.current = null;
      setSvcBusy(null);
      void refreshService();
    }
  }, [refreshModels, refreshService]);

  const onStopService = useCallback(async () => {
    if (configLockedRef.current) {
      toast.error("任务运行中，暂不能启停 Ollama 服务");
      return;
    }
    if (svcBusyRef.current) return;
    svcBusyRef.current = "stop";
    setSvcBusy("stop");
    try {
      const res = await apiCall<any>("stop_ollama");
      if (res && res.ok) {
        toast("Ollama 服务已停止");
      } else {
        toast.error("停止失败", { description: (res && res.error) || "未能停止本机 Ollama 服务" });
      }
    } catch (e: any) {
      toast.error("停止失败", { description: String(e?.message || e) });
    } finally {
      svcBusyRef.current = null;
      setSvcBusy(null);
      void refreshService();
    }
  }, [refreshService]);

  /* ---------------- 初始化：等待桥 → 读配置 ---------------- */
  useEffect(() => {
    let alive = true;
    (async () => {
      const ok = await waitForBridge(8000);
      if (!alive) return;
      setBridgeOk(ok);
      if (ok) {
        try {
          const raw = await apiCall<any>("load_config");
          if (!alive) return;
          setConfig({
            ollama_url: raw?.ollama_url || DEFAULT_CONFIG.ollama_url,
            vlm_model: raw?.vlm_model ?? DEFAULT_CONFIG.vlm_model,
            llm_model: raw?.llm_model ?? DEFAULT_CONFIG.llm_model,
          });
        } catch {
          const cfg = await fetchConfig();
          if (alive) setConfig(cfg);
        }
      } else {
        const cfg = await fetchConfig();
        if (alive) setConfig(cfg);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  /* ---------------- 配置就绪后：轮询服务状态 + 首次环境自检 ---------------- */
  useEffect(() => {
    if (!config) return;
    cfgUrlRef.current = (config.ollama_url || DEFAULT_CONFIG.ollama_url).trim();
    void refreshService();
    void refreshModels(false);
    const timer = window.setInterval(() => {
      void refreshService();
    }, 2000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config?.ollama_url]);

  const onActivate = useCallback(() => setPage("convert"), []);

  /* ---------------- 渲染 ---------------- */
  if (!config) {
    return (
      <>
        <div className="fixed inset-0 flex items-center justify-center p-6">
          <GlassCard className="px-8 py-6 text-center">
            <div className="text-[15px] font-semibold text-neutral-900">正在连接本地服务…</div>
            <div className="mt-1 text-xs text-neutral-500">首次启动会自动检测本机 Ollama 服务（不会自动启动）</div>
          </GlassCard>
        </div>
        <DragFrame />
        <EdgeHandles />
        <GlassToaster title="通知" labels={{ less: "收起", clear: "清空" }} side="bottom" align="end" />
      </>
    );
  }

  const meta = PAGE_META[page];

  return (
    <>
      <div className="relative z-10 flex h-full w-full gap-6 overflow-hidden p-6">
        {/* 左侧边栏菜单 */}
        <aside className="flex shrink-0">
          <GlassCard className="flex h-full w-[232px] flex-col rounded-[28px] p-4">
            <div
              data-native-drag="move"
              className="v2d-drag flex items-center gap-2.5 rounded-2xl px-2 py-2"
              title="按住拖动窗口"
            >
              <span className="flex size-9 shrink-0 items-center justify-center rounded-2xl bg-neutral-900 text-white shadow-lg">
                <HugeiconsIcon icon={Video01Icon} className="size-[18px]" />
              </span>
              <div className="min-w-0">
                <div className="text-[15px] leading-tight font-bold text-neutral-900">视频转文档</div>
                <div className="truncate text-[11px] text-neutral-500">本地 AI · 视频 → Word</div>
              </div>
            </div>

            <div className="mt-4 min-h-0 flex-1">
              <GlassTabs<PageKey>
                aria-label="页面导航"
                orientation="vertical"
                size="lg"
                value={page}
                onValueChange={setPage}
                options={NAV_ITEMS}
                className="v2d-nav w-full flex-col"
              />
            </div>

            <div className="mt-4 border-t border-black/10 pt-4">
              <GlassButton
                size="sm"
                pull={false}
                className="v2d-side-btn"
                icon={
                  <span
                    className={
                      "size-2 shrink-0 rounded-full " +
                      (service?.running ? "bg-emerald-500" : "bg-neutral-400")
                    }
                  />
                }
                iconPosition="start"
                onClick={() => setPage("params")}
              >
                {!bridgeOk
                  ? "Ollama：桥接不可用"
                  : service
                    ? service.running
                      ? "Ollama：运行中"
                      : "Ollama：未运行"
                    : "Ollama：检测中…"}
              </GlassButton>
            </div>
          </GlassCard>
        </aside>

        {/* 右侧内容区 */}
        <div className="flex min-w-0 flex-1 flex-col">
          <header
            data-native-drag="move"
            className="v2d-drag flex h-14 shrink-0 items-center gap-4 px-0"
            title="按住拖动窗口，双击最大化/还原"
          >
            <div className="min-w-0">
              <h1 className="truncate text-lg leading-6 font-bold text-neutral-900">{meta.title}</h1>
              <p className="truncate text-xs leading-5 text-neutral-500">{meta.sub}</p>
            </div>
            <div className="ml-auto flex shrink-0 items-center gap-1.5" data-no-drag>
              <GlassButton
                size="sm"
                pull={false}
                className="v2d-win-btn"
                aria-label="最小化"
                title="最小化"
                icon={<HugeiconsIcon icon={MinusSignIcon} className="size-4" />}
                onClick={() => windowAction("win_minimize")}
              />
              <GlassButton
                size="sm"
                pull={false}
                className="v2d-win-btn"
                aria-label="最大化 / 还原"
                title="最大化 / 还原（也可双击标题栏）"
                icon={<HugeiconsIcon icon={SquareIcon} className="size-3.5" />}
                onClick={() => windowAction("win_maximize_toggle")}
              />
              <GlassButton
                size="sm"
                material="tinted"
                className="v2d-win-btn bg-red-500 text-white"
                aria-label="关闭"
                title="关闭"
                icon={<HugeiconsIcon icon={Cancel01Icon} className="size-4" />}
                onClick={() => windowAction("win_close")}
              />
            </div>
          </header>

          <main className="mt-8 min-h-0 flex-1 overflow-x-hidden overflow-y-auto pr-2 pb-2">
            <section hidden={page !== "convert"}>
              <ConvertPage
                bridgeOk={bridgeOk}
                params={params}
                onActivate={onActivate}
                locked={tutorialBusy}
                onRunningChange={setConvertBusy}
              />
            </section>
            <section hidden={page !== "params"}>
              <ParamSettingsPage
                locked={configLocked}
                bridgeOk={bridgeOk}
                service={service}
                svcBusy={svcBusy}
                models={models}
                modelsLoading={modelsLoading}
                selfcheck={selfcheck}
                onStartService={onStartService}
                onStopService={onStopService}
                onCheckService={() => refreshModels(true)}
                params={params}
                preset={preset}
                onPresetChange={applyPreset}
                onParamChange={setParam}
                onResetParams={resetParams}
                accent={themeDef(theme).accent}
                savedConfigs={savedConfigs}
                onSaveConfig={saveNamedConfig}
                onApplyConfig={applySavedConfig}
                onDeleteConfig={deleteSavedConfig}
              />
            </section>
            <section hidden={page !== "docs"}>
              <ParamDocsPage />
            </section>
            <section hidden={page !== "tutorial"}>
              <TutorialPage locked={convertBusy} onBusyChange={setTutorialBusy} />
            </section>
            <section hidden={page !== "settings"}>
              <SettingsPage theme={theme} onThemeChange={setTheme} mode={mode} onModeChange={setMode} />
            </section>
          </main>
        </div>
      </div>

      <DragFrame />
      <EdgeHandles />
      <GlassToaster title="通知" labels={{ less: "收起", clear: "清空" }} side="bottom" align="end" />
    </>
  );
}
