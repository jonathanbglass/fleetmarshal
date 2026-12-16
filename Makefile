.PHONY: bootstrap

# One-command account bootstrap. Example:
#   make bootstrap BOOTSTRAP_ARGS='--yes --region us-east-1 --github-org acme --github-repo fleetmarshal'
bootstrap:
	python3 -m installer bootstrap $(BOOTSTRAP_ARGS)
