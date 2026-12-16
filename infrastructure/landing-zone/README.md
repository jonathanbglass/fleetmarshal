# Control Tower landing zone

This root module is separate from `infra/`. It has its own state file and does not read the app stack. Apply it by hand from the organization's management account. The GitHub deploy workflows do not apply it.

The landing zone operation takes about an hour. The resource timeout is 120 minutes.

Arguments match the AWS provider 5.100 schemas this repository pins (`~> 5.80`):

- `aws_controltower_landing_zone` takes `manifest_json` and `version`.
- `aws_controltower_control` takes `control_identifier`, `target_identifier`, and optional `parameters`.
- `aws_servicecatalog_provisioned_product` takes `product_name` and `provisioning_parameters`.
- `aws_cloudformation_stack_set` uses `permission_model = SERVICE_MANAGED` and `auto_deployment`.
- `aws_cloudformation_stack_set_instance` targets OUs with `deployment_targets` and `region`.

The manifest is the landing zone 4.0 document. Version 4 removed `organizationStructure`, so this module creates the OUs itself. The log archive and audit accounts share one OU directly under the root. `centralizedLogging.accountId` is the log archive account. `securityRoles.accountId` and `config.accountId` are the audit account. `landing_zone_version` stays on 4.x.

Landing zone 4.0 does not require `AWSControlTowerConfigAggregatorRoleForOrganizations`. The module still creates that role, with `AWSConfigRoleForOrganizations`, because the API prerequisite list includes it.

## Before apply

1. Sign up the management account, turn on MFA for the root user, and add a payment method. OpenTofu cannot do those.
2. Bootstrap a state bucket. `infra/bootstrap` creates one. Use a different state key from the app, as in `backend.hcl.example` (`fleetmarshal/landing-zone/terraform.tfstate`).
3. When `enable_iam_identity_center` is true (the default), enable IAM Identity Center in the home region before apply. The manifest sets `accessManagement.enabled` from that variable.
4. Run the apply in `aws_region`. That region is the home region and must be listed in `governed_regions`.

If the management account already has an organization, set `create_organization = false` and enable trusted access for these principals before apply:

- `cloudtrail.amazonaws.com`
- `config.amazonaws.com`
- `config-multiaccountsetup.amazonaws.com`
- `controltower.amazonaws.com`
- `member.org.stacksets.cloudformation.amazonaws.com`
- `sso.amazonaws.com`
- `backup.amazonaws.com`, only when `enable_backup` is true

An organization this module creates gets that list itself.

## What apply creates

- The organization, when `create_organization` is true, with service control policies and the trusted principals above.
- A security OU under the root, plus `organizational_unit_names` (default `Sandbox`).
- Log archive and audit accounts in the security OU (`aws_organizations_account`). `close_on_deletion` is false.
- `AWSControlTowerAdmin`, `AWSControlTowerCloudTrailRole`, `AWSControlTowerStackSetRole`, and `AWSControlTowerConfigAggregatorRoleForOrganizations` under `/service-role/`.
- The landing zone. Expect about an hour.
- Controls in `controls`, after the landing zone exists. The target OU has to be registered in Control Tower or AWS rejects the control. The security OU is registered by the landing zone. Extra OUs are not registered by this module.
- Account Factory accounts in `account_factory_accounts`, through the Service Catalog product `AWS Control Tower Account Factory`. The provider requires `provisioning_artifact_name` (default `AWS Control Tower Account Factory`). The parameters are `AccountName`, `AccountEmail`, `ManagedOrganizationalUnit`, `SSOUserEmail`, `SSOUserFirstName`, and `SSOUserLastName`. `ManagedOrganizationalUnit` is `OU name (ou-id)`. Leave the list empty to skip vending. Set `account_factory_path_id` if the product has more than one path.
- A service-managed stack set for `infrastructure/fleetmarshal-member-role.yaml` when `enable_member_role_stackset` is true. The instance targets the organization root unless `member_role_target_ou_ids` is set. Auto-deployment is on. The stack set does not deploy into the management account. The template runs in one region because the resource is an IAM role.

## Apply

```bash
cd infrastructure/landing-zone
cp terraform.tfvars.example terraform.tfvars   # replace the placeholder addresses
cp backend.hcl.example backend.hcl             # set the state bucket
tofu init -input=false -backend-config=backend.hcl
tofu plan
tofu apply
```

Placeholder addresses in the example file are `log-archive@example.com` and `audit@example.com`. Replace them with addresses you can receive. Account emails must be unique in AWS.
