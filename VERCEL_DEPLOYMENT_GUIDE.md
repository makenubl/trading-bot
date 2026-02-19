# 🚀 Vercel Dashboard Deployment Guide

## ✅ Prerequisites Completed

- ✅ v1.1.2 committed and pushed to Git
- ✅ Next.js dashboard ready in `dashboard-frontend/`
- ✅ All dependencies configured

---

## 📊 Dashboard Features

Your Next.js dashboard includes:
- 💰 Real-time capital and P&L tracking
- 📈 Open positions monitoring
- 🔄 Recent trades history
- 📱 Responsive design (mobile-friendly)
- ⚡ Auto-refresh every 5 seconds

---

## 🚀 Quick Deployment to Vercel

### Step 1: Install Vercel CLI

```bash
npm i -g vercel
```

### Step 2: Login to Vercel

```bash
vercel login
```

### Step 3: Deploy Dashboard

```bash
cd /Users/ubl/trading-bot/dashboard-frontend
vercel
```

**Follow the prompts:**
- Set up and deploy? `Y`
- Which scope? (Your account)
- Link to existing project? `N` (first time)
- Project name? `trading-bot-dashboard` (or your choice)
- Directory? `./` (current directory)
- Override settings? `N`

**Deployment will take ~1-2 minutes**

### Step 4: Get Your Dashboard URL

After deployment, Vercel will show:
```
✅ Deployed to production. Run `vercel --prod` to overwrite later.
🔗 Preview: https://trading-bot-dashboard-xyz.vercel.app
```

---

## 🔌 Connect Dashboard to Your Bot

Your dashboard needs to fetch data from your local bot. You have 2 options:

### Option A: ngrok Tunnel (Recommended for Remote Access)

**Why:** Access your dashboard from anywhere (phone, laptop, etc.)

1. **Install ngrok:**
   ```bash
   brew install ngrok/ngrok/ngrok
   # OR download from https://ngrok.com/download
   ```

2. **Start API Server (if not already running):**
   ```bash
   cd /Users/ubl/trading-bot
   python3 api_server.py
   ```

   This exposes bot data at: `http://localhost:5002`

3. **Start ngrok tunnel:**
   ```bash
   ngrok http 5002
   ```

4. **Copy the public URL:**
   ```
   Forwarding: https://abc123.ngrok-free.app -> http://localhost:5002
   ```

5. **Configure Dashboard:**
   - Open your Vercel dashboard: `https://trading-bot-dashboard-xyz.vercel.app`
   - Top-right corner: Paste your ngrok URL: `https://abc123.ngrok-free.app`
   - Click "Save"
   - Dashboard will now fetch live data! ✅

**Note:** Free ngrok URLs change when you restart. For permanent URLs, use ngrok Pro.

---

### Option B: Local Testing Only

**Why:** Testing on same computer as bot (no remote access)

1. **Start API Server:**
   ```bash
   cd /Users/ubl/trading-bot
   python3 api_server.py
   ```

2. **Test Dashboard Locally:**
   ```bash
   cd dashboard-frontend
   npm run dev
   ```

   Open: http://localhost:3000

3. **Configure API URL:**
   - Dashboard URL input: `http://localhost:5002`
   - Dashboard will fetch local data ✅

**Limitation:** Only works on your computer. Won't work on phone or remote devices.

---

## 📁 What Gets Deployed to Vercel

✅ **Deployed:**
- Next.js app (dashboard-frontend/)
- Static frontend files (HTML, CSS, JS)
- React components

❌ **NOT Deployed (stays local):**
- Trading bot (`main.py`)
- API server (`api_server.py`)
- Database (`trading_bot.db`)
- Risk state (`risk_state.json`)
- Your API keys (`.env`)

**Your bot stays on your Mac. Dashboard runs on Vercel and fetches data via API.**

---

## 🔄 Update Deployment

When you make changes to the dashboard:

```bash
cd /Users/ubl/trading-bot/dashboard-frontend
vercel --prod
```

---

## 📊 Architecture Diagram

```
┌─────────────────────────────────────────────────┐
│                 VERCEL CLOUD                    │
│  ┌───────────────────────────────────────────┐ │
│  │   Dashboard Frontend (Next.js)            │ │
│  │   https://trading-bot-dashboard.vercel.app│ │
│  └───────────────────────────────────────────┘ │
└──────────────────┬──────────────────────────────┘
                   │ HTTPS Requests
                   ▼
         ┌──────────────────────┐
         │   ngrok Tunnel       │
         │   (Public → Local)   │
         │ https://abc.ngrok.io │
         └──────────────────────┘
                   │ HTTP
                   ▼
┌──────────────────────────────────────────────────┐
│           YOUR MAC (Local Machine)               │
│  ┌────────────────────────────────────────────┐ │
│  │  API Server (Flask)                        │ │
│  │  Port 5002                                 │ │
│  │  GET /api/status                           │ │
│  └────────────────────────────────────────────┘ │
│                   │ Reads Files                  │
│                   ▼                              │
│  ┌────────────────────────────────────────────┐ │
│  │  Trading Bot (v1.1.2)                      │ │
│  │  - risk_state.json                         │ │
│  │  - trading_bot.db                          │ │
│  │  - logs/trading_bot.log                    │ │
│  └────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────┘
```

---

## 🛠️ Troubleshooting

### Dashboard shows "Failed to fetch data"

**Cause:** Dashboard can't reach your API server

**Solutions:**
1. ✅ Check API server is running: `curl http://localhost:5002/api/status`
2. ✅ Check ngrok is running: `curl https://your-ngrok-url.ngrok.io/api/status`
3. ✅ Verify API URL in dashboard matches your ngrok URL
4. ✅ Check for CORS errors (API server has CORS enabled by default)

---

### ngrok URL changes every restart

**Cause:** Free ngrok gives random URLs

**Solutions:**
- Option A: Get ngrok Pro ($8/month) for permanent URLs
- Option B: Just update dashboard URL when ngrok restarts

---

### Dashboard shows old data

**Cause:** Caching or stale API response

**Solutions:**
1. Hard refresh: `Cmd + Shift + R` (Mac) or `Ctrl + Shift + R` (Windows)
2. Check API server is returning fresh data: `curl http://localhost:5002/api/status`
3. Restart API server if needed

---

## 📱 Access Dashboard from Phone

1. ✅ Deploy dashboard to Vercel (public URL)
2. ✅ Start ngrok on your Mac (public API URL)
3. ✅ Configure dashboard with ngrok URL
4. ✅ Open Vercel URL on your phone: `https://trading-bot-dashboard.vercel.app`

**Your phone can now monitor your bot in real-time!** 📊📱

---

## 🔐 Security Notes

### Public Dashboard
Your Vercel dashboard URL is public. Anyone with the URL can view it.

**To secure:**
1. Keep URL private (don't share publicly)
2. Add authentication (requires code changes)
3. Use Vercel's password protection feature

### API Keys
- ✅ Your `.env` file (with API keys) stays LOCAL
- ✅ Never committed to git (.gitignore protects it)
- ✅ Not deployed to Vercel
- ✅ Safe on your Mac

### ngrok Tunnel
- ⚠️ Exposes your local API publicly
- ✅ But API only reads data (no write/trade operations)
- ✅ Recommended: Keep ngrok URL private

---

## 💡 Pro Tips

### Tip 1: Keep ngrok Running
```bash
# Run ngrok in background
nohup ngrok http 5002 > ngrok.log 2>&1 &
```

### Tip 2: Auto-start API Server
Add to your Mac's startup scripts:
```bash
cd /Users/ubl/trading-bot && python3 api_server.py &
```

### Tip 3: Monitor Multiple Bots
Run multiple API servers on different ports:
- Bot 1: Port 5002
- Bot 2: Port 5003
- Deploy 2 dashboards to Vercel

---

## ✅ Final Checklist

Before deployment:
- [ ] Bot is running (`ps aux | grep main.py`)
- [ ] API server ready (`python3 api_server.py`)
- [ ] Dashboard tested locally (`npm run dev`)
- [ ] Vercel CLI installed (`vercel --version`)
- [ ] Logged into Vercel (`vercel login`)

Ready to deploy:
- [ ] `cd dashboard-frontend && vercel`
- [ ] Start ngrok: `ngrok http 5002`
- [ ] Configure dashboard with ngrok URL
- [ ] Test live dashboard!

---

## 🎯 Summary

```bash
# Terminal 1: Bot (already running)
cd /Users/ubl/trading-bot
python3 main.py

# Terminal 2: API Server
cd /Users/ubl/trading-bot
python3 api_server.py

# Terminal 3: ngrok
ngrok http 5002

# Terminal 4: Deploy Dashboard (one-time)
cd /Users/ubl/trading-bot/dashboard-frontend
vercel

# Result:
✅ Bot running locally
✅ API server exposing data
✅ ngrok tunneling to public
✅ Dashboard deployed to Vercel
✅ Monitor from anywhere! 🌍
```

---

**🚀 Your dashboard will be live at: `https://trading-bot-dashboard-{random}.vercel.app`**

**📱 Access from any device, monitor your v1.1.2 bot in real-time!**
