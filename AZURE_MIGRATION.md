# Azure App Service Deployment

How to run this app on Azure App Service (Linux, Python 3.11), plus the scaling limits to know
about first. Provisioning happens in the Azure portal. Nothing in this repo creates Azure
resources, and there is no hand-written deploy workflow anymore: Azure's Deployment Center
generates one. See CLAUDE.md section 7 for why each step is the way it is.

## What's already done (code/config prep)

- [x] Output/cache storage goes through `src/storage.py`'s `AnalysisStorage` interface instead of
      scattered hardcoded paths - a future `AzureBlobStorage` class implementing the same methods
      (`paths_for`, `write_json`, `read_json`, `cache_get`, `cache_set`, ...) can replace it with
      no changes to `main.py`/`server.py`.
- [x] `Dockerfile` + `.dockerignore` - runs the existing Flask app in a container (not needed for
      the code-deploy path below; useful for testing locally exactly like production).
- [x] Removed the dead `openai` dependency/`OPENAI_API_KEY` (the AI Overview never called it -
      see CLAUDE.md section 1, finding 4) - one less secret to provision.
- [x] Single gunicorn worker everywhere (`Procfile`, `render.yaml`, `Dockerfile`, and the startup
      command below) - `analysis_status`/`active_analyses` in `server.py` are in-memory and
      process-local, so this constraint has to travel with the app wherever it runs.
- [x] Python version reconciled to 3.11 across `netlify.toml`/`render.yaml`/`runtime.txt`.

## Not yet solved - real blockers if you scale beyond one instance

These are documented, not fixed, because fixing them means picking and provisioning specific
Azure services:

1. **Local disk output.** `AnalysisStorage` still writes to local disk
   (`fantasy_analysis_output/leagues/<league_id>/<season>/...`). On Azure App Service this
   *works* on a single always-on instance, but is not guaranteed to survive a restart, a deploy
   swap, or scaling to >1 instance. Fix: implement an `AzureBlobStorage` class with the same
   method signatures as `AnalysisStorage` (Azure Blob Storage, one container, blobs keyed by
   `leagues/<league_id>/<season>/...` - same layout, different backend), and swap it in via a
   config flag/env var.
2. **In-memory analysis status/locks.** `server.py`'s `analysis_status`, `active_analyses`, and
   `src/storage.py`'s per-(league,season) locks are process-local Python dicts. Fine on one
   gunicorn worker/one instance; breaks (spurious 404s on `/api/status`, duplicate analysis runs)
   the moment there's more than one instance or worker. Fix: move this state to Azure Table
   Storage, Cosmos DB, or Azure Cache for Redis if you need horizontal scaling.
3. **Long-running background work in a request-handling process.** `/api/analyze` spawns a
   `threading.Thread` that runs the whole analysis pipeline in-process. On App Service (always-on
   instance) this is fine. On Azure Functions or anything that can scale to zero / recycle
   instances between requests, a thread started in one invocation won't survive to be polled by
   a later one. Fix: only move to Functions/Container Apps jobs if you also move to a real queue
   (Azure Queue Storage + a worker, or Durable Functions).

If you're deploying to a single always-on App Service instance (the path below), none of the
three above block you - they only matter once you scale out.

## App Service setup

1. **Create the Web App** (portal > Create a resource > Web App):
   - Publish: **Code**
   - Runtime stack: **Python 3.11**
   - Operating system: **Linux**
   - Pricing plan: **Basic B1 or higher**. Free (F1) can't use a custom domain, has no Always On,
     and caps CPU time per day - a bad fit for an app users wait on while an analysis runs.

   Do **not** use Azure Static Web Apps for this app. It serves static files plus Azure
   Functions; it can't run the Flask server or its background analysis thread.

2. **Startup command** (Settings > Configuration > General settings > Startup Command):
   ```
   gunicorn --bind=0.0.0.0 --timeout 120 --workers 1 --threads 8 server:app
   ```
   Required - App Service only auto-detects a Flask app in `app.py` or `application.py`, and it
   does not read `Procfile`. Keep `--bind=0.0.0.0` (gunicorn otherwise listens on localhost only)
   and keep `--workers 1` (see blocker #2 above).

3. **Always On** (same General settings page): turn it **on**, so the app isn't unloaded while
   idle and an in-progress analysis thread isn't killed.

4. **Connect GitHub** (Deployment > Deployment Center):
   - Source: **GitHub** > organization `MarchedGarlic`, repository `FantasyFootball`, branch
     `main`.
   - Authentication: leave the default (user-assigned identity / OpenID Connect) - no publish
     profile or secrets to copy by hand.
   - Save. Azure commits `.github/workflows/main_<app-name>.yml` to `main`, adds the login secrets
     it needs to the repo, and starts the first deploy. Every push to `main` deploys after that.
     Run `git pull` locally afterward so you have the generated file.
   - Leave that workflow as generated. It relies on Azure running `pip install` during the deploy
     (`SCM_DO_BUILD_DURING_DEPLOYMENT=true`, set automatically). A previous hand-written workflow
     pre-installed packages into `.python_packages/lib/site-packages` instead - that's the Azure
     Functions layout, and App Service's Python runtime doesn't import from it.

5. **Check it's live:** open the **Default domain** from the Web App's Overview page. New apps get
   a unique hostname (like `<app-name>-<random>.<region>-01.azurewebsites.net`), not
   `<app-name>.azurewebsites.net`, so copy it from the portal rather than guessing. If it errors,
   check Monitoring > Log stream and the GitHub Actions run.

6. **Custom domain** (Settings > Custom domains > Add custom domain):
   - Domain provider: **All other domain services**; TLS/SSL certificate: **App Service Managed
     Certificate** (free, auto-renewing).
   - The wizard shows the exact DNS records to add at your registrar:
     - Root domain (`example.com`): an **A** record `@` pointing to the app's IP address, plus a
       **TXT** record `asuid` with the Custom Domain Verification ID.
     - `www`: a **CNAME** record `www` pointing to the default domain from step 5, plus a **TXT**
       record `asuid.www` with the same verification ID.
   - The verification ID is per subscription, so an `asuid` record left over from an earlier app
     in the same subscription still works - just confirm its value matches what the wizard shows.

7. Application settings (Settings > Environment variables), if not already there:
   - `FLASK_ENV=production`
   - `PORT` - Azure sets this for you; don't hardcode it (server.py already reads it from env).

8. Restrict CORS (`server.py`'s `CORS(app)` is currently wide-open) to your actual frontend
   origin once you know it - either in `server.py` (`CORS(app, origins=[...])`) or via Azure
   Front Door/APIM if you put one in front of App Service.

9. Add auth/rate limiting in front of `/api/analyze` before exposing this publicly - it's an
   unauthenticated endpoint that triggers real outbound API calls and background work per
   request; Azure API Management or App Service Authentication (Easy Auth) are the standard ways
   to add this without changing application code.

## Data/secrets decisions

- **Storage**: local disk (single instance, simplest) vs. Azure Blob Storage (needed for
  multi-instance or if you want output to survive instance recycling). Pick before writing
  `AzureBlobStorage`.
- **`league_config.json`**: no longer tracked in git, but past commits still contain a real
  Sleeper username/league_id (scrubbing history was considered and declined - see CLAUDE.md
  section 7).
- **Secrets**: the app itself needs none right now (OpenAI was removed as dead weight). The deploy
  workflow's Azure login secrets are created by Deployment Center (step 4). If you ever add the
  pluggable LLM narration layer mentioned in CLAUDE.md section 8, that API key should go in
  Azure Key Vault (referenced from App Settings), not a plain App Setting.

## Testing before cutting over from Render/Netlify

1. `docker build -t fantasyfootball . && docker run -p 8000:8000 fantasyfootball`, then run
   through the full flow (pick a season/league, analyze, view results) against `localhost:8000`.
2. Confirm `/api/results` and `/results/<file>` work with `league_id`/`season` query params (the
   season-isolation fix - see CLAUDE.md section 3.2) before assuming parity with Render.
3. Only then point a real domain/DNS at the Azure App Service (step 6) and retire the Render
   service.
