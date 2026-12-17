/* 视频转换参数：预设、滑块定义、参数说明与输入校验（与旧版 video2doc_gui.py 对齐） */

export const VIDEO_EXTS = ['.mp4', '.mkv', '.avi', '.mov', '.flv', '.webm', '.m4v', '.ts', '.wmv'];

export type PresetName = 'quiz' | 'general';

export type ParamState = {
  template: 'quiz' | 'general';
  mode: 'auto' | 'vision' | 'ocr' | 'asr';
  vlm: string;
  llm: string;
  interval: number;
  dedup_dist: number;
  ocr_budget: number;
  budget: number;
  scene_th: number;
  width: number;
  num_ctx: number;
  scene_only: boolean;
  keep_frames: boolean;
  fresh: boolean;
};

export type SliderKey = 'interval' | 'dedup_dist' | 'ocr_budget' | 'budget' | 'scene_th' | 'width' | 'num_ctx';

export type SliderDef = {
  key: SliderKey;
  label: string;
  short: string;
  min: number;
  max: number;
  step: number;
  int: boolean;
  fmt: (v: number) => string;
};

export const SLIDERS: SliderDef[] = [
  {
    key: 'interval',
    label: '抽帧间隔（秒，0=自动）',
    short: '0 = 按视频时长与预算自动计算；题库/试卷类视频建议 2 秒。',
    min: 0,
    max: 10,
    step: 0.5,
    int: false,
    fmt: (v) => (Math.round(v * 10) % 10 === 0 ? String(Math.round(v)) : v.toFixed(1)),
  },
  {
    key: 'dedup_dist',
    label: '去重阈值',
    short: '0 = 只丢完全相同的帧（最保险）；越大去重越激进、帧越少。',
    min: 0,
    max: 10,
    step: 1,
    int: true,
    fmt: (v) => String(Math.round(v)),
  },
  {
    key: 'ocr_budget',
    label: 'OCR 抽帧预算',
    short: 'OCR 高密度通道最多处理多少帧；越大越全、也越慢。',
    min: 100,
    max: 2000,
    step: 50,
    int: true,
    fmt: (v) => String(Math.round(v)),
  },
  {
    key: 'budget',
    label: '视觉精选帧预算',
    short: '送入视觉模型的帧数上限；越大覆盖越全，越耗时、越吃显存。',
    min: 50,
    max: 600,
    step: 10,
    int: true,
    fmt: (v) => String(Math.round(v)),
  },
  {
    key: 'scene_th',
    label: '场景切换阈值',
    short: '0.01–0.60，越小越敏感、判定切换越容易、抽帧越多。',
    min: 0.01,
    max: 0.6,
    step: 0.01,
    int: false,
    fmt: (v) => v.toFixed(2),
  },
  {
    key: 'width',
    label: '帧宽度',
    short: '越小越省 token 与显存，小字更难看清；896 是折中值。',
    min: 640,
    max: 1280,
    step: 32,
    int: true,
    fmt: (v) => String(Math.round(v)),
  },
  {
    key: 'num_ctx',
    label: '模型上下文（num_ctx）',
    short: '越大一次可喂更多图片、更少截断，但更吃显存；8GB 显存推荐 12288。',
    min: 4096,
    max: 32768,
    step: 1024,
    int: true,
    fmt: (v) => String(Math.round(v)),
  },
];

export const PRESETS: Record<PresetName, Partial<ParamState>> = {
  quiz: {
    template: 'quiz',
    mode: 'auto',
    interval: 2,
    dedup_dist: 0,
    ocr_budget: 1200,
    budget: 240,
    scene_th: 0.25,
    width: 896,
    num_ctx: 12288,
    scene_only: false,
  },
  general: {
    template: 'general',
    mode: 'auto',
    interval: 0,
    dedup_dist: 2,
    ocr_budget: 600,
    budget: 240,
    scene_th: 0.25,
    width: 896,
    num_ctx: 12288,
    scene_only: false,
  },
};

export const PRESET_OPTIONS = [
  { value: 'quiz', label: '题库/试卷（推荐）' },
  { value: 'general', label: '普通长视频/课程' },
];

export const TEMPLATE_OPTIONS = [
  { value: 'quiz', label: 'quiz（题库/试卷）' },
  { value: 'general', label: 'general（通用文稿）' },
];

export const MODE_OPTIONS = [
  { value: 'auto', label: 'auto（自动判断）' },
  { value: 'vision', label: 'vision（视觉模型）' },
  { value: 'ocr', label: 'ocr（纯 OCR 快通道）' },
  { value: 'asr', label: 'asr（仅语音）' },
];

export const LLM_SAME = '同VLM';

export const DEFAULT_VLM = 'qwen3-vl:8b';

export type ParamDocCategory = '基础与模型' | '抽帧与预算' | '画面与上下文' | '开关选项';

export const PARAM_DOCS: { name: string; desc: string; category: ParamDocCategory }[] = [
  {
    name: '预设',
    category: '基础与模型',
    desc: '两组推荐参数组合。「题库/试卷（推荐）」= quiz 模板 + 抽帧间隔 2 秒 + 去重阈值 0 + OCR 预算 1200，适合试卷、题库、PPT 等画面变化较少的视频；「普通长视频/课程」= general 模板 + 自动抽帧间隔 + 去重阈值 2 + OCR 预算 600，适合网课、会议、讲座。切换预设会覆盖下方所有参数，覆盖后仍可手动微调。也可以把当前参数保存为下方「我的参数配置」中的自定义配置，命名并写明说明，随时应用或删除。',
  },
  {
    name: '输出模板（template）',
    category: '基础与模型',
    desc: 'quiz：面向题库/试卷整理，输出带题号、题目、选项的结构化文档；general：普通笔记/文稿格式，适合课程与会议。',
  },
  {
    name: '处理模式（mode）',
    category: '基础与模型',
    desc: 'auto：自动判断音轨与画面情况选择流水线（推荐）；vision：主要用视觉模型看图理解；ocr：纯 OCR 文字快通道，不调用视觉模型，速度快但理解较浅；asr：只用语音转写，不分析画面。',
  },
  {
    name: '视觉模型（VLM）',
    category: '基础与模型',
    desc: '负责“看”视频画面并识别画面中的文字，例如 qwen3-vl:8b。下拉列表来自本机已下载的 Ollama 模型；可在「参数设置」页的「本地 AI 服务」卡片里点击「开始环境自检」重新读取。',
  },
  {
    name: '成稿模型（LLM）',
    category: '基础与模型',
    desc: '负责把逐段笔记汇总润色成 Word 文稿；选「同 VLM」时由视觉模型兼任。8GB 显存无法同时加载两个模型，建议保持「同 VLM」。',
  },
  {
    name: '抽帧间隔（--interval）',
    category: '抽帧与预算',
    desc: '手动指定每隔多少秒抽一帧（0–10 秒）；0 表示不指定、按视频时长与预算自动计算。题库/试卷类视频用 2 秒更稳妥。',
  },
  {
    name: '去重阈值（--dedup-dist）',
    category: '抽帧与预算',
    desc: '相邻画面去重的汉明距离阈值（0–10）：0 = 只丢弃完全相同的帧（最保险，帧最多、最慢），数值越大去重越激进、帧越少。',
  },
  {
    name: 'OCR 抽帧预算（--ocr-budget）',
    category: '抽帧与预算',
    desc: 'OCR 高密度通道最多处理多少帧（100–2000）。OCR 比视觉模型便宜得多，可以多抽；越大内容越全，也越慢。',
  },
  {
    name: '视觉精选帧预算（--budget）',
    category: '抽帧与预算',
    desc: '送入视觉模型的帧数上限（50–600）；越大覆盖越全面，但耗时与显存占用更高。',
  },
  {
    name: '场景切换阈值（--scene-th）',
    category: '画面与上下文',
    desc: '场景检测灵敏度（0.01–0.60）：越小越敏感、判定场景切换越容易、抽帧越多；越大越不敏感。',
  },
  {
    name: '帧宽度（--width）',
    category: '画面与上下文',
    desc: '抽帧缩放后的画面宽度（640–1280，896 为折中）：越小越省 token 与显存，但画面中的小字更难看清。',
  },
  {
    name: '模型上下文（--num-ctx）',
    category: '画面与上下文',
    desc: '传给 Ollama 模型的上下文窗口大小（4096–32768 token）：越大一次可喂更多图片、更少截断，但更吃显存；12288 适合 8GB 显存。',
  },
  {
    name: '仅场景变化抽帧（--scene-only）',
    category: '开关选项',
    desc: '只在画面发生变化时抽帧，放弃定时抽帧。PPT、录屏等静态画面多的视频用它可大幅减少帧数与段数；画面变化少的教学视频若担心漏字可保持关闭。默认关闭。',
  },
  {
    name: '保留抽帧图（--keep-frames）',
    category: '开关选项',
    desc: '保留抽出的画面图片到工作目录，便于排查问题或复用断点缓存；不勾选时不保留（默认关闭），可节省磁盘空间。',
  },
  {
    name: '忽略缓存全量重跑（--fresh）',
    category: '开关选项',
    desc: '不读取断点缓存，从头重新处理整个视频；默认关闭，中断后重新运行可继续利用已有结果。',
  },
];

export function defaultParams(cfg?: { vlm_model?: string; llm_model?: string }): ParamState {
  return {
    template: 'quiz',
    mode: 'auto',
    vlm: (cfg?.vlm_model || '').trim() || DEFAULT_VLM,
    llm: (cfg?.llm_model || '').trim() || LLM_SAME,
    interval: 2,
    dedup_dist: 0,
    ocr_budget: 1200,
    budget: 240,
    scene_th: 0.25,
    width: 896,
    num_ctx: 12288,
    scene_only: false,
    keep_frames: false,
    fresh: false,
  };
}

/* ---------------- 参数持久化 / 用户自定义参数配置（localStorage） ---------------- */

const PARAMS_STORAGE_KEY = 'v2d_params_v1';
const CONFIG_STORAGE_KEY = 'v2d_param_configs_v1';

export type StoredParamState = { preset: PresetName; params: ParamState };

export type SavedParamConfig = {
  id: string;
  name: string;
  desc: string;
  preset: PresetName;
  params: ParamState;
  updatedAt: number;
};

function hasStorage(): boolean {
  try {
    return typeof localStorage !== 'undefined';
  } catch {
    return false;
  }
}

/** 把任意来源的数据清洗成合法的 ParamState，缺失/非法字段回落到默认值 */
export function sanitizeParams(input: any, cfg?: { vlm_model?: string; llm_model?: string }): ParamState {
  const base = defaultParams(cfg);
  if (!input || typeof input !== 'object') return base;
  const out: ParamState = { ...base };
  out.template = input.template === 'general' ? 'general' : 'quiz';
  out.mode = ['auto', 'vision', 'ocr', 'asr'].includes(input.mode) ? input.mode : base.mode;
  if (typeof input.vlm === 'string' && input.vlm.trim()) out.vlm = input.vlm.trim();
  if (typeof input.llm === 'string' && input.llm.trim()) out.llm = input.llm.trim();
  for (const s of SLIDERS) {
    const n = Number(input[s.key]);
    if (Number.isFinite(n)) {
      const v = Math.max(s.min, Math.min(s.max, s.int ? Math.round(n) : Number(n.toFixed(2))));
      (out as any)[s.key] = v;
    }
  }
  out.scene_only = !!input.scene_only;
  out.keep_frames = !!input.keep_frames;
  out.fresh = !!input.fresh;
  return out;
}

export function loadStoredParamState(): StoredParamState | null {
  if (!hasStorage()) return null;
  try {
    const raw = JSON.parse(localStorage.getItem(PARAMS_STORAGE_KEY) || 'null');
    if (!raw || typeof raw !== 'object') return null;
    const preset: PresetName = raw.preset === 'general' ? 'general' : 'quiz';
    return { preset, params: sanitizeParams(raw.params) };
  } catch {
    return null;
  }
}

export function saveStoredParamState(preset: PresetName, params: ParamState) {
  if (!hasStorage()) return;
  try {
    localStorage.setItem(PARAMS_STORAGE_KEY, JSON.stringify({ preset, params }));
  } catch {
    /* ignore */
  }
}

export function loadSavedParamConfigs(): SavedParamConfig[] {
  if (!hasStorage()) return [];
  try {
    const raw = JSON.parse(localStorage.getItem(CONFIG_STORAGE_KEY) || 'null');
    if (!Array.isArray(raw)) return [];
    return raw
      .filter((item) => item && typeof item === 'object' && typeof item.name === 'string' && item.name.trim())
      .map((item, i) => ({
        id: typeof item.id === 'string' && item.id ? item.id : `cfg_${Date.now()}_${i}`,
        name: String(item.name).trim(),
        desc: typeof item.desc === 'string' ? item.desc.trim() : '',
        preset: item.preset === 'general' ? 'general' : 'quiz',
        params: sanitizeParams(item.params),
        updatedAt: Number(item.updatedAt) || Date.now(),
      }));
  } catch {
    return [];
  }
}

export function saveSavedParamConfigs(list: SavedParamConfig[]) {
  if (!hasStorage()) return;
  try {
    localStorage.setItem(CONFIG_STORAGE_KEY, JSON.stringify(list));
  } catch {
    /* ignore */
  }
}

export function isVideoPath(p: string): boolean {
  const s = String(p || '').toLowerCase();
  return VIDEO_EXTS.some((ext) => s.endsWith(ext));
}

export function baseName(p: string): string {
  const s = String(p || '');
  const i = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'));
  return i >= 0 ? s.slice(i + 1) : s;
}

export function defaultOut(path: string): string {
  const s = String(path || '');
  const dot = s.lastIndexOf('.');
  const slash = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'));
  const base = dot > slash + 1 ? s.slice(0, dot) : s;
  return base + '_整理.docx';
}

export function formatSize(n?: number | null): string {
  if (!n || !Number.isFinite(n) || n <= 0) return '';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return (v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(1)) + ' ' + units[i];
}
