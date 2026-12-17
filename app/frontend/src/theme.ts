/* 主题色定义：通过 html[data-theme] 切换强调色与背景光晕，保存在 localStorage */

export type ThemeColorKey = "blue" | "violet" | "emerald" | "amber";

export type ThemeColorDef = {
  key: ThemeColorKey;
  label: string;
  accent: string;
  desc: string;
};

export const THEME_COLORS: ThemeColorDef[] = [
  { key: "blue", label: "海天蓝", accent: "#2563eb", desc: "默认主题色，清爽通透的蓝白玻璃质感。" },
  { key: "violet", label: "罗兰紫", accent: "#7c3aed", desc: "偏冷的紫色强调，适合夜间或长时间编辑。" },
  { key: "emerald", label: "青翠绿", accent: "#059669", desc: "柔和的绿色强调，阅读与整理时更护眼。" },
  { key: "amber", label: "琥珀橙", accent: "#d97706", desc: "温暖的橙色强调，为工作台增加一点暖意。" },
];

export const DEFAULT_THEME: ThemeColorKey = "blue";

export type ThemeMode = "light" | "dark";

export function loadMode(): ThemeMode {
  try {
    return localStorage.getItem("v2d_mode") === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function saveMode(mode: ThemeMode) {
  try {
    localStorage.setItem("v2d_mode", mode);
  } catch {
    /* ignore */
  }
}

export function loadTheme(): ThemeColorKey {
  try {
    const saved = localStorage.getItem("v2d_theme");
    if (saved && THEME_COLORS.some((t) => t.key === saved)) return saved as ThemeColorKey;
  } catch {
    /* ignore */
  }
  return DEFAULT_THEME;
}

export function saveTheme(key: ThemeColorKey) {
  try {
    localStorage.setItem("v2d_theme", key);
  } catch {
    /* ignore */
  }
}

export function themeDef(key: ThemeColorKey): ThemeColorDef {
  return THEME_COLORS.find((t) => t.key === key) || THEME_COLORS[0];
}
