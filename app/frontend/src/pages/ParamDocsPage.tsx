import { PARAM_DOCS, type ParamDocCategory } from "../params";
import { GlassCard } from "../leibox/components/liquid-glass/glass-card";
import { GlassStep } from "../GlassStep";

const CATEGORIES: { name: ParamDocCategory; desc: string }[] = [
  { name: "基础与模型", desc: "决定输出格式、处理方式以及负责“看”和“写”的本地模型。" },
  { name: "抽帧与预算", desc: "控制抽多少帧、如何去重以及送进 OCR 与视觉模型的帧数上限。" },
  { name: "画面与上下文", desc: "影响画面清晰度、场景切换灵敏度与模型一次能接收的上下文长度。" },
  { name: "开关选项", desc: "高级行为开关，默认均为关闭，按需勾选。" },
];

const ORDER: ParamDocCategory[] = ["基础与模型", "抽帧与预算", "画面与上下文", "开关选项"];

function indexOf(name: string): number {
  return PARAM_DOCS.findIndex((d) => d.name === name) + 1;
}

export default function ParamDocsPage() {
  return (
    <div className="flex flex-col gap-6 pb-2">
      <GlassCard className="rounded-[26px] p-6">
        <h2 className="text-base leading-6 font-bold text-neutral-900">参数说明</h2>
        <p className="mt-2 text-sm leading-6 text-neutral-600">
          「参数设置」页所有参数的作用、取值范围与调节建议都整理在这里；
          想恢复初始设置，可在「参数设置」页点「重置参数」。
        </p>
      </GlassCard>

      {ORDER.map((cat) => {
        const meta = CATEGORIES.find((c) => c.name === cat);
        const items = PARAM_DOCS.filter((d) => d.category === cat);
        return (
          <GlassCard key={cat} className="rounded-[26px] p-6">
            <div className="flex items-center gap-3">
              <h3 className="text-base leading-6 font-bold text-neutral-900">{cat}</h3>
              <span className="text-xs text-neutral-400">{items.length} 项</span>
            </div>
            {meta?.desc ? <p className="mt-1 text-xs leading-5 text-neutral-500">{meta.desc}</p> : null}

            <div className="mt-4 flex flex-col gap-4">
              {items.map((d) => (
                <div key={d.name} className="flex gap-3">
                  <GlassStep label={String(indexOf(d.name))} className="mt-0.5" />
                  <div className="min-w-0 flex-1">
                    <div className="text-[13px] leading-5 font-semibold text-neutral-900">{d.name}</div>
                    <div className="mt-1 text-[12px] leading-5 text-neutral-600">{d.desc}</div>
                  </div>
                </div>
              ))}
            </div>
          </GlassCard>
        );
      })}
    </div>
  );
}
