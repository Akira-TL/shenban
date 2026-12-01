import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { fileURLToPath } from "node:url";
import { transformSync } from "rolldown/utils";

const root = new URL("../../../", import.meta.url).href;

registerHooks({
  load(url, context, next) {
    if (!url.startsWith(root) || !url.endsWith(".ts")) return next(url, context);
    const source = readFileSync(fileURLToPath(url), "utf8");
    const transformed = transformSync(fileURLToPath(url), source, { lang: "ts", target: "es2023" });
    if (transformed.errors.length) throw new Error("定向测试模块未能转换");
    return { format: "module", source: transformed.code, shortCircuit: true };
  },
});
