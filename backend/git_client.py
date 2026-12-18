"""
Git Client — Manages interactions with the fleetmarshal-policies GitHub repository.

Handles committing policy changes, creating PRs, checking pipeline status,
and scaffolding/decommissioning org directories.

Uses the GitHub REST API directly (via requests) to avoid adding a heavy
dependency like PyGithub.
"""

import os
import json
import base64
import hashlib
import time
import boto3
import urllib.request
import urllib.error

# Config from environment variables
POLICIES_REPO = os.environ.get('POLICIES_REPO', 'your-org/fleetmarshal-policies')
POLICIES_BRANCH = os.environ.get('POLICIES_BRANCH', 'main')
GITHUB_PAT_SSM_KEY = os.environ.get('GITHUB_PAT_SSM_KEY', '/fleetmarshal/github-pat')

_cached_pat = None


def _get_github_pat():
    """Retrieve GitHub PAT from SSM Parameter Store (cached)."""
    global _cached_pat
    if _cached_pat:
        return _cached_pat

    is_offline = os.environ.get('IS_OFFLINE')
    if is_offline:
        _cached_pat = os.environ.get('GITHUB_PAT', 'fake-pat-for-testing')
        return _cached_pat

    ssm = boto3.client('ssm')
    resp = ssm.get_parameter(Name=GITHUB_PAT_SSM_KEY, WithDecryption=True)
    _cached_pat = resp['Parameter']['Value']
    return _cached_pat


def _github_api(method, path, body=None):
    """Make an authenticated request to the GitHub REST API."""
    pat = _get_github_pat()
    url = f"https://api.github.com{path}"
    headers = {
        'Authorization': f'Bearer {pat}',
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
    }

    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    else:
        data = None

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:  # noqa: S310 - https://api.github.com only  # nosec B310
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        error_body = e.read().decode('utf-8') if e.fp else ''
        print(f"[GitClient] GitHub API error: {e.code} {e.reason} — {error_body}")
        raise


def _get_file_sha(file_path):
    """Get the SHA of an existing file in the repo (needed for updates)."""
    try:
        resp = _github_api('GET', f'/repos/{POLICIES_REPO}/contents/{file_path}?ref={POLICIES_BRANCH}')
        return resp.get('sha')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


# -------------------------------------------------------------------------
# Public API
# -------------------------------------------------------------------------

def _require_org_id(org_id):
    """Validate before interpolating org_id into a git path."""
    from policy_generator import validate_org_id
    return validate_org_id(org_id)


def commit_policy_update(org_id, tfvars_content, commit_message, branch=None, role_arn=None,
                         external_id=None):
    """
    Commit an updated terraform.tfvars file for an organization.
    If the org directory doesn't exist yet (no main.tf), scaffolds it first.

    When role_arn is provided, also rewrites providers.tf so Terraform assume_role
    includes the customer's ExternalId (required by FleetMarshalRole trust policy).
    """
    org_id = _require_org_id(org_id)
    target_branch = branch or POLICIES_BRANCH
    main_tf_path = f"organizations/{org_id}/main.tf"

    # Check if the org has been scaffolded yet
    if _get_file_sha(main_tf_path) is None:
        from policy_generator import get_scaffolding_files
        if not role_arn:
            raise ValueError(f"Cannot scaffold org {org_id}: no role_arn provided. "
                           "Ensure the connection has a valid roleArn.")
        files = get_scaffolding_files(
            org_id, role_arn=role_arn, org_name=org_id, external_id=external_id
        )
        files[f"organizations/{org_id}/terraform.tfvars"] = tfvars_content
        return scaffold_org(org_id, files, commit_message, branch=target_branch)

    files = {
        f"organizations/{org_id}/terraform.tfvars": tfvars_content,
    }
    # Refresh module list so existing orgs pick up newly added controls.
    try:
        from policy_generator import get_scaffolding_files, generate_providers_tf
        scaffold = get_scaffolding_files(
            org_id,
            role_arn=role_arn or 'arn:aws:iam::000000000000:role/FleetMarshalRole',
            org_name=org_id,
            external_id=external_id,
        )
        files[f"organizations/{org_id}/main.tf"] = scaffold[f"organizations/{org_id}/main.tf"]
        files[f"organizations/{org_id}/variables.tf"] = scaffold[f"organizations/{org_id}/variables.tf"]
        if role_arn:
            files[f"organizations/{org_id}/providers.tf"] = generate_providers_tf(
                role_arn, external_id=external_id
            )
    except Exception as e:
        print(f"[GitClient] Could not refresh org scaffolding: {e}")
        if role_arn:
            from policy_generator import generate_providers_tf
            files[f"organizations/{org_id}/providers.tf"] = generate_providers_tf(
                role_arn, external_id=external_id
            )
    return _commit_files(files, commit_message, branch=target_branch)


def _commit_files(files, commit_message, branch=None):
    """Atomic multi-file commit via the Git Trees API."""
    target_branch = branch or POLICIES_BRANCH

    ref = _github_api('GET', f'/repos/{POLICIES_REPO}/git/ref/heads/{target_branch}')
    head_sha = ref['object']['sha']

    commit = _github_api('GET', f'/repos/{POLICIES_REPO}/git/commits/{head_sha}')
    base_tree_sha = commit['tree']['sha']

    tree_items = []
    for file_path, content in files.items():
        blob = _github_api('POST', f'/repos/{POLICIES_REPO}/git/blobs', {
            'content': content,
            'encoding': 'utf-8',
        })
        tree_items.append({
            'path': file_path,
            'mode': '100644',
            'type': 'blob',
            'sha': blob['sha'],
        })

    tree = _github_api('POST', f'/repos/{POLICIES_REPO}/git/trees', {
        'base_tree': base_tree_sha,
        'tree': tree_items,
    })

    new_commit = _github_api('POST', f'/repos/{POLICIES_REPO}/git/commits', {
        'message': commit_message,
        'tree': tree['sha'],
        'parents': [head_sha],
    })

    _github_api('PATCH', f'/repos/{POLICIES_REPO}/git/refs/heads/{target_branch}', {
        'sha': new_commit['sha'],
    })

    return {
        'commit_sha': new_commit['sha'],
        'commit_url': f'https://github.com/{POLICIES_REPO}/commit/{new_commit["sha"]}',
    }


def scaffold_org(org_id, files, commit_message=None, branch=None):
    """
    Create all scaffolding files for a new organization.

    Args:
        org_id: Organization ID
        files: Dict of {file_path: content} from policy_generator.get_scaffolding_files()
        commit_message: Optional custom commit message
        branch: Branch to commit to (defaults to POLICIES_BRANCH)

    Returns:
        dict with commit_sha
    """
    org_id = _require_org_id(org_id)
    message = commit_message or f"Onboard organization {org_id}"
    return _commit_files(files, message, branch=branch)


def decommission_org(org_id, tfvars_content):
    """
    Set all controls to false for an org (phase 1 of offboarding).
    The pipeline will run terraform apply to destroy all resources.

    Args:
        org_id: Organization ID
        tfvars_content: Updated tfvars with all controls disabled

    Returns:
        dict with commit_sha
    """
    return commit_policy_update(
        org_id,
        tfvars_content,
        f"Decommission {org_id} — disable all controls"
    )


def delete_org_directory(org_id):
    """
    Delete all files for an org (phase 2 of offboarding, after terraform destroy).

    Args:
        org_id: Organization ID
    """
    org_id = _require_org_id(org_id)
    dir_path = f"organizations/{org_id}"

    # List all files in the directory
    try:
        contents = _github_api('GET', f'/repos/{POLICIES_REPO}/contents/{dir_path}?ref={POLICIES_BRANCH}')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            print(f"[GitClient] Directory {dir_path} already deleted")
            return
        raise

    # Delete each file
    for item in contents:
        _github_api('DELETE', f'/repos/{POLICIES_REPO}/contents/{item["path"]}', {
            'message': f"Remove {item['path']} (org offboarding)",
            'sha': item['sha'],
            'branch': POLICIES_BRANCH,
        })


def create_pr(org_id, branch_name, title, body_text):
    """
    Create a pull request for an org's policy changes (approval mode).

    Args:
        org_id: Organization ID
        branch_name: Source branch name
        title: PR title
        body_text: PR description

    Returns:
        dict with pr_url and pr_number
    """
    org_id = _require_org_id(org_id)
    resp = _github_api('POST', f'/repos/{POLICIES_REPO}/pulls', {
        'title': title,
        'body': body_text,
        'head': branch_name,
        'base': POLICIES_BRANCH,
    })

    return {
        'pr_url': resp['html_url'],
        'pr_number': resp['number'],
    }


def create_branch(branch_name):
    """Create a new branch from the current HEAD of main."""
    ref = _github_api('GET', f'/repos/{POLICIES_REPO}/git/ref/heads/{POLICIES_BRANCH}')
    head_sha = ref['object']['sha']

    _github_api('POST', f'/repos/{POLICIES_REPO}/git/refs', {
        'ref': f'refs/heads/{branch_name}',
        'sha': head_sha,
    })


def get_pipeline_status(org_id):
    """
    Get the latest GitHub Actions workflow run status for an org.

    Returns:
        dict with status, conclusion, run_url, updated_at
    """
    org_id = _require_org_id(org_id)
    # Query workflow runs for the apply workflow, filtered by path
    resp = _github_api(
        'GET',
        f'/repos/{POLICIES_REPO}/actions/workflows/apply.yml/runs?per_page=5'
    )

    for run in resp.get('workflow_runs', []):
        # Check if this run was triggered by a change to this org
        # (We check the head_commit message for the org ID)
        commit_msg = run.get('head_commit', {}).get('message', '')
        if org_id in commit_msg:
            return {
                'status': run['status'],           # queued, in_progress, completed
                'conclusion': run.get('conclusion'),  # success, failure, cancelled
                'updated_at': run['updated_at'],
                'run_id': run['id'],
            }

    return {
        'status': 'unknown',
        'conclusion': None,
        'updated_at': None,
    }


def get_commit_history(org_id, limit=10):
    """
    Get the commit history for an org's configuration files.

    Returns:
        list of dicts with sha, message, author, date, url
    """
    org_id = _require_org_id(org_id)
    path = f"organizations/{org_id}/terraform.tfvars"
    resp = _github_api(
        'GET',
        f'/repos/{POLICIES_REPO}/commits?path={path}&per_page={limit}'
    )

    return [
        {
            'sha': c['sha'][:7],
            'message': c['commit']['message'].split('\n')[0],  # first line only
            'author': c['commit']['author']['name'],
            'date': c['commit']['author']['date'],
        }
        for c in resp
    ]


def get_current_tfvars(org_id):
    """
    Read the current terraform.tfvars from the policies repo and parse it
    into a dict of {setting_id: bool}.

    Returns:
        dict mapping setting IDs (e.g. 'iam-5') to booleans, or empty dict
        if the file doesn't exist.
    """
    org_id = _require_org_id(org_id)
    from policy_generator import SETTING_TO_TFVAR

    file_path = f"organizations/{org_id}/terraform.tfvars"
    try:
        resp = _github_api(
            'GET',
            f'/repos/{POLICIES_REPO}/contents/{file_path}?ref={POLICIES_BRANCH}'
        )
        content = base64.b64decode(resp['content']).decode('utf-8')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {}
        raise

    # Build reverse map: tf_var_name → setting_id
    tfvar_to_setting = {v: k for k, v in SETTING_TO_TFVAR.items()}

    # Parse HCL-style key = value lines
    settings = {}
    for line in content.split('\n'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if '=' not in line:
            continue
        key, _, value = line.partition('=')
        key = key.strip()
        value = value.strip().rstrip(',')

        if key in tfvar_to_setting:
            settings[tfvar_to_setting[key]] = value.lower() == 'true'

    return settings
