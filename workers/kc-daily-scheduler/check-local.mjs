import { spawnSync } from "node:child_process";
import { checkDailyDelivery } from "./scheduler.mjs";

function request(path, { method = "GET", body } = {}) {
  const args = [
    "api", "--hostname", "github.com", "--include", "--method", method,
    "--header", "X-GitHub-Api-Version: 2026-03-10", path,
  ];
  if (body !== undefined) {
    args.push("--input", "-");
  }
  const result = spawnSync(process.env.KC_GH_BIN || "gh", args, {
    encoding: "utf8",
    input: body === undefined ? undefined : JSON.stringify(body),
    env: { ...process.env, GH_PROMPT_DISABLED: "1", GH_PAGER: "cat" },
    timeout: 25_000,
  });
  const headers = /^HTTP\/\S+ (\d{3})[^\n]*\n[\s\S]*?\r?\n\r?\n/.exec(result.stdout ?? "");
  if (!headers) {
    throw new Error(`GitHub CLI request did not return HTTP status (${result.error?.code ?? result.status})`);
  }
  const status = Number(headers[1]);
  const payload = result.stdout.slice(headers[0].length).trim();
  return new Response(payload || null, { status });
}

const result = await checkDailyDelivery(request);
console.log(JSON.stringify(result));
