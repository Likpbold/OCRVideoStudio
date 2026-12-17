// 构建：esbuild 打包 TSX → ../dist/app.js，tailwindcss CLI 生成 ../dist/app.css
import { build } from "esbuild";
import { spawnSync } from "node:child_process";
import { mkdirSync } from "node:fs";

mkdirSync("../dist", { recursive: true });

await build({
  entryPoints: ["src/main.tsx"],
  bundle: true,
  format: "esm",
  target: ["chrome110"],
  outfile: "../dist/app.js",
  minify: true,
  jsx: "automatic",
  define: { "process.env.NODE_ENV": '"production"' },
  logLevel: "info",
});

const tw = spawnSync(
  process.platform === "win32" ? "node_modules\\.bin\\tailwindcss.cmd" : "node_modules/.bin/tailwindcss",
  ["-i", "src/app.css", "-o", "../dist/app.css", "--minify"],
  { stdio: "inherit", shell: process.platform === "win32" },
);
if (tw.status !== 0) process.exit(tw.status ?? 1);