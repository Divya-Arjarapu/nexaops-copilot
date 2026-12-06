# Setup guide: deploy NexaOps for ₹0 (everything in the browser)

Time needed: about 1.5–2 hours the first time. Do the steps in order.
Menu names on these websites change sometimes. If a button looks a little different, look for the closest match.

**What it costs**
- Hosting, database, monitoring, evals and Jira: free. Azure is free for 12 months; Grafana, LangSmith (Developer plan) and Jira (Free plan) stay free.
- OpenAI: pay-as-you-go. Add $5 once. That covers the whole project, including many eval runs.

---

## Step 1 — Put the code on GitHub

1. Go to github.com → **New repository** → name it `nexaops-copilot` → **Public** → **Create repository** (leave it empty: no README).
2. Upload the code, using either option:
   - **Easiest:** tell Claude the repository name. Claude can push the code for you.
   - **Or** install **GitHub Desktop** → File → Add local repository → choose the unzipped `nexaops-copilot` folder → Publish/Push.
   (Uploading by drag-and-drop on the website can skip the hidden `.github` folder, so avoid that.)
3. Open the **Actions** tab. Wait for "Backend — test and publish image" to show a green tick (about 5 minutes).
4. On your GitHub profile, open **Packages** → `nexaops-copilot-api` → **Package settings** → **Change visibility** → **Public**. (Azure needs to download this image.)

## Step 2 — OpenAI key (with a spending limit)

1. platform.openai.com → **Settings → Billing** → add $5 credit.
2. **Settings → Limits** → set a monthly budget of $5, so you can never be charged more.
3. **API keys** → **Create new secret key** → copy it into a private note.

## Step 3 — Azure free account and budget alert

1. azure.microsoft.com/free → create the free account (a card is needed for identity check).
2. In the portal, search **Cost Management** → **Budgets** → **Add** → amount ₹100 → alert at 50% → your email. You get an email before any surprise charge.
3. Add a phone reminder for **11 months from today**: "Azure free year ends. Delete or move NexaOps."

## Step 4 — Database: Azure Database for PostgreSQL

1. Portal → **Create a resource** → search **Azure Database for PostgreSQL Flexible Server** → **Create**.
2. Basics:
   - Resource group: **Create new** → `nexaops-rg`
   - Server name: `nexaops-db-<yourname>`
   - Region: **Central India** (or the nearest region that offers the free tier)
   - PostgreSQL version: **16**
   - Workload type: **Development**. Then **Configure server** → **Burstable, B1ms**, storage **32 GiB**. The page should say the free offer applies.
   - High availability: **off**
   - Authentication: **PostgreSQL authentication only**. Admin user: `nexaadmin`. Password: **letters and numbers only** (symbols break the connection link). Save it.
3. Networking: **Public access** → tick **"Allow public access from any Azure service within Azure to this server"**.
4. **Review + create** → **Create** (about 5–10 minutes).
5. When it is ready, open the server → **Settings → Server parameters** → search `azure.extensions` → tick **VECTOR** → **Save**.
6. Your connection link (used in Step 7):
   `postgresql://nexaadmin:YOURPASSWORD@nexaops-db-<yourname>.postgres.database.azure.com:5432/postgres?sslmode=require`

## Step 5 — LangSmith key

smith.langchain.com → sign up (Developer plan) → **Settings → API Keys → Create API Key** → copy it.
**Do not add a credit card.** Without a card it stops at the free limit instead of charging you.

## Step 6 — Grafana Cloud logs

1. grafana.com → sign up for the free plan → it creates a "stack" for you.
2. Go to grafana.com → **My Account** → your stack → **Loki** → **Details** (or "Send Logs").
3. Copy these 3 values:
   - **URL** (for example `https://logs-prod-XXX.grafana.net`). Add `/loki/api/v1/push` to the end.
   - **User** (a number)
   - **Password / API token**: click **Generate now**, give it the **logs:write** scope, and copy the token.

## Step 7 — Backend: Azure Container App

1. Portal → **Create a resource** → **Container App** → **Create**.
2. Basics: resource group `nexaops-rg`, name `nexaops-api`, region same as the database. Container Apps environment: **Create new** (Consumption only).
3. Container tab:
   - Untick **Use quickstart image**
   - Image source: **Docker Hub or other registries**, Image type: **Public**
   - Registry login server: `ghcr.io`
   - Image and tag: `<your-github-username>/nexaops-copilot-api:latest` (all lowercase)
   - CPU and memory: **0.5 CPU, 1 Gi**
   - Environment variables: add the list below
4. Ingress tab: **Enabled**, **Accepting traffic from anywhere**, Target port **8000**.
5. **Review + create** → **Create**.
6. After it is created, go to **Application → Scale** → Min replicas **0**, Max replicas **1** → Save. (0 = it sleeps when unused, so it stays inside the free allowance. The first visit after sleeping takes about 20–40 seconds.)
7. Open **Overview** → copy the **Application Url**. Visit `<that url>/api/health`. You should see `"status":"ok"`.

**Environment variables.** Better practice: put the keys under **Settings → Secrets** first, then choose "Reference a secret" for them.

| Name | Value |
|---|---|
| `DATABASE_URL` | the link from Step 4 |
| `LLM_PROVIDER` | `openai` |
| `OPENAI_API_KEY` | from Step 2 |
| `JWT_SECRET` | any long random text, 40+ characters |
| `ADMIN_USERNAME` | `admin` |
| `ADMIN_PASSWORD` | a strong password (only you use this) |
| `DEMO_USERNAME` | `recruiter` |
| `DEMO_PASSWORD` | a simple password you can share with recruiters |
| `LANGSMITH_TRACING` | `true` |
| `LANGSMITH_API_KEY` | from Step 5 |
| `LANGSMITH_PROJECT` | `nexaops-copilot` |
| `LOKI_URL` | from Step 6 (ending in `/loki/api/v1/push`) |
| `LOKI_USER` | from Step 6 |
| `LOKI_TOKEN` | from Step 6 |
| `CORS_ORIGINS` | `*` for now (you change this in Step 9) |

## Step 8 — Frontend: Azure Static Web App

1. Portal → **Create a resource** → **Static Web App** → **Create**.
2. Resource group `nexaops-rg`, name `nexaops-web`, Plan: **Free**.
3. Source: **GitHub** → sign in → choose your repository, branch `main`.
4. Build details: Build preset **React**. App location `/frontend`. Api location: empty. Output location `dist`.
5. **Review + create**. Azure adds a small workflow file to your GitHub repository and builds the site (about 3 minutes, visible in the **Actions** tab).
6. Open the Static Web App → **Overview** → copy its **URL**.

## Step 9 — Connect the two

1. On GitHub, open `frontend/public/config.json` → click the **pencil (edit)** icon → set:
   ```json
   { "apiUrl": "https://<your Container App Application Url>" }
   ```
   → **Commit changes**. The site redeploys automatically.
2. In Azure → Container App → **Settings → Environment variables** → set `CORS_ORIGINS` to your Static Web App URL (no slash at the end) → **Apply**.
3. Open the Static Web App URL → log in as `admin`.

## Step 10 — Load the policy documents

Download these public PDFs from **rbi.org.in** (search each title on the site), then upload them on the **Policy documents** page. Add the RBI page link as the "Source link" so citations open the original.

- Fair Practices Code for Lenders (Master Circular / Directions)
- Fair Lending Practice – Penal Charges in Loan Accounts (August 2023)
- Key Facts Statement (KFS) for Loans & Advances (April 2024)
- Responsible Lending Conduct – Release of Movable / Immovable Property Documents on Repayment (September 2023)
- Guidelines / Directions on Digital Lending
- Master Direction – Interest Rate on Advances
- Master Direction – Know Your Customer (KYC)

Text PDFs work. Scanned image PDFs show a "No text found" message, so skip those.

## Step 11 — Run the evaluations (your "before / after" proof)

1. **Evaluation** page → **Generate 50 questions** (about 1–2 minutes).
2. Click **Show questions** and **review them**. Delete any question that is unclear or has a wrong expected answer. This review is what makes your numbers trustworthy in interviews.
3. Run the presets **in order**: 1 → 2 → 3 → 4. **Keep the page open** while a run is going (each takes about 2–4 minutes).
4. Read the deltas (green ▲/▼ = better than baseline).
5. Tune if needed. The setting `MIN_RERANK_SCORE` (default `0.05`) decides when the copilot refuses before calling the AI:
   - Too many **wrong refusals** → lower it (for example `0.02`)
   - It **answers** questions it should refuse → raise it (for example `0.1`)
   Change it in Container App environment variables, then run preset 4 again. Each tuning run is one more "before / after" row for your story.
6. Click **Copy as Markdown table** → on GitHub, edit `README.md` → paste over the empty results table → commit.
7. In LangSmith → **Datasets & Experiments**, every run also appears as an experiment you can compare side by side. Screenshots of this are great for LinkedIn.

## Step 12 — Grafana dashboard

Grafana (your stack) → **Dashboards → New → Import** → upload `monitoring/grafana-dashboard.json` → choose your **Loki** data source (named like `grafanacloud-<name>-logs`) → **Import**.
Ask a few questions in the app, wait a minute, and the panels fill in.

## Step 13 (optional) — Jira tickets

1. atlassian.com → Jira → **Get it free** → create a site and a project with key `NEXA`.
2. id.atlassian.com → **Security → API tokens → Create**.
3. Add Container App environment variables: `JIRA_BASE_URL` (`https://<site>.atlassian.net`), `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_PROJECT_KEY` = `NEXA`.
4. In the chat, type "raise a ticket for the compliance team about penal charges", or click **Raise Jira ticket** under an answer.

## Step 14 (optional) — MCP server

1. Add environment variable `MCP_TOKEN` = a long random text.
2. Any MCP client can now connect to `https://<your api url>/mcp/` with header `Authorization: Bearer <MCP_TOKEN>`. Tools: `search_policies`, `ask_policy_copilot`, `create_jira_ticket`.

---

## Updating after code changes

GitHub builds a new image automatically on every change to `backend/`. To use it: Container App → **Application → Revisions and replicas** → **Create new revision** → **Create** (same settings). The frontend updates by itself.

## Safety checklist

- [ ] OpenAI monthly budget set to $5
- [ ] Azure budget alert set to ₹100
- [ ] No credit card in LangSmith
- [ ] Container App min replicas = 0
- [ ] Reminder set for the end of the Azure free year
- [ ] Demo user limit (`DEMO_DAILY_LIMIT`, default 40 questions a day) protects your OpenAI credit

## Troubleshooting

| Problem | Fix |
|---|---|
| Login says "Cannot reach the server" | The API is waking up. Wait 30 seconds and try again. Check `config.json` has the right URL. |
| Browser console shows a CORS error | `CORS_ORIGINS` must exactly match the Static Web App URL (https, no slash at the end). |
| `/api/health` fails, logs mention `vector` | Step 4.5: enable **VECTOR** in `azure.extensions`. |
| Container App cannot pull the image | Step 1.4: make the GitHub package **Public**. Use lowercase in the image name. |
| Logs mention "Embedding size … EMBED_DIM" | You changed the embedding model. Keep `EMBED_DIM=1536` for OpenAI. If you switch, use a new empty database. |
| An eval run shows "failed: Server restarted" | The app went to sleep during the run. Keep the Evaluation page open and run it again. |

Where to read errors: Container App → **Monitoring → Log stream**, or the Grafana "Recent logs" panel.
