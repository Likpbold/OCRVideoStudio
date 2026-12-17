import { GlassBadge } from "./leibox/components/liquid-glass/glass-badge";

/** 标题/列表左侧的玻璃圆形序号徽章（替代纯色圆圈） */
export function GlassStep({ label, className = "" }: { label: string; className?: string }) {
  return (
    <GlassBadge className={"v2d-step " + className} dotColor="#ffffff" animated={false}>
      {label}
    </GlassBadge>
  );
}

export default GlassStep;
