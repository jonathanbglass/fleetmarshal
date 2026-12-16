resource "aws_cognito_user_pool" "this" {
  name                     = "${var.service}-user-pool-${var.stage}"
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]
  deletion_protection      = var.deletion_protection ? "ACTIVE" : "INACTIVE"

  email_configuration {
    email_sending_account  = var.ses_from_email == "" ? "COGNITO_DEFAULT" : "DEVELOPER"
    from_email_address     = var.ses_from_email == "" ? null : "${var.ses_from_name} <${var.ses_from_email}>"
    reply_to_email_address = var.ses_from_email == "" ? null : var.ses_from_email
    # Domain identity ARN is identity/<domain>. An address you verified
    # yourself stays identity/<ses_from_email>.
    source_arn = (
      var.ses_from_email == "" ? null :
      var.enable_ses_domain ? aws_ses_domain_identity.this[0].arn :
      format(
        "arn:aws:ses:%s:%s:identity/%s",
        var.aws_region,
        data.aws_caller_identity.current.account_id,
        var.ses_from_email,
      )
    )
  }

  depends_on = [
    aws_ses_domain_identity.this,
    aws_ses_domain_identity_verification.this,
  ]

  verification_message_template {
    default_email_option = "CONFIRM_WITH_CODE"
    email_subject        = "Your FleetMarshal verification code"
    email_message        = "Your FleetMarshal verification code is {####}. If you did not request this, you can ignore this email."
  }

  password_policy {
    minimum_length    = 8
    require_lowercase = true
    require_numbers   = true
    require_symbols   = true
    require_uppercase = true
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  lambda_config {
    # Reference the trigger module directly. A merged ARN map would also
    # depend on the HTTP functions, and those functions read this pool id.
    post_confirmation = module.trigger_lambda[local.cognito_post_confirmation].arn
  }
}

resource "aws_cognito_user_pool_domain" "this" {
  domain       = local.cognito_domain_prefix
  user_pool_id = aws_cognito_user_pool.this.id
}

resource "aws_cognito_identity_provider" "google" {
  count = var.enable_google_idp ? 1 : 0

  user_pool_id  = aws_cognito_user_pool.this.id
  provider_name = "Google"
  provider_type = "Google"

  provider_details = {
    client_id        = data.aws_ssm_parameter.google_client_id[0].value
    client_secret    = data.aws_ssm_parameter.google_client_secret[0].value
    authorize_scopes = "openid email profile"
  }

  attribute_mapping = {
    email    = "email"
    username = "sub"
  }
}

resource "aws_cognito_user_pool_client" "this" {
  name         = "${var.service}-user-pool-client-${var.stage}"
  user_pool_id = aws_cognito_user_pool.this.id

  generate_secret = false

  explicit_auth_flows = [
    "ALLOW_USER_SRP_AUTH",
    "ALLOW_REFRESH_TOKEN_AUTH",
  ]

  access_token_validity  = 1
  id_token_validity      = 1
  refresh_token_validity = 12

  token_validity_units {
    access_token  = "hours"
    id_token      = "hours"
    refresh_token = "hours"
  }

  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email", "profile"]
  allowed_oauth_flows_user_pool_client = true
  supported_identity_providers         = concat(["COGNITO"], var.enable_google_idp ? ["Google"] : [])
  callback_urls                        = var.cognito_callback_urls
  logout_urls                          = var.cognito_logout_urls

  depends_on = [aws_cognito_identity_provider.google]
}

resource "aws_lambda_permission" "cognito_post_confirmation" {
  statement_id  = "AllowCognitoPostConfirmation"
  action        = "lambda:InvokeFunction"
  function_name = module.trigger_lambda[local.cognito_post_confirmation].function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.this.arn
}
