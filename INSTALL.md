# Install

The deploy path is the [Quickstart](README.md#quickstart) in the README. Use this repository as a GitHub template, run `bash scripts/bootstrap.sh --yes`, and let the deploy workflows publish the site. This file does not describe a second path.

Connect an account with `FleetMarshalRole` (`infrastructure/fleetmarshal-mgmt-role.yaml`, external ID required). Member accounts in an organization get `FleetMarshal-SecurityRemediation` from `infrastructure/fleetmarshal-member-role.yaml`.

Account signup, root MFA, registrar name-server delegation, and SES production access stay in the console. They are listed in the quickstart.

`bash scripts/preflight.sh` warns, and does not stop apply, when `dns.domain_name` is set but the hosted zone does not exist yet, and when `ses.enabled` is true but the domain identity is not verified or the account is still in the SES sandbox. It fails when `dns.zone_id` names a zone that does not exist. `bash scripts/smoke.sh` signs in with Cognito SRP (`USER_SRP_AUTH`) and needs `SMOKE_USER_POOL_ID` as well as the other `SMOKE_*` values in the quickstart. The frontend workflow runs that smoke test on a push to `main` and on `workflow_dispatch`, and skips it when `SMOKE_APP_URL` is unset.
