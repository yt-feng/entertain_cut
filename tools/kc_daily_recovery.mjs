const hour = 60 * 60 * 1000;
const target = 5;
export const compensationTitle = "KC daily compensation";
const dailyCompensationLimit = 2;

async function readJson(response, label) {
  if (!response.ok) {
    throw new Error(`GitHub ${label}: HTTP ${response.status}`);
  }
  return response.json();
}

export async function checkDailyDelivery(request, { repository, branch, now = Date.now(), finishing }) {
  const beijing = new Date(now + 8 * hour).toISOString();
  const date = beijing.slice(0, 10);
  if (finishing && date !== finishing.date) {
    return { date, status: "delivery_date_changed" };
  }
  if (beijing.slice(11, 16) < "07:17") {
    return { date, status: "before_delivery_window" };
  }

  const contents = `repos/${repository}/contents/outputs/kc_entertain/${date}`;
  const listing = await request(`${contents}?ref=${encodeURIComponent(branch)}`);
  const files = listing.status === 404 ? [] : await readJson(listing, "daily output listing");
  if (!Array.isArray(files)) {
    throw new Error("GitHub daily output listing is invalid");
  }
  const published = files.filter(file => file.type === "file" && file.name.endsWith(".mp4")).length;
  if (published >= target) {
    return { date, status: "already_delivered", published };
  }

  const workflow = `repos/${repository}/actions/workflows/douyin-free-kc-daily.yml`;
  const midnight = Date.parse(`${date}T00:00:00+08:00`);
  const query = new URLSearchParams({
    branch,
    // Include a run from the previous date that could still be executing.
    created: `>=${new Date(midnight - 6 * hour).toISOString()}`,
    per_page: "100",
  });
  const { workflow_runs: runs, total_count: total } = await readJson(
    await request(`${workflow}/runs?${query}`), "workflow run listing",
  );
  if (!Array.isArray(runs) || !Number.isInteger(total) || total > runs.length) {
    throw new Error("GitHub workflow run listing is incomplete");
  }
  // The caller's production job has ended, but its overall workflow is still active
  // while running this reusable check. Every other queued or active run takes priority.
  if (finishing && !runs.some(run => run.id === finishing.runId)) {
    throw new Error("GitHub workflow run listing does not contain the finishing production run");
  }
  const active = runs.find(run => run.status !== "completed" && (!finishing || run.id !== finishing.runId));
  if (active) {
    return { date, status: "run_active", published, runId: active.id };
  }

  const compensations = runs.filter(run => run.event === "workflow_dispatch"
    && run.display_title === compensationTitle
    && Date.parse(run.created_at) >= midnight);
  const attempts = compensations.length;
  if (attempts >= dailyCompensationLimit) {
    return { date, status: "daily_compensation_limit", published, attempts };
  }
  // Keep the final slot for later if scheduled production and a recovery have both
  // just run. A lone first recovery can still follow up without waiting for cron.
  const justRan = run => (finishing && run.id === finishing.runId)
    || Date.parse(run.updated_at || run.created_at) >= now - 2 * hour;
  if (compensations.some(justRan) && runs.some(run =>
    run.event === "schedule" && Date.parse(run.created_at) >= midnight && justRan(run))) {
    return { date, status: "retry_cooldown", published, attempts };
  }

  // The delivery workflow serializes starts and rechecks the latest publication.
  const dispatch = await request(`${workflow}/dispatches`, {
    method: "POST",
    body: { ref: branch, inputs: { limit: String(target), compensate_only: true } },
  });
  if (!dispatch.ok) {
    throw new Error(`GitHub workflow dispatch: HTTP ${dispatch.status}`);
  }
  const details = dispatch.status === 200 ? await dispatch.json() : {};
  return { date, status: "dispatched", published, runId: details.workflow_run_id };
}

export function githubRequest(token) {
  if (!token) throw new Error("GitHub Actions token is required");
  return (path, { method = "GET", body } = {}) => fetch(`https://api.github.com/${path}`, {
    method,
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      "X-GitHub-Api-Version": "2026-03-10",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error",
    signal: AbortSignal.timeout(20_000),
  });
}
