"""Command line entry point for the maintainer AWS change tracker."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from aws_change_tracker.xai import XaiInvoker
from aws_change_tracker.catalog import load_catalog, render_catalog
from aws_change_tracker.collector import collect
from aws_change_tracker.dedupe import duplicate_reason
from aws_change_tracker.digest import digest_title
from aws_change_tracker.github_io import GitHubClient, publish_live
from aws_change_tracker.pipeline import previous_digest_text, run_pipeline
from aws_change_tracker.sources import diff_botocore_tags, http_get, list_botocore_tags
from aws_change_tracker.state import empty_state
from aws_change_tracker.verify import verify_url

DEFAULT_MODEL = "grok-4.20-0309-non-reasoning"
DEFAULT_PASS1 = DEFAULT_MODEL
DEFAULT_PASS2 = DEFAULT_MODEL
DEFAULT_MAX_ITEMS = 25
DEFAULT_PASS1_TOKENS = 1024
DEFAULT_PASS2_TOKENS = 2048
DEFAULT_LOOKBACK = 14


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    dry_run = _parse_bool(args.dry_run)
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    run_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    token = os.environ.get("GITHUB_TOKEN") or ""
    repo = os.environ.get("GITHUB_REPOSITORY") or ""

    if not dry_run and (not token or not repo):
        print("GITHUB_TOKEN and GITHUB_REPOSITORY are required to file an issue.", file=sys.stderr)
        return 1

    state = empty_state()
    state_number = None
    github = None
    if token and repo:
        github = GitHubClient(token, repo)
        try:
            github.ensure_labels()
        except Exception as exc:
            print(f"Could not ensure labels: {exc}", file=sys.stderr)
            return 1
    if args.state_file:
        state_path = Path(args.state_file)
        if state_path.is_file():
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            state = empty_state()
            state.update(loaded)
    elif github is not None:
        try:
            state, state_number = github.load_state()
        except Exception as exc:
            print(f"Could not load tracker state: {exc}", file=sys.stderr)
            return 1

    try:
        collection = collect(
            state=state,
            now=now,
            lookback_days=args.lookback_days,
            list_tags=lambda: list_botocore_tags(token or None),
            diff_refs=diff_botocore_tags,
            fetch_text=lambda url: http_get(url, token=token or None),
        )
    except Exception as exc:
        print(f"Collecting AWS changes failed: {exc}", file=sys.stderr)
        return 1
    if collection.fatal:
        print(collection.fatal, file=sys.stderr)
        return 1

    try:
        catalog_text = render_catalog(load_catalog(Path(args.repo_root)))
    except Exception as exc:
        print(f"Could not read the check catalog: {exc}", file=sys.stderr)
        return 1

    ignore: set[int] = set()
    if github is not None:
        try:
            existing = github.find_open_by_title(digest_title(day), "enhancement-candidate")
        except Exception as exc:
            print(f"Could not search existing digests: {exc}", file=sys.stderr)
            return 1
        if existing is not None:
            ignore.add(existing)
    previous = previous_digest_text(state, day)

    def duplicates(fingerprint: str) -> str | None:
        def search(value: str) -> str | None:
            if github is None:
                return None
            return github.search_fingerprint(value, ignore)

        return duplicate_reason(fingerprint, previous, search if github is not None else None)

    api_key = os.environ.get("XAI_API_KEY") or ""
    invoker = XaiInvoker(api_key)
    try:
        result = run_pipeline(
            collection.items,
            state=state,
            catalog_text=catalog_text,
            cursor_update=collection.cursor_update,
            notes=collection.notes,
            day=day,
            run_at=run_at,
            dry_run=dry_run,
            max_items=args.max_items,
            pass1_model=args.pass1_model,
            pass2_model=args.pass2_model,
            pass1_max_tokens=args.pass1_max_tokens,
            pass2_max_tokens=args.pass2_max_tokens,
            invoker=invoker,
            verifier=lambda url, source_urls: verify_url(url, allowed_for_item=source_urls),
            duplicates=duplicates,
        )
    except Exception as exc:
        print(f"Model pipeline failed: {exc}", file=sys.stderr)
        return 1

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "digest.md").write_text(result.digest, encoding="utf-8")
    (output_dir / "cost.txt").write_text(result.cost_line + "\n", encoding="utf-8")
    (output_dir / "state-next.json").write_text(
        json.dumps(result.next_state, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(result.cost_line)

    if dry_run:
        print(f"dry-run: wrote {output_dir / 'digest.md'}")
        return 0

    if github is None:
        print("GITHUB_TOKEN and GITHUB_REPOSITORY are required to file an issue.", file=sys.stderr)
        return 1
    try:
        ref = publish_live(
            dry_run=False,
            client=github,
            state_number=state_number,
            title=digest_title(day),
            result=result,
        )
    except Exception as exc:
        print(f"Filing the digest failed: {exc}", file=sys.stderr)
        return 1
    print(f"filed {ref}")
    return 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Propose FleetMarshal check updates from AWS changes.")
    parser.add_argument("--repo-root", default=os.environ.get("AWS_CHANGE_TRACKER_REPO_ROOT", "."))
    parser.add_argument("--output-dir", default=os.environ.get("AWS_CHANGE_TRACKER_OUTPUT_DIR", "aws-change-tracker-out"))
    parser.add_argument("--state-file", default=os.environ.get("AWS_CHANGE_TRACKER_STATE_FILE"))
    parser.add_argument(
        "--dry-run",
        default=os.environ.get("AWS_CHANGE_TRACKER_DRY_RUN", "true"),
        help="true writes artifacts and does not file an issue. Default true.",
    )
    parser.add_argument("--pass1-model", default=os.environ.get("AWS_CHANGE_TRACKER_PASS1_MODEL", DEFAULT_PASS1))
    parser.add_argument("--pass2-model", default=os.environ.get("AWS_CHANGE_TRACKER_PASS2_MODEL", DEFAULT_PASS2))
    parser.add_argument("--max-items", type=int, default=_env_int("AWS_CHANGE_TRACKER_MAX_ITEMS", DEFAULT_MAX_ITEMS))
    parser.add_argument(
        "--pass1-max-tokens",
        type=int,
        default=_env_int("AWS_CHANGE_TRACKER_PASS1_MAX_TOKENS", DEFAULT_PASS1_TOKENS),
    )
    parser.add_argument(
        "--pass2-max-tokens",
        type=int,
        default=_env_int("AWS_CHANGE_TRACKER_PASS2_MAX_TOKENS", DEFAULT_PASS2_TOKENS),
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=_env_int("AWS_CHANGE_TRACKER_LOOKBACK_DAYS", DEFAULT_LOOKBACK),
    )
    return parser.parse_args(argv)


def _parse_bool(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return int(raw)


if __name__ == "__main__":
    sys.exit(main())
