# Install

The deploy path is the [Quickstart](README.md#quickstart) in the README. Use this repository as a GitHub template, run `bash scripts/bootstrap.sh --yes`, and let the deploy workflows publish the site. This file does not describe a second path.

Connect an account with `FleetMarshalRole` (`infrastructure/fleetmarshal-mgmt-role.yaml`, external ID required). Member accounts in an organization get `FleetMarshal-SecurityRemediation` from `infrastructure/fleetmarshal-member-role.yaml`.

Account signup, root MFA, registrar name-server delegation, and SES production access stay in the console. They are listed in the quickstart.
