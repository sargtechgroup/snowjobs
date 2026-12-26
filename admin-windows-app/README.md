# GroundWorkr Admin — Windows Desktop App

Standalone Windows desktop application for GroundWorkr office workers and administrators.

## Features Included
- **Worker Login:** Individual office workers sign in with their own encrypted email + password (accounts with `Owner / Admin` permission), or Master Admin Password.
- **Full Operations Suite:** Overview, Payments & Payouts, Users & Full Profile Inspector, Contractors + Rating/Dispute Admin Reviews + Rejection Comments, Jobs & Disputes + Full Job Profile + Complaint Discounts + Cancel Fee Override, Pricing & Surge + 15-min AI Auto-Surge, and Canada/USA Forecast Surge Map.
- **Always Up to Date:** Connects securely to your live Azure backend (`https://snowjobs-e0370c84-fyd6gwe4d7apaehq.westus3-01.azurewebsites.net`).

## Run on Windows
Double-click **`Start GroundWorkr Admin.bat`** or run:
```powershell
npm.cmd start
```

## Build Distributable Windows `.exe` for Workers
```powershell
npm.cmd run build:win
```
The installer (`GroundWorkr Admin Setup 1.0.0.exe`) and portable `.exe` will be created in `dist/`.
