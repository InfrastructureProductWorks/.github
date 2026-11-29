#!/usr/bin/env python3
"""Deterministic GitHub-driven work-item progress engine (stdlib-only).

Derives structured, Jira-agnostic engineering progress records from GitHub pull
requests, reviews, checks, merges, deployments, hosted verifications, rollbacks,
and explicit acceptance evidence.

Security and governance invariants:
- Treats all PR text, branch names, commit messages, and event payloads as untrusted.
- Never executes external Jira writes or requires Jira credentials.
- Keeps code, review, validation, deployment, verification, and acceptance as
  separate orthogonal facts; never collapses them into a single linear status.
- Never marks a work item complete merely because a PR merged or deployed.
- Enforces idempotency, monotonic per-domain ordering (older/replayed events
  never overwrite newer verified state while preserving original event times),
  multi-PR / multi-repo tracking, and fork/untrusted publication denial.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sys
from typing import Any
import zipfile

SCHEMA_VERSION = "ipw.work-item-progress-event/v1"
LEDGER_SCHEMA_VERSION = "ipw.work-item-progress-ledger/v1"

MAX_TITLE_CHARS = 512
MAX_BODY_CHARS = 65536
MAX_BRANCH_CHARS = 256
MAX_TEXT_CHARS = 512
MAX_EVIDENCE_LINKS = 20

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
KEY_RE = re.compile(r"(?<![A-Za-z0-9.])([A-Z][A-Z0-9]{1,9}-[1-9][0-9]*)(?![A-Za-z0-9.])")
NON_WORK_ITEM_PREFIXES = frozenset({
    "SHA",
    "UTF",
    "ISO",
    "TLS",
    "SSL",
    "RFC",
    "HTTP",
    "HTTPS",
    "CVE",
    "CWE",
})
TOKEN_CANDIDATE_RE = re.compile(r"[A-Za-z0-9_-]+")
RFC3339_UTC_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$"
)
HTTPS_URL_RE = re.compile(r"^https://[^\s<>\"']{1,1024}$")

TRAILER_LINK_RE = re.compile(
    r"(?im)^[ \t]*(?:Work-Item|Work-Items|Refs|Jira|Issue)[ \t]*:[ \t]*(.*)$"
)
TRAILER_EXEMPT_RE = re.compile(
    r"(?im)^[ \t]*(?:No-Work-Item|Maintenance-Exemption)[ \t]*:[ \t]*(.+)$"
)

MAINTENANCE_BRANCH_PREFIXES = ("dependabot/", "renovate/", "chore/", "ci/", "docs/")

EVENT_TYPES = frozenset({
    "pr_opened",
    "pr_drafted",
    "pr_ready_for_review",
    "pr_reopened",
    "review_requested",
    "review_changes_requested",
    "review_approved",
    "checks_passed",
    "checks_failed",
    "pr_merged",
    "pr_closed_unmerged",
    "deployment_started",
    "deployment_succeeded",
    "deployment_failed",
    "hosted_verification_passed",
    "hosted_verification_failed",
    "rollback_completed",
    "acceptance_recorded",
})

FACT_DOMAINS = ("code", "review", "validation", "deployment", "verification", "acceptance")

ZERO_AUTHORITY = {
    "jiraWriteExecuted": False,
    "autoCompleteWorkItem": False,
    "productionAuthorized": False,
}


class ProgressError(ValueError):
    """Raised when an untrusted payload or contract invariant fails validation."""


class UnauthorizedPublishError(PermissionError):
    """Raised when an untrusted/forked PR attempts privileged progress publication."""


class RestoreDeferredError(RuntimeError):
    """Raised when retained ledger restoration fails and publication must defer fail-closed."""


def _sanitize_text(value: Any, *, max_chars: int = MAX_TEXT_CHARS) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ProgressError("expected string input")
    cleaned = "".join(ch for ch in value if ch in ("\n", "\t") or ord(ch) >= 32)
    return cleaned[:max_chars].strip()


def normalize_utc_timestamp(timestamp: str) -> str:
    """Normalize RFC3339 timestamp (Z or numeric offset) to canonical UTC Z format."""
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ProgressError(f"eventTime must be a non-empty RFC3339 timestamp: {timestamp!r}")
    raw = timestamp.strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ProgressError(f"invalid RFC3339 eventTime: {timestamp!r}") from exc
    if dt.tzinfo is None:
        raise ProgressError(f"eventTime must include timezone offset or Z: {timestamp!r}")
    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.microsecond:
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%f").rstrip("0") + "Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc_ns(timestamp: str) -> int:
    if not isinstance(timestamp, str) or RFC3339_UTC_RE.fullmatch(timestamp) is None:
        raise ProgressError(f"eventTime must be RFC3339 UTC ending with Z: {timestamp!r}")
    dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(timezone.utc)
    return int(dt.timestamp() * 1_000_000) * 1_000


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _extract_keys_from_text(text: str) -> list[str]:
    found: list[str] = []
    for match in KEY_RE.finditer(text):
        key = match.group(1)
        prefix = key.split("-", 1)[0]
        if prefix in NON_WORK_ITEM_PREFIXES:
            continue
        if key not in found:
            found.append(key)
    return found


def _detect_malformed_trailer_tokens(raw_value: str) -> list[str]:
    malformed: list[str] = []
    # Split on commas/whitespace; ignore markdown comments or placeholders
    cleaned = re.sub(r"<!--.*?-->", "", raw_value).strip()
    if not cleaned:
        return []
    for part in re.split(r"[\s,;]+", cleaned):
        token = part.strip("[]()\"'`")
        if not token or token.lower() in ("none", "n/a", "tbd", "-"):
            continue
        if KEY_RE.fullmatch(token):
            continue
        # Catch malformed key-like tokens (e.g. ipw-123, IPW-0, IPW-, 123-ABC, IPW_123)
        if "-" in token or "_" in token or any(ch.isdigit() for ch in token):
            malformed.append(token[:128])
    return malformed


def extract_work_item_linkage(
    *,
    pr_body: str = "",
    pr_title: str = "",
    branch_name: str = "",
    commit_messages: list[str] | None = None,
    explicit_work_items: list[str] | None = None,
    allow_unlinked: bool = True,
) -> dict[str, Any]:
    """Extract work-item keys using deterministic precedence and conflict detection.

    Precedence (highest to lowest):
      1. explicit_input (e.g., carried from merged PR into deployment/verification)
      2. pr_body_trailer (`Work-Item:` / `Refs:`)
      3. pr_title
      4. branch_name
      5. commit_trailers (for squash/merge commit preservation)
    """
    body = _sanitize_text(pr_body, max_chars=MAX_BODY_CHARS)
    title = _sanitize_text(pr_title, max_chars=MAX_TITLE_CHARS)
    branch = _sanitize_text(branch_name, max_chars=MAX_BRANCH_CHARS)

    warnings: list[str] = []
    conflicts: list[str] = []
    malformed: list[str] = []

    # Check explicit exemption trailer
    exempt_reason: str | None = None
    exempt_match = TRAILER_EXEMPT_RE.search(body)
    if exempt_match:
        exempt_reason = _sanitize_text(exempt_match.group(1), max_chars=256) or "documented-maintenance"

    # Parse PR body trailers
    trailer_keys: list[str] = []
    for match in TRAILER_LINK_RE.finditer(body):
        raw_val = match.group(1)
        for key in _extract_keys_from_text(raw_val):
            if key not in trailer_keys:
                trailer_keys.append(key)
        for bad in _detect_malformed_trailer_tokens(raw_val):
            if bad not in malformed:
                malformed.append(bad)

    title_keys = _extract_keys_from_text(title)
    # Branch keys: support lowercase branch segments like feat/ipw-123-desc while
    # rejecting semver/version tokens such as pyyaml-6.0.3 or automated dependency branches.
    branch_keys = _extract_keys_from_text(branch)
    if (
        not branch_keys
        and branch
        and not branch.lower().startswith(("dependabot/", "renovate/"))
    ):
        for seg_match in re.finditer(
            r"(?<![a-z0-9.])([a-z][a-z0-9]{1,9}-[1-9][0-9]*)(?![a-z0-9.])", branch
        ):
            upper = seg_match.group(1).upper()
            if upper.split("-", 1)[0] in NON_WORK_ITEM_PREFIXES:
                continue
            if KEY_RE.fullmatch(upper) and upper not in branch_keys:
                branch_keys.append(upper)

    commit_keys: list[str] = []
    for msg in (commit_messages or []):
        sanitized = _sanitize_text(msg, max_chars=4096)
        for key in _extract_keys_from_text(sanitized):
            if key not in commit_keys:
                commit_keys.append(key)

    explicit_keys: list[str] = []
    if explicit_work_items is not None:
        for raw_key in explicit_work_items:
            if isinstance(raw_key, str) and KEY_RE.fullmatch(raw_key.strip()):
                k = raw_key.strip()
                if k not in explicit_keys:
                    explicit_keys.append(k)
            else:
                malformed.append(str(raw_key)[:128])

    # Determine authoritative source by strict precedence
    if explicit_keys:
        chosen, source = explicit_keys, "explicit_input"
    elif trailer_keys:
        chosen, source = trailer_keys, "pr_body_trailer"
    elif title_keys:
        chosen, source = title_keys, "pr_title"
    elif branch_keys:
        chosen, source = branch_keys, "branch_name"
    elif commit_keys:
        chosen, source = commit_keys, "commit_trailers"
    elif exempt_reason is not None or branch.lower().startswith(MAINTENANCE_BRANCH_PREFIXES):
        chosen = []
        source = "maintenance_exempt"
        if exempt_reason is None:
            exempt_reason = f"maintenance-branch:{branch.split('/', 1)[0]}"
    else:
        chosen = []
        source = "unlinked"
        if allow_unlinked:
            warnings.append("no-work-item-linked (permitted while Jira configuration is deferred)")
        else:
            warnings.append("no-work-item-linked")

    # Detect cross-source conflicts (e.g. PR title names IPW-200 while branch names IPW-100)
    source_sets = [
        ("pr_body_trailer", set(trailer_keys)),
        ("pr_title", set(title_keys)),
        ("branch_name", set(branch_keys)),
    ]
    populated = [(name, keys) for name, keys in source_sets if keys]
    if len(populated) >= 2:
        primary_name, primary_set = populated[0]
        for other_name, other_set in populated[1:]:
            if other_set != primary_set:
                conflicts.append(
                    f"{primary_name}={sorted(primary_set)} differs from {other_name}={sorted(other_set)}; "
                    f"using {source}={chosen}"
                )

    if chosen and exempt_reason is not None:
        conflicts.append(
            f"both work-item keys ({chosen}) and No-Work-Item exemption present; using linked keys"
        )
        exempt_reason = None

    if malformed:
        warnings.append("malformed-work-item-tokens-detected")

    return {
        "workItems": chosen,
        "linkage": {
            "source": source,
            "exemptReason": exempt_reason,
            "warnings": warnings,
            "conflicts": conflicts,
            "malformed": malformed,
        },
    }


def assert_trusted_publish_context(
    *,
    event_name: str,
    head_repo: str | None,
    base_repo: str,
    is_fork: bool = False,
    require_head_repo: bool = False,
) -> None:
    """Deny privileged publication from untrusted forked or missing-head PR contexts."""
    if require_head_repo and not head_repo:
        raise UnauthorizedPublishError(
            f"Refusing privileged progress publication with missing/deleted head repository into {base_repo!r} "
            f"(event={event_name})"
        )
    if is_fork or (head_repo and head_repo.lower() != base_repo.lower()):
        raise UnauthorizedPublishError(
            f"Refusing privileged progress publication from forked/external head {head_repo!r} into {base_repo!r} "
            f"(event={event_name})"
        )


TRUSTED_DEFAULT_BRANCH_CALLER_EVENTS = frozenset({"workflow_dispatch", "deployment_status", "push"})


def is_trusted_artifact_provenance(
    *,
    artifact: dict[str, Any],
    producing_run: dict[str, Any] | None,
    expected_repo: str,
    expected_workflow_id: int | None,
    default_branch: str | None = None,
    trusted_workflow_ids: set[int] | frozenset[int] | None = None,
) -> bool:
    """Authenticate that a retained ledger artifact was produced by a trusted workflow run in expected_repo."""
    if not isinstance(expected_workflow_id, int) or expected_workflow_id <= 0:
        return False
    if not isinstance(artifact, dict) or not isinstance(producing_run, dict):
        return False
    if artifact.get("expired", False):
        return False
    art_wr = artifact.get("workflow_run")
    if not isinstance(art_wr, dict) or not isinstance(art_wr.get("id"), int):
        return False
    if producing_run.get("id") != art_wr.get("id"):
        return False
    repo_id = art_wr.get("repository_id")
    head_repo_id = art_wr.get("head_repository_id")
    if repo_id is not None and head_repo_id is not None and head_repo_id != repo_id:
        return False
    ev = (producing_run.get("event") or "").lower()
    run_status = (producing_run.get("status") or "completed").lower()
    if run_status == "completed":
        if (producing_run.get("conclusion") or "").lower() not in ("success", "failure", "cancelled"):
            return False
    elif run_status == "in_progress":
        if producing_run.get("conclusion") not in (None, ""):
            return False
    else:
        return False
    run_repo = (producing_run.get("repository") or {}).get("full_name") or ""
    if run_repo.lower() != expected_repo.lower():
        return False
    head_repo_obj = producing_run.get("head_repository")
    if not isinstance(head_repo_obj, dict):
        return False
    if head_repo_obj.get("fork", False):
        return False
    head_full = head_repo_obj.get("full_name") or ""
    if head_full.lower() != expected_repo.lower():
        return False
    allowed_workflow_ids = {expected_workflow_id}
    if trusted_workflow_ids:
        allowed_workflow_ids.update(wid for wid in trusted_workflow_ids if isinstance(wid, int) and wid > 0)
    same_or_trusted_workflow = producing_run.get("workflow_id") in allowed_workflow_ids
    trusted_default_caller = (
        bool(default_branch)
        and producing_run.get("head_branch") == default_branch
        and ev in TRUSTED_DEFAULT_BRANCH_CALLER_EVENTS
    )
    return same_or_trusted_workflow or trusted_default_caller


def reconcile_retained_artifacts(
    *,
    ledger: ProgressLedger,
    expected_repo: str,
    current_run_id: int,
    default_branch: str | None,
    fetch_run_fn: Callable[[int], dict[str, Any]],
    list_artifacts_fn: Callable[[str], list[dict[str, Any]]],
    download_zip_fn: Callable[[int], bytes],
    skip_run_id: int | None = None,
    skip_artifact_name: str | None = None,
    trusted_workflow_ids: set[int] | frozenset[int] | None = None,
) -> dict[str, Any]:
    """Losslessly reconcile all authenticated retained ledgers and uncovered per-run snapshots.

    Raises RestoreDeferredError on any API, JSON, ZIP, or schema error so callers fail closed
    instead of publishing a partial or empty ledger. Uses reconcile-meta.json inside rolling
    ledger artifacts to skip already-covered artifacts without ever truncating uncovered history.
    """
    try:
        cur_json = fetch_run_fn(current_run_id)
    except Exception as exc:
        raise RestoreDeferredError(f"failed to query current workflow run {current_run_id}: {exc}") from exc
    if not isinstance(cur_json, dict) or not isinstance(cur_json.get("workflow_id"), int):
        raise RestoreDeferredError(f"missing trusted integer workflow_id on current workflow run {current_run_id}")
    current_workflow_id = cur_json["workflow_id"]
    resolved_default_branch = default_branch or (cur_json.get("repository") or {}).get("default_branch") or None

    seen_ids: set[int] = set()
    ledger_candidates: list[dict[str, Any]] = []
    per_run_candidates: list[dict[str, Any]] = []
    for query in (
        f"repos/{expected_repo}/actions/artifacts?name=work-item-progress-ledger&per_page=100",
        f"repos/{expected_repo}/actions/artifacts?per_page=100",
    ):
        try:
            items = list_artifacts_fn(query)
        except Exception as exc:
            raise RestoreDeferredError(f"failed to list repository artifacts via {query}: {exc}") from exc
        if not isinstance(items, list):
            raise RestoreDeferredError(f"unexpected artifact listing payload from {query}")
        for art in items:
            if not isinstance(art, dict):
                continue
            aid = art.get("id")
            if not isinstance(aid, int) or aid in seen_ids or art.get("expired", False):
                continue
            aname = str(art.get("name", ""))
            if aname == "work-item-progress-ledger" or aname.startswith("work-item-progress-ledger-"):
                seen_ids.add(aid)
                ledger_candidates.append(art)
            elif aname.startswith("work-item-progress-"):
                seen_ids.add(aid)
                per_run_candidates.append(art)

    ledger_candidates.sort(key=lambda a: (str(a.get("created_at", "")), int(a["id"])), reverse=True)
    per_run_candidates.sort(key=lambda a: (str(a.get("created_at", "")), int(a["id"])), reverse=True)

    run_cache: dict[int, dict[str, Any]] = {}
    rejected_untrusted = 0
    covered_ledger_ids: set[int] = set()
    covered_artifact_ids: set[int] = set()
    trusted_count = 0
    merged_count = 0

    def _authenticate(art: dict[str, Any]) -> bool:
        nonlocal rejected_untrusted
        art_wr = art.get("workflow_run") or {}
        wr_id = art_wr.get("id")
        if not isinstance(wr_id, int):
            rejected_untrusted += 1
            return False
        if (
            art_wr.get("repository_id") is not None
            and art_wr.get("head_repository_id") is not None
            and art_wr.get("head_repository_id") != art_wr.get("repository_id")
        ):
            rejected_untrusted += 1
            return False
        if wr_id not in run_cache:
            try:
                r_json = fetch_run_fn(wr_id)
            except Exception as exc:
                raise RestoreDeferredError(
                    f"failed to query producing workflow run {wr_id} for artifact {art.get('id')}: {exc}"
                ) from exc
            if not isinstance(r_json, dict):
                raise RestoreDeferredError(f"unexpected payload from producing workflow run {wr_id}")
            run_cache[wr_id] = r_json
        if not is_trusted_artifact_provenance(
            artifact=art,
            producing_run=run_cache[wr_id],
            expected_repo=expected_repo,
            expected_workflow_id=current_workflow_id,
            default_branch=resolved_default_branch,
            trusted_workflow_ids=trusted_workflow_ids,
        ):
            rejected_untrusted += 1
            return False
        return True

    def _download_and_merge(art: dict[str, Any], *, is_ledger: bool) -> None:
        nonlocal merged_count, trusted_count
        aid = int(art["id"])
        try:
            raw_zip = download_zip_fn(aid)
        except Exception as exc:
            raise RestoreDeferredError(
                f"failed to download trusted artifact {aid} ({art.get('name')}): {exc}"
            ) from exc
        if not raw_zip:
            raise RestoreDeferredError(f"empty download for trusted artifact {aid} ({art.get('name')})")
        try:
            with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                names = zf.namelist()
                if "ledger.json" in names:
                    data = json.loads(zf.read("ledger.json").decode("utf-8"))
                    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
                        raise RestoreDeferredError(f"malformed ledger.json in trusted artifact {aid}")
                    scoped = [
                        ev for ev in data["events"]
                        if isinstance(ev, dict) and str(ev.get("repository", "")).lower() == expected_repo.lower()
                    ]
                    merged_count += ledger.merge_events(scoped)
                elif "event.json" in names:
                    ev = json.loads(zf.read("event.json").decode("utf-8"))
                    if not isinstance(ev, dict):
                        raise RestoreDeferredError(f"malformed event.json in trusted artifact {aid}")
                    if str(ev.get("repository", "")).lower() == expected_repo.lower():
                        merged_count += ledger.merge_events([ev])
                else:
                    raise RestoreDeferredError(
                        f"trusted artifact {aid} contained neither ledger.json nor event.json"
                    )
                if is_ledger and "reconcile-meta.json" in names:
                    meta = json.loads(zf.read("reconcile-meta.json").decode("utf-8"))
                    if not isinstance(meta, dict):
                        raise RestoreDeferredError(f"malformed reconcile-meta.json in trusted artifact {aid}")
                    for mid in meta.get("mergedArtifactIds", []):
                        if isinstance(mid, int):
                            covered_artifact_ids.add(mid)
                    for lid in meta.get("mergedLedgerIds", []):
                        if isinstance(lid, int):
                            covered_ledger_ids.add(lid)
        except RestoreDeferredError:
            raise
        except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
            raise RestoreDeferredError(f"failed to parse trusted artifact {aid}: {exc}") from exc
        trusted_count += 1

    # 1. Reconcile newest uncovered trusted rolling ledgers first so covered snapshots are skipped cleanly
    for art in ledger_candidates:
        aid = int(art["id"])
        if aid in covered_ledger_ids:
            continue
        if not _authenticate(art):
            continue
        _download_and_merge(art, is_ledger=True)
        covered_ledger_ids.add(aid)

    # 2. Reconcile EVERY non-expired trusted per-run snapshot not yet covered by a reconciled ledger (no truncation)
    for art in per_run_candidates:
        aid = int(art["id"])
        if aid in covered_artifact_ids:
            continue
        art_wr = art.get("workflow_run") or {}
        if skip_artifact_name is not None:
            if str(art.get("name", "")) == skip_artifact_name and art_wr.get("id") == current_run_id:
                covered_artifact_ids.add(aid)
                continue
        elif skip_run_id is not None and art_wr.get("id") == skip_run_id:
            covered_artifact_ids.add(aid)
            continue
        if not _authenticate(art):
            continue
        _download_and_merge(art, is_ledger=False)
        covered_artifact_ids.add(aid)

    active_ledger_ids = {int(a["id"]) for a in ledger_candidates}
    active_per_run_ids = {int(a["id"]) for a in per_run_candidates}
    return {
        "mergedCount": merged_count,
        "trustedCount": trusted_count,
        "rejectedUntrusted": rejected_untrusted,
        "mergedArtifactIds": sorted(covered_artifact_ids & active_per_run_ids),
        "mergedLedgerIds": sorted(covered_ledger_ids & active_ledger_ids),
    }


def summarize_commit_validations(
    *,
    workflow_runs: list[dict[str, Any]],
    check_runs: list[dict[str, Any]],
    expected_repo: str,
    exclude_run_id: int | None = None,
    exclude_workflow_id: int | None = None,
) -> str:
    """Reduce commit workflow runs and check-runs using only the latest execution per workflow/context.

    Excludes the capturing workflow run by exact run/workflow ID as well as progress helper names.
    Returns 'failed', 'pending', or 'passed'.
    """
    latest_runs: dict[tuple[Any, str], tuple[tuple[int, int, str, int], dict[str, Any]]] = {}
    for wr in workflow_runs:
        if not isinstance(wr, dict):
            continue
        if exclude_run_id is not None and wr.get("id") == exclude_run_id:
            continue
        if exclude_workflow_id is not None and wr.get("workflow_id") == exclude_workflow_id:
            continue
        wname = (wr.get("name") or "").lower()
        if "work-item progress" in wname:
            continue
        wr_head = wr.get("head_repository") or {}
        if wr_head.get("fork", False) or (wr_head.get("full_name") or "").lower() != expected_repo.lower():
            continue
        wf_key = (wr.get("workflow_id") if wr.get("workflow_id") is not None else wname, (wr.get("event") or "").lower())
        rank = (
            int(wr.get("run_number") or 0),
            int(wr.get("run_attempt") or 0),
            str(wr.get("created_at") or ""),
            int(wr.get("id") or 0),
        )
        prev = latest_runs.get(wf_key)
        if prev is None or rank >= prev[0]:
            latest_runs[wf_key] = (rank, wr)

    latest_checks: dict[tuple[Any, str], tuple[tuple[int, int, str], dict[str, Any]]] = {}
    for cr in check_runs:
        if not isinstance(cr, dict):
            continue
        cname = (cr.get("name") or "").lower()
        if "capture-progress" in cname or "reconcile-ledger" in cname or "work-item progress" in cname:
            continue
        app_id = (cr.get("app") or {}).get("id")
        ck_key = (app_id, cname)
        ts = str(cr.get("started_at") or cr.get("completed_at") or "")
        cstatus = (cr.get("status") or "").lower()
        rank = (
            int(cr.get("id") or 0),
            1 if (not ts and cstatus != "completed") else 0,
            ts,
        )
        prev = latest_checks.get(ck_key)
        if prev is None or rank >= prev[0]:
            latest_checks[ck_key] = (rank, cr)

    any_failed = False
    any_pending = False
    for _, wr in latest_runs.values():
        if (wr.get("status") or "").lower() != "completed":
            any_pending = True
        elif (wr.get("conclusion") or "").lower() not in ("success", "neutral", "skipped"):
            any_failed = True
    for _, cr in latest_checks.values():
        if (cr.get("status") or "").lower() != "completed":
            any_pending = True
        elif (cr.get("conclusion") or "").lower() not in ("success", "neutral", "skipped"):
            any_failed = True

    if any_failed:
        return "failed"
    if any_pending:
        return "pending"
    return "passed"


def derive_effective_review_event(
    *,
    reviews: list[dict[str, Any]],
    commit_sha: str,
) -> str:
    """Recompute effective PR review event from full review history for commit_sha.

    Ignores comment-only submissions. Dismissals revoke prior decisions for that reviewer.
    Approvals apply only to commit_sha; active changes_requested blocks until approved or dismissed.
    Returns 'review_changes_requested', 'review_approved', or 'review_requested'.
    """
    ordered = sorted(
        (r for r in reviews if isinstance(r, dict)),
        key=lambda r: (str(r.get("submitted_at") or ""), int(r.get("id") or 0)),
    )
    by_reviewer: dict[str, tuple[str, str]] = {}
    for rev in ordered:
        state = (rev.get("state") or "").lower()
        if state not in ("approved", "changes_requested", "dismissed"):
            continue
        user = rev.get("user") or {}
        reviewer_key = str(user.get("id") or user.get("login") or f"anon-{rev.get('id', 0)}")
        rev_sha = str(rev.get("commit_id") or "")
        if state == "dismissed":
            by_reviewer[reviewer_key] = ("dismissed", rev_sha)
        else:
            by_reviewer[reviewer_key] = (state, rev_sha)

    if any(st == "changes_requested" for st, _ in by_reviewer.values()):
        return "review_changes_requested"
    if any(st == "approved" and sha == commit_sha for st, sha in by_reviewer.values()):
        return "review_approved"
    return "review_requested"


def _facts_for_event(event_type: str, acceptance_outcome: str | None = None) -> dict[str, str | None]:
    facts: dict[str, str | None] = {domain: None for domain in FACT_DOMAINS}
    mapping: dict[str, tuple[str, str]] = {
        "pr_drafted": ("code", "draft"),
        "pr_opened": ("code", "open"),
        "pr_ready_for_review": ("code", "open"),
        "pr_reopened": ("code", "open"),
        "pr_merged": ("code", "merged"),
        "pr_closed_unmerged": ("code", "closed_unmerged"),
        "review_requested": ("review", "requested"),
        "review_changes_requested": ("review", "changes_requested"),
        "review_approved": ("review", "approved"),
        "checks_passed": ("validation", "passed"),
        "checks_failed": ("validation", "failed"),
        "deployment_started": ("deployment", "in_progress"),
        "deployment_succeeded": ("deployment", "succeeded"),
        "deployment_failed": ("deployment", "failed"),
        "rollback_completed": ("deployment", "rolled_back"),
        "hosted_verification_passed": ("verification", "passed"),
        "hosted_verification_failed": ("verification", "failed"),
    }
    if event_type in mapping:
        domain, val = mapping[event_type]
        facts[domain] = val
        if event_type == "rollback_completed":
            facts["verification"] = "passed"
    elif event_type == "acceptance_recorded":
        outcome = acceptance_outcome or "accepted"
        if outcome not in ("pending", "accepted", "rejected"):
            raise ProgressError(f"invalid acceptance outcome: {outcome!r}")
        facts["acceptance"] = outcome
    return facts


def build_progress_event(
    *,
    event_type: str,
    event_time: str,
    repository: str,
    commit_sha: str,
    work_items: list[str],
    linkage: dict[str, Any],
    sequence: int = 0,
    synthetic: bool = False,
    pr: dict[str, Any] | None = None,
    artifact: dict[str, Any] | None = None,
    environment: dict[str, Any] | None = None,
    evidence_links: list[str] | None = None,
    summary: str = "",
    acceptance_outcome: str | None = None,
) -> dict[str, Any]:
    """Build and validate a canonical, content-addressed work-item progress event."""
    if event_type not in EVENT_TYPES:
        raise ProgressError(f"unsupported eventType: {event_type!r}")
    _parse_utc_ns(event_time)
    if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
        raise ProgressError("sequence must be a non-negative integer")
    if not isinstance(repository, str) or REPO_RE.fullmatch(repository) is None:
        raise ProgressError(f"invalid repository: {repository!r}")
    if not isinstance(commit_sha, str) or SHA40_RE.fullmatch(commit_sha) is None:
        raise ProgressError(f"invalid commitSha: {commit_sha!r}")

    clean_items: list[str] = []
    for k in work_items:
        if not isinstance(k, str) or KEY_RE.fullmatch(k) is None:
            raise ProgressError(f"invalid work-item key: {k!r}")
        if k not in clean_items:
            clean_items.append(k)

    clean_pr = None
    if pr is not None:
        pr_num = pr.get("number")
        if not isinstance(pr_num, int) or isinstance(pr_num, bool) or pr_num < 1:
            raise ProgressError("pr.number must be a positive integer")
        pr_url = str(pr.get("url", ""))
        if not HTTPS_URL_RE.fullmatch(pr_url):
            raise ProgressError("pr.url must be HTTPS")
        pr_state = pr.get("state")
        if pr_state not in ("draft", "open", "merged", "closed_unmerged"):
            raise ProgressError(f"invalid pr.state: {pr_state!r}")
        clean_pr = {
            "number": pr_num,
            "url": pr_url,
            "title": _sanitize_text(pr.get("title", ""), max_chars=MAX_TITLE_CHARS),
            "headBranch": _sanitize_text(pr.get("headBranch", ""), max_chars=MAX_BRANCH_CHARS),
            "baseBranch": _sanitize_text(pr.get("baseBranch", "main"), max_chars=MAX_BRANCH_CHARS),
            "mergeStrategy": pr.get("mergeStrategy"),
            "state": pr_state,
        }

    clean_artifact = None
    if artifact is not None:
        name = _sanitize_text(artifact.get("name", ""), max_chars=256)
        digest = artifact.get("digest", "")
        src = artifact.get("sourceRevision", commit_sha)
        prior = artifact.get("priorDigest")
        if not name or not SHA256_RE.fullmatch(str(digest)) or not SHA40_RE.fullmatch(str(src)):
            raise ProgressError("artifact requires valid name, sha256 digest, and 40-hex sourceRevision")
        if prior is not None and not SHA256_RE.fullmatch(str(prior)):
            raise ProgressError("artifact.priorDigest must be sha256 or null")
        clean_artifact = {
            "name": name,
            "digest": digest,
            "priorDigest": prior,
            "sourceRevision": src,
        }

    clean_env = None
    if environment is not None:
        ename = _sanitize_text(environment.get("name", ""), max_chars=128)
        if not ename:
            raise ProgressError("environment.name is required")
        eurl = environment.get("url")
        if eurl is not None and not HTTPS_URL_RE.fullmatch(str(eurl)):
            raise ProgressError("environment.url must be HTTPS or null")
        clean_env = {
            "name": ename,
            "deploymentId": (
                _sanitize_text(str(environment["deploymentId"]), max_chars=128)
                if environment.get("deploymentId") is not None
                else None
            ),
            "url": eurl,
        }
        raw_covered = environment.get("coveredCommits")
        if raw_covered is not None:
            if not isinstance(raw_covered, list):
                raise ProgressError("environment.coveredCommits must be a list of 40-hex commit SHAs")
            clean_covered: list[str] = []
            for csha in raw_covered:
                if not isinstance(csha, str) or SHA40_RE.fullmatch(csha) is None:
                    raise ProgressError(f"invalid coveredCommit SHA: {csha!r}")
                if csha not in clean_covered:
                    clean_covered.append(csha)
            clean_env["coveredCommits"] = clean_covered

    clean_links: list[str] = []
    for link in (evidence_links or []):
        if isinstance(link, str) and HTTPS_URL_RE.fullmatch(link) and link not in clean_links:
            clean_links.append(link)
        if len(clean_links) >= MAX_EVIDENCE_LINKS:
            break

    facts = _facts_for_event(event_type, acceptance_outcome=acceptance_outcome)

    identity_tuple: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "eventType": event_type,
        "eventTime": event_time,
        "sequence": sequence,
        "repository": repository,
        "commitSha": commit_sha,
        "prNumber": clean_pr["number"] if clean_pr else None,
        "environment": clean_env["name"] if clean_env else None,
        "deploymentId": clean_env["deploymentId"] if clean_env else None,
        "artifactDigest": clean_artifact["digest"] if clean_artifact else None,
        "workItems": clean_items,
        "facts": facts,
    }
    if clean_env and clean_env.get("coveredCommits"):
        identity_tuple["coveredCommits"] = sorted(clean_env["coveredCommits"])
    event_id = "sha256:" + hashlib.sha256(_canonical_json(identity_tuple)).hexdigest()
    idempotency_key = (
        f"{repository}:{clean_pr['number'] if clean_pr else 'no-pr'}:"
        f"{clean_env['name'] if clean_env else 'no-env'}:{event_type}:{commit_sha[:12]}:{event_id[7:19]}"
    )

    return {
        "schemaVersion": SCHEMA_VERSION,
        "eventId": event_id,
        "idempotencyKey": idempotency_key,
        "eventType": event_type,
        "eventTime": event_time,
        "sequence": sequence,
        "synthetic": bool(synthetic),
        "repository": repository,
        "commitSha": commit_sha,
        "pr": clean_pr,
        "artifact": clean_artifact,
        "environment": clean_env,
        "workItems": clean_items,
        "linkage": deepcopy(linkage),
        "facts": facts,
        "summary": _sanitize_text(summary, max_chars=MAX_TEXT_CHARS),
        "evidenceLinks": clean_links,
        "authority": dict(ZERO_AUTHORITY),
    }


def carry_linkage_from_pr_or_commit(
    *,
    pr_linkage: dict[str, Any] | None = None,
    merge_commit_message: str = "",
) -> dict[str, Any]:
    """Carry work-item linkage into release/deployment records across squash/merge/rebase."""
    if pr_linkage and pr_linkage.get("workItems"):
        return {
            "workItems": list(pr_linkage["workItems"]),
            "linkage": {
                "source": "explicit_input",
                "exemptReason": None,
                "warnings": [],
                "conflicts": [],
                "malformed": [],
            },
        }
    return extract_work_item_linkage(
        commit_messages=[merge_commit_message] if merge_commit_message else [],
        allow_unlinked=True,
    )


class ProgressLedger:
    """Durable append-only progress ledger with idempotency, monotonic ordering, and multi-PR reduction."""

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        if state is None:
            self.state: dict[str, Any] = {
                "schemaVersion": LEDGER_SCHEMA_VERSION,
                "seenEventIds": [],
                "events": [],
                "workItems": {},
                "deliveryLedger": {},
                "auditLog": [],
            }
        else:
            self.state = deepcopy(state)

    @classmethod
    def load(cls, path: Path) -> "ProgressLedger":
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schemaVersion") != LEDGER_SCHEMA_VERSION:
            raise ProgressError("unsupported ledger schemaVersion")
        return cls(data)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.state, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def append_jsonl(self, jsonl_path: Path, event: dict[str, Any]) -> None:
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")

    def work_items_for_commit(self, repository: str, commit_sha: str) -> list[str]:
        """Return currently linked work items associated with a repository commit SHA (including superseded PR heads)."""
        current: list[str] = []
        matched_pr_slot = False
        for wi, rec in self.state.get("workItems", {}).items():
            for pr_slot in (rec.get("pullRequests") or {}).values():
                if pr_slot.get("repository") == repository and (
                    pr_slot.get("commitSha") == commit_sha
                    or commit_sha in (pr_slot.get("supersededCommits") or [])
                ):
                    matched_pr_slot = True
                    if wi != "_UNLINKED_" and wi not in current:
                        current.append(wi)
        if matched_pr_slot:
            return current
        found: list[str] = []
        for ev in self.state["events"]:
            if ev.get("repository") == repository and ev.get("commitSha") == commit_sha:
                for wi in ev.get("workItems", []):
                    if wi not in found:
                        found.append(wi)
        return found

    def pr_for_commit(self, repository: str, commit_sha: str) -> dict[str, Any] | None:
        """Return the latest retained PR object associated with a repository commit SHA."""
        ordered = sorted(
            self.state["events"],
            key=lambda e: (_parse_utc_ns(e["eventTime"]), int(e["sequence"]), e["eventId"]),
            reverse=True,
        )
        for ev in ordered:
            if (
                ev.get("repository") == repository
                and ev.get("commitSha") == commit_sha
                and isinstance(ev.get("pr"), dict)
            ):
                return deepcopy(ev["pr"])
        return None

    def merged_commits_for_repo(self, repository: str) -> list[str]:
        """Return unique merged PR commit SHAs recorded for repository."""
        found: list[str] = []
        for ev in self.state["events"]:
            if (
                ev.get("repository") == repository
                and (ev.get("facts") or {}).get("code") == "merged"
                and isinstance(ev.get("commitSha"), str)
                and ev["commitSha"] not in found
            ):
                found.append(ev["commitSha"])
        return found

    def merge_events(self, events: list[dict[str, Any]]) -> int:
        """Losslessly merge events from concurrent/prior ledgers, deduplicating by eventId."""
        added = 0
        for ev in events:
            eid = ev.get("eventId")
            if not eid or eid in self.state["seenEventIds"]:
                continue
            self.state["seenEventIds"].append(eid)
            self.state["events"].append(deepcopy(ev))
            self.state["deliveryLedger"].setdefault(
                eid,
                {
                    "eventId": eid,
                    "idempotencyKey": ev["idempotencyKey"],
                    "originalEventTime": ev["eventTime"],
                    "status": "PENDING",
                    "attempts": 0,
                    "lastError": None,
                    "externalJiraWriteExecuted": False,
                },
            )
            added += 1
        if added:
            self._rebuild_work_items()
        return added

    def _apply_event_in_order(self, event: dict[str, Any]) -> tuple[list[str], list[str]]:
        """Apply one event in canonical (eventTime, sequence, eventId) order to materialized state."""
        event_id = event["eventId"]
        event_ns = _parse_utc_ns(event["eventTime"])
        seq = int(event["sequence"])
        applied_domains: list[str] = []
        stale_domains: list[str] = []

        target_items = event["workItems"] or ["_UNLINKED_"]
        target_set = set(target_items)
        detached_records: list[dict[str, Any]] = []
        existing_pr_slot: dict[str, Any] | None = None
        if event.get("pr") is not None:
            pr_key = f"{event['repository']}#{event['pr']['number']}"
            for other_rec in self.state["workItems"].values():
                if pr_key in other_rec["pullRequests"]:
                    existing_pr_slot = deepcopy(other_rec["pullRequests"][pr_key])
                    break
            if event["facts"].get("code") is not None:
                for other_wi, other_rec in self.state["workItems"].items():
                    if other_wi not in target_set and pr_key in other_rec["pullRequests"]:
                        other_rec["pullRequests"].pop(pr_key)
                        detached_records.append(other_rec)

        for wi in target_items:
            record = self.state["workItems"].setdefault(
                wi,
                {
                    "workItem": wi,
                    "synthetic": bool(event["synthetic"]),
                    "pullRequests": {},
                    "environments": {},
                    "acceptance": {"status": "pending", "eventId": None, "eventTime": None, "sequence": -1},
                    "allLinkedPRsMerged": False,
                    "readyForAcceptanceReview": False,
                    "workItemDone": False,
                    "evidenceLinks": [],
                },
            )
            for link in event.get("evidenceLinks", []):
                if link not in record["evidenceLinks"]:
                    record["evidenceLinks"].append(link)

            # PR-scoped facts: code/review/validation bound to exact current PR commitSha
            if event.get("pr") is not None:
                pr_key = f"{event['repository']}#{event['pr']['number']}"
                code_val = event["facts"].get("code")
                if pr_key not in record["pullRequests"] and existing_pr_slot is not None and code_val is None:
                    stale_domains.append(f"{wi}:{pr_key}:obsolete-pr-linkage")
                    pr_slot = None
                else:
                    if pr_key not in record["pullRequests"] and existing_pr_slot is not None:
                        record["pullRequests"][pr_key] = deepcopy(existing_pr_slot)
                    pr_slot = record["pullRequests"].setdefault(
                        pr_key,
                        {
                            "repository": event["repository"],
                            "number": event["pr"]["number"],
                            "url": event["pr"]["url"],
                            "headBranch": event["pr"]["headBranch"],
                            "commitSha": event["commitSha"],
                            "supersededCommits": [],
                            "validatedCommitSha": None,
                            "reviewedCommitSha": None,
                            "facts": {
                                "code": None,
                                "review": None,
                                "validation": None,
                            },
                            "watermarks": {},
                        },
                    )
                if pr_slot is not None and code_val is not None:
                    prev_code = pr_slot["facts"]["code"]
                    prev_commit = pr_slot["commitSha"]
                    pr_slot["facts"]["code"] = code_val
                    if prev_commit != event["commitSha"]:
                        if prev_commit not in pr_slot["supersededCommits"]:
                            pr_slot["supersededCommits"].append(prev_commit)
                        if event["commitSha"] in pr_slot["supersededCommits"]:
                            pr_slot["supersededCommits"].remove(event["commitSha"])
                        pr_slot["commitSha"] = event["commitSha"]
                        if pr_slot.get("validatedCommitSha") != event["commitSha"]:
                            pr_slot["facts"]["validation"] = "pending"
                            pr_slot["validatedCommitSha"] = None
                        if code_val != "merged" and pr_slot.get("reviewedCommitSha") != event["commitSha"]:
                            pr_slot["facts"]["review"] = "none"
                            pr_slot["reviewedCommitSha"] = None
                    if not (
                        prev_code == "merged"
                        and code_val == "merged"
                        and prev_commit == event["commitSha"]
                        and "code" in pr_slot["watermarks"]
                    ):
                        pr_slot["watermarks"]["code"] = {
                            "ns": event_ns,
                            "seq": seq,
                            "eventTime": event["eventTime"],
                            "eventId": event_id,
                        }
                    applied_domains.append(f"{wi}:{pr_key}:code={code_val}")

                if pr_slot is not None:
                    for domain, rev_field in (("review", "reviewedCommitSha"), ("validation", "validatedCommitSha")):
                        val = event["facts"].get(domain)
                        if val is None:
                            continue
                        if event["commitSha"] != pr_slot["commitSha"]:
                            if event["commitSha"] in pr_slot["supersededCommits"]:
                                stale_domains.append(f"{wi}:{pr_key}:{domain}-superseded-commit")
                                continue
                            if pr_slot["facts"]["code"] is not None:
                                # A check/review for a different non-superseded commit must not rewind the PR's current commit
                                stale_domains.append(f"{wi}:{pr_key}:{domain}-commit-mismatch")
                                continue
                        pr_slot["facts"][domain] = val
                        pr_slot[rev_field] = event["commitSha"]
                        pr_slot["watermarks"][domain] = {
                            "ns": event_ns,
                            "seq": seq,
                            "eventTime": event["eventTime"],
                            "eventId": event_id,
                        }
                        applied_domains.append(f"{wi}:{pr_key}:{domain}={val}")

            # Environment-scoped facts: deployment & verification bound to exact candidate
            if event.get("environment") is not None:
                self._apply_environment_event(
                    wi=wi,
                    record=record,
                    event=event,
                    event_id=event_id,
                    event_ns=event_ns,
                    seq=seq,
                    applied_domains=applied_domains,
                    stale_domains=stale_domains,
                )

            acc_val = event["facts"].get("acceptance")
            if acc_val is not None:
                acc_env = event.get("environment") or {}
                acc_art = event.get("artifact")
                record["acceptance"] = {
                    "status": acc_val,
                    "eventId": event_id,
                    "eventTime": event["eventTime"],
                    "sequence": seq,
                    "repository": event["repository"],
                    "commitSha": event["commitSha"],
                    "environment": acc_env.get("name") if isinstance(acc_env, dict) else None,
                    "deploymentId": acc_env.get("deploymentId") if isinstance(acc_env, dict) else None,
                    "artifactDigest": acc_art["digest"] if isinstance(acc_art, dict) else None,
                    "coveredCommits": list(acc_env.get("coveredCommits") or []) if isinstance(acc_env, dict) else [],
                }
                applied_domains.append(f"{wi}:acceptance={acc_val}")

            self._recompute_work_item_readiness(record)

        # Propagate physical environment replacement to prior occupants of the same repo:environment
        if event.get("environment") is not None and (
            event["facts"].get("deployment") is not None or event["facts"].get("verification") is not None
        ):
            env_key = f"{event['repository']}:{event['environment']['name']}"
            target_env_applied = any(
                f":{env_key}:deployment=" in d or f":{env_key}:verification=" in d
                for d in applied_domains
            )
            if target_env_applied:
                ver_only = (
                    event["facts"].get("deployment") is None
                    and event["facts"].get("verification") is not None
                )
                for other_wi, other_rec in self.state["workItems"].items():
                    if other_wi not in target_set and env_key in other_rec["environments"]:
                        self._apply_environment_event(
                            wi=other_wi,
                            record=other_rec,
                            event=event,
                            event_id=event_id,
                            event_ns=event_ns,
                            seq=seq,
                            applied_domains=None,
                            stale_domains=None,
                            allow_verification_replacement=ver_only,
                        )
                        self._recompute_work_item_readiness(other_rec)

        for detached_rec in detached_records:
            self._recompute_work_item_readiness(detached_rec)

        return applied_domains, stale_domains

    @staticmethod
    def _apply_environment_event(
        *,
        wi: str,
        record: dict[str, Any],
        event: dict[str, Any],
        event_id: str,
        event_ns: int,
        seq: int,
        applied_domains: list[str] | None,
        stale_domains: list[str] | None,
        allow_verification_replacement: bool = False,
    ) -> None:
        env_key = f"{event['repository']}:{event['environment']['name']}"
        ev_art = event.get("artifact")
        ev_art_digest = ev_art["digest"] if isinstance(ev_art, dict) else None
        ev_dep_id = event["environment"].get("deploymentId")
        ev_covered = list(event["environment"].get("coveredCommits") or [])
        env_slot = record["environments"].setdefault(
            env_key,
            {
                "repository": event["repository"],
                "environment": event["environment"]["name"],
                "commitSha": event["commitSha"],
                "deploymentId": ev_dep_id,
                "supersededDeploymentIds": [],
                "supersededCommits": [],
                "coveredCommits": [],
                "artifact": deepcopy(ev_art) if ev_art is not None else None,
                "verifiedCommitSha": None,
                "verifiedArtifactDigest": None,
                "verifiedDeploymentId": None,
                "facts": {
                    "deployment": None,
                    "verification": None,
                },
                "watermarks": {},
            },
        )
        env_slot.setdefault("supersededCommits", [])
        dep_val = event["facts"].get("deployment")
        ver_val = event["facts"].get("verification")
        if dep_val is not None:
            if ev_dep_id is not None and ev_dep_id in env_slot["supersededDeploymentIds"]:
                if stale_domains is not None:
                    stale_domains.append(f"{wi}:{env_key}:deployment-superseded-id")
            else:
                prev_commit = env_slot["commitSha"]
                prev_dep_id = env_slot.get("deploymentId")
                prev_art_digest = (
                    env_slot["artifact"]["digest"]
                    if isinstance(env_slot.get("artifact"), dict)
                    else None
                )
                candidate_changed = (
                    prev_commit != event["commitSha"]
                    or (ev_dep_id is not None and prev_dep_id is not None and prev_dep_id != ev_dep_id)
                    or (ev_art_digest is not None and prev_art_digest != ev_art_digest)
                )
                if (
                    candidate_changed
                    and prev_dep_id is not None
                    and prev_dep_id != ev_dep_id
                    and prev_dep_id not in env_slot["supersededDeploymentIds"]
                ):
                    env_slot["supersededDeploymentIds"].append(prev_dep_id)
                if prev_commit != event["commitSha"] and prev_commit not in env_slot["supersededCommits"]:
                    env_slot["supersededCommits"].append(prev_commit)
                if event["commitSha"] in env_slot["supersededCommits"]:
                    env_slot["supersededCommits"].remove(event["commitSha"])
                env_slot["facts"]["deployment"] = dep_val
                env_slot["commitSha"] = event["commitSha"]
                if ev_dep_id is not None:
                    env_slot["deploymentId"] = ev_dep_id
                elif candidate_changed:
                    env_slot["deploymentId"] = None
                if candidate_changed:
                    env_slot["coveredCommits"] = list(ev_covered)
                else:
                    for csha in ev_covered:
                        if csha not in env_slot["coveredCommits"]:
                            env_slot["coveredCommits"].append(csha)
                if ev_art is not None:
                    env_slot["artifact"] = deepcopy(ev_art)
                elif candidate_changed:
                    env_slot["artifact"] = None
                env_slot["watermarks"]["deployment"] = {
                    "ns": event_ns,
                    "seq": seq,
                    "eventTime": event["eventTime"],
                    "eventId": event_id,
                }
                if applied_domains is not None:
                    applied_domains.append(f"{wi}:{env_key}:deployment={dep_val}")
                if dep_val in ("in_progress", "failed") or (
                    dep_val == "succeeded" and (
                        candidate_changed
                        or env_slot.get("verifiedCommitSha") != event["commitSha"]
                        or (ev_dep_id is not None and env_slot.get("verifiedDeploymentId") != ev_dep_id)
                        or (ev_art_digest is not None and env_slot.get("verifiedArtifactDigest") != ev_art_digest)
                    )
                ):
                    env_slot["facts"]["verification"] = "none"
                    env_slot["verifiedCommitSha"] = None
                    env_slot["verifiedArtifactDigest"] = None
                    env_slot["verifiedDeploymentId"] = None

        if ver_val is not None:
            current_art_digest = (
                env_slot["artifact"]["digest"]
                if isinstance(env_slot.get("artifact"), dict)
                else None
            )
            current_dep_id = env_slot.get("deploymentId")
            is_superseded_dep = ev_dep_id is not None and ev_dep_id in env_slot["supersededDeploymentIds"]
            is_superseded_commit = (
                event["commitSha"] in env_slot["supersededCommits"]
                and env_slot["commitSha"] != event["commitSha"]
            )
            can_replace_via_verification = (
                env_slot["facts"]["deployment"] is None
                or (allow_verification_replacement and not is_superseded_commit)
            )
            matches_current = (
                not is_superseded_dep
                and (
                    can_replace_via_verification
                    or (
                        env_slot["commitSha"] == event["commitSha"]
                        and (
                            ev_dep_id is None
                            or current_dep_id is None
                            or ev_dep_id == current_dep_id
                        )
                        and (
                            ev_art_digest is None
                            or current_art_digest is None
                            or ev_art_digest == current_art_digest
                        )
                    )
                )
            )
            if not matches_current:
                if stale_domains is not None:
                    stale_domains.append(f"{wi}:{env_key}:verification-revision-mismatch")
            else:
                if can_replace_via_verification:
                    ver_candidate_changed = (
                        env_slot["commitSha"] != event["commitSha"]
                        or (ev_dep_id is not None and current_dep_id is not None and ev_dep_id != current_dep_id)
                        or (ev_art_digest is not None and current_art_digest is not None and ev_art_digest != current_art_digest)
                    )
                    if ver_candidate_changed:
                        if (
                            current_dep_id is not None
                            and current_dep_id != ev_dep_id
                            and current_dep_id not in env_slot["supersededDeploymentIds"]
                        ):
                            env_slot["supersededDeploymentIds"].append(current_dep_id)
                        if (
                            env_slot["commitSha"] != event["commitSha"]
                            and env_slot["commitSha"] not in env_slot["supersededCommits"]
                        ):
                            env_slot["supersededCommits"].append(env_slot["commitSha"])
                        if env_slot["facts"]["deployment"] is not None:
                            env_slot["facts"]["deployment"] = None
                        env_slot["coveredCommits"] = []
                        env_slot["deploymentId"] = ev_dep_id
                        env_slot["artifact"] = deepcopy(ev_art) if ev_art is not None else None
                        current_dep_id = ev_dep_id
                        current_art_digest = ev_art_digest
                    else:
                        if ev_dep_id is not None:
                            env_slot["deploymentId"] = ev_dep_id
                        if ev_art is not None:
                            env_slot["artifact"] = deepcopy(ev_art)
                    env_slot["commitSha"] = event["commitSha"]
                for csha in ev_covered:
                    if csha not in env_slot["coveredCommits"]:
                        env_slot["coveredCommits"].append(csha)
                env_slot["facts"]["verification"] = ver_val
                env_slot["verifiedCommitSha"] = event["commitSha"]
                env_slot["verifiedArtifactDigest"] = ev_art_digest or current_art_digest
                env_slot["verifiedDeploymentId"] = ev_dep_id or current_dep_id
                env_slot["watermarks"]["verification"] = {
                    "ns": event_ns,
                    "seq": seq,
                    "eventTime": event["eventTime"],
                    "eventId": event_id,
                }
                if applied_domains is not None:
                    applied_domains.append(f"{wi}:{env_key}:verification={ver_val}")

    @staticmethod
    def _recompute_work_item_readiness(record: dict[str, Any]) -> None:
        prs = list(record["pullRequests"].values())
        envs = list(record["environments"].values())
        all_merged = bool(prs) and all(p["facts"]["code"] == "merged" for p in prs)
        any_validation_failed = any(p["facts"]["validation"] == "failed" for p in prs)

        all_merged_by_repo: dict[str, list[tuple[tuple[int, int], str]]] = {}
        max_merge_key: tuple[int, int] = (-1, -1)
        for p in prs:
            if p["facts"]["code"] == "merged":
                wm = p["watermarks"].get("code") or {}
                mkey = (int(wm.get("ns", 0)), int(wm.get("seq", 0)))
                if mkey > max_merge_key:
                    max_merge_key = mkey
                all_merged_by_repo.setdefault(p["repository"], []).append((mkey, p["commitSha"]))

        def _env_self_verified(env_rec: dict[str, Any]) -> bool:
            dep_state = env_rec["facts"]["deployment"]
            if dep_state not in (None, "succeeded", "rolled_back"):
                return False
            if env_rec["facts"]["verification"] != "passed":
                return False
            if env_rec.get("verifiedCommitSha") != env_rec["commitSha"]:
                return False
            if env_rec.get("deploymentId") is not None and env_rec.get("verifiedDeploymentId") != env_rec.get("deploymentId"):
                return False
            art = env_rec.get("artifact")
            if isinstance(art, dict) and env_rec.get("verifiedArtifactDigest") != art["digest"]:
                return False
            return True

        def _env_ver_key(env_rec: dict[str, Any]) -> tuple[int, int]:
            ver_wm = env_rec["watermarks"].get("verification") or {}
            return (int(ver_wm.get("ns", 0)), int(ver_wm.get("seq", 0)))

        def _env_covers_merge(env_rec: dict[str, Any], mkey: tuple[int, int], msha: str) -> bool:
            if not _env_self_verified(env_rec):
                return False
            if _env_ver_key(env_rec) < mkey:
                return False
            if env_rec["facts"]["deployment"] == "rolled_back":
                return True
            return env_rec["commitSha"] == msha or msha in env_rec.get("coveredCommits", [])

        covering_ver_keys: list[tuple[int, int]] = []
        all_linked_merges_verified = bool(all_merged_by_repo)
        for repo_name, merges in all_merged_by_repo.items():
            repo_envs = [e for e in envs if e["repository"] == repo_name]
            for mkey, msha in merges:
                matching_envs = [e for e in repo_envs if _env_covers_merge(e, mkey, msha)]
                if not matching_envs:
                    all_linked_merges_verified = False
                else:
                    covering_ver_keys.extend(_env_ver_key(e) for e in matching_envs)

        any_env_unhealthy_or_pending = any(
            e["facts"]["deployment"] in ("in_progress", "failed")
            or e["facts"]["verification"] == "failed"
            or (e["facts"]["deployment"] == "succeeded" and not _env_self_verified(e))
            for e in envs
        )
        max_ver_key = max(covering_ver_keys, default=(-1, -1))
        acc = record["acceptance"]
        acc_valid_for_current = False
        if acc["status"] == "accepted" and acc.get("eventTime"):
            acc_key = (_parse_utc_ns(acc["eventTime"]), int(acc.get("sequence", 0)))
            time_ok = acc_key >= max_merge_key and acc_key >= max_ver_key
            target_ok = True
            acc_repo = acc.get("repository")
            acc_commit = acc.get("commitSha")
            acc_env_name = acc.get("environment")
            acc_dep_id = acc.get("deploymentId")
            acc_art_digest = acc.get("artifactDigest")
            acc_covered = list(acc.get("coveredCommits") or [])

            if acc_env_name and acc_repo:
                env_rec = record["environments"].get(f"{acc_repo}:{acc_env_name}")
                if env_rec is None or not _env_self_verified(env_rec):
                    target_ok = False
                else:
                    if acc_commit and env_rec["commitSha"] != acc_commit:
                        target_ok = False
                    if acc_dep_id is not None and (
                        env_rec.get("deploymentId") != acc_dep_id
                        or acc_dep_id in env_rec.get("supersededDeploymentIds", [])
                    ):
                        target_ok = False
                    env_art = env_rec.get("artifact")
                    if acc_art_digest is not None and isinstance(env_art, dict) and env_art["digest"] != acc_art_digest:
                        target_ok = False
            elif acc_dep_id is not None:
                if any(acc_dep_id in e.get("supersededDeploymentIds", []) for e in envs):
                    target_ok = False
                elif envs and not any(
                    _env_self_verified(e) and e.get("deploymentId") == acc_dep_id for e in envs
                ):
                    target_ok = False

            if target_ok and acc_repo and acc_repo in all_merged_by_repo and acc_commit:
                latest_mkey, latest_msha = max(all_merged_by_repo[acc_repo], key=lambda item: item[0])
                repo_envs = [e for e in envs if e["repository"] == acc_repo]
                if (
                    acc_commit != latest_msha
                    and latest_msha not in acc_covered
                    and not any(
                        _env_covers_merge(e, latest_mkey, latest_msha) and e["commitSha"] == acc_commit
                        for e in repo_envs
                    )
                ):
                    target_ok = False

            acc_valid_for_current = time_ok and target_ok

        record["allLinkedPRsMerged"] = all_merged
        record["readyForAcceptanceReview"] = (
            all_merged
            and not any_validation_failed
            and all_linked_merges_verified
            and not any_env_unhealthy_or_pending
        )
        record["workItemDone"] = (
            record["readyForAcceptanceReview"] and acc_valid_for_current
        )

    def _rebuild_work_items(self) -> dict[str, tuple[list[str], list[str]]]:
        """Deterministically reconstruct all work-item state in canonical source-event order."""
        self.state["workItems"] = {}
        ordered = sorted(
            self.state["events"],
            key=lambda e: (_parse_utc_ns(e["eventTime"]), int(e["sequence"]), e["eventId"]),
        )
        outcomes: dict[str, tuple[list[str], list[str]]] = {}
        for ev in ordered:
            outcomes[ev["eventId"]] = self._apply_event_in_order(ev)
        return outcomes

    def ingest(self, event: dict[str, Any]) -> dict[str, Any]:
        """Ingest one progress event idempotently and rebuild canonical order-independent state."""
        event_id = event["eventId"]
        event_ns = _parse_utc_ns(event["eventTime"])
        seq = int(event["sequence"])

        if event_id in self.state["seenEventIds"]:
            receipt = {
                "eventId": event_id,
                "status": "duplicate_ignored",
                "eventTime": event["eventTime"],
            }
            self.state["auditLog"].append(receipt)
            return receipt

        # Check whether this event is strictly older than an existing watermark for any domain it touches
        prior_work_items = deepcopy(self.state["workItems"])
        stale_against_prior: list[str] = []
        for wi in (event["workItems"] or ["_UNLINKED_"]):
            rec = prior_work_items.get(wi)
            if not rec:
                continue
            if event.get("pr") is not None:
                pr_slot = rec["pullRequests"].get(f"{event['repository']}#{event['pr']['number']}")
                if pr_slot:
                    for dom in ("code", "review", "validation"):
                        if event["facts"].get(dom) is not None:
                            wm = pr_slot["watermarks"].get(dom)
                            if wm is not None and (event_ns, seq) < (wm["ns"], wm["seq"]):
                                stale_against_prior.append(f"{wi}:pr:{dom}")
            if event.get("environment") is not None:
                env_slot = rec["environments"].get(f"{event['repository']}:{event['environment']['name']}")
                if env_slot:
                    for dom in ("deployment", "verification"):
                        if event["facts"].get(dom) is not None:
                            wm = env_slot["watermarks"].get(dom)
                            if wm is not None and (event_ns, seq) < (wm["ns"], wm["seq"]):
                                stale_against_prior.append(f"{wi}:env:{dom}")

        self.state["seenEventIds"].append(event_id)
        self.state["events"].append(deepcopy(event))
        self.state["deliveryLedger"][event_id] = {
            "eventId": event_id,
            "idempotencyKey": event["idempotencyKey"],
            "originalEventTime": event["eventTime"],
            "status": "PENDING",
            "attempts": 0,
            "lastError": None,
            "externalJiraWriteExecuted": False,
        }

        outcomes = self._rebuild_work_items()
        applied_domains, mismatch_domains = outcomes[event_id]
        stale_all = sorted(set(stale_against_prior + mismatch_domains))
        is_stale_only = bool(stale_all) and (
            not applied_domains or len(stale_against_prior) >= len(applied_domains)
        )
        receipt = {
            "eventId": event_id,
            "status": "stale_ignored_for_state" if is_stale_only else "applied",
            "applied": applied_domains,
            "staleIgnored": stale_all,
            "eventTime": event["eventTime"],
        }
        self.state["auditLog"].append(receipt)
        return receipt

    def deliver_pending(self, adapter: Any, *, max_retries: int = 3) -> list[dict[str, Any]]:
        """Deliver pending/retryable events through an adapter without blocking builds/deploys."""
        results: list[dict[str, Any]] = []
        events_by_id = {e["eventId"]: e for e in self.state["events"]}
        for event_id, entry in self.state["deliveryLedger"].items():
            if entry["status"] not in ("PENDING", "FAILED_RETRYABLE"):
                continue
            event = events_by_id[event_id]
            work_item_snapshots = {
                wi: self.state["workItems"][wi]
                for wi in (event["workItems"] or ["_UNLINKED_"])
                if wi in self.state["workItems"]
            }
            entry["attempts"] += 1
            try:
                res = adapter.deliver(event, work_item_snapshots)
                entry["status"] = res.get("status", "DRY_RUN_READY")
                entry["lastError"] = None
                entry["externalJiraWriteExecuted"] = False
                entry["previewSummary"] = res.get("previewSummary")
                results.append({"eventId": event_id, **res})
            except Exception as exc:  # noqa: BLE001 - visible delivery failure must not break CI
                entry["lastError"] = _sanitize_text(str(exc), max_chars=256)
                entry["status"] = "DEAD_LETTER" if entry["attempts"] >= max_retries else "FAILED_RETRYABLE"
                results.append(
                    {
                        "eventId": event_id,
                        "status": entry["status"],
                        "attempts": entry["attempts"],
                        "error": entry["lastError"],
                        "originalEventTime": entry["originalEventTime"],
                        "externalJiraWriteExecuted": False,
                    }
                )
        return results

    def replay_failed(self, adapter: Any, *, max_retries: int = 3) -> list[dict[str, Any]]:
        """Re-attempt delivery for FAILED_RETRYABLE and DEAD_LETTER events preserving original eventTime."""
        for entry in self.state["deliveryLedger"].values():
            if entry["status"] in ("FAILED_RETRYABLE", "DEAD_LETTER"):
                entry["status"] = "FAILED_RETRYABLE"
                if entry["attempts"] >= max_retries:
                    entry["attempts"] = max_retries - 1
        return self.deliver_pending(adapter, max_retries=max_retries)


def _cli() -> int:
    parser = argparse.ArgumentParser(description="IPW GitHub-driven work-item progress helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_link = sub.add_parser("check-link", help="Inspect PR/branch/title work-item linkage")
    p_link.add_argument("--pr-title", default="")
    p_link.add_argument("--pr-body", default="")
    p_link.add_argument("--branch", default="")
    p_link.add_argument("--require-link", action="store_true")

    p_emit = sub.add_parser("emit", help="Emit a versioned progress event and update a ledger")
    p_emit.add_argument("--event-type", required=True)
    p_emit.add_argument("--event-time", required=True)
    p_emit.add_argument("--sequence", type=int, default=0)
    p_emit.add_argument("--repository", required=True)
    p_emit.add_argument("--commit-sha", required=True)
    p_emit.add_argument("--pr-number", type=int)
    p_emit.add_argument("--pr-url", default="")
    p_emit.add_argument("--pr-title", default="")
    p_emit.add_argument("--pr-body", default="")
    p_emit.add_argument("--head-branch", default="")
    p_emit.add_argument("--base-branch", default="main")
    p_emit.add_argument("--pr-state", default="open")
    p_emit.add_argument("--merge-strategy", default=None)
    p_emit.add_argument("--environment", default=None)
    p_emit.add_argument("--deployment-id", default=None)
    p_emit.add_argument("--environment-url", default=None)
    p_emit.add_argument("--artifact-name", default=None)
    p_emit.add_argument("--artifact-digest", default=None)
    p_emit.add_argument("--prior-artifact-digest", default=None)
    p_emit.add_argument("--work-items", nargs="*", default=None)
    p_emit.add_argument("--evidence-link", action="append", default=[])
    p_emit.add_argument("--summary", default="")
    p_emit.add_argument("--synthetic", action="store_true")
    p_emit.add_argument("--ledger", type=Path, default=None)
    p_emit.add_argument("--jsonl", type=Path, default=None)
    p_emit.add_argument("--output-event", type=Path, default=None)
    p_emit.add_argument("--output-preview", type=Path, default=None)

    args = parser.parse_args()
    if args.cmd == "check-link":
        result = extract_work_item_linkage(
            pr_body=args.pr_body,
            pr_title=args.pr_title,
            branch_name=args.branch,
            allow_unlinked=not args.require_link,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        if result["linkage"]["malformed"]:
            return 2
        if args.require_link and not result["workItems"] and result["linkage"]["source"] != "maintenance_exempt":
            return 1
        return 0

    if args.cmd == "emit":
        from jira_progress_adapter import DryRunProgressAdapter

        linked = extract_work_item_linkage(
            pr_body=args.pr_body,
            pr_title=args.pr_title,
            branch_name=args.head_branch,
            explicit_work_items=args.work_items,
            allow_unlinked=True,
        )
        pr_obj = None
        if args.pr_number is not None:
            pr_obj = {
                "number": args.pr_number,
                "url": args.pr_url or f"https://github.com/{args.repository}/pull/{args.pr_number}",
                "title": args.pr_title,
                "headBranch": args.head_branch,
                "baseBranch": args.base_branch,
                "mergeStrategy": args.merge_strategy,
                "state": args.pr_state,
            }
        art_obj = None
        if args.artifact_name and args.artifact_digest:
            art_obj = {
                "name": args.artifact_name,
                "digest": args.artifact_digest,
                "priorDigest": args.prior_artifact_digest,
                "sourceRevision": args.commit_sha,
            }
        env_obj = None
        if args.environment:
            env_obj = {
                "name": args.environment,
                "deploymentId": args.deployment_id,
                "url": args.environment_url,
            }
        event = build_progress_event(
            event_type=args.event_type,
            event_time=args.event_time,
            sequence=args.sequence,
            repository=args.repository,
            commit_sha=args.commit_sha,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=args.synthetic,
            pr=pr_obj,
            artifact=art_obj,
            environment=env_obj,
            evidence_links=args.evidence_link,
            summary=args.summary,
        )
        ledger = ProgressLedger.load(args.ledger) if args.ledger else ProgressLedger()
        receipt = ledger.ingest(event)
        adapter = DryRunProgressAdapter()
        delivery = ledger.deliver_pending(adapter)
        if args.ledger:
            ledger.save(args.ledger)
        if args.jsonl:
            ledger.append_jsonl(args.jsonl, event)
        if args.output_event:
            args.output_event.parent.mkdir(parents=True, exist_ok=True)
            args.output_event.write_text(json.dumps(event, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if args.output_preview:
            args.output_preview.parent.mkdir(parents=True, exist_ok=True)
            preview_md = adapter.render_markdown_preview(event, ledger.state["workItems"])
            args.output_preview.write_text(preview_md, encoding="utf-8")
        print(json.dumps({"event": event, "receipt": receipt, "delivery": delivery}, indent=2, sort_keys=True))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(_cli())
