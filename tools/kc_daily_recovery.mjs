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

export async function checkDailyDelivery(request, { repository, branch, now = Date.now() }) {
  const beijing = new Date(now + 8 * hour).toISOString();
  const date = beijing.slice(0, 10);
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
  const active = runs.find(run => run.status !== "completed");
  if (active) {
    return { date, status: "run_active", published, runId: active.id };
  }

  const attempts = runs.filter(run => run.event === "workflow_dispatch"
    && run.display_title === compensationTitle
    && Date.parse(run.created_at) >= midnight).length;
  if (attempts >= dailyCompensationLimit) {
    return { date, status: "daily_compensation_limit", published, attempts };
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
