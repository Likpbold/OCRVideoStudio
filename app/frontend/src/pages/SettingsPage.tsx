import { HugeiconsIcon } from "@hugeicons/react";
import { Video01Icon } from "@hugeicons/core-free-icons";

import { THEME_COLORS, themeDef, type ThemeColorKey, type ThemeMode } from "../theme";
import { GlassCard } from "../leibox/components/liquid-glass/glass-card";
import { GlassTabs } from "../leibox/components/liquid-glass/glass-tabs";

const APP_VERSION = "1.0.0";

const MODE_OPTIONS: { value: ThemeMode; label: string }[] = [
  { value: "light", label: "浅色模式" },
  { value: "dark", label: "深色模式" },
];

type Props = {
  theme: ThemeColorKey;
  onThemeChange: (key: ThemeColorKey) => void;
  mode: ThemeMode;
  onModeChange: (mode: ThemeMode) => void;
};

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

export default function SettingsPage({ theme, onThemeChange, mode, onModeChange }: Props) {
  const current = themeDef(theme);

  return (
    <div className="flex flex-col gap-6 pb-2">
      {/* 版本说明 */}
      <GlassCard className="rounded-[26px] p-6">
        <h2 className="text-base leading-6 font-bold text-neutral-900">版本说明</h2>

        <div className="mt-6 flex items-center gap-4 rounded-2xl bg-white/55 px-4 py-4">
          <span className="v2d-primary flex size-11 shrink-0 items-center justify-center rounded-2xl">
            <HugeiconsIcon icon={Video01Icon} className="size-5" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="text-[15px] leading-6 font-bold text-neutral-900">视频转文档 · Video2Doc</div>
            <div className="text-xs leading-5 text-neutral-500">本地 AI · 视频 → 结构化 Word 文稿</div>
          </div>
          <span className="shrink-0 rounded-full bg-black/[0.06] px-2.5 py-1 text-xs font-semibold tabular-nums text-neutral-700">
            v{APP_VERSION}
          </span>
        </div>

        <div className="mt-6 grid gap-x-6 gap-y-3 border-t border-black/10 pt-6 text-xs sm:grid-cols-2">
          <KvRow label="版本号" value={"v" + APP_VERSION} />
          <KvRow label="运行环境" value="Windows · 本地离线" />
          <KvRow label="界面组件" value="leibox Liquid Glass" />
          <KvRow label="技术栈" value="Python · React 19 · Tailwind v4" />
        </div>

        <div className="mt-6 rounded-2xl bg-white/55 px-4 py-4">
          <div className="text-[13px] leading-5 font-semibold text-neutral-900">v{APP_VERSION} 更新内容</div>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-5 text-neutral-600">
            <li>视频抽帧 + 本地 Ollama 视觉 / OCR 识别，自动整理为结构化 Word 文档。</li>
            <li>「参数设置」「参数说明」独立页面，Ollama 服务地址自动检测。</li>
            <li>参数自动记住并可保存多套命名配置；设置页提供版本说明、主题色与深色模式切换。</li>
          </ul>
        </div>
      </GlassCard>

      {/* 主题色切换 */}
      <GlassCard className="rounded-[26px] p-6">
        <h2 className="text-base leading-6 font-bold text-neutral-900">主题色切换</h2>
        <p className="mt-1 text-xs leading-5 text-neutral-500">
          选择浅色 / 深色外观与界面强调色，用于主要按钮、步骤序号与背景光晕；立即生效并在本机记住。
        </p>

        <div className="mt-6 flex flex-col gap-5">
          <div className="flex flex-col gap-2">
            <span className="px-1 text-xs leading-5 font-semibold text-neutral-700">外观模式</span>
            <GlassTabs<ThemeMode>
              aria-label="外观模式"
              value={mode}
              onValueChange={onModeChange}
              options={MODE_OPTIONS}
              className="w-fit"
            />
          </div>

          <div className="flex flex-col gap-2">
            <span className="px-1 text-xs leading-5 font-semibold text-neutral-700">主题色</span>
            <GlassTabs<ThemeColorKey>
              aria-label="主题色"
              value={theme}
              onValueChange={onThemeChange}
              options={THEME_COLORS.map((t) => ({
                value: t.key,
                label: (
                  <span className="inline-flex items-center gap-2">
                    <span className="size-2.5 shrink-0 rounded-full" style={{ background: t.accent }} />
                    {t.label}
                  </span>
                ),
              }))}
              className="w-fit"
            />
          </div>
        </div>

        <div className="mt-6 flex items-center gap-3 rounded-2xl bg-white/55 px-4 py-3">
          <span className="size-5 shrink-0 rounded-full shadow-sm" style={{ background: current.accent }} />
          <div className="min-w-0 flex-1">
            <div className="text-[13px] leading-5 font-semibold text-neutral-900">
              当前：{mode === "dark" ? "深色模式" : "浅色模式"} · {current.label}
            </div>
            <div className="text-xs leading-5 text-neutral-500">{current.desc}</div>
          </div>
        </div>
      </GlassCard>
    </div>
  );
}
