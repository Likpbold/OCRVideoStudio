import { useMemo, useState, type ReactNode } from "react";
import { HugeiconsIcon } from "@hugeicons/react";
import {
  Alert02Icon,
  CheckListIcon,
  Delete02Icon,
  RotateLeft01Icon,
  Tick02Icon,
} from "@hugeicons/core-free-icons";

import type { SelfCheckState, ServiceInfo } from "../api";
import {
  LLM_SAME,
  MODE_OPTIONS,
  PRESET_OPTIONS,
  SLIDERS,
  TEMPLATE_OPTIONS,
  type ParamState,
  type PresetName,
  type SavedParamConfig,
} from "../params";
import { GlassBadge } from "../leibox/components/liquid-glass/glass-badge";
import { GlassButton } from "../leibox/components/liquid-glass/glass-button";
import { GlassCard } from "../leibox/components/liquid-glass/glass-card";
import { GlassInput } from "../leibox/components/liquid-glass/glass-input";
import { GlassSelect } from "../leibox/components/liquid-glass/glass-select";
import { Checkbox } from "../leibox/components/liquid-glass/controls/Checkbox";
import { RangeSlider } from "../leibox/components/liquid-glass/controls/RangeSlider";
import { GlassStep } from "../GlassStep";

type Props = {
  bridgeOk: boolean;
  service: ServiceInfo | null;
  svcBusy: "start" | "stop" | null;
  models: string[];
  modelsLoading: boolean;
  selfcheck: SelfCheckState;
  onStartService: () => void | Promise<void>;
  onStopService: () => void | Promise<void>;
  onCheckService: () => void | Promise<void>;
  params: ParamState;
  preset: PresetName;
  onPresetChange: (name: PresetName) => void;
  onParamChange: <K extends keyof ParamState>(key: K, value: ParamState[K]) => void;
  onResetParams: () => void;
  accent: string;
  savedConfigs: SavedParamConfig[];
  onSaveConfig: (name: string, desc: string) => boolean;
  onApplyConfig: (cfg: SavedParamConfig) => void;
  onDeleteConfig: (id: string) => void;
  /** 任务运行中（转换 / 下载模型 / 安装等）：锁定所有配置与服务启停，禁止修改 */
  locked?: boolean;
};

function SectionTitle({ step, title, desc, right }: { step: string; title: string; desc?: string; right?: ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      <GlassStep label={step} />
      <div className="min-w-0 flex-1">
        <h2 className="text-base leading-6 font-bold text-neutral-900">{title}</h2>
        {desc ? <p className="text-xs leading-5 text-neutral-500">{desc}</p> : null}
      </div>
      {right}
    </div>
  );
}

function KvRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <span className="shrink-0 text-neutral-500">{label}</span>
      <span className="min-w-0 truncate text-right font-medium text-neutral-800" title={value}>
        {value}
      </span>
    </div>
  );
}

function configSummary(p: ParamState): string {
  const parts = [
    "模板 " + p.template,
    "模式 " + p.mode,
    "抽帧 " + (p.interval > 0 ? p.interval + " 秒" : "自动"),
    "去重 " + p.dedup_dist,
    "OCR " + p.ocr_budget,
    "视觉帧 " + p.budget,
    "VLM " + p.vlm,
  ];
  if (p.llm && p.llm !== LLM_SAME) parts.push("LLM " + p.llm);
  if (p.scene_only) parts.push("仅场景抽帧");
  if (p.keep_frames) parts.push("保留抽帧图");
  if (p.fresh) parts.push("忽略缓存");
  return parts.join(" · ");
}

export default function ParamSettingsPage({
  bridgeOk,
  service,
  svcBusy,
  models,
  modelsLoading,
  selfcheck,
  onStartService,
  onStopService,
  onCheckService,
  params,
  preset,
  onPresetChange,
  onParamChange,
  onResetParams,
  accent,
  savedConfigs,
  onSaveConfig,
  onApplyConfig,
  onDeleteConfig,
  locked = false,
}: Props) {
  const [cfgName, setCfgName] = useState("");
  const [cfgDesc, setCfgDesc] = useState("");
  const isLocked = Boolean(locked);

  /* 模型下拉只列出本机 Ollama 真实已下载的模型，不展示默认值/配置里但未下载的模型 */
  const modelOptions = useMemo(() => {
    const list: string[] = [];
    models.forEach((m) => {
      const s = String(m || "").trim();
      if (s && !list.includes(s)) list.push(s);
    });
    return list.map((m) => ({ value: m, label: m }));
  }, [models]);

  const hasModels = modelOptions.length > 0;
  const vlmOptions = modelOptions;
  const llmOptions = useMemo(
    () => [{ value: LLM_SAME, label: "同 VLM（默认）" }, ...modelOptions],
    [modelOptions],
  );
  const vlmValue = modelOptions.some((o) => o.value === params.vlm) ? params.vlm : "";
  const llmValue =
    params.llm && params.llm !== LLM_SAME && modelOptions.some((o) => o.value === params.llm)
      ? params.llm
      : LLM_SAME;
  const showChip = svcBusy !== null || selfcheck.state !== "idle";
  const chipTone =
    svcBusy === "start" || svcBusy === "stop"
      ? "run"
      : selfcheck.state === "ok"
        ? "ok"
        : selfcheck.state === "err"
          ? "err"
          : "run";
  const chipText =
    svcBusy === "start"
      ? "正在启动…"
      : svcBusy === "stop"
        ? "正在停止…"
        : selfcheck.state === "checking"
          ? "检查中…"
          : selfcheck.state === "ok"
            ? "已连接 · " + (selfcheck.count ?? models.length) + " 模型"
            : "未连接 Ollama";
  const starting = svcBusy === "start";
  const stopping = svcBusy === "stop";

  const modelPlaceholder = !bridgeOk
    ? "桌面桥接不可用"
    : starting || (modelsLoading && !hasModels)
      ? "检测中…"
      : hasModels
        ? "请选择已下载模型"
        : selfcheck.state === "err"
          ? "未检测到已下载模型"
          : "暂无已下载模型";

  // 服务地址只显示真实可用的检测结果；未连接时显示未检测到，不用配置默认值冒充
  const serviceUrl = service?.running && service.url ? service.url : service ? "未检测到（服务未运行）" : "正在检测…";

  function handleSaveConfig() {
    if (isLocked) return;
    if (onSaveConfig(cfgName, cfgDesc)) {
      setCfgName("");
      setCfgDesc("");
    }
  }

  return (
    <div className="flex flex-col gap-6 pb-2">
      {isLocked ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded-2xl border border-amber-500/30 bg-amber-50/80 px-4 py-3 text-xs leading-5 font-medium text-amber-800 dark:bg-amber-950/25 dark:text-amber-300"
        >
          <HugeiconsIcon icon={Alert02Icon} className="size-4 shrink-0" />
          任务运行中，相关配置已锁定，暂时不能修改；请等待任务结束或先到对应页面停止任务。
        </div>
      ) : null}

      {/* 本地 AI 服务（含模型选择） */}
      <GlassCard className="flex flex-col gap-4 rounded-[26px] p-6">
        <SectionTitle
          step="AI"
          title="本地 AI 服务"
          desc="自动检测本机 Ollama 地址并读取模型，可直接启停本机服务"
          right={
            showChip ? (
              <span className="ml-auto inline-flex shrink-0 items-center">
                <GlassBadge
                  className={"v2d-chip-wide v2d-chip-" + chipTone}
                  dotColor="#ffffff"
                  animated={false}
                >
                  {chipText}
                </GlassBadge>
              </span>
            ) : undefined
          }
        />

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={
              "size-2.5 rounded-full " +
              (service?.running
                ? "bg-emerald-500 shadow-[0_0_0_4px_rgba(16,185,129,0.15)]"
                : starting
                  ? "animate-pulse bg-amber-500 shadow-[0_0_0_4px_rgba(245,158,11,0.15)]"
                  : "bg-neutral-400")
            }
          />
          <span className="text-sm leading-5 font-semibold text-neutral-900">
            {!bridgeOk
              ? "桌面桥接不可用"
              : starting
                ? "正在启动 Ollama 服务，请稍候…"
                : stopping
                  ? "正在停止 Ollama 服务…"
                  : service
                    ? service.running
                      ? "Ollama 服务运行中"
                      : "Ollama 服务未运行"
                    : "正在检测 Ollama 服务…"}
          </span>
          {service && !service.local ? <span className="text-xs leading-5 text-neutral-500">（远程地址）</span> : null}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <GlassButton
            size="sm"
            material="tinted"
            className="v2d-primary"
            pull={false}
            disabled={!bridgeOk || svcBusy !== null || !service || service.running || !service.local || isLocked}
            onClick={() => {
              void onStartService();
            }}
          >
            {svcBusy === "start" ? "启动中…" : "启动服务"}
          </GlassButton>
          <GlassButton
            size="sm"
            material="tinted"
            className="bg-red-600 text-white"
            pull={false}
            disabled={!bridgeOk || svcBusy !== null || !service || !service.running || !service.local || isLocked}
            onClick={() => {
              void onStopService();
            }}
          >
            {svcBusy === "stop" ? "停止中…" : "停止服务"}
          </GlassButton>
          <GlassButton
            size="sm"
            pull={false}
            icon={<HugeiconsIcon icon={CheckListIcon} className="size-3.5" />}
            iconPosition="start"
            disabled={!bridgeOk || modelsLoading || svcBusy !== null || isLocked}
            onClick={() => {
              void onCheckService();
            }}
          >
            {modelsLoading ? "检查中…" : "开始环境自检"}
          </GlassButton>
        </div>

        {starting ? (
          <span className="flex min-w-0 items-center gap-2 text-xs leading-5 text-neutral-500">
            <span className="size-1.5 shrink-0 animate-pulse rounded-full bg-amber-500" />
            <span className="truncate">正在启动本机 Ollama 服务（首次启动可能需要数秒），请稍候…</span>
          </span>
        ) : !stopping && selfcheck.state === "err" && selfcheck.message ? (
          service?.running ? (
            <span className="min-w-0 truncate text-xs leading-5 text-red-600" title={selfcheck.message}>
              {selfcheck.message}
            </span>
          ) : (
            <span
              className="min-w-0 truncate text-xs leading-5 text-neutral-500"
              title="启动服务后点击「开始环境自检」可读取已下载模型"
            >
              启动服务后点击「开始环境自检」，即可读取本机已下载的模型
            </span>
          )
        ) : null}

        <div className="grid gap-x-6 gap-y-4 border-t border-black/10 pt-4 sm:grid-cols-2">
          <GlassSelect
            label="视觉模型（VLM）"
            options={vlmOptions}
            value={vlmValue}
            placeholder={modelPlaceholder}
            disabled={!bridgeOk || !hasModels || isLocked}
            onValueChange={(v) => {
              if (v) onParamChange("vlm", v);
            }}
            className="v2d-select-full"
          />
          <GlassSelect
            label="成稿模型（LLM）"
            options={llmOptions}
            value={llmValue}
            placeholder={modelPlaceholder}
            disabled={!bridgeOk || !hasModels || isLocked}
            onValueChange={(v) => onParamChange("llm", v || LLM_SAME)}
            className="v2d-select-full"
          />
        </div>

        <div className="border-t border-black/10 pt-4 text-xs">
          <KvRow label="服务地址（自动检测）" value={serviceUrl} />
        </div>
      </GlassCard>

      {/* 参数设置 */}
      <GlassCard className="rounded-[26px] p-6">
        <SectionTitle
          step="2"
          title="参数设置"
          desc="切预设会套用一组推荐参数，下面仍可微调；完整解释见左侧「参数说明」页"
          right={
            <GlassButton
              size="sm"
              pull={false}
              icon={<HugeiconsIcon icon={RotateLeft01Icon} className="size-3.5" />}
              iconPosition="start"
              disabled={isLocked}
              onClick={() => {
                if (isLocked) return;
                onResetParams();
              }}
            >
              重置参数
            </GlassButton>
          }
        />

        <div className="mt-6 grid gap-x-6 gap-y-4 sm:grid-cols-3">
          <GlassSelect
            label="预设"
            options={PRESET_OPTIONS}
            value={preset}
            disabled={isLocked}
            onValueChange={(v) => {
              if (isLocked) return;
              if (v === "quiz" || v === "general") onPresetChange(v);
            }}
            className="v2d-select-full"
          />
          <GlassSelect
            label="输出模板"
            options={TEMPLATE_OPTIONS}
            value={params.template}
            disabled={isLocked}
            onValueChange={(v) => {
              if (isLocked) return;
              if (v === "quiz" || v === "general") onParamChange("template", v);
            }}
            className="v2d-select-full"
          />
          <GlassSelect
            label="处理模式"
            options={MODE_OPTIONS}
            value={params.mode}
            disabled={isLocked}
            onValueChange={(v) => {
              if (isLocked) return;
              if (v === "auto" || v === "vision" || v === "ocr" || v === "asr") onParamChange("mode", v);
            }}
            className="v2d-select-full"
          />
        </div>

        <div className="mt-6 grid gap-x-6 gap-y-5 border-t border-black/10 pt-6 sm:grid-cols-2">
          {SLIDERS.map((s) => (
            <div key={s.key} className="min-w-0">
              <div className="flex items-baseline justify-between gap-2 px-1">
                <span className="text-[13px] leading-5 font-semibold text-neutral-900">{s.label}</span>
                <span className="text-xs leading-5 font-semibold tabular-nums text-neutral-700">
                  {s.fmt(Number(params[s.key]))}
                </span>
              </div>
              <RangeSlider
                label=""
                showValue={false}
                size="sm"
                color={accent}
                disabled={isLocked}
                min={s.min}
                max={s.max}
                step={s.step}
                value={Number(params[s.key])}
                onChange={(v: number) => {
                  if (isLocked) return;
                  const rounded = s.int ? Math.round(v) : Number(Number(v).toFixed(2));
                  onParamChange(s.key, Math.max(s.min, Math.min(s.max, rounded)) as any);
                }}
              />
            </div>
          ))}
        </div>

        <div className="mt-6 grid gap-x-6 gap-y-4 border-t border-black/10 pt-6 md:grid-cols-3">
          <Checkbox
            checked={params.scene_only}
            disabled={isLocked}
            onChange={(v) => {
              if (!isLocked) onParamChange("scene_only", v);
            }}
            label="仅场景变化抽帧（scene-only）"
            color={accent}
          />
          <Checkbox
            checked={params.keep_frames}
            disabled={isLocked}
            onChange={(v) => {
              if (!isLocked) onParamChange("keep_frames", v);
            }}
            label="保留抽帧图（keep-frames）"
            color={accent}
          />
          <Checkbox
            checked={params.fresh}
            disabled={isLocked}
            onChange={(v) => {
              if (!isLocked) onParamChange("fresh", v);
            }}
            label="忽略缓存全量重跑（fresh）"
            color={accent}
          />
        </div>
      </GlassCard>

      {/* 我的参数配置 */}
      <GlassCard className="rounded-[26px] p-6">
        <div className="flex flex-wrap items-start gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-base leading-6 font-bold text-neutral-900">我的参数配置</h2>
            <p className="mt-1 text-xs leading-5 text-neutral-500">
              把当前参数保存成带名称和说明的配置，可保存多套、随时应用或删除；参数改动会自动记住，下次打开沿用上一次的值。
            </p>
          </div>
          <GlassButton
            size="sm"
            material="tinted"
            className="v2d-primary"
            pull={false}
            icon={<HugeiconsIcon icon={Tick02Icon} className="size-3.5" />}
            iconPosition="start"
            disabled={isLocked}
            onClick={handleSaveConfig}
          >
            保存当前参数
          </GlassButton>
        </div>

        <div className="mt-6 grid gap-x-6 gap-y-4 sm:grid-cols-2">
          <div>
            <label className="mb-2 block text-[13px] leading-5 font-medium text-neutral-800">配置名称</label>
            <GlassInput
              size="md"
              className="w-full"
              value={cfgName}
              disabled={isLocked}
              onValueChange={(v) => setCfgName(String(v ?? ""))}
              placeholder="例如：题库快速版"
              clearLabel="清除"
              clearable
            />
          </div>
          <div>
            <label className="mb-2 block text-[13px] leading-5 font-medium text-neutral-800">配置说明（可选）</label>
            <GlassInput
              size="md"
              className="w-full"
              value={cfgDesc}
              disabled={isLocked}
              onValueChange={(v) => setCfgDesc(String(v ?? ""))}
              placeholder="例如：2 秒抽帧 + 题库模板，适合试卷类视频"
              clearLabel="清除"
              clearable
            />
          </div>
        </div>

        {savedConfigs.length > 0 ? (
          <div className="mt-6 flex flex-col gap-3 border-t border-black/10 pt-6">
            {savedConfigs.map((cfg) => (
              <div key={cfg.id} className="flex flex-wrap items-start gap-3 rounded-2xl bg-white/55 px-4 py-3">
                <div className="min-w-0 flex-1">
                  <div className="text-[13px] leading-5 font-semibold text-neutral-900">{cfg.name}</div>
                  {cfg.desc ? (
                    <div className="mt-0.5 text-xs leading-5 text-neutral-600">{cfg.desc}</div>
                  ) : null}
                  <div className="mt-1 text-[11px] leading-4 text-neutral-400">{configSummary(cfg.params)}</div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <GlassButton
                    size="sm"
                    material="tinted"
                    className="v2d-primary"
                    pull={false}
                    disabled={isLocked}
                    onClick={() => {
                      if (isLocked) return;
                      onApplyConfig(cfg);
                    }}
                  >
                    应用
                  </GlassButton>
                  <GlassButton
                    size="sm"
                    pull={false}
                    disabled={isLocked}
                    icon={<HugeiconsIcon icon={Delete02Icon} className="size-3.5" />}
                    iconPosition="start"
                    onClick={() => {
                      if (isLocked) return;
                      onDeleteConfig(cfg.id);
                    }}
                  >
                    删除
                  </GlassButton>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="mt-6 border-t border-black/10 pt-6 text-xs leading-5 text-neutral-500">
            还没有保存的参数配置。填好名称和说明后点击「保存当前参数」，即可保存第一套配置。
          </p>
        )}
      </GlassCard>
    </div>
  );
}
