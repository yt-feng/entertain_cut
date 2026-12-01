import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { checkDailyDelivery, compensationTitle } from "../kc_daily_recovery.mjs";

const morning = Date.parse("2026-12-02T07:17:00+08:00");
const options = { repository: "test/repo", branch: "main", now: morning };
const completedCompensation = {
  status: "completed",
  event: "workflow_dispatch",
  display_title: compensationTitle,
  created_at: "2026-12-01T23:16:00Z",
};

function github({ published, runs = [], incomplete = false }) {
  const calls = [];
  const request = async (path, init) => {
    calls.push({ path, init });
    if (path.includes("/contents/")) {
      assert.match(path, /^repos\/test\/repo\/contents\/outputs\/kc_entertain\/2026-12-02\?ref=main$/);
      if (published === undefined) return new Response(null, { status: 404 });
      if (published === 503) return new Response(null, { status: 503 });
      const clips = Array.from({ length: published }, (_, i) => ({ name: `kc-${i}.mp4`, type: "file" }));
      return Response.json([...clips, { name: "report.json", type: "file" }]);
    }
    if (path.includes("/runs?")) {
      assert.match(path, /branch=main&created=/);
      return Response.json({ workflow_runs: runs, total_count: incomplete ? 102 : runs.length });
    }
    assert.match(path, /\/dispatches$/);
    return Response.json({ workflow_run_id: 123 });
  };
  return { request, calls };
}

test("early checks wait until the Beijing delivery window", async () => {
  const { request, calls } = github({});
  const result = await checkDailyDelivery(request, { ...options, now: morning - 1 });
  assert.deepEqual(result, { date: "2026-12-02", status: "before_delivery_window" });
  assert.equal(calls.length, 0);
});

test("published delivery skips GitHub run listing and dispatch", async () => {
  const { request, calls } = github({ published: 5 });
  assert.deepEqual(await checkDailyDelivery(request, options), {
    date: "2026-12-02", published: 5, status: "already_delivered",
  });
  assert.equal(calls.length, 1);
});

test("a missing or partial batch queues guarded compensation", async () => {
  for (const published of [undefined, 3]) {
    const { request, calls } = github({ published, runs: [completedCompensation] });
    assert.deepEqual(await checkDailyDelivery(request, options), {
      date: "2026-12-02", published: published ?? 0, status: "dispatched", runId: 123,
    });
    assert.deepEqual(calls[2].init, {
      method: "POST", body: { ref: "main", inputs: { limit: "5", compensate_only: true } },
    });
  }
});

test("queued, running, waiting and pending runs prevent another start", async () => {
  for (const status of ["queued", "in_progress", "waiting", "pending"]) {
    const { request, calls } = github({ published: 3, runs: [{ id: 12, status }] });
    assert.deepEqual(await checkDailyDelivery(request, options), {
      date: "2026-12-02", published: 3, status: "run_active", runId: 12,
    });
    assert.equal(calls.length, 2);
  }
});

test("the recovery cap counts only today's guarded dispatches", async () => {
  const otherDay = { ...completedCompensation, created_at: "2026-12-01T15:59:59Z" };
  const regular = { ...completedCompensation, event: "schedule" };
  const { request, calls } = github({
    published: 3,
    runs: [otherDay, regular, completedCompensation, completedCompensation],
  });
  assert.deepEqual(await checkDailyDelivery(request, options), {
    date: "2026-12-02", published: 3, status: "daily_compensation_limit", attempts: 2,
  });
  assert.equal(calls.length, 2);
});

test("read failures and incomplete run listings stop before dispatch", async () => {
  const outage = github({ published: 503 });
  await assert.rejects(checkDailyDelivery(outage.request, options), /HTTP 503/);
  assert.equal(outage.calls.length, 1);
  const incomplete = github({ incomplete: true });
  await assert.rejects(checkDailyDelivery(incomplete.request, options), /listing is incomplete/);
  assert.equal(incomplete.calls.length, 2);
});

test("workflow run name matches the compensation identifier", () => {
  const workflow = readFileSync(new URL("../../.github/workflows/douyin-free-kc-daily.yml", import.meta.url), "utf8");
  assert.ok(workflow.includes(`inputs.compensate_only && '${compensationTitle}'`));
});
