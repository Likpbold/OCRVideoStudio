import { useState, type Ref } from "react";
import { HugeiconsIcon } from "@hugeicons/react";
import { Alert02Icon, Copy01Icon, Tick02Icon } from "@hugeicons/core-free-icons";

import { GlassButton } from "./leibox/components/liquid-glass/glass-button";
import { toast } from "./leibox/components/liquid-glass/glass-toast";

export type FailureInfo = {
  reason: string;
  suggestion?: string;
  detail?: string;
};

/** 复制文本到剪贴板：优先 Clipboard API，失败时回退到隐藏 textarea + execCommand */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* 回退到 execCommand */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.opacity = "0";
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

export function failureToText(f: FailureInfo): string {
  const lines = ["【失败原因】", f.reason || "操作未成功完成"];
  if (f.suggestion) lines.push("", "【处理建议】", f.suggestion);
  const detail = String(f.detail || "").trim();
  if (detail) lines.push("", "【详细报错】", detail);
  return lines.join("\n");
}

type Props = {
  failure: FailureInfo;
  title?: string;
  className?: string;
  cardRef?: Ref<HTMLDivElement>;
};

export default function FailureNotice({ failure, title = "操作失败", className = "", cardRef }: Props) {
  const [copied, setCopied] = useState(false);
  const [showDetail, setShowDetail] = useState(false);
  const detail = String(failure.detail || "").trim();

  async function handleCopy() {
    const ok = await copyText(failureToText(failure));
    if (ok) {
      setCopied(true);
      toast.success("已复制失败信息", { description: "失败原因与报错详情已复制到剪贴板" });
      window.setTimeout(() => setCopied(false), 1600);
    } else {
      toast.error("复制失败", { description: "请点击「详细报错」后手动选择文本复制" });
      setShowDetail(true);
    }
  }

  return (
    <div
      ref={cardRef}
      role="alert"
      className={
        "rounded-[22px] border border-rose-500/25 bg-rose-50/70 p-4 dark:bg-rose-950/25 " + className
      }
    >
      <div className="flex flex-wrap items-start gap-3">
        <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full bg-rose-500/15 text-rose-600 dark:text-rose-300">
          <HugeiconsIcon icon={Alert02Icon} className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="text-xs leading-5 font-semibold text-rose-600 dark:text-rose-300">{title}</div>
          <div className="mt-0.5 text-sm leading-6 font-bold break-words text-neutral-900">{failure.reason}</div>
          {failure.suggestion ? (
            <p className="mt-1 text-[13px] leading-5 break-words text-neutral-600">
              <span className="font-semibold text-neutral-700">建议：</span>
              {failure.suggestion}
            </p>
          ) : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <GlassButton
            size="sm"
            material="tinted"
            className="shrink-0 bg-rose-600 text-white"
            pull={false}
            icon={<HugeiconsIcon icon={copied ? Tick02Icon : Copy01Icon} className="size-3.5" />}
            iconPosition="start"
            onClick={() => {
              void handleCopy();
            }}
          >
            {copied ? "已复制" : "复制失败信息"}
          </GlassButton>
          {detail ? (
            <GlassButton size="sm" pull={false} className="shrink-0" onClick={() => setShowDetail((v) => !v)}>
              {showDetail ? "收起详细报错" : "查看详细报错"}
            </GlassButton>
          ) : null}
        </div>
      </div>
      {showDetail && detail ? (
        <pre className="mt-3 max-h-48 overflow-auto rounded-2xl bg-black/[0.05] p-3 font-mono text-xs leading-[1.7] break-words whitespace-pre-wrap select-text text-neutral-600">
          {detail}
        </pre>
      ) : null}
    </div>
  );
}
