/* 桌面桥接调用封装（pywebview js_api）与原生窗口拖拽接口 */

const w = window as any;

export type ServiceInfo = {
  running: boolean;
  local: boolean;
  url: string;
  exe: string;
};

export type SelfCheckState = {
  state: 'idle' | 'checking' | 'ok' | 'err';
  message?: string;
  count?: number;
};

export function bridgeReady(): boolean {
  return Boolean(w.pywebview && w.pywebview.api);
}

/** 等待 pywebview 注入 window.pywebview.api（桌面端启动时注入稍晚于页面脚本） */
export function waitForBridge(timeoutMs = 8000): Promise<boolean> {
  if (bridgeReady()) return Promise.resolve(true);
  return new Promise((resolve) => {
    const start = Date.now();
    const timer = window.setInterval(() => {
      if (bridgeReady()) {
        window.clearInterval(timer);
        resolve(true);
      } else if (Date.now() - start >= timeoutMs) {
        window.clearInterval(timer);
        resolve(false);
      }
    }, 100);
  });
}

export async function apiCall<T = any>(name: string, ...args: any[]): Promise<T> {
  const api = w.pywebview && w.pywebview.api;
  if (!api || typeof api[name] !== 'function') {
    throw new Error('桌面桥接不可用：' + name);
  }
  return await api[name](...args);
}

/**
 * 请求后端把窗口交给 Windows 原生非客户区拖拽/缩放（kind: move / n / s / w / e / nw / ne / sw / se）。
 * 后端在 UI 线程 ReleaseCapture + SendMessageW(WM_NCLBUTTONDOWN)，之后完全由系统接管。
 */
export function nativeDrag(kind: string) {
  try {
    const api = w.pywebview && w.pywebview.api;
    if (api && typeof api.win_native_drag === 'function') {
      const p = api.win_native_drag(kind);
      if (p && typeof p.catch === 'function') p.catch(() => {});
    }
  } catch {
    /* ignore */
  }
}
