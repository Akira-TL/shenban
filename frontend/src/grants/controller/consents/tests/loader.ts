import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { fileURLToPath } from "node:url";
import { transformSync } from "rolldown/utils";

const frontend = fileURLToPath(new URL("../../../../../", import.meta.url));

registerHooks({
  load(url, context, nextLoad) {
    if (!url.startsWith("file:") || !url.endsWith(".ts")) return nextLoad(url, context);
    const path = fileURLToPath(url);
    if (!path.startsWith(frontend)) return nextLoad(url, context);
    const transformed = transformSync(path, readFileSync(path, "utf8"));
    if (transformed.errors.length) throw new Error("用途同意测试模块无法转换。");
    return { format: "module", source: transformed.code, shortCircuit: true };
  },
});
