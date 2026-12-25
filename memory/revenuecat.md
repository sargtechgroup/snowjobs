# RevenueCat: integrated (2026-12-25)
Changes go through connectors__revenuecat_setup and connectors__revenuecat_products only, never the RevenueCat REST API.

- rc_project_id: proj1d52b3ab
- apple_app_id: appd82a6c9023
- play_app_id: appbba7811a14
- entitlement_lookup_key: pro
- offering_lookup_key: default
- Packages (package -> product_id, price):
  - $rc_monthly -> prod1643dd27f1 ($9.99 / P1M, trial: P1W)
  - $rc_annual  -> prod130b31b832 ($79.99 / P1Y, trial: P1W)
- App IDs (bundle + package): com.sargtechgroup.yardhero (changed 2026-12-25)
- Dashboard: https://app.revenuecat.com/projects/proj1d52b3ab

One plan "YardHero Plus" (entitlement pro), gated client-side only:
- Contractor mode: gigs posted in the last 30 minutes are visible to members only (find.tsx), Pro badge in Profile
- Client mode: weekly repeat and after-snowfall auto-booking (job/[id].tsx)
- Paywall: app/paywall.tsx; SDK wrapper: src/revenuecat.tsx; identity logIn/logOut in src/auth.tsx
