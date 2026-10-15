# Digital 3D Heart Modelling — Live Demonstration Guide

This guide explains how to run and demonstrate the **Digital 3D Heart** platform with your 60-patient HVSMR dataset.

---

## 1. Quick One-Click Launch (Local)

Double-click `start_all.bat` in the project root:
- Starts the **FastAPI Backend** on `http://127.0.0.1:8000`
- Starts the **Vite Web Frontend** on `http://localhost:5173`

Or start them individually:
- **Backend**: Double click `start_backend.bat`
- **Frontend**: Double click `start_frontend.bat`
- **Public Tunnel**: Double click `start_tunnel.bat`

---

## 2. Using the Preloaded HVSMR Dataset

1. Open `http://localhost:5173` in your browser.
2. Select the **Preloaded HVSMR Dataset** tab.
3. Choose any patient from the dropdown (e.g., `PAT17`, `PAT0`, `PAT9`, `PAT15`, `PAT20`, `PAT35`).
4. Click **Analyze PAT17**.
5. The platform will:
   - Perform segmentation and volume extraction
   - Calculate cardiac metrics (volumes, wall dimensions, stroke volume, ejection fraction)
   - Perform reference cohort comparison & morphological abnormality screening
   - Screen for Ventricular & Atrial Septal Defects (VSD / ASD)
   - Generate and render interactive **3D STL heart anatomy** (8 cardiac structures: LV, RV, LA, RA, Aorta, Pulmonary Artery, SVC, IVC) with Three.js orbit controls, opacity sliders, and slice clipping.

---

## 3. Connecting the Deployed Vercel Website

Your deployed link `https://digital-3-d-heart-modelling.vercel.app` was originally hardcoded to an offline Render URL. We have created a secure public HTTPS tunnel that forwards requests directly to your local Python backend:

- **Active Public Tunnel URL**: `https://laundry-authority-phillips-ellis.trycloudflare.com`

### How to use your Vercel website with this backend right now:
1. Open this link directly:
   ```
   https://digital-3-d-heart-modelling.vercel.app/?api=https://laundry-authority-phillips-ellis.trycloudflare.com
   ```
   *(Once opened with `?api=...`, the frontend stores the backend address in `localStorage` so it persists on subsequent reloads.)*

2. Click on the **Backend Connection Badge** in the top-right corner anytime to verify connection status or switch between Localhost, Cloudflare Tunnel, or a custom backend URL.

3. To permanently update the Vercel deployment:
   Commit and push the latest repository changes to GitHub:
   ```bash
   git add .
   git commit -m "Add preloaded dataset support, dynamic backend URL, and Windows fixes"
   git push origin main
   ```
   Vercel will automatically redeploy the frontend with all the new features and dataset selector!
