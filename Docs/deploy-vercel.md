# Deploy on Vercel

This project uses a **split deployment**:

| Part | Host | What runs there |
|---|---|---|
| UI + `/api/*` entrypoint | **Vercel** | `Public/` static files and `api/proxy.js` |
| Python backend | **Render** | FastAPI, ChromaDB, MiniLM, Groq client |

Vercel serves the browser UI and proxies the four public API routes to Render.
The browser only talks to the Vercel domain, so there is no CORS configuration
and no API key in the frontend.

## Why not the whole backend on Vercel?

- `sentence-transformers` + `torch` alone exceed the standard Python function
  bundle limit (this checkout's `site-packages` is about 1.3 GB).
- ChromaDB needs a writable directory; Vercel functions have a read-only
  filesystem apart from ephemeral `/tmp`.
- Ingestion fetches five Groww pages and downloads MiniLM; doing that on every
  cold start is slow and fragile.

The Node proxy is a few kilobytes and keeps the Python stack on a host that
supports it.

## 1. Rotate the Groq key

The key pasted into chat should be treated as public. Create a fresh key at
<https://console.groq.com/keys> and use it only in the Render dashboard.

## 2. Deploy the backend on Render

### Option A — Blueprint (recommended)

1. Render Dashboard → **New → Blueprint**.
2. Select `Manaspinglikar/Milestone_3_Manas_Pinglikar`.
3. Render reads `render.yaml` and asks for `GROK_API_KEY`. Paste the new key.
4. Apply. The first build runs `pip install -r requirements.txt` and
   `python -m backend.ingest --all` (network access required for Groww and the
   MiniLM model).
5. Wait for the health check to pass, then copy the service URL:
   `https://<service-name>.onrender.com`.

### Option B — Manual web service

Create a **Web Service** from the same repository with:

| Setting | Value |
|---|---|
| Language / Runtime | Python 3 |
| Build Command | `pip install --upgrade pip && pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements.txt && python -m backend.ingest --all` |
| Start Command | `uvicorn backend.app:app --host 0.0.0.0 --port $PORT` |
| Health Check Path | `/api/health` |

Environment variables:

```
GROK_API_KEY=<new key>
GROK_BASE_URL=https://api.groq.com/openai/v1
LLM_MODEL=qwen/qwen3.8-27b
RATE_LIMIT_PER_MINUTE=30
TRUST_FORWARDED_FOR=true
PYTHON_VERSION=3.12.10
```

Verify before touching Vercel:

```powershell
Invoke-RestMethod https://<service-name>.onrender.com/api/health
# {"status":"ok","corpus_size":5,"chunks":46}
```

Free-tier notes:

- The blueprint installs CPU-only torch from
  `https://download.pytorch.org/whl/cpu`. The default Linux wheel pulls
  multi-GB CUDA packages, which is wasteful and can fail on a free build.
- The service sleeps after 15 minutes without traffic. The first request after
  sleep takes about a minute (Render's documented spin-up plus MiniLM loading).
- 512 MB RAM is borderline with torch. If the service restarts with an OOM,
  move it to the 2 GB plan; nothing else has to change.
- Build-time files (the Chroma index) are part of the deploy image. Runtime
  writes are ephemeral, so do not run ingestion on every request.
- The workspace gets 750 free instance hours per month. A single always-awake
  free service can use most of that; spun-down time does not count.

## 3. Deploy the UI and proxy on Vercel

1. Vercel Dashboard → **Add New → Project** → import the same repository.
2. Configure the project:

| Setting | Value |
|---|---|
| Project Name | anything, e.g. `milestone-3-manas-pinglikar` |
| Framework Preset | **Other** |
| Root Directory | **`./`** (the repository root) |
| Build Command | *(leave empty)* |
| Output Directory | *(leave empty; `vercel.json` sets `Public`)* |
| Install Command | *(leave empty)* |

3. Add an environment variable:

```
BACKEND_URL = https://<service-name>.onrender.com
```

No trailing slash. Add it to Production, Preview and Development.

4. Deploy. `vercel.json` does the rest:
   - `outputDirectory: "Public"` serves the UI at `/`.
   - `api/proxy.js` handles `/api/ask`, `/api/examples`, `/api/schemes` and
     `/api/health`.
   - `/api/*` responses are marked `Cache-Control: no-store`.

Do **not** add `GROK_API_KEY` to Vercel. The key stays on Render.

`pyproject.toml` still contains the original `[tool.vercel]` FastAPI entrypoint
for reference, but `.vercelignore` excludes it. Do not remove that ignore rule:
if Vercel sees the Python entrypoint it may try to build the torch/ChromaDB
backend inside a function instead of using `api/proxy.js`.

Vercel Hobby notes:

- Hobby is for personal, non-commercial projects. Use Pro for commercial work.
- Hobby cannot import repositories owned by a GitHub organization. If yours is
  under an org, move/fork it to your personal account (this repo is personal).
- The proxy function is capped at 120 seconds (`maxDuration` in
  `vercel.json`), which is enough for Render's ~1 minute cold start plus the LLM
  call. A Render instance that takes longer than that returns a proxy error.
- Runtime logs are retained for only 1 hour on Hobby; check them right after a
  failed request.
- Changing `BACKEND_URL` requires a redeploy of the Vercel project.

## 4. Verify the deployment

Open `https://<project>.vercel.app/` and check:

1. `https://<project>.vercel.app/api/health` → `{"status":"ok","corpus_size":5,"chunks":46}`.
2. Ask *"What is the ELSS lock-in period?"* → one factual card, one Groww
   citation, `Last updated from sources:`.
3. Ask *"Should I buy the ELSS fund?"* → refusal card with the educational link.
4. Ask *"My PAN is ABCDE1234F..."* → privacy notice; no PAN in the response.

If the first request is slow, wait for Render's cold start and retry.

## Local development

Nothing changes:

```powershell
uvicorn backend.app:app --reload --port 8000
```

FastAPI still serves `Public/` on the same origin. The Vercel proxy is only
used when the UI is deployed separately.

## How the rate limit sees visitors

`api/proxy.js` forwards the browser's `X-Forwarded-For` header, and Render runs
with `TRUST_FORWARDED_FOR=true`, so the 30/minute limiter keys on the visitor
address instead of Vercel's egress IP. Leave `TRUST_FORWARDED_FOR=false` when
the backend is reachable directly, otherwise a client can spoof the header.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `/api/health` returns `503 Answer service is not configured` | `BACKEND_URL` is missing in Vercel. Add it and redeploy. |
| `/api/*` returns `502 Answer service is unavailable` | Render is down, sleeping, or the URL is wrong. Open the Render URL directly. |
| Vercel build mentions Python, torch or a 500 MB limit | `backend/`, `requirements.txt` or `.vercelignore` changed. Vercel must upload only `Public/`, `api/` and `vercel.json`. |
| Render build fails during ingest | Groww markup changed or the build has no network. Re-run `python -m backend.ingest --all` locally and check the loader tests. |
| Factual question shows "Answer service unavailable" | `GROK_API_KEY` is missing/invalid or `qwen/qwen3.8-27b` is unavailable on the Groq account. See ADR-002 for fallbacks. |
| Several questions work, then every answer returns 503 | Groq's free tier caps the model at about 7,000 input tokens/minute. Wait a minute, space the questions out, or upgrade. The generator already waits for `Retry-After` before its single retry. |
| First question times out | Render free-tier cold start. Retry, keep the service warm, or use a paid instance. |

## Refreshing the corpus

After a Groww page changes, rebuild on Render with a new deploy (the build
command runs `python -m backend.ingest --all`), or run locally:

```powershell
python -m backend.ingest --all --rebuild
```

To point Vercel at a different backend, update `BACKEND_URL` and redeploy.
