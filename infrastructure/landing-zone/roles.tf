# Roles the CreateLandingZone API expects in the management account.
# Names and paths follow the Control Tower API setup. Landing zone 4.0 no
# longer requires the Config aggregator role. It is still created so the
# prerequisite set in the API guide is present.

data "aws_iam_policy_document" "control_tower_admin_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["controltower.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "control_tower_admin" {
  name               = "AWSControlTowerAdmin"
  path               = "/service-role/"
  assume_role_policy = data.aws_iam_policy_document.control_tower_admin_trust.json
}

resource "aws_iam_role_policy_attachment" "control_tower_admin" {
  role       = aws_iam_role.control_tower_admin.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSControlTowerServiceRolePolicy"
}

resource "aws_iam_role_policy" "control_tower_admin" {
  name = "AWSControlTowerAdminPolicy"
  role = aws_iam_role.control_tower_admin.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ec2:DescribeAvailabilityZones"
        Resource = "*"
      }
    ]
  })
}

data "aws_iam_policy_document" "control_tower_cloudtrail_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "control_tower_cloudtrail" {
  name               = "AWSControlTowerCloudTrailRole"
  path               = "/service-role/"
  assume_role_policy = data.aws_iam_policy_document.control_tower_cloudtrail_trust.json
}

resource "aws_iam_role_policy_attachment" "control_tower_cloudtrail" {
  role       = aws_iam_role.control_tower_cloudtrail.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSControlTowerCloudTrailRolePolicy"
}

data "aws_iam_policy_document" "control_tower_stackset_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["cloudformation.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "control_tower_stackset" {
  name               = "AWSControlTowerStackSetRole"
  path               = "/service-role/"
  assume_role_policy = data.aws_iam_policy_document.control_tower_stackset_trust.json
}

resource "aws_iam_role_policy" "control_tower_stackset" {
  name = "AWSControlTowerStackSetRolePolicy"
  role = aws_iam_role.control_tower_stackset.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "sts:AssumeRole"
        Resource = "arn:aws:iam::*:role/AWSControlTowerExecution"
      }
    ]
  })
}

data "aws_iam_policy_document" "control_tower_config_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["config.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "control_tower_config" {
  name               = "AWSControlTowerConfigAggregatorRoleForOrganizations"
  path               = "/service-role/"
  assume_role_policy = data.aws_iam_policy_document.control_tower_config_trust.json
}

resource "aws_iam_role_policy_attachment" "control_tower_config" {
  role       = aws_iam_role.control_tower_config.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSConfigRoleForOrganizations"
}
