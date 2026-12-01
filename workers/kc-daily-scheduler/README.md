# KC entertainment daily scheduling

GitHub Actions has three scheduled starts at 07:17, 07:47, and 08:17 Beijing time.
The Cloudflare Worker is set to check at 07:27, 08:27, and 10:27 Beijing time.
Each check counts published MP4 files and looks for an active run.
When a batch is short, the Worker dispatches with `compensate_only` so the
workflow checks delivery again and reuses same-day files before rendering the gap.
The same check can run locally with `node workers/kc-daily-scheduler/check-local.mjs`
using an authenticated GitHub CLI.

Deploy the Worker with a private GitHub App installed on
`yt-feng/entertain_cut` with Actions read/write and Contents read permissions.
Set `GITHUB_APP_ID`, `GITHUB_INSTALLATION_ID`, and the PKCS#8
`GITHUB_APP_PRIVATE_KEY` as Worker secrets. GitHub's downloaded RSA key can be
converted with `openssl pkcs8 -topk8 -nocrypt -in <key-file>`.
Apply the Worker and its cron configuration with
`wrangler deploy --config workers/kc-daily-scheduler/wrangler.toml`.
Worker logs record each checkpoint's date, dispatch decision and available run ID.
