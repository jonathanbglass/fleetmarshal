# FleetMarshal frontend prototype

Visual prototype of a refreshed FleetMarshal UI. The current app in `frontend/` is unchanged.

The shell is adapted from [shadcn-admin](https://github.com/satnaing/shadcn-admin) by Sat Naing (MIT). This folder keeps that project's layout, sidebar, light and dark theme, and data tables, and replaces the sample pages with FleetMarshal screens. The MIT license and copyright notice are in `LICENSE`.

## Run

```bash
cd frontend-v2
npm install
npm run dev
```

`npm run build` writes a static site to `frontend-v2/dist`. Host those files on S3 and CloudFront the same way as `frontend/`: the CloudFront distribution should serve `index.html` for unknown paths.

`VITE_API_URL` defaults to `http://localhost:3000` (the local API from `backend/local_api.py`). There is no Cognito sign-in in this prototype.

## What each screen reads

| Screen | Live call | If that call fails |
| --- | --- | --- |
| Overview, organizations table | `GET /connections` | Placeholder organizations |
| Approved settings | `GET /settings` | The catalog in `src/features/fleet/mock-settings.json` (same shape as `backend/data/settings.json`) |
| Findings | `GET /scan/{id}` when connections came from the API and the details use catalog ids | Placeholder findings shaped like `details[]` on a scan record |
| Member accounts | none | Placeholder `ACCOUNT` nodes shaped like `GET /organization/{id}` |
| Policy changes | none | Placeholder commits shaped like `GET /policy/history/{orgId}` |
| Audit trail | none | Placeholder rows shaped like `GET /audit` |
| Score history chart | none | Placeholder points shaped like `GET /scan-history/{id}` |

Each page labels live API data and mock data.

## Still to finish

- Cognito sign-in, the profile call, and role-gated navigation.
- Remediate, revert, scan, and job polling (`202` plus `GET /jobs/{jobId}`).
- Organization tree, migrate, Terraform repositories, invitations, and audit export.
- Wire findings, drift, and member accounts to the live routes above once a tenant session exists.
- Point the frontend deploy workflow at this folder only after the prototype is accepted. This change does not do that.
