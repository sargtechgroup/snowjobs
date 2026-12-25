# YardHero – PRD

## Problem statement
Android + iOS app for snow shoveling, lawn cutting and yard maintenance gig work. Clients post jobs,
vetted independent contractors complete them with before/after photos, clients are billed in-app,
contractors keep a percentage. Estimates from sq ft, ice and other conditions.

## User choices
- Sign-in: Emergent-managed Google; login screen has "Continue as Client" / "Continue as Contractor";
  one account can do both and switch in Profile
- Payment: client saves a card (Stripe, test mode first); card is charged when a contractor accepts
- Split: 70% contractor / 30% app commission, shown to both sides
- Cashout: first cashout unlocks 7 days after first finished job, then each job unlocks after 24h
- Estimate: auto from size + conditions; contractor can adjust (client approves; difference charged/refunded)
- Prices: market-based default rates, editable by the owner
- Vetting: contractor applies (phone, experience, photo ID); owner approves
- Owner: first real person to sign in
- Sample data: labelled sample people/jobs, removable by owner
- Ratings: everyone starts at 5.0; client rates finished job; contractor can dispute; office decides
- Office dashboard: review all jobs, allocate open jobs to contractors (best rated first)

## Architecture
- Expo Router frontend (`/app/frontend`), FastAPI (`/app/backend/server.py`), MongoDB
- Photos/ID: Emergent object storage (`backend/storage.py`), served via `/api/files/{path}`
- Stripe: Checkout (setup mode) to save card, off-session PaymentIntent on accept, Refund on cancel,
  Transfer to connected account on cashout (needs Stripe Connect)
- Map: Leaflet + OpenStreetMap in WebView/iframe, addresses geocoded with Nominatim

## Implemented (Dec 2026)
All of the above. Screens: login, role, Post, Find (map + list, vetting form), Jobs, Earnings (commission,
cashout), Profile (switch role, card, rating), Job detail (photos, price change, rating, dispute),
Office dashboard (`/owner`: jobs+allocate, contractors, disputes, rates, sample data).

## Known blocker
- Real bank payouts need Stripe Connect enabled on the Stripe account. Until then cashouts are
  recorded as "requested".

## Backlog
- P1: Enable Stripe Connect and verify payouts end to end
- P2: Distance filter / contractor location, job chat, email receipts, client ratings by contractors

## Added (iteration 3)
- Nearby jobs: contractor location (expo-location, asked on tap) sorts Find by distance and shows miles per gig
- Job chat: `/chat/[id]`, client <-> assigned contractor, polled every 5s (`/api/jobs/{id}/messages`)
- Email receipt: sent to the client on completion via Emergent managed email (`backend/emailer.py`),
  with before/after photos served from `/api/receipts/{token}/{kind}`
- Bank payouts: code path ready (Connect account onboarding + transfers); blocked until the owner
  claims the Stripe sandbox and enables Connect in the Stripe dashboard

## Added (iteration 4)
- Chat alerts: unread count on job cards, job chat button and a red badge on the Jobs tab (15s poll)
- Book again: one tap on a finished job re-posts it at today's price, reserved 24h for the same contractor;
  "Repeat every week" auto-books the next visit each time one is completed (stop anytime)
- Contractors rate clients (hidden from clients); office dashboard "Clients" tab, lowest first
- Not done: automatic snowfall detection (no weather data); bank payouts still blocked on Stripe Connect

## Added (iteration 5)
- Snowfall auto-booking (Open-Meteo, checked every 3h, >= 2.5 cm/day after the last visit), owner can pause
  clients from posting, favourite contractors (new jobs offered to them first for 24h)
- RevenueCat "YardHero Plus" (see /app/memory/revenuecat.md): early gig access for contractors,
  weekly + snowfall auto-booking for clients; gating is client-side only
- Extra test user: test_session_other (approved contractor user_other, has a Test Store membership)

## Added (iteration 6)
- Plus plans: free first week (P1W trial) added in RevenueCat, prices unchanged ($9.99 / $79.99); price changes go through the agent
- Member stats on the paywall (`/api/plus/perks`), snow forecast banner for clients on Jobs (`/api/snow-forecast`, Open-Meteo, next 3 days)
- Bank payouts still blocked: Stripe Connect not enabled

## Added (iteration 7)
- Snow banner one-tap booking of the last snow contractor (`/api/snow-forecast` returns book_job_id; uses `/jobs/{id}/rebook`)
- Contractor leaderboard on Earnings (`/api/contractor/leaderboard`: jobs finished this month, then rating)
- Pending on user: Stripe Connect (payouts), new Plus prices

## Added (iteration 8)
- Storm surge: office sets a multiplier (x1.25-x2.5) for 6-48h on new snow jobs (`POST /api/owner/surge`), split 70/30, auto-expires
- Condition surcharges ("extras") editable by the office in Rates (`PUT /api/owner/pricing` conditions)
- Top contractor of last month badge (settings key `top_contractor`), shown to clients on job detail and to the winner in Earnings
- Plus prices confirmed unchanged ($9.99 / $79.99, first week free)

## Added (iteration 9)
- Automatic storm surge (`/api/owner/auto-surge`: trigger inches, multiplier, hours; checked every 3h with the snow loop, once a day max)
- Contractor surge banner on Find
- Client loyalty: 15% off the job after every 5th finished job, taken from the app's share (contractor keeps 70% of full price)

## Added (iteration 10)
- Discount carries over on approved price changes (client pays 85% of new price, contractor 70% of full)
- Client Profile: loyalty 5-step tracker (`/api/rewards`) and neighbour invites (`/api/referral/redeem`):
  inviter gets 15% off one job when an invited new client finishes their first job; one discount per job, loyalty first

## Added (iteration 11)
- Welcome discount: invited neighbour gets 15% off first job (kind "welcome", app's share)
- Invite links `<app url>/login?invite=CODE` (captured in src/auth.tsx, redeemed after sign-in)
- Office "Discounts given" report (Clients tab, `rewards` in /api/owner/overview)
- Clients no longer see the contractor's payout or the app commission (UI only; API still returns the fields)

## Added (iteration 12)
- Clients never receive contractor_share / platform_fee (ClientSafeRoute in server.py strips them from every non-owner response; /estimate too)
- Invite landing page `/api/invite/{code}`: opens the app via scheme `frontend://login?invite=CODE`, falls back to web; app handles warm-start links
- Requested, NOT done: move data to the user's own PostgreSQL (sargbizs_sargsnow @ 66.23.203.210). Needs full backend rewrite from MongoDB; DB password was shared in chat and should be rotated and supplied via the secure secrets card.

## Database move (iteration 13)
- Storage layer `backend/pgdb.py`: PostgreSQL, one JSONB table per collection (`yh_users`, `yh_jobs`, ...), same call style as before
- server.py uses Postgres when POSTGRES_PASSWORD is set (host/db/user are in backend/.env), otherwise falls back to MongoDB
- Verified end to end against a local Postgres 15 (script /tmp/pg_e2e.py pattern): full job lifecycle, Stripe charge/refund, photos, ratings, rewards, surge, concurrency on accept
- Data is NOT migrated from MongoDB; Postgres starts with sample data only; first real sign-in becomes owner
- backend/tests/test_yardhero.py seeds through MongoDB directly and is outdated
- BLOCKED: sargbizs_sargsnow rejects remote connections ("no pg_hba.conf entry for host 34.16.56.64 ... no encryption").
  Owner must allow remote access on the Postgres server. Then set USE_POSTGRES=true in backend/.env and restart. Until then USE_POSTGRES=false (MongoDB).
- "Emergent" references: none in app text. Remaining: bundle id com.emergent.snowcrew.kws9mt (app.json, tied to RevenueCat apps), hosted Google sign-in page (auth.emergentagent.com).

## Iteration 14
- App ID changed to com.sargtechgroup.yardhero (app.json; RevenueCat setup re-run with it)
- Own Google sign-in built: `/api/auth/google/start` + `/api/auth/google/callback` (server.py). Uses GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET
  when saved; until then falls back to the hosted sign-in page (which shows the "secured by" badge). Redirect URI to register in
  Google Cloud: https://<app host>/api/auth/google/callback. Keys NOT yet collected (use secrets card).
- Still blocked on user: Postgres remote access (pg_hba, no SSL), Stripe Connect, GitHub push (Save to GitHub button)

## Iteration 15
- Welcome intro: `app/welcome.tsx` (3 steps, shown once before login, flag `welcome_seen` in storage); Gate in `app/_layout.tsx` routes to it.
  Company name lives in `src/company.ts` (COMPANY_NAME = "Sarg Tech Group", guessed from the GitHub handle - confirm with user).
- Postgres retried: still refused (pg_hba has no entry for 34.16.56.64, server rejects SSL). USE_POSTGRES stays false.
- GitHub: agent must not run git remote/push; user has to use Save to GitHub.

## Iteration 16
- GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET saved; login now goes straight to Google (no hosted sign-in page, badge gone). Google accepted the
  client, redirect URI and secret; a full login with a real Google account was not run by the agent.
- Google still shows "to continue to <preview address>" until the user's own domain + verified branding are in place.
