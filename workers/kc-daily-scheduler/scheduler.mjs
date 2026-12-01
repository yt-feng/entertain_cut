const owner = "yt-feng";
const repository = "entertain_cut";
const branch = "main";
const target = 5;
const workflow = `repos/${owner}/${repository}/actions/workflows/douyin-free-kc-daily.yml`;
const hour = 60 * 60 * 1000;

function beijingDate(time) {
  return new Date(time + 8 * hour).toISOString().slice(0, 10);
}

async function readJson(response, label) {
  if (!response.ok) {
    throw new Error(`GitHub ${label}: HTTP ${response.status}`);
  }
  return response.json();
}

export async function checkDailyDelivery(request, scheduledAt = Date.now(), now = Date.now()) {
  const date = beijingDate(scheduledAt);
  if (date !== beijingDate(now)) {
    return { date, status: "expired" };
  }

  const contentsPath = `repos/${owner}/${repository}/contents/outputs/kc_entertain/${date}`;
  const listing = await request(`${contentsPath}?ref=${branch}`);
  const files = listing.status === 404 ? [] : await readJson(listing, "daily output listing");
  if (!Array.isArray(files)) {
    throw new Error("GitHub daily output listing is invalid");
  }
  const published = files.filter(file => file.type === "file" && file.name.endsWith(".mp4")).length;
  if (published >= target) {
    return { date, status: "already_delivered", published };
  }

  const midnight = Date.parse(`${date}T00:00:00+08:00`);
  const query = new URLSearchParams({
    branch,
    created: `>=${new Date(midnight - 6 * hour).toISOString()}`,
    per_page: "100",
  });
  const response = await request(`${workflow}/runs?${query}`);
  const { workflow_runs: runs, total_count: total } = await readJson(response, "workflow run listing");
  if (!Array.isArray(runs) || !Number.isInteger(total) || total > runs.length) {
    throw new Error("GitHub workflow run listing is incomplete");
  }
  const active = runs.find(run => run.status !== "completed");
  if (active) {
    return { date, status: "run_active", published, runId: active.id };
  }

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

function base64url(bytes) {
  return btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

async function appJwt(env) {
  const { GITHUB_APP_ID: id, GITHUB_APP_PRIVATE_KEY: pem } = env;
  if (!id || !pem?.startsWith("-----BEGIN PRIVATE KEY-----")) {
    throw new Error("GitHub App ID and a PKCS#8 private key are required");
  }
  const der = atob(pem.replace(/-----[^-]+-----|\s/g, ""));
  const key = await crypto.subtle.importKey(
    "pkcs8", Uint8Array.from(der, char => char.charCodeAt(0)),
    { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["sign"],
  );
  const encoder = new TextEncoder();
  const now = Math.floor(Date.now() / 1000);
  const header = base64url(encoder.encode(JSON.stringify({ alg: "RS256", typ: "JWT" })));
  const claims = base64url(encoder.encode(JSON.stringify({ iat: now - 60, exp: now + 480, iss: id })));
  const unsigned = `${header}.${claims}`;
  const signature = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key, encoder.encode(unsigned));
  return `${unsigned}.${base64url(signature)}`;
}

function githubRequest(token) {
  return (path, { method = "GET", body } = {}) => fetch(`https://api.github.com/${path}`, {
    method,
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      "User-Agent": "kc-daily-scheduler",
      "X-GitHub-Api-Version": "2026-03-10",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error",
    signal: AbortSignal.timeout(20_000),
  });
}

export async function authenticateGithubApp(env) {
  const installation = env.GITHUB_INSTALLATION_ID;
  if (!/^\d+$/.test(installation ?? "")) {
    throw new Error("GitHub App installation ID is required");
  }
  const request = githubRequest(await appJwt(env));
  const response = await request(`app/installations/${installation}/access_tokens`, {
    method: "POST",
    body: { repositories: [repository], permissions: { actions: "write", contents: "read" } },
  });
  const { token } = await readJson(response, "installation token");
  if (typeof token !== "string" || !token) {
    throw new Error("GitHub App installation returned an empty token");
  }
  return githubRequest(token);
}

export default {
  async scheduled(event, env) {
    const result = await checkDailyDelivery(await authenticateGithubApp(env), event.scheduledTime);
    console.log(JSON.stringify(result));
  },
};
