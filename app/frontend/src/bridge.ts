/* ============ 后端桥：pywebview js_api + 浏览器预览兜底 ============ */

export type AppConfig = {
  ollama_url: string;
  vlm_model: string;
  llm_model: string;
};

export const DEFAULT_CONFIG: AppConfig = {
  ollama_url: "http://localhost:11434",
  vlm_model: "qwen3-vl:8b",
  llm_model: "",
};

export type VideoInfo = { name: string; size: number; path: string | null };

const w = window as any;
export const hasBridge = () => Boolean(w.pywebview && w.pywebview.api);

export async function callApi<T = any>(name: string, ...args: any[]): Promise<T> {
  if (hasBridge()) return w.pywebview.api[name](...args);
  throw new Error(`bridge unavailable: ${name}`);
}

/* 浏览器预览兜底（开发时用）：配置存 localStorage，自检直接 fetch */
export const fallback = {
  load_config(): AppConfig {
    try {
      return { ...DEFAULT_CONFIG, ...JSON.parse(localStorage.getItem("v2d_cfg") || "{}") };
    } catch {
      return { ...DEFAULT_CONFIG };
    }
  },
  save_config(cfg: AppConfig) {
    localStorage.setItem("v2d_cfg", JSON.stringify(cfg));
    return { ok: true, path: "localStorage（浏览器预览模式）" };
  },
  async test_ollama(url: string): Promise<{ ok: boolean; models?: string[]; error?: string }> {
    try {
      const res = await fetch(String(url).replace(/\/+$/, "") + "/api/tags");
      const data = await res.json();
      return { ok: true, models: (data.models || []).map((m: any) => m.name) };
    } catch (e: any) {
      return { ok: false, error: String(e.message || e) };
    }
  },
};

export async function fetchConfig(): Promise<AppConfig> {
  try {
    return hasBridge() ? await callApi<AppConfig>("load_config") : fallback.load_config();
  } catch {
    return { ...DEFAULT_CONFIG };
  }
}

export async function saveConfig(cfg: AppConfig) {
  return hasBridge() ? callApi("save_config", cfg) : fallback.save_config(cfg);
}

export async function testOllama(url: string) {
  try {
    return hasBridge() ? await callApi("test_ollama", url) : await fallback.test_ollama(url);
  } catch (e: any) {
    return { ok: false, error: String(e.message || e) };
  }
}

export async function chooseVideo(): Promise<VideoInfo | null> {
  if (!hasBridge()) return null;
  return callApi<VideoInfo | null>("choose_video");
}

export async function openExternal(url: string) {
  if (hasBridge()) await callApi("open_external", url);
  else window.open(url, "_blank");
}