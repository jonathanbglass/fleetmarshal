variable "target_root_id" {
  type        = string
  description = "The target Root ID of the AWS Organization to attach the policy to."
}

resource "aws_organizations_policy" "ai_opt_out" {
  name        = "FleetMarshal-AI-Opt-Out"
  description = "Opt out of all AI services data training organization-wide"
  type        = "AISERVICES_OPT_OUT_POLICY"
  content     = <<EOF
{
  "services": {
    "default": {
      "opt_out_policy": {
        "@@assign": "optOut"
      }
    }
  }
}
EOF
}

resource "aws_organizations_policy_attachment" "ai_opt_out_attach" {
  policy_id = aws_organizations_policy.ai_opt_out.id
  target_id = var.target_root_id
}
