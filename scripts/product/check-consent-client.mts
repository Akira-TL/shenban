import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import type { ConsentPurpose } from "../../frontend/src/consents/contracts.ts";

import { isIdentityResponse } from "../../frontend/src/account/contracts.ts";
import type { IdentityResponse } from "../../frontend/src/account/contracts.ts";
import {
  listConsents,
  readConsentContext,
  readConsentPage,
} from "../../frontend/src/consents/api.ts";
import {
  isConsentPurpose,
  isIdentifier,
} from "../../frontend/src/consents/guards.ts";

const { values } = parseArgs({
  options: {
    "credential-file": { type: "string" },
    "child-id": { type: "string" },
    purpose: { type: "string", default: "model_improvement" },
  },
});

const credentialFile = values["credential-file"];
const childId = values["child-id"];
const purpose = values.purpose;
if (!credentialFile || !isIdentifier(childId) || !isConsentPurpose(purpose)) {
  throw new Error("请指定本机临时凭证文件、完整儿童标识及合法用途。");
}
const base = new URL(process.env.SHENBAN_API_BASE ?? "http://127.0.0.1:8765");
if (
  !["127.0.0.1", "localhost", "[::1]"].includes(base.hostname) ||
  !["http:", "https:"].includes(base.protocol) ||
  base.username ||
  base.password ||
  base.search ||
  base.hash ||
  base.pathname !== "/"
) {
  throw new Error("此检查只允许明确的本机回环服务，不向外部发送临时凭证。");
}

interface WireResult {
  readonly childId: string;
  readonly purpose: string;
  readonly currentRevision: number;
  readonly documentCount: number;
  readonly consentCount: number;
  readonly historyFirstPageSize: number;
  readonly historyHasMore: boolean;
  readonly historyNextPageSize: number | null;
}

async function check(
  credentialFile: string,
  childId: string,
  purpose: ConsentPurpose,
): Promise<void> {
  const actualFetch = globalThis.fetch;
  const credential = readFileSync(credentialFile, "utf8").trim();
  const login = await actualFetch(new URL("/api/v1/session/login", base), {
    method: "POST",
    headers: { "Content-Type": "application/json", Origin: base.origin },
    body: JSON.stringify({ credential }),
    redirect: "error",
  });
  const cookie = login.headers.get("Set-Cookie")?.split(";")[0];
  if (login.status !== 200 || !cookie)
    throw new Error("本机临时账号登录未成功。");
  let session: IdentityResponse | null = null;
  let result: WireResult | null = null;
  globalThis.fetch = async (input, init) => {
    const url = new URL(
      input instanceof Request ? input.url : String(input),
      base,
    );
    if (url.origin !== base.origin) throw new Error("请求超出本机服务范围。");
    const headers = new Headers(init?.headers);
    headers.set("Cookie", cookie);
    if (init?.method === "POST") headers.set("Origin", base.origin);
    return actualFetch(url, { ...init, headers });
  };
  try {
    const me = await actualFetch(new URL("/api/v1/me", base), {
      headers: { Cookie: cookie, Accept: "application/json" },
      signal: AbortSignal.timeout(15_000),
      redirect: "error",
    });
    const identity: unknown = await me.json();
    if (me.status !== 200 || !isIdentityResponse(identity)) {
      throw new Error("当前测试账号响应不满足实际身份契约。");
    }
    const active = identity;
    session = active;
    if (
      active.data.identityProvider !== "local_research" ||
      !active.data.roles.includes("guardian") ||
      !active.data.guardianChildIds.includes(childId)
    ) {
      throw new Error("此检查只使用本机监护测试账号及其已关联的虚构儿童。");
    }
    const context = await readConsentContext(childId, purpose);
    if (context.data.dataOrigin !== "synthetic")
      throw new Error("此检查不能读取真实儿童用途。");
    const consents = await listConsents(childId);
    const history = await readConsentPage(childId, {
      includeHistory: true,
      limit: 1,
    });
    const next = history.meta.hasMore
      ? await readConsentPage(childId, {
          includeHistory: true,
          limit: 1,
          cursor: history.meta.nextCursor,
        })
      : null;
    const samples = [...consents.data, ...history.data, ...(next?.data ?? [])];
    if (
      samples.some(
        (value) =>
          value.guardianId !== active.data.userId ||
          value.dataOrigin !== "synthetic",
      ) ||
      (next !== null &&
        next.data.some((value) =>
          history.data.some((first) => first.consentId === value.consentId),
        ))
    ) {
      throw new Error("分页记录重复或不属于当前虚构测试资料。");
    }
    result = {
      childId,
      purpose,
      currentRevision: context.data.currentRevision,
      documentCount: context.data.documents.length,
      consentCount: consents.data.length,
      historyFirstPageSize: history.data.length,
      historyHasMore: history.meta.hasMore,
      historyNextPageSize: next?.data.length ?? null,
    };
  } finally {
    globalThis.fetch = actualFetch;
    if (session) {
      const logout = await actualFetch(
        new URL("/api/v1/session/logout", base),
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Origin: base.origin,
            Cookie: cookie,
            "X-CSRF-Token": session.meta.csrfToken,
          },
          body: JSON.stringify({ sessionId: session.meta.sessionId }),
          redirect: "error",
        },
      );
      if (logout.status !== 204)
        throw new Error("测试会话未完成退出，请核对本机服务。");
    }
  }
  if (!result) throw new Error("用途客户端检查未完成。");
  process.stdout.write(JSON.stringify(result) + "\n");
}

await check(credentialFile, childId, purpose).catch((error: unknown) => {
  process.stderr.write(
    (error instanceof Error ? error.message : "用途客户端检查未完成。") + "\n",
  );
  process.exitCode = 1;
});
