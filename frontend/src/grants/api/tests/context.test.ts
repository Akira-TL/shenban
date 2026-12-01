import assert from "node:assert/strict";
import { test } from "node:test";
import { GrantError, readGrantContext } from "../index.ts";
import { configured, contextReply, ids, response, target } from "./fixtures.ts";

test("省略机构选择时，政策解析出的机构与当前授权也必须一致", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({
      ...contextReply,
      data: {
        ...contextReply.data,
        currentGrant: {
          ...configured,
          orgId: ids.other,
          subject: { ...configured.subject, orgId: ids.other },
        },
      },
    }),
  );
  await assert.rejects(
    readGrantContext({ ...target, orgId: null }),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});
