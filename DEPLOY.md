# Deploy Jarvis for free: GitHub + Neon + Vercel

You need three free accounts (all can sign up with your GitHub login):
**GitHub** (stores the code), **Neon** (permanent database), **Vercel** (hosts the app),
plus your **Groq API key** (console.groq.com/keys).

Why a database? Vercel has no permanent disk, so the SQLite file used on your laptop would lose
your tasks, expenses and notes. Neon is a free Postgres database. The app creates its own tables.

---

## Step 1: Put the code on GitHub

1. On github.com click **New repository**. Name it `jarvis-assistant`. Private is fine.
   Do not add a README or .gitignore (the project already has them).
2. In a terminal, inside the project folder:

```bash
git init
git add .
git status          # check that .env is NOT listed (it is ignored on purpose)
git commit -m "Jarvis assistant"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/jarvis-assistant.git
git push -u origin main
```

Never upload your `.env` file or paste API keys into the code. Keys go only into Vercel (Step 3).

## Step 2: Create the free database (Neon)

1. Sign up at neon.com and click **Create project**. Any name.
2. **Region: AWS US East (N. Virginia).** Vercel runs your app in Washington D.C. by default,
   so this keeps database calls fast.
3. Click **Connect**, keep **Connection pooling** switched on, and copy the connection string.
   It starts with `postgresql://`. Keep this tab open.

Neon's free database goes to sleep after 5 minutes without use. The first request after that is a
little slower while it wakes up. The app reconnects by itself.

## Step 3: Deploy on Vercel

1. Sign in at vercel.com with GitHub, then **Add New > Project** and import `jarvis-assistant`.
   Allow Vercel to see the repository if it asks.
2. Framework should show **FastAPI** (if it shows "Other", leave it). No build settings are needed.
3. Open **Environment Variables** and add:

| Name | Value |
|---|---|
| `GROQ_API_KEY` | your Groq key |
| `DATABASE_URL` | the Neon connection string from Step 2 |
| `APP_TZ` | `Asia/Karachi` |
| `DEFAULT_CITY` | your city, for example `Hyderabad` |

4. Click **Deploy** and wait one or two minutes.

## Step 4: Check that it works

1. Open `https://YOUR-PROJECT.vercel.app/api/health`. You should see
   `"storage":"postgres"` and `"key_set":true`.
2. Open `https://YOUR-PROJECT.vercel.app/` in **Chrome or Edge**, allow the microphone, press
   **Talk to Jarvis** and say: "Add a task to call the supplier tomorrow at 4".
3. Refresh the page. The task should still be there (the Storage row says **Permanent**).

To update later: change the code, then `git add . && git commit -m "update" && git push`.
Vercel redeploys automatically. If you change an environment variable, redeploy once
(Deployments tab > the latest one > Redeploy).

---

## If something goes wrong

| What you see | What to do |
|---|---|
| Health shows `"storage":"sqlite-temporary"` | `DATABASE_URL` is missing or misspelled. Add it in Vercel > Settings > Environment Variables, then redeploy. Data is temporary until this is fixed. |
| Health shows `"key_set":false` | `GROQ_API_KEY` is missing. Add it and redeploy. Basic things (greetings, weather, time) still work without it. |
| Errors or a blank page | Vercel > your project > **Logs**. The last error line says what failed. A typo in the database password is the usual cause. |
| Microphone does nothing | Use Chrome or Edge, open the https:// address, and allow the microphone in the address bar. |
| "Rate limit reached" | Groq's free tier is busy. Wait a minute. |
| Web search says it failed | Search engines sometimes block cloud servers. The other features are not affected. |
| First reply is slow | Cold start plus the sleeping database. The next replies are fast. |

## Good to know

- Anyone who has your link can use your Groq quota. Do not post the link publicly.
- Vercel's free plan is meant for personal, non-commercial projects, which fits a student project.
- Alternative host: a free Hugging Face Space (SDK: Docker) also works with this folder as it is.
  Add `GROQ_API_KEY` and, for permanent data, `DATABASE_URL` as Secrets.
