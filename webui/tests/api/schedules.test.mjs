import assert from "node:assert/strict";
import { test } from "node:test";
import { server } from "../helpers/vite.mjs";

test("the desktop checks the server identity before sending schedule data", async () => {
  const { schedules } = await server.ssrLoadModule("/src/api/schedules.ts");
  const originalWindow = globalThis.window, originalFetch = globalThis.fetch;
  const session = { protocol: 1, instance: "local", token: "short-token" };
  const requests = [];
  try {
    globalThis.window = { __TAURI_INTERNALS__: { invoke: async command => {
      assert.equal(command, "server_credentials");
      return session;
    } } };
    let identity = "other";
    globalThis.fetch = async (url, init) => {
      assert(!url.includes(session.token));
      if (url.endsWith("/desktop/identity")) {
        assert.equal(init.headers, undefined);
        return Response.json({ protocol: 1, instance: identity });
      }
      requests.push([url, init]);
      return Response.json({ status: "paused" });
    };
    await assert.rejects(schedules.update("p", { active: false }), /不匹配/);
    assert.equal(requests.length, 0);
    identity = session.instance;
    await schedules.update("p", { active: false });
    assert.equal(requests.length, 1);
    const [url, init] = requests[0];
    assert(url.endsWith("/api/v1/schedules/p"));
    assert.equal(init.method, "PUT");
    assert.equal(init.headers.get("Authorization"), "Bearer short-token");
    assert.deepEqual(JSON.parse(init.body), { active: false });
  } finally {
    globalThis.window = originalWindow;
    globalThis.fetch = originalFetch;
  }
});
