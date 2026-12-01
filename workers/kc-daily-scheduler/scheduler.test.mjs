import assert from "node:assert/strict";
import { test } from "node:test";
import { checkDailyDelivery } from "./scheduler.mjs";

const morning = Date.parse("2026-12-02T07:27:00+08:00");

function github({ published, run, unknownListing = false }) {
  const calls = [];
  const request = async (path, options) => {
    calls.push({ path, options });
    if (path.includes("/contents/")) {
      assert.match(path, /\/2026-12-02\?ref=main$/);
      if (published === undefined) return new Response(null, { status: 404 });
      if (published === 503) return new Response(null, { status: 503 });
      const files = Array.from({ length: published }, (_, i) => ({ name: `kc-${i}.mp4`, type: "file" }));
      return Response.json([...files, { name: "report.json", type: "file" }]);
    }
    if (path.includes("/runs?")) {
      assert.match(path, /branch=main&created=/);
      const runs = run ? [run] : [];
      return Response.json({ workflow_runs: runs, total_count: unknownListing ? 102 : runs.length });
    }
    assert.match(path, /\/dispatches$/);
    return Response.json({ workflow_run_id: 123 });
  };
  return { request, calls };
}

test("a full published batch skips the run lookup and dispatch", async () => {
  const { request, calls } = github({ published: 5 });
  assert.deepEqual(await checkDailyDelivery(request, morning, morning), {
    date: "2026-12-02", published: 5, status: "already_delivered",
  });
  assert.equal(calls.length, 1);
});

test("a missing folder triggers guarded compensation", async () => {
  const { request, calls } = github({});
  assert.deepEqual(await checkDailyDelivery(request, morning, morning), {
    date: "2026-12-02", published: 0, status: "dispatched", runId: 123,
  });
  assert.deepEqual(calls[2].options, {
    method: "POST", body: { ref: "main", inputs: { limit: "5", compensate_only: true } },
  });
});

test("a completed partial batch is eligible for compensation", async () => {
  const { request, calls } = github({ published: 3, run: { id: 12, status: "completed" } });
  assert.equal((await checkDailyDelivery(request, morning, morning)).status, "dispatched");
  assert.equal(calls.length, 3);
});

test("queued, in-progress and waiting runs prevent another dispatch", async () => {
  for (const status of ["queued", "in_progress", "waiting", "pending"]) {
    const { request, calls } = github({ published: 3, run: { id: 12, status } });
    assert.deepEqual(await checkDailyDelivery(request, morning, morning), {
      date: "2026-12-02", published: 3, status: "run_active", runId: 12,
    });
    assert.equal(calls.length, 2);
  }
});

test("a checkpoint arriving after its Beijing date does not dispatch", async () => {
  const { request, calls } = github({});
  assert.deepEqual(await checkDailyDelivery(request, morning, morning + 24 * 60 * 60 * 1000), {
    date: "2026-12-02", status: "expired",
  });
  assert.equal(calls.length, 0);
});

test("API failures and incomplete run listings stop before dispatch", async () => {
  const unavailable = github({ published: 503 });
  await assert.rejects(checkDailyDelivery(unavailable.request, morning, morning), /HTTP 503/);
  assert.equal(unavailable.calls.length, 1);
  const incomplete = github({ unknownListing: true });
  await assert.rejects(checkDailyDelivery(incomplete.request, morning, morning), /listing is incomplete/);
  assert.equal(incomplete.calls.length, 2);
});
