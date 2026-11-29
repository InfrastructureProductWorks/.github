#!/usr/bin/env python3
"""Comprehensive tests and deterministic 6-stage synthetic demonstration for IPW work-item progress automation."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jira_progress_adapter import (  # noqa: E402
    DryRunProgressAdapter,
    JiraDeliveryDisabledError,
    MockJiraPreviewAdapter,
    assert_external_jira_disabled,
)
from work_item_progress import (  # noqa: E402
    ProgressError,
    ProgressLedger,
    RestoreDeferredError,
    SCHEMA_VERSION,
    UnauthorizedPublishError,
    assert_trusted_publish_context,
    build_progress_event,
    carry_linkage_from_pr_or_commit,
    derive_effective_review_event,
    extract_work_item_linkage,
    is_trusted_artifact_provenance,
    normalize_utc_timestamp,
    reconcile_retained_artifacts,
    summarize_commit_validations,
)


SYNTHETIC_REPO = "example-org/example-service"
SYNTHETIC_COMMIT_1 = "1111111111111111111111111111111111111111"
SYNTHETIC_COMMIT_2 = "2222222222222222222222222222222222222222"
SYNTHETIC_PRIOR_DIGEST = "sha256:" + "a" * 64
SYNTHETIC_NEW_DIGEST = "sha256:" + "b" * 64


def run_synthetic_six_stage_demo() -> tuple[dict, str]:
    """Run the deterministic 6-stage synthetic lifecycle for illustrative key IPW-9001.

    Stages:
      1. PR creation (draft -> ready)
      2. Review (changes requested -> approved) & validation (checks passed)
      3. Squash merge preserving linkage into release/deployment
      4. Staging deployment (test-staging, exact commit + artifact digest)
      5. Hosted staging verification (passed)
      6. Failure on candidate + rollback to retained prior artifact + verification
    """
    ledger = ProgressLedger()
    adapter = DryRunProgressAdapter()
    previews: list[str] = [
        "# Synthetic Work-Item Progress Demonstration (No Live Jira)",
        "",
        "> **SYNTHETIC EXAMPLE ONLY.** `IPW-9001` is an illustrative key; external Jira synchronization is disabled.",
        "",
    ]

    linked = extract_work_item_linkage(
        pr_body="## Summary\nAdd staging health contract.\n\nWork-Item: IPW-9001\n",
        pr_title="feat(staging): IPW-9001 add staging health contract",
        branch_name="feat/ipw-9001-staging-health",
    )
    pr_base = {
        "number": 42,
        "url": f"https://github.com/{SYNTHETIC_REPO}/pull/42",
        "title": "feat(staging): IPW-9001 add staging health contract",
        "headBranch": "feat/ipw-9001-staging-health",
        "baseBranch": "main",
        "mergeStrategy": None,
        "state": "draft",
    }

    # Stage 1: PR creation (draft -> ready)
    ev1 = build_progress_event(
        event_type="pr_drafted",
        event_time="2026-11-29T10:00:00Z",
        sequence=1,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_1,
        work_items=linked["workItems"],
        linkage=linked["linkage"],
        synthetic=True,
        pr=pr_base,
        evidence_links=[pr_base["url"]],
        summary="Draft PR opened for synthetic work item IPW-9001.",
    )
    # Stage 2: Review & validation
    ev2 = build_progress_event(
        event_type="review_changes_requested",
        event_time="2026-11-29T10:05:00Z",
        sequence=2,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_1,
        work_items=linked["workItems"],
        linkage=linked["linkage"],
        synthetic=True,
        pr={**pr_base, "state": "open"},
        evidence_links=[pr_base["url"]],
        summary="Reviewer requested stricter rollback verification.",
    )
    ev3 = build_progress_event(
        event_type="checks_passed",
        event_time="2026-11-29T10:15:00Z",
        sequence=3,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_2,
        work_items=linked["workItems"],
        linkage=linked["linkage"],
        synthetic=True,
        pr={**pr_base, "state": "open"},
        evidence_links=[f"https://github.com/{SYNTHETIC_REPO}/actions/runs/90001"],
        summary="Required CI checks passed on updated commit.",
    )
    ev4 = build_progress_event(
        event_type="review_approved",
        event_time="2026-11-29T10:18:00Z",
        sequence=4,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_2,
        work_items=linked["workItems"],
        linkage=linked["linkage"],
        synthetic=True,
        pr={**pr_base, "state": "open"},
        evidence_links=[pr_base["url"]],
        summary="Code review approved on verified commit.",
    )
    # Stage 3: Squash merge carrying linkage automatically into release/deployment
    ev5 = build_progress_event(
        event_type="pr_merged",
        event_time="2026-11-29T10:20:00Z",
        sequence=5,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_2,
        work_items=linked["workItems"],
        linkage=linked["linkage"],
        synthetic=True,
        pr={**pr_base, "state": "merged", "mergeStrategy": "squash"},
        evidence_links=[f"https://github.com/{SYNTHETIC_REPO}/commit/{SYNTHETIC_COMMIT_2}"],
        summary="Squash-merged to main; work-item linkage carried forward automatically.",
    )
    carried = carry_linkage_from_pr_or_commit(
        merge_commit_message="feat(staging): IPW-9001 add staging health contract (#42)"
    )
    # Stage 4: Staging deployment
    ev6 = build_progress_event(
        event_type="deployment_succeeded",
        event_time="2026-11-29T10:25:00Z",
        sequence=6,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_2,
        work_items=carried["workItems"],
        linkage=carried["linkage"],
        synthetic=True,
        environment={"name": "test-staging", "deploymentId": "dep-synth-101", "url": "https://staging.example.invalid"},
        artifact={
            "name": "example-service-oci",
            "digest": SYNTHETIC_NEW_DIGEST,
            "priorDigest": SYNTHETIC_PRIOR_DIGEST,
            "sourceRevision": SYNTHETIC_COMMIT_2,
        },
        evidence_links=[f"https://github.com/{SYNTHETIC_REPO}/actions/runs/90002"],
        summary="Deployed immutable tested artifact to test-staging.",
    )
    # Stage 5: Hosted staging verification
    ev7 = build_progress_event(
        event_type="hosted_verification_passed",
        event_time="2026-11-29T10:30:00Z",
        sequence=7,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_2,
        work_items=carried["workItems"],
        linkage=carried["linkage"],
        synthetic=True,
        environment={"name": "test-staging", "deploymentId": "dep-synth-101", "url": "https://staging.example.invalid"},
        artifact={
            "name": "example-service-oci",
            "digest": SYNTHETIC_NEW_DIGEST,
            "priorDigest": SYNTHETIC_PRIOR_DIGEST,
            "sourceRevision": SYNTHETIC_COMMIT_2,
        },
        evidence_links=[f"https://github.com/{SYNTHETIC_REPO}/actions/runs/90003"],
        summary="Hosted staging synthetic journey, restart, and isolation checks passed (workItemDone remains false until explicit acceptance).",
    )
    # Stage 6: Verification failure + rollback to retained prior artifact
    ev8 = build_progress_event(
        event_type="hosted_verification_failed",
        event_time="2026-11-29T10:40:00Z",
        sequence=8,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_2,
        work_items=carried["workItems"],
        linkage=carried["linkage"],
        synthetic=True,
        environment={"name": "test-staging", "deploymentId": "dep-synth-102", "url": "https://staging.example.invalid"},
        artifact={
            "name": "example-service-oci",
            "digest": SYNTHETIC_NEW_DIGEST,
            "priorDigest": SYNTHETIC_PRIOR_DIGEST,
            "sourceRevision": SYNTHETIC_COMMIT_2,
        },
        evidence_links=[f"https://github.com/{SYNTHETIC_REPO}/actions/runs/90004"],
        summary="Simulated synthetic staging probe detected regression; initiating rollback.",
    )
    ev9 = build_progress_event(
        event_type="rollback_completed",
        event_time="2026-11-29T10:45:00Z",
        sequence=9,
        repository=SYNTHETIC_REPO,
        commit_sha=SYNTHETIC_COMMIT_1,
        work_items=carried["workItems"],
        linkage=carried["linkage"],
        synthetic=True,
        environment={"name": "test-staging", "deploymentId": "dep-synth-103", "url": "https://staging.example.invalid"},
        artifact={
            "name": "example-service-oci",
            "digest": SYNTHETIC_PRIOR_DIGEST,
            "priorDigest": SYNTHETIC_NEW_DIGEST,
            "sourceRevision": SYNTHETIC_COMMIT_1,
        },
        evidence_links=[f"https://github.com/{SYNTHETIC_REPO}/actions/runs/90005"],
        summary="Rolled back test-staging to retained prior verified artifact and re-verified health.",
    )

    for ev in (ev1, ev2, ev3, ev4, ev5, ev6, ev7, ev8, ev9):
        ledger.ingest(ev)
        deliveries = ledger.deliver_pending(adapter)
        for d in deliveries:
            previews.append(d["previewSummary"])
            previews.append("---\n")

    return ledger.state, "\n".join(previews)


class WorkItemProgressTests(unittest.TestCase):
    def test_linkage_precedence_conflicts_malformed_and_exemptions(self) -> None:
        # Precedence: PR body trailer > PR title > branch name
        res = extract_work_item_linkage(
            pr_body="Work-Item: IPW-200, IPW-201\n",
            pr_title="feat: IPW-150 title key",
            branch_name="feat/ipw-100-branch-key",
        )
        self.assertEqual(res["workItems"], ["IPW-200", "IPW-201"])
        self.assertEqual(res["linkage"]["source"], "pr_body_trailer")
        self.assertEqual(len(res["linkage"]["conflicts"]), 2)

        # Lowercase branch key extraction when title/body omit key
        res_branch = extract_work_item_linkage(
            pr_body="No trailer",
            pr_title="Add staging workflow",
            branch_name="feat/ipw-314-staging-env",
        )
        self.assertEqual(res_branch["workItems"], ["IPW-314"])
        self.assertEqual(res_branch["linkage"]["source"], "branch_name")
        self.assertEqual(res_branch["linkage"]["conflicts"], [])

        # Malformed key detection in trailer
        res_bad = extract_work_item_linkage(pr_body="Work-Item: ipw-0, BAD_\n")
        self.assertEqual(res_bad["workItems"], [])
        self.assertIn("ipw-0", res_bad["linkage"]["malformed"])
        self.assertIn("BAD_", res_bad["linkage"]["malformed"])

        # Maintenance exemption
        res_exempt = extract_work_item_linkage(
            pr_body="No-Work-Item: dependency pin bump\n",
            branch_name="dependabot/pip/pyyaml-6.0.3",
        )
        self.assertEqual(res_exempt["workItems"], [])
        self.assertEqual(res_exempt["linkage"]["source"], "maintenance_exempt")
        self.assertEqual(res_exempt["linkage"]["exemptReason"], "dependency pin bump")

        # Unlinked allowed while Jira is deferred (never invents a fake key or false-positives on SHA-256/UTF-8/TLS-1.3)
        res_unlinked = extract_work_item_linkage(
            pr_body="Regular PR verifying SHA-256, UTF-8, and TLS-1.3 handling",
            pr_title="Improve SHA-256 and UTF-8 test reliability",
            branch_name="fix/sha-256-utf-8-timeout",
            allow_unlinked=True,
        )
        self.assertEqual(res_unlinked["workItems"], [])
        self.assertEqual(res_unlinked["linkage"]["source"], "unlinked")

    def test_six_stage_synthetic_lifecycle_and_never_auto_done(self) -> None:
        state, preview_md = run_synthetic_six_stage_demo()
        self.assertEqual(len(state["events"]), 9)
        wi = state["workItems"]["IPW-9001"]
        self.assertTrue(wi["allLinkedPRsMerged"])
        self.assertTrue(wi["readyForAcceptanceReview"])
        # Must NEVER auto-complete without explicit acceptance!
        self.assertFalse(wi["workItemDone"])
        self.assertEqual(wi["environments"][f"{SYNTHETIC_REPO}:test-staging"]["facts"]["deployment"], "rolled_back")
        self.assertEqual(
            wi["environments"][f"{SYNTHETIC_REPO}:test-staging"]["artifact"]["digest"],
            SYNTHETIC_PRIOR_DIGEST,
        )
        self.assertIn("**[SYNTHETIC]**", preview_md)
        self.assertIn("External Jira synchronization is **disabled (not configured)**", preview_md)

    def test_duplicate_events_are_idempotent(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-401 test idempotency")
        ev = build_progress_event(
            event_type="pr_opened",
            event_time="2026-11-29T10:00:00Z",
            sequence=1,
            repository=SYNTHETIC_REPO,
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            pr={
                "number": 7,
                "url": f"https://github.com/{SYNTHETIC_REPO}/pull/7",
                "title": "IPW-401 test idempotency",
                "headBranch": "feat/ipw-401",
                "baseBranch": "main",
                "mergeStrategy": None,
                "state": "open",
            },
        )
        r1 = ledger.ingest(ev)
        r2 = ledger.ingest(ev)
        self.assertEqual(r1["status"], "applied")
        self.assertEqual(r2["status"], "duplicate_ignored")
        self.assertEqual(len(ledger.state["events"]), 1)

    def test_out_of_order_older_event_does_not_overwrite_newer_verified_state(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-402 ordering test")
        ev_newer = build_progress_event(
            event_type="hosted_verification_passed",
            event_time="2026-11-29T11:00:00Z",
            sequence=5,
            repository=SYNTHETIC_REPO,
            commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-2", "url": None},
        )
        ev_older = build_progress_event(
            event_type="hosted_verification_failed",
            event_time="2026-11-29T10:50:00Z",
            sequence=2,
            repository=SYNTHETIC_REPO,
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-1", "url": None},
        )
        ledger.ingest(ev_newer)
        r_old = ledger.ingest(ev_older)
        self.assertEqual(r_old["status"], "stale_ignored_for_state")
        self.assertEqual(r_old["eventTime"], "2026-11-29T10:50:00Z")
        env_state = ledger.state["workItems"]["IPW-402"]["environments"][f"{SYNTHETIC_REPO}:test-staging"]
        self.assertEqual(env_state["facts"]["verification"], "passed")
        self.assertEqual(env_state["commitSha"], SYNTHETIC_COMMIT_2)

    def test_retry_dead_letter_and_replay_preserve_original_event_time(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-403 retry test")
        ev = build_progress_event(
            event_type="deployment_succeeded",
            event_time="2026-11-29T09:15:30Z",
            sequence=1,
            repository=SYNTHETIC_REPO,
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-9", "url": None},
        )
        ledger.ingest(ev)
        flaky_adapter = MockJiraPreviewAdapter(fail_next_attempts=3)
        # Three consecutive failures -> FAILED_RETRYABLE -> FAILED_RETRYABLE -> DEAD_LETTER (no exception raised!)
        r1 = ledger.deliver_pending(flaky_adapter, max_retries=3)
        self.assertEqual(r1[0]["status"], "FAILED_RETRYABLE")
        r2 = ledger.deliver_pending(flaky_adapter, max_retries=3)
        self.assertEqual(r2[0]["status"], "FAILED_RETRYABLE")
        r3 = ledger.deliver_pending(flaky_adapter, max_retries=3)
        self.assertEqual(r3[0]["status"], "DEAD_LETTER")
        # Replay once downstream recovers; original eventTime is preserved verbatim!
        r4 = ledger.replay_failed(flaky_adapter, max_retries=3)
        self.assertEqual(r4[0]["status"], "DELIVERED_MOCK")
        self.assertEqual(flaky_adapter.delivered_payloads[0]["eventTime"], "2026-11-29T09:15:30Z")
        self.assertFalse(flaky_adapter.delivered_payloads[0]["externalJiraWriteExecuted"])

    def test_multi_pr_multi_repo_prevents_premature_completion(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-404 multi-repo feature")
        # PR #1 in repo-a merged + verified; PR #2 in repo-b still open
        ev_a_merge = build_progress_event(
            event_type="pr_merged",
            event_time="2026-11-29T10:00:00Z",
            sequence=1,
            repository="example-org/service-a",
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            pr={
                "number": 10,
                "url": "https://github.com/example-org/service-a/pull/10",
                "title": "IPW-404 part 1",
                "headBranch": "feat/ipw-404-a",
                "baseBranch": "main",
                "mergeStrategy": "squash",
                "state": "merged",
            },
        )
        ev_a_ver = build_progress_event(
            event_type="hosted_verification_passed",
            event_time="2026-11-29T10:05:00Z",
            sequence=2,
            repository="example-org/service-a",
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-a1", "url": None},
        )
        ev_b_open = build_progress_event(
            event_type="pr_opened",
            event_time="2026-11-29T10:02:00Z",
            sequence=3,
            repository="example-org/service-b",
            commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            pr={
                "number": 20,
                "url": "https://github.com/example-org/service-b/pull/20",
                "title": "IPW-404 part 2",
                "headBranch": "feat/ipw-404-b",
                "baseBranch": "main",
                "mergeStrategy": None,
                "state": "open",
            },
        )
        ev_accept = build_progress_event(
            event_type="acceptance_recorded",
            event_time="2026-11-29T10:10:00Z",
            sequence=4,
            repository="example-org/service-a",
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            acceptance_outcome="accepted",
        )
        for ev in (ev_a_merge, ev_a_ver, ev_b_open, ev_accept):
            ledger.ingest(ev)
        wi = ledger.state["workItems"]["IPW-404"]
        # Still NOT Done because service-b#20 is still open!
        self.assertFalse(wi["allLinkedPRsMerged"])
        self.assertFalse(wi["readyForAcceptanceReview"])
        self.assertFalse(wi["workItemDone"])

        # Merging service-b#20 completes allLinkedPRsMerged, but prior verification/acceptance for service-a#10 alone
        # must NOT mark the updated merged set readyForAcceptanceReview or workItemDone!
        ev_b_merge = build_progress_event(
            event_type="pr_merged",
            event_time="2026-11-29T10:15:00Z",
            sequence=5,
            repository="example-org/service-b",
            commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            pr={
                "number": 20,
                "url": "https://github.com/example-org/service-b/pull/20",
                "title": "IPW-404 part 2",
                "headBranch": "feat/ipw-404-b",
                "baseBranch": "main",
                "mergeStrategy": "merge",
                "state": "merged",
            },
        )
        ledger.ingest(ev_b_merge)
        wi_after = ledger.state["workItems"]["IPW-404"]
        self.assertTrue(wi_after["allLinkedPRsMerged"])
        self.assertFalse(wi_after["readyForAcceptanceReview"])
        self.assertFalse(wi_after["workItemDone"])

        # Post-merge verification covering service-b#20 restores readyForAcceptanceReview (still not Done until fresh acceptance)
        ledger.ingest(
            build_progress_event(
                event_type="hosted_verification_passed",
                event_time="2026-11-29T10:20:00Z",
                sequence=6,
                repository="example-org/service-b",
                commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"],
                linkage=linked["linkage"],
                synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-b1", "url": None},
            )
        )
        wi_ver = ledger.state["workItems"]["IPW-404"]
        self.assertTrue(wi_ver["readyForAcceptanceReview"])
        self.assertFalse(wi_ver["workItemDone"])

        # Fresh acceptance after latest merge and verification sets workItemDone=True
        ledger.ingest(
            build_progress_event(
                event_type="acceptance_recorded",
                event_time="2026-11-29T10:25:00Z",
                sequence=7,
                repository="example-org/service-b",
                commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"],
                linkage=linked["linkage"],
                synthetic=True,
                acceptance_outcome="accepted",
            )
        )
        self.assertTrue(ledger.state["workItems"]["IPW-404"]["workItemDone"])

    def test_unauthorized_fork_publishing_and_disabled_jira_fail_closed(self) -> None:
        with self.assertRaises(UnauthorizedPublishError):
            assert_trusted_publish_context(
                event_name="pull_request_target",
                head_repo="external-attacker/example-service",
                base_repo=SYNTHETIC_REPO,
                is_fork=True,
            )
        with self.assertRaises(JiraDeliveryDisabledError):
            assert_external_jira_disabled(jira_enabled=True)
        with self.assertRaises(ProgressError):
            build_progress_event(
                event_type="pr_opened",
                event_time="not-a-timestamp",
                repository=SYNTHETIC_REPO,
                commit_sha=SYNTHETIC_COMMIT_1,
                work_items=["IPW-1"],
                linkage={"source": "pr_title", "exemptReason": None, "warnings": [], "conflicts": [], "malformed": []},
            )

    def test_durable_ledger_roundtrip_and_schema_version(self) -> None:
        state, _ = run_synthetic_six_stage_demo()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ledger.json"
            ledger = ProgressLedger(state)
            ledger.save(path)
            loaded = ProgressLedger.load(path)
            self.assertEqual(loaded.state, state)
            for ev in loaded.state["events"]:
                self.assertEqual(ev["schemaVersion"], SCHEMA_VERSION)
                self.assertFalse(ev["authority"]["jiraWriteExecuted"])
                self.assertFalse(ev["authority"]["autoCompleteWorkItem"])
                self.assertFalse(ev["authority"]["productionAuthorized"])


    def test_new_deployment_invalidates_prior_verification_and_acceptance_done(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-405 candidate supersession")
        pr_meta = {
            "number": 55,
            "url": f"https://github.com/{SYNTHETIC_REPO}/pull/55",
            "title": "IPW-405 candidate supersession",
            "headBranch": "feat/ipw-405",
            "baseBranch": "main",
            "mergeStrategy": "merge",
            "state": "merged",
        }
        # Merge, deploy A, verify A, record explicit acceptance -> workItemDone=True
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=2,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None},
                artifact={"name": "svc", "digest": SYNTHETIC_PRIOR_DIGEST, "priorDigest": None, "sourceRevision": SYNTHETIC_COMMIT_1},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=3,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None},
                artifact={"name": "svc", "digest": SYNTHETIC_PRIOR_DIGEST, "priorDigest": None, "sourceRevision": SYNTHETIC_COMMIT_1},
            ),
            build_progress_event(
                event_type="acceptance_recorded", event_time="2026-11-29T10:07:00Z", sequence=4,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                acceptance_outcome="accepted",
            ),
        ):
            ledger.ingest(ev)
        self.assertTrue(ledger.state["workItems"]["IPW-405"]["workItemDone"])
        self.assertEqual(ledger.work_items_for_commit(SYNTHETIC_REPO, SYNTHETIC_COMMIT_1), ["IPW-405"])

        # Starting deployment of revision B MUST invalidate verification from A and clear workItemDone!
        ledger.ingest(
            build_progress_event(
                event_type="deployment_started", event_time="2026-11-29T10:10:00Z", sequence=5,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None},
                artifact={"name": "svc", "digest": SYNTHETIC_NEW_DIGEST, "priorDigest": SYNTHETIC_PRIOR_DIGEST, "sourceRevision": SYNTHETIC_COMMIT_2},
            )
        )
        wi = ledger.state["workItems"]["IPW-405"]
        env_b = wi["environments"][f"{SYNTHETIC_REPO}:test-staging"]
        self.assertEqual(env_b["facts"]["deployment"], "in_progress")
        self.assertEqual(env_b["facts"]["verification"], "none")
        self.assertIsNone(env_b["verifiedCommitSha"])
        self.assertFalse(wi["readyForAcceptanceReview"])
        self.assertFalse(wi["workItemDone"])

        # Late verification for revision A must NOT mark revision B verified!
        r_mismatch = ledger.ingest(
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:11:00Z", sequence=6,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None},
                artifact={"name": "svc", "digest": SYNTHETIC_PRIOR_DIGEST, "priorDigest": None, "sourceRevision": SYNTHETIC_COMMIT_1},
            )
        )
        self.assertEqual(r_mismatch["status"], "stale_ignored_for_state")
        self.assertFalse(ledger.state["workItems"]["IPW-405"]["workItemDone"])

    def test_normalize_utc_timestamp_preserves_source_instants(self) -> None:
        self.assertEqual(normalize_utc_timestamp("2026-11-29T02:30:00-08:00"), "2026-11-29T10:30:00Z")
        self.assertEqual(normalize_utc_timestamp("2026-11-29T10:30:00.123000Z"), "2026-11-29T10:30:00.123Z")
        with self.assertRaises(ProgressError):
            normalize_utc_timestamp("2026-11-29T10:30:00")

    def test_delayed_deployment_events_preserve_newer_verification(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-406 delayed deploy events")
        # Arrives out of order: verification (10:02) first, then deployment_started (09:59), then deployment_succeeded (10:00)
        ev_ver = build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:02:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-1", "url": None},
            artifact={"name": "svc", "digest": SYNTHETIC_PRIOR_DIGEST, "priorDigest": None, "sourceRevision": SYNTHETIC_COMMIT_1},
        )
        ev_start = build_progress_event(
            event_type="deployment_started", event_time="2026-11-29T09:59:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-1", "url": None},
            artifact={"name": "svc", "digest": SYNTHETIC_PRIOR_DIGEST, "priorDigest": None, "sourceRevision": SYNTHETIC_COMMIT_1},
        )
        ev_ok = build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:00:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-1", "url": None},
            artifact={"name": "svc", "digest": SYNTHETIC_PRIOR_DIGEST, "priorDigest": None, "sourceRevision": SYNTHETIC_COMMIT_1},
        )
        for ev in (ev_ver, ev_start, ev_ok):
            ledger.ingest(ev)
        env = ledger.state["workItems"]["IPW-406"]["environments"][f"{SYNTHETIC_REPO}:test-staging"]
        self.assertEqual(env["facts"]["deployment"], "succeeded")
        self.assertEqual(env["facts"]["verification"], "passed")
        self.assertEqual(env["verifiedCommitSha"], SYNTHETIC_COMMIT_1)

    def test_delayed_pr_checks_never_rewind_current_commit(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-407 pr revision guard")
        pr_meta = {
            "number": 77,
            "url": f"https://github.com/{SYNTHETIC_REPO}/pull/77",
            "title": "IPW-407 pr revision guard",
            "headBranch": "feat/ipw-407",
            "baseBranch": "main",
            "mergeStrategy": None,
            "state": "open",
        }
        # PR opened at B (10:05), then older check for A (09:58) AND late-finishing check for A (10:06) arrive!
        ledger.ingest(
            build_progress_event(
                event_type="pr_opened", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
            )
        )
        ledger.ingest(
            build_progress_event(
                event_type="pr_opened", event_time="2026-11-29T10:05:00Z", sequence=2,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
            )
        )
        ledger.ingest(
            build_progress_event(
                event_type="checks_passed", event_time="2026-11-29T10:06:00Z", sequence=3,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
            )
        )
        pr_slot = ledger.state["workItems"]["IPW-407"]["pullRequests"][f"{SYNTHETIC_REPO}#77"]
        self.assertEqual(pr_slot["commitSha"], SYNTHETIC_COMMIT_2)
        self.assertEqual(pr_slot["facts"]["validation"], "pending")
        self.assertIsNone(pr_slot["validatedCommitSha"])

    def test_concurrent_ledger_merge_is_lossless_and_commutative(self) -> None:
        linked = extract_work_item_linkage(pr_title="IPW-408 concurrent runs")
        ev1 = build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            pr={"number": 88, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/88", "title": "IPW-408", "headBranch": "feat/ipw-408", "baseBranch": "main", "mergeStrategy": "merge", "state": "merged"},
        )
        ev2 = build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-88", "url": None},
        )
        l_a = ProgressLedger()
        l_a.ingest(ev1)
        l_b = ProgressLedger()
        l_b.ingest(ev2)
        reconciled_ab = ProgressLedger()
        reconciled_ab.merge_events(l_a.state["events"])
        reconciled_ab.merge_events(l_b.state["events"])
        reconciled_ba = ProgressLedger()
        reconciled_ba.merge_events(l_b.state["events"])
        reconciled_ba.merge_events(l_a.state["events"])
        self.assertEqual(reconciled_ab.state["workItems"], reconciled_ba.state["workItems"])
        self.assertEqual(len(reconciled_ab.state["events"]), 2)

    def test_same_sha_different_deployment_id_verification_rejected(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-409 deploymentId binding")
        pr_meta = {
            "number": 89, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/89",
            "title": "IPW-409", "headBranch": "feat/ipw-409", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
        ))
        ledger.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-new", "url": None},
        ))
        # Verification explicitly referencing older deploymentId 'dep-old' for the same SHA must be rejected
        r = ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-old", "url": None},
        ))
        self.assertEqual(r["status"], "stale_ignored_for_state")
        wi = ledger.state["workItems"]["IPW-409"]
        self.assertFalse(wi["readyForAcceptanceReview"])

    def test_pr_head_advance_invalidates_prior_review_approval(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-410 review invalidation")
        pr_meta = {
            "number": 90, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/90",
            "title": "IPW-410", "headBranch": "feat/ipw-410", "baseBranch": "main",
            "mergeStrategy": None, "state": "open",
        }
        ledger.ingest(build_progress_event(
            event_type="pr_opened", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
        ))
        ledger.ingest(build_progress_event(
            event_type="review_approved", event_time="2026-11-29T10:02:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
        ))
        ledger.ingest(build_progress_event(
            event_type="pr_opened", event_time="2026-11-29T10:05:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
        ))
        pr_slot = ledger.state["workItems"]["IPW-410"]["pullRequests"][f"{SYNTHETIC_REPO}#90"]
        self.assertEqual(pr_slot["commitSha"], SYNTHETIC_COMMIT_2)
        self.assertEqual(pr_slot["facts"]["review"], "none")
        self.assertIsNone(pr_slot["reviewedCommitSha"])

    def test_artifact_provenance_authentication_and_missing_head_denial(self) -> None:
        base_artifact = {
            "id": 1001,
            "name": "work-item-progress-ledger",
            "expired": False,
            "workflow_run": {"id": 5001, "repository_id": 42, "head_repository_id": 42},
        }
        trusted_run = {
            "id": 5001,
            "workflow_id": 777,
            "event": "pull_request_target",
            "conclusion": "success",
            "head_branch": "feat/ipw-500",
            "repository": {"full_name": SYNTHETIC_REPO},
            "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
        }
        self.assertTrue(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run=trusted_run,
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Trusted default-branch reusable caller (e.g. hosted-staging-verify workflow_dispatch on main)
        default_caller_run = {
            **trusted_run,
            "workflow_id": 888,
            "event": "workflow_dispatch",
            "head_branch": "main",
        }
        self.assertTrue(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run=default_caller_run,
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Reject fork PR artifact with mismatched head_repository_id / event=pull_request / fork=True
        fork_artifact = {
            **base_artifact,
            "workflow_run": {"id": 5002, "repository_id": 42, "head_repository_id": 9999},
        }
        fork_run = {
            **trusted_run,
            "id": 5002,
            "workflow_id": 999,
            "event": "pull_request",
            "head_repository": {"full_name": "attacker/example-service", "fork": True},
        }
        self.assertFalse(
            is_trusted_artifact_provenance(
                artifact=fork_artifact,
                producing_run=fork_run,
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Authenticated same-repo pull_request from the trusted progress workflow (non-fork) is preserved
        self.assertTrue(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "event": "pull_request"},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Reject same-repo pull_request from an unrelated workflow ID
        self.assertFalse(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "event": "pull_request", "workflow_id": 888, "head_branch": "main"},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Trusted default-branch reusable caller with sibling job failure (if: always() failure capture) is accepted
        self.assertTrue(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**default_caller_run, "status": "completed", "conclusion": "failure"},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Trusted per-run capture whose sibling reconcile-ledger job was concurrency-cancelled or is still queued is accepted
        self.assertTrue(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "status": "completed", "conclusion": "cancelled"},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        self.assertTrue(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "status": "in_progress", "conclusion": None},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Reject timed_out or queued producing runs
        self.assertFalse(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "status": "completed", "conclusion": "timed_out"},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        self.assertFalse(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "status": "queued", "conclusion": None},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Cross-caller deployment workflow (888) accepts same-repo PR artifact from designated PR caller (777)
        self.assertTrue(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "workflow_id": 777, "event": "pull_request", "head_branch": "feat/ipw-500"},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=888,
                default_branch="main",
                trusted_workflow_ids={777},
            )
        )
        # Fork PR artifact remains rejected even when its workflow_id is in trusted_workflow_ids
        self.assertFalse(
            is_trusted_artifact_provenance(
                artifact=fork_artifact,
                producing_run={**fork_run, "workflow_id": 777},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=888,
                default_branch="main",
                trusted_workflow_ids={777},
            )
        )
        # Reject unrelated workflow on non-default branch
        self.assertFalse(
            is_trusted_artifact_provenance(
                artifact=base_artifact,
                producing_run={**trusted_run, "workflow_id": 888, "event": "workflow_dispatch", "head_branch": "feat/x"},
                expected_repo=SYNTHETIC_REPO,
                expected_workflow_id=777,
                default_branch="main",
            )
        )
        # Reject missing/deleted head_repo when require_head_repo=True
        with self.assertRaises(UnauthorizedPublishError):
            assert_trusted_publish_context(
                event_name="workflow_run",
                head_repo=None,
                base_repo=SYNTHETIC_REPO,
                is_fork=False,
                require_head_repo=True,
            )

    def test_summarize_commit_validations_uses_latest_run_per_context(self) -> None:
        # Earlier failed run of workflow 10 superseded by newer passing rerun on same SHA -> passed!
        runs = [
            {
                "id": 100, "workflow_id": 10, "name": "Validate", "event": "pull_request",
                "run_number": 1, "run_attempt": 1, "created_at": "2026-11-29T10:00:00Z",
                "status": "completed", "conclusion": "failure",
                "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
            },
            {
                "id": 101, "workflow_id": 10, "name": "Validate", "event": "pull_request",
                "run_number": 2, "run_attempt": 1, "created_at": "2026-11-29T10:05:00Z",
                "status": "completed", "conclusion": "success",
                "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
            },
            # Fork run failure must be ignored
            {
                "id": 102, "workflow_id": 10, "name": "Validate", "event": "pull_request",
                "run_number": 3, "run_attempt": 1, "created_at": "2026-11-29T10:06:00Z",
                "status": "completed", "conclusion": "failure",
                "head_repository": {"full_name": "attacker/example-service", "fork": True},
            },
        ]
        checks = [
            {
                "id": 200, "name": "unit-tests", "app": {"id": 15368},
                "started_at": "2026-11-29T10:00:00Z", "completed_at": "2026-11-29T10:01:00Z",
                "status": "completed", "conclusion": "failure",
            },
            {
                "id": 201, "name": "unit-tests", "app": {"id": 15368},
                "started_at": "2026-11-29T10:05:00Z", "completed_at": "2026-11-29T10:06:00Z",
                "status": "completed", "conclusion": "success",
            },
        ]
        self.assertEqual(
            summarize_commit_validations(workflow_runs=runs, check_runs=checks, expected_repo=SYNTHETIC_REPO),
            "passed",
        )
        # Newer queued check without started_at/completed_at must beat older completed check -> pending!
        checks_with_queued = checks + [{
            "id": 202, "name": "unit-tests", "app": {"id": 15368},
            "started_at": None, "completed_at": None,
            "status": "queued", "conclusion": None,
        }]
        self.assertEqual(
            summarize_commit_validations(workflow_runs=runs, check_runs=checks_with_queued, expected_repo=SYNTHETIC_REPO),
            "pending",
        )
        # Running capture/reconcile workflow named 'CI' (no 'work-item progress' in name) is excluded
        runs_with_self = runs + [{
            "id": 999, "workflow_id": 55, "name": "CI", "event": "workflow_run",
            "run_number": 9, "run_attempt": 1, "created_at": "2026-11-29T10:07:00Z",
            "status": "in_progress", "conclusion": None,
            "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
        }]
        checks_with_self = checks + [
            {
                "id": 998, "name": "CI / capture-progress", "app": {"id": 15368},
                "details_url": f"https://github.com/{SYNTHETIC_REPO}/actions/runs/999/job/1234",
                "started_at": "2026-11-29T10:07:00Z", "completed_at": None,
                "status": "in_progress", "conclusion": None,
            },
            {
                "id": 997, "name": "CI / reconcile-ledger", "app": {"id": 15368},
                "details_url": f"https://github.com/{SYNTHETIC_REPO}/actions/runs/999/job/1235",
                "started_at": None, "completed_at": None,
                "status": "queued", "conclusion": None,
            },
        ]
        self.assertEqual(
            summarize_commit_validations(
                workflow_runs=runs_with_self,
                check_runs=checks_with_self,
                expected_repo=SYNTHETIC_REPO,
                exclude_run_id=999,
                exclude_workflow_id=55,
            ),
            "passed",
        )
        # Sibling validation check (e.g. 'build') in the same exclude_run_id MUST still surface failures!
        checks_with_sibling_failure = checks_with_self + [
            {
                "id": 996, "name": "build", "app": {"id": 15368},
                "details_url": f"https://github.com/{SYNTHETIC_REPO}/actions/runs/999/job/1233",
                "started_at": "2026-11-29T10:06:00Z", "completed_at": "2026-11-29T10:06:30Z",
                "status": "completed", "conclusion": "failure",
            },
        ]
        self.assertEqual(
            summarize_commit_validations(
                workflow_runs=runs_with_self,
                check_runs=checks_with_sibling_failure,
                expected_repo=SYNTHETIC_REPO,
                exclude_run_id=999,
                exclude_workflow_id=55,
            ),
            "failed",
        )
        # If a different workflow (workflow_id 20) still failed on its latest run, aggregate is failed
        runs_with_other_fail = runs + [{
            "id": 103, "workflow_id": 20, "name": "Security", "event": "pull_request",
            "run_number": 1, "run_attempt": 1, "created_at": "2026-11-29T10:06:00Z",
            "status": "completed", "conclusion": "failure",
            "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
        }]
        self.assertEqual(
            summarize_commit_validations(workflow_runs=runs_with_other_fail, check_runs=checks, expected_repo=SYNTHETIC_REPO),
            "failed",
        )
        # If a newer check-run is in_progress, aggregate is pending
        checks_pending = checks + [{
            "id": 202, "name": "unit-tests", "app": {"id": 15368},
            "started_at": "2026-11-29T10:07:00Z", "completed_at": None,
            "status": "in_progress", "conclusion": None,
        }]
        self.assertEqual(
            summarize_commit_validations(workflow_runs=runs, check_runs=checks_pending, expected_repo=SYNTHETIC_REPO),
            "pending",
        )

    def test_derive_effective_review_event_handles_dismissal_and_comments(self) -> None:
        # Approval dismissed -> reverts to review_requested
        self.assertEqual(
            derive_effective_review_event(
                reviews=[
                    {"id": 1, "state": "DISMISSED", "commit_id": SYNTHETIC_COMMIT_1, "submitted_at": "2026-11-29T10:00:00Z", "user": {"id": 10}},
                ],
                commit_sha=SYNTHETIC_COMMIT_1,
            ),
            "review_requested",
        )
        # Alice approves, Bob requests changes, Bob's review is dismissed -> Alice's approval stands
        self.assertEqual(
            derive_effective_review_event(
                reviews=[
                    {"id": 1, "state": "APPROVED", "commit_id": SYNTHETIC_COMMIT_1, "submitted_at": "2026-11-29T10:00:00Z", "user": {"id": 10}},
                    {"id": 2, "state": "DISMISSED", "commit_id": SYNTHETIC_COMMIT_1, "submitted_at": "2026-11-29T10:01:00Z", "user": {"id": 20}},
                    {"id": 3, "state": "COMMENTED", "commit_id": SYNTHETIC_COMMIT_1, "submitted_at": "2026-11-29T10:02:00Z", "user": {"id": 10}},
                ],
                commit_sha=SYNTHETIC_COMMIT_1,
            ),
            "review_approved",
        )
        # Active changes_requested overrides approval
        self.assertEqual(
            derive_effective_review_event(
                reviews=[
                    {"id": 1, "state": "APPROVED", "commit_id": SYNTHETIC_COMMIT_1, "submitted_at": "2026-11-29T10:00:00Z", "user": {"id": 10}},
                    {"id": 2, "state": "CHANGES_REQUESTED", "commit_id": SYNTHETIC_COMMIT_1, "submitted_at": "2026-11-29T10:01:00Z", "user": {"id": 20}},
                ],
                commit_sha=SYNTHETIC_COMMIT_1,
            ),
            "review_changes_requested",
        )
        # Approval on an older commit does not satisfy newer head SHA
        self.assertEqual(
            derive_effective_review_event(
                reviews=[
                    {"id": 1, "state": "APPROVED", "commit_id": SYNTHETIC_COMMIT_1, "submitted_at": "2026-11-29T10:00:00Z", "user": {"id": 10}},
                ],
                commit_sha=SYNTHETIC_COMMIT_2,
            ),
            "review_requested",
        )

    def test_pr_for_commit_recovers_latest_pr_slot_for_validation(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_body="Work-Item: IPW-411\n")
        pr_meta = {
            "number": 91, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/91",
            "title": "Harden staging check", "headBranch": "feat/staging-check", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
        ))
        recovered = ledger.pr_for_commit(SYNTHETIC_REPO, SYNTHETIC_COMMIT_1)
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered["number"], 91)
        self.assertEqual(recovered["state"], "merged")
        self.assertIsNone(ledger.pr_for_commit(SYNTHETIC_REPO, SYNTHETIC_COMMIT_2))

    def test_superseded_deployment_terminal_status_preserves_newer_verified_deployment(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-412 overlapping deployment protection")
        pr_meta = {
            "number": 92, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/92",
            "title": "IPW-412", "headBranch": "feat/ipw-412", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
            ),
            build_progress_event(
                event_type="deployment_started", event_time="2026-11-29T10:01:00Z", sequence=2,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None},
            ),
            build_progress_event(
                event_type="deployment_started", event_time="2026-11-29T10:02:00Z", sequence=3,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None},
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:03:00Z", sequence=4,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:04:00Z", sequence=5,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None},
            ),
        ):
            ledger.ingest(ev)
        # Late failure of superseded deployment A must NOT overwrite B or clear B's verification
        r_late = ledger.ingest(build_progress_event(
            event_type="deployment_failed", event_time="2026-11-29T10:05:00Z", sequence=6,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-A", "url": None},
        ))
        self.assertEqual(r_late["status"], "stale_ignored_for_state")
        wi = ledger.state["workItems"]["IPW-412"]
        env_slot = wi["environments"][f"{SYNTHETIC_REPO}:test-staging"]
        self.assertEqual(env_slot["deploymentId"], "dep-B")
        self.assertEqual(env_slot["commitSha"], SYNTHETIC_COMMIT_2)
        self.assertEqual(env_slot["facts"]["deployment"], "succeeded")
        self.assertEqual(env_slot["facts"]["verification"], "passed")
        self.assertTrue(wi["readyForAcceptanceReview"])

    def test_same_repo_second_merged_pr_requires_new_deployment_verification(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-413 same-repo second PR")
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                pr={"number": 1, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/1", "title": "IPW-413 p1", "headBranch": "feat/p1", "baseBranch": "main", "mergeStrategy": "merge", "state": "merged"},
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=2,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-1", "url": None},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=3,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-1", "url": None},
            ),
            build_progress_event(
                event_type="acceptance_recorded", event_time="2026-11-29T10:07:00Z", sequence=4,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                acceptance_outcome="accepted",
            ),
        ):
            ledger.ingest(ev)
        self.assertTrue(ledger.state["workItems"]["IPW-413"]["workItemDone"])

        # Second PR merges at commit B while environment remains deployed at commit A
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:20:00Z", sequence=5,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            pr={"number": 2, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/2", "title": "IPW-413 p2", "headBranch": "feat/p2", "baseBranch": "main", "mergeStrategy": "merge", "state": "merged"},
        ))
        wi = ledger.state["workItems"]["IPW-413"]
        self.assertTrue(wi["allLinkedPRsMerged"])
        self.assertFalse(wi["readyForAcceptanceReview"])
        self.assertFalse(wi["workItemDone"])

    def test_batched_descendant_deployment_covers_merged_pr_while_pre_merge_reverify_rejected(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-414 batched release coverage")
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            pr={"number": 10, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/10", "title": "IPW-414", "headBranch": "feat/ipw-414", "baseBranch": "main", "mergeStrategy": "merge", "state": "merged"},
        ))
        # Redeploying an unrelated/older commit WITHOUT coveredCommits proving it includes A must stay unready!
        old_commit = "0" * 40
        ledger.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:02:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=old_commit,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-old-redeploy", "url": None},
        ))
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:03:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=old_commit,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-old-redeploy", "url": None},
        ))
        self.assertFalse(ledger.state["workItems"]["IPW-414"]["readyForAcceptanceReview"])

        # Post-merge batched release at descendant commit B WITH ancestry-proven coveredCommits=[A] satisfies readiness
        ledger.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=4,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={
                "name": "test-staging",
                "deploymentId": "dep-batch",
                "url": None,
                "coveredCommits": [SYNTHETIC_COMMIT_1],
            },
        ))
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=5,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={
                "name": "test-staging",
                "deploymentId": "dep-batch",
                "url": None,
                "coveredCommits": [SYNTHETIC_COMMIT_1],
            },
        ))
        self.assertTrue(ledger.state["workItems"]["IPW-414"]["readyForAcceptanceReview"])

        # A second PR merging at 10:15 invalidates readiness even if the pre-merge dep-batch is re-verified at 10:20
        commit_3 = "3" * 40
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:15:00Z", sequence=6,
            repository=SYNTHETIC_REPO, commit_sha=commit_3,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            pr={"number": 11, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/11", "title": "IPW-414 follow-up", "headBranch": "feat/ipw-414-2", "baseBranch": "main", "mergeStrategy": "merge", "state": "merged"},
        ))
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:20:00Z", sequence=7,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-batch", "url": None},
        ))
        self.assertFalse(ledger.state["workItems"]["IPW-414"]["readyForAcceptanceReview"])

    def test_multi_repo_requires_verification_for_every_linked_repository(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-415 multi-repo verification coverage")
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository="example-org/repo-a", commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                pr={"number": 1, "url": "https://github.com/example-org/repo-a/pull/1", "title": "IPW-415 A", "headBranch": "feat/a", "baseBranch": "main", "mergeStrategy": "merge", "state": "merged"},
            ),
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:01:00Z", sequence=2,
                repository="example-org/repo-b", commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                pr={"number": 2, "url": "https://github.com/example-org/repo-b/pull/2", "title": "IPW-415 B", "headBranch": "feat/b", "baseBranch": "main", "mergeStrategy": "merge", "state": "merged"},
            ),
            # Verify ONLY repo-a after both merged
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=3,
                repository="example-org/repo-a", commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-a", "url": None},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=4,
                repository="example-org/repo-a", commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-a", "url": None},
            ),
            build_progress_event(
                event_type="acceptance_recorded", event_time="2026-11-29T10:07:00Z", sequence=5,
                repository="example-org/repo-a", commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                acceptance_outcome="accepted",
            ),
        ):
            ledger.ingest(ev)
        wi = ledger.state["workItems"]["IPW-415"]
        self.assertTrue(wi["allLinkedPRsMerged"])
        self.assertFalse(wi["readyForAcceptanceReview"])
        self.assertFalse(wi["workItemDone"])

        # Once repo-b is also deployed & verified and fresh acceptance is recorded, workItemDone becomes True
        ledger.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:10:00Z", sequence=6,
            repository="example-org/repo-b", commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-b", "url": None},
        ))
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:11:00Z", sequence=7,
            repository="example-org/repo-b", commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-b", "url": None},
        ))
        self.assertTrue(ledger.state["workItems"]["IPW-415"]["readyForAcceptanceReview"])
        self.assertFalse(ledger.state["workItems"]["IPW-415"]["workItemDone"])
        ledger.ingest(build_progress_event(
            event_type="acceptance_recorded", event_time="2026-11-29T10:12:00Z", sequence=8,
            repository="example-org/repo-b", commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            acceptance_outcome="accepted",
        ))
        self.assertTrue(ledger.state["workItems"]["IPW-415"]["workItemDone"])

    def test_reconcile_retained_artifacts_is_lossless_beyond_45_and_fails_closed(self) -> None:
        linked = extract_work_item_linkage(pr_title="IPW-416 burst reconciliation")

        def make_zip(files: dict[str, bytes]) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for name, content in files.items():
                    zf.writestr(name, content)
            return buf.getvalue()

        artifacts: list[dict] = []
        runs: dict[int, dict] = {
            9999: {
                "id": 9999,
                "workflow_id": 777,
                "event": "push",
                "status": "in_progress",
                "conclusion": None,
                "head_branch": "main",
                "repository": {"full_name": SYNTHETIC_REPO, "default_branch": "main"},
                "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
            }
        }
        zips: dict[int, bytes] = {}
        for idx in range(1, 47):
            aid = 1000 + idx
            rid = 5000 + idx
            ev = build_progress_event(
                event_type="pr_opened",
                event_time=f"2026-11-29T10:{idx:02d}:00Z",
                sequence=idx,
                repository=SYNTHETIC_REPO,
                commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"],
                linkage=linked["linkage"],
                synthetic=True,
                pr={
                    "number": idx,
                    "url": f"https://github.com/{SYNTHETIC_REPO}/pull/{idx}",
                    "title": f"IPW-416 PR {idx}",
                    "headBranch": f"feat/ipw-416-{idx}",
                    "baseBranch": "main",
                    "mergeStrategy": None,
                    "state": "open",
                },
            )
            artifacts.append({
                "id": aid,
                "name": f"work-item-progress-{rid}-1",
                "expired": False,
                "created_at": f"2026-11-29T10:{idx:02d}:05Z",
                "workflow_run": {"id": rid, "repository_id": 42, "head_repository_id": 42},
            })
            runs[rid] = {
                "id": rid,
                "workflow_id": 777,
                "event": "pull_request",
                "status": "completed",
                "conclusion": "cancelled",
                "head_branch": f"feat/ipw-416-{idx}",
                "repository": {"full_name": SYNTHETIC_REPO, "default_branch": "main"},
                "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
            }
            zips[aid] = make_zip({"event.json": json.dumps(ev).encode("utf-8")})

        # Current run event (#47)
        cur_ev = build_progress_event(
            event_type="pr_opened",
            event_time="2026-11-29T11:00:00Z",
            sequence=47,
            repository=SYNTHETIC_REPO,
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            pr={
                "number": 47,
                "url": f"https://github.com/{SYNTHETIC_REPO}/pull/47",
                "title": "IPW-416 PR 47",
                "headBranch": "feat/ipw-416-47",
                "baseBranch": "main",
                "mergeStrategy": None,
                "state": "open",
            },
        )
        ledger = ProgressLedger()
        ledger.merge_events([cur_ev])

        stats = reconcile_retained_artifacts(
            ledger=ledger,
            expected_repo=SYNTHETIC_REPO,
            current_run_id=9999,
            default_branch="main",
            fetch_run_fn=lambda rid: runs[rid],
            list_artifacts_fn=lambda q: [a for a in artifacts if a["name"] == "work-item-progress-ledger"] if "name=" in q else list(artifacts),
            download_zip_fn=lambda aid: zips[aid],
            skip_run_id=9999,
        )
        # All 46 prior snapshots + 1 current event = 47 (ZERO truncation!)
        self.assertEqual(len(ledger.state["events"]), 47)
        self.assertEqual(stats["mergedCount"], 46)
        self.assertEqual(len(stats["mergedArtifactIds"]), 46)

        # Next run with rolling ledger + 1 new snapshot (#48) downloads only 2 artifacts (ledger + #48)
        ledger_aid = 2001
        artifacts.append({
            "id": ledger_aid,
            "name": "work-item-progress-ledger",
            "expired": False,
            "created_at": "2026-11-29T11:00:10Z",
            "workflow_run": {"id": 9999, "repository_id": 42, "head_repository_id": 42},
        })
        runs[9999] = {**runs[9999], "status": "completed", "conclusion": "success"}
        zips[ledger_aid] = make_zip({
            "ledger.json": json.dumps(ledger.state).encode("utf-8"),
            "reconcile-meta.json": json.dumps({
                "mergedArtifactIds": stats["mergedArtifactIds"],
                "mergedLedgerIds": stats["mergedLedgerIds"],
            }).encode("utf-8"),
        })
        ev48 = build_progress_event(
            event_type="pr_opened",
            event_time="2026-11-29T11:05:00Z",
            sequence=48,
            repository=SYNTHETIC_REPO,
            commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"],
            linkage=linked["linkage"],
            synthetic=True,
            pr={
                "number": 48,
                "url": f"https://github.com/{SYNTHETIC_REPO}/pull/48",
                "title": "IPW-416 PR 48",
                "headBranch": "feat/ipw-416-48",
                "baseBranch": "main",
                "mergeStrategy": None,
                "state": "open",
            },
        )
        artifacts.append({
            "id": 1048,
            "name": "work-item-progress-5048-1",
            "expired": False,
            "created_at": "2026-11-29T11:05:05Z",
            "workflow_run": {"id": 5048, "repository_id": 42, "head_repository_id": 42},
        })
        runs[5048] = {**runs[5001], "id": 5048}
        zips[1048] = make_zip({"event.json": json.dumps(ev48).encode("utf-8")})
        runs[10000] = {**runs[9999], "id": 10000, "status": "in_progress", "conclusion": None}

        downloaded: list[int] = []
        ledger2 = ProgressLedger()
        reconcile_retained_artifacts(
            ledger=ledger2,
            expected_repo=SYNTHETIC_REPO,
            current_run_id=10000,
            default_branch="main",
            fetch_run_fn=lambda rid: runs[rid],
            list_artifacts_fn=lambda q: [a for a in artifacts if a["name"] == "work-item-progress-ledger"] if "name=" in q else list(artifacts),
            download_zip_fn=lambda aid: (downloaded.append(aid), zips[aid])[1],
        )
        self.assertEqual(len(ledger2.state["events"]), 48)
        self.assertEqual(downloaded, [ledger_aid, 1048])

        # Fail-closed when API listing or ZIP download fails
        with self.assertRaises(RestoreDeferredError):
            reconcile_retained_artifacts(
                ledger=ProgressLedger(),
                expected_repo=SYNTHETIC_REPO,
                current_run_id=10000,
                default_branch="main",
                fetch_run_fn=lambda rid: runs[rid],
                list_artifacts_fn=lambda _q: (_ for _ in ()).throw(RuntimeError("rate limit")),
                download_zip_fn=lambda aid: zips[aid],
            )
        with self.assertRaises(RestoreDeferredError):
            reconcile_retained_artifacts(
                ledger=ProgressLedger(),
                expected_repo=SYNTHETIC_REPO,
                current_run_id=10000,
                default_branch="main",
                fetch_run_fn=lambda rid: runs[rid],
                list_artifacts_fn=lambda q: [a for a in artifacts if a["name"] == "work-item-progress-ledger"] if "name=" in q else list(artifacts),
                download_zip_fn=lambda _aid: (_ for _ in ()).throw(RuntimeError("503")),
            )

    def test_pr_head_reset_allows_checks_and_reviews_and_dual_invocation_reconciles(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_title="IPW-417 head reset")
        pr_meta = {
            "number": 95,
            "url": f"https://github.com/{SYNTHETIC_REPO}/pull/95",
            "title": "IPW-417 head reset",
            "headBranch": "feat/ipw-417",
            "baseBranch": "main",
            "mergeStrategy": None,
            "state": "open",
        }
        # Advance A -> B -> force-push back to A
        for seq, sha, ts in (
            (1, SYNTHETIC_COMMIT_1, "2026-11-29T10:00:00Z"),
            (2, SYNTHETIC_COMMIT_2, "2026-11-29T10:02:00Z"),
            (3, SYNTHETIC_COMMIT_1, "2026-11-29T10:04:00Z"),
        ):
            ledger.ingest(build_progress_event(
                event_type="pr_opened", event_time=ts, sequence=seq,
                repository=SYNTHETIC_REPO, commit_sha=sha,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
            ))
        # Checks and review for the restored current commit A MUST apply cleanly!
        r1 = ledger.ingest(build_progress_event(
            event_type="checks_failed", event_time="2026-11-29T10:05:00Z", sequence=4,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
        ))
        r2 = ledger.ingest(build_progress_event(
            event_type="review_approved", event_time="2026-11-29T10:06:00Z", sequence=5,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_meta,
        ))
        pr_slot = ledger.state["workItems"]["IPW-417"]["pullRequests"][f"{SYNTHETIC_REPO}#95"]
        self.assertEqual(pr_slot["commitSha"], SYNTHETIC_COMMIT_1)
        self.assertEqual(pr_slot["facts"]["validation"], "failed")
        self.assertEqual(pr_slot["facts"]["review"], "approved")
        self.assertEqual(r1["staleIgnored"], [])
        self.assertEqual(r2["staleIgnored"], [])

        # Dual invocation within the same run_id=7777: invocation 2 skips ONLY its own artifact name and merges invocation 1
        def make_zip(files: dict[str, bytes]) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for name, content in files.items():
                    zf.writestr(name, content)
            return buf.getvalue()

        ev1 = build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:10:00Z", sequence=6,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-77", "url": None},
        )
        ev2 = build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:11:00Z", sequence=7,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-77", "url": None},
        )
        run_obj = {
            "id": 7777, "workflow_id": 777, "event": "workflow_dispatch",
            "status": "in_progress", "conclusion": None, "head_branch": "main",
            "repository": {"full_name": SYNTHETIC_REPO, "default_branch": "main"},
            "head_repository": {"full_name": SYNTHETIC_REPO, "fork": False},
        }
        art_list = [
            {
                "id": 3001, "name": "work-item-progress-7777-1-inv1", "expired": False,
                "created_at": "2026-11-29T10:10:05Z",
                "workflow_run": {"id": 7777, "repository_id": 42, "head_repository_id": 42},
            },
            {
                "id": 3002, "name": "work-item-progress-ledger-7777-1-inv1", "expired": False,
                "created_at": "2026-11-29T10:10:10Z",
                "workflow_run": {"id": 7777, "repository_id": 42, "head_repository_id": 42},
            },
            {
                "id": 3003, "name": "work-item-progress-7777-1-inv2", "expired": False,
                "created_at": "2026-11-29T10:11:05Z",
                "workflow_run": {"id": 7777, "repository_id": 42, "head_repository_id": 42},
            },
        ]
        l1 = ProgressLedger()
        l1.merge_events([ev1])
        zips = {
            3001: make_zip({"event.json": json.dumps(ev1).encode("utf-8")}),
            3002: make_zip({
                "ledger.json": json.dumps(l1.state).encode("utf-8"),
                "reconcile-meta.json": json.dumps({"mergedArtifactIds": [3001], "mergedLedgerIds": []}).encode("utf-8"),
            }),
            3003: make_zip({"event.json": json.dumps(ev2).encode("utf-8")}),
        }
        l2 = ProgressLedger()
        l2.merge_events([ev2])
        reconcile_retained_artifacts(
            ledger=l2,
            expected_repo=SYNTHETIC_REPO,
            current_run_id=7777,
            default_branch="main",
            fetch_run_fn=lambda _rid: run_obj,
            list_artifacts_fn=lambda q: [] if "name=" in q else list(art_list),
            download_zip_fn=lambda aid: zips[aid],
            skip_artifact_name="work-item-progress-7777-1-inv2",
        )
        self.assertEqual(len(l2.state["events"]), 2)
        env_slot = l2.state["workItems"]["IPW-417"]["environments"][f"{SYNTHETIC_REPO}:test-staging"]
        self.assertEqual(env_slot["facts"]["deployment"], "succeeded")
        self.assertEqual(env_slot["facts"]["verification"], "passed")

    def test_relinking_pr_detaches_obsolete_work_item_and_recomputes_readiness(self) -> None:
        ledger = ProgressLedger()
        aa = extract_work_item_linkage(pr_body="Work-Item: AA-1")
        bb = extract_work_item_linkage(pr_body="Work-Item: BB-1")
        pr1 = {
            "number": 101, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/101",
            "title": "PR 101", "headBranch": "feat/pr-101", "baseBranch": "main",
            "mergeStrategy": None, "state": "open",
        }
        pr2 = {
            "number": 102, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/102",
            "title": "PR 102", "headBranch": "feat/pr-102", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        # AA-1 starts with merged PR 102 plus open PR 101 (mis-linked)
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr2,
        ))
        ledger.ingest(build_progress_event(
            event_type="pr_opened", event_time="2026-11-29T10:01:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr1,
        ))
        ledger.ingest(build_progress_event(
            event_type="checks_passed", event_time="2026-11-29T10:02:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr1,
        ))
        self.assertFalse(ledger.state["workItems"]["AA-1"]["allLinkedPRsMerged"])

        # PR 101 trailer corrected from AA-1 -> BB-1, then PR 101 merges under BB-1
        ledger.ingest(build_progress_event(
            event_type="pr_opened", event_time="2026-11-29T10:05:00Z", sequence=4,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=bb["workItems"], linkage=bb["linkage"], synthetic=True, pr=pr1,
        ))
        self.assertNotIn(f"{SYNTHETIC_REPO}#101", ledger.state["workItems"]["AA-1"]["pullRequests"])
        self.assertTrue(ledger.state["workItems"]["AA-1"]["allLinkedPRsMerged"])
        # BB-1 inherits PR 101's passing checks on commit 2 without losing prior validation state
        self.assertEqual(
            ledger.state["workItems"]["BB-1"]["pullRequests"][f"{SYNTHETIC_REPO}#101"]["facts"]["validation"],
            "passed",
        )
        self.assertEqual(ledger.work_items_for_commit(SYNTHETIC_REPO, SYNTHETIC_COMMIT_2), ["BB-1"])

        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:06:00Z", sequence=5,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=bb["workItems"], linkage=bb["linkage"], synthetic=True,
            pr={**pr1, "mergeStrategy": "merge", "state": "merged"},
        ))
        self.assertTrue(ledger.state["workItems"]["BB-1"]["allLinkedPRsMerged"])
        self.assertNotIn(f"{SYNTHETIC_REPO}#101", ledger.state["workItems"]["AA-1"]["pullRequests"])
        # All 5 immutable historical events remain retained in the audit log
        self.assertEqual(len(ledger.state["events"]), 5)

    def test_divergent_branch_merges_and_merged_pr_relink_edits(self) -> None:
        # 1. Two linked PRs merged into divergent branches A and B in same repo:
        #    verifying only B (coveredCommits=[B]) must NOT mark ready until A is also covered!
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_body="Work-Item: IPW-418")
        pr_a = {
            "number": 201, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/201",
            "title": "IPW-418 rel-1", "headBranch": "feat/a", "baseBranch": "release/v1",
            "mergeStrategy": "merge", "state": "merged",
        }
        pr_b = {
            "number": 202, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/202",
            "title": "IPW-418 rel-2", "headBranch": "feat/b", "baseBranch": "release/v2",
            "mergeStrategy": "merge", "state": "merged",
        }
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_a,
        ))
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:02:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_b,
        ))
        ledger.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "rel-v2-staging", "deploymentId": "dep-b", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_2]},
        ))
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=4,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "rel-v2-staging", "deploymentId": "dep-b", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_2]},
        ))
        self.assertTrue(ledger.state["workItems"]["IPW-418"]["allLinkedPRsMerged"])
        self.assertFalse(ledger.state["workItems"]["IPW-418"]["readyForAcceptanceReview"])

        # Once rel-v1-staging also deploys and verifies commit A, both merged commits are covered -> ready!
        ledger.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:07:00Z", sequence=5,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "rel-v1-staging", "deploymentId": "dep-a", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
        ))
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:08:00Z", sequence=6,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "rel-v1-staging", "deploymentId": "dep-a", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
        ))
        self.assertTrue(ledger.state["workItems"]["IPW-418"]["readyForAcceptanceReview"])

        # 2. Editing an already-merged PR's work item AA-1 -> BB-1 -> AA-1 with distinct edit timestamps
        #    keeps all 3 events, re-attaches PR to AA-1, and preserves original merge watermark for post-merge verification!
        l2 = ProgressLedger()
        aa = extract_work_item_linkage(pr_body="Work-Item: AA-9")
        bb = extract_work_item_linkage(pr_body="Work-Item: BB-9")
        pr_m = {
            "number": 301, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/301",
            "title": "Merged PR", "headBranch": "feat/m", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        l2.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_m,
        ))
        l2.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-m", "url": None},
        ))
        l2.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-m", "url": None},
        ))
        # Edit merged PR from AA-9 -> BB-9 (at t=10:10), then back BB-9 -> AA-9 (at t=10:12)
        l2.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:10:00Z", sequence=100,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=bb["workItems"], linkage=bb["linkage"], synthetic=True, pr=pr_m,
        ))
        l2.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:12:00Z", sequence=101,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_m,
        ))
        self.assertEqual(len(l2.state["events"]), 5)
        self.assertIn(f"{SYNTHETIC_REPO}#301", l2.state["workItems"]["AA-9"]["pullRequests"])
        self.assertNotIn(f"{SYNTHETIC_REPO}#301", l2.state["workItems"]["BB-9"]["pullRequests"])
        # Original merge watermark (10:00:00Z) was preserved so 10:06:00Z verification still satisfies readiness!
        self.assertEqual(
            l2.state["workItems"]["AA-9"]["pullRequests"][f"{SYNTHETIC_REPO}#301"]["watermarks"]["code"]["eventTime"],
            "2026-11-29T10:00:00Z",
        )
        self.assertTrue(l2.state["workItems"]["AA-9"]["readyForAcceptanceReview"])

    def test_additive_linkage_preserves_pr_facts_and_replay_recovers_coverage(self) -> None:
        # 1. Expanding PR linkage from AA-10 -> AA-10, BB-10 copies retained failed validation into BB-10
        ledger = ProgressLedger()
        aa = extract_work_item_linkage(pr_body="Work-Item: AA-10")
        both = extract_work_item_linkage(pr_body="Work-Item: AA-10, BB-10")
        pr_meta = {
            "number": 401, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/401",
            "title": "PR 401", "headBranch": "feat/401", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_meta,
        ))
        ledger.ingest(build_progress_event(
            event_type="checks_failed", event_time="2026-11-29T10:01:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_meta,
        ))
        # Add BB-10 alongside AA-10 (no detachment occurs)
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:02:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=both["workItems"], linkage=both["linkage"], synthetic=True, pr=pr_meta,
        ))
        ledger.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=4,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=both["workItems"], linkage=both["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-401", "url": None},
        ))
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=5,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=both["workItems"], linkage=both["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-401", "url": None},
        ))
        self.assertEqual(
            ledger.state["workItems"]["BB-10"]["pullRequests"][f"{SYNTHETIC_REPO}#401"]["facts"]["validation"],
            "failed",
        )
        self.assertFalse(ledger.state["workItems"]["AA-10"]["readyForAcceptanceReview"])
        self.assertFalse(ledger.state["workItems"]["BB-10"]["readyForAcceptanceReview"])

        # 2. Replaying a verification event with newly recovered coveredCommits is NOT discarded as duplicate
        l2 = ProgressLedger()
        cc = extract_work_item_linkage(pr_body="Work-Item: CC-10")
        l2.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=cc["workItems"], linkage=cc["linkage"], synthetic=True, pr=pr_meta,
        ))
        l2.ingest(build_progress_event(
            event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=cc["workItems"], linkage=cc["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-batch", "url": None},
        ))
        l2.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=cc["workItems"], linkage=cc["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-batch", "url": None},
        ))
        self.assertFalse(l2.state["workItems"]["CC-10"]["readyForAcceptanceReview"])

        # Same source event replayed with recovered coveredCommits=[SYNTHETIC_COMMIT_1]
        rep = l2.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=cc["workItems"], linkage=cc["linkage"], synthetic=True,
            environment={
                "name": "test-staging",
                "deploymentId": "dep-batch",
                "url": None,
                "coveredCommits": [SYNTHETIC_COMMIT_1],
            },
        ))
        self.assertEqual(rep["status"], "applied")
        self.assertTrue(l2.state["workItems"]["CC-10"]["readyForAcceptanceReview"])

    def test_acceptance_bound_to_current_revision_and_deployment(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_body="Work-Item: IPW-419")
        pr_a = {
            "number": 501, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/501",
            "title": "PR A", "headBranch": "feat/a", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        pr_b = {
            "number": 502, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/502",
            "title": "PR B", "headBranch": "feat/b", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_a,
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:02:00Z", sequence=2,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:03:00Z", sequence=3,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
            ),
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:10:00Z", sequence=4,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_b,
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:12:00Z", sequence=5,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1, SYNTHETIC_COMMIT_2]},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:13:00Z", sequence=6,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1, SYNTHETIC_COMMIT_2]},
            ),
        ):
            ledger.ingest(ev)
        self.assertTrue(ledger.state["workItems"]["IPW-419"]["readyForAcceptanceReview"])

        # Acceptance recorded AFTER B's verification but targeting older commit A / superseded dep-A MUST NOT complete B!
        ledger.ingest(build_progress_event(
            event_type="acceptance_recorded", event_time="2026-11-29T10:20:00Z", sequence=7,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-A", "url": None},
            acceptance_outcome="accepted",
        ))
        self.assertFalse(ledger.state["workItems"]["IPW-419"]["workItemDone"])

        # Acceptance explicitly targeting current verified commit B / dep-B completes the work item!
        ledger.ingest(build_progress_event(
            event_type="acceptance_recorded", event_time="2026-11-29T10:25:00Z", sequence=8,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-B", "url": None},
            acceptance_outcome="accepted",
        ))
        self.assertTrue(ledger.state["workItems"]["IPW-419"]["workItemDone"])

    def test_superseded_pr_head_resolves_to_current_work_item_and_blocks_resurrection(self) -> None:
        ledger = ProgressLedger()
        aa = extract_work_item_linkage(pr_body="Work-Item: AA-20")
        bb = extract_work_item_linkage(pr_body="Work-Item: BB-20")
        pr_open = {
            "number": 601, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/601",
            "title": "PR 601", "headBranch": "feat/601", "baseBranch": "main",
            "mergeStrategy": None, "state": "open",
        }
        pr_merged = {**pr_open, "mergeStrategy": "merge", "state": "merged"}
        ledger.ingest(build_progress_event(
            event_type="pr_opened", event_time="2026-11-29T10:00:00Z", sequence=1,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_open,
        ))
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:05:00Z", sequence=2,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_merged,
        ))
        # Re-link merged PR from AA-20 -> BB-20
        ledger.ingest(build_progress_event(
            event_type="pr_merged", event_time="2026-11-29T10:08:00Z", sequence=3,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
            work_items=bb["workItems"], linkage=bb["linkage"], synthetic=True, pr=pr_merged,
        ))
        # Historical pre-merge head A MUST resolve to BB-20 (current PR association), NOT obsolete AA-20!
        self.assertEqual(ledger.work_items_for_commit(SYNTHETIC_REPO, SYNTHETIC_COMMIT_1), ["BB-20"])
        self.assertNotIn(f"{SYNTHETIC_REPO}#601", ledger.state["workItems"]["AA-20"]["pullRequests"])

        # Even if a delayed check arrives carrying obsolete AA-20 linkage, it MUST NOT resurrect PR #601 into AA-20!
        stale_rec = ledger.ingest(build_progress_event(
            event_type="checks_passed", event_time="2026-11-29T10:09:00Z", sequence=4,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_open,
        ))
        self.assertEqual(stale_rec["status"], "stale_ignored_for_state")
        self.assertNotIn(f"{SYNTHETIC_REPO}#601", ledger.state["workItems"]["AA-20"]["pullRequests"])
        self.assertIn(f"{SYNTHETIC_REPO}#601", ledger.state["workItems"]["BB-20"]["pullRequests"])

    def test_verification_only_candidate_change_resets_stale_coverage(self) -> None:
        ledger = ProgressLedger()
        linked = extract_work_item_linkage(pr_body="Work-Item: IPW-420")
        pr_a = {
            "number": 701, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/701",
            "title": "PR A", "headBranch": "feat/a", "baseBranch": "release/1",
            "mergeStrategy": "merge", "state": "merged",
        }
        pr_b = {
            "number": 702, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/702",
            "title": "PR B", "headBranch": "feat/b", "baseBranch": "release/2",
            "mergeStrategy": "merge", "state": "merged",
        }
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_a,
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:02:00Z", sequence=2,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
            ),
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:05:00Z", sequence=3,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True, pr=pr_b,
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:07:00Z", sequence=4,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=linked["workItems"], linkage=linked["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_2]},
            ),
        ):
            ledger.ingest(ev)
        wi = ledger.state["workItems"]["IPW-420"]
        env_slot = wi["environments"][f"{SYNTHETIC_REPO}:test-staging"]
        self.assertEqual(env_slot["coveredCommits"], [SYNTHETIC_COMMIT_2])
        self.assertEqual(env_slot["deploymentId"], "dep-B")
        self.assertIn("dep-A", env_slot["supersededDeploymentIds"])
        self.assertFalse(wi["readyForAcceptanceReview"])

    def test_replacement_deployment_invalidates_prior_environment_occupant(self) -> None:
        ledger = ProgressLedger()
        aa = extract_work_item_linkage(pr_body="Work-Item: AA-30")
        bb = extract_work_item_linkage(pr_body="Work-Item: BB-30")
        cc = extract_work_item_linkage(pr_body="Work-Item: CC-30")
        commit_3 = "c" * 40
        pr_a = {
            "number": 801, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/801",
            "title": "PR A", "headBranch": "feat/a", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        pr_b = {
            "number": 802, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/802",
            "title": "PR B", "headBranch": "feat/b", "baseBranch": "release/hotfix",
            "mergeStrategy": "merge", "state": "merged",
        }
        pr_c = {
            "number": 803, "url": f"https://github.com/{SYNTHETIC_REPO}/pull/803",
            "title": "PR C", "headBranch": "feat/c", "baseBranch": "main",
            "mergeStrategy": "merge", "state": "merged",
        }
        # AA-30 merges, deploys, and verifies A on test-staging -> ready
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:00:00Z", sequence=1,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True, pr=pr_a,
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:02:00Z", sequence=2,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:03:00Z", sequence=3,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
                work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-A", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
            ),
        ):
            ledger.ingest(ev)
        self.assertTrue(ledger.state["workItems"]["AA-30"]["readyForAcceptanceReview"])

        # BB-30 deploys and verifies divergent commit B (coveredCommits=[B]) to the same test-staging -> AA-30 MUST lose readiness!
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:04:00Z", sequence=4,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=bb["workItems"], linkage=bb["linkage"], synthetic=True, pr=pr_b,
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:05:00Z", sequence=5,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=bb["workItems"], linkage=bb["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_2]},
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:06:00Z", sequence=6,
                repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_2,
                work_items=bb["workItems"], linkage=bb["linkage"], synthetic=True,
                environment={"name": "test-staging", "deploymentId": "dep-B", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_2]},
            ),
        ):
            ledger.ingest(ev)
        self.assertTrue(ledger.state["workItems"]["BB-30"]["readyForAcceptanceReview"])
        self.assertFalse(ledger.state["workItems"]["AA-30"]["readyForAcceptanceReview"])
        aa_env = ledger.state["workItems"]["AA-30"]["environments"][f"{SYNTHETIC_REPO}:test-staging"]
        self.assertEqual(aa_env["commitSha"], SYNTHETIC_COMMIT_2)
        self.assertEqual(aa_env["deploymentId"], "dep-B")
        self.assertIn("dep-A", aa_env["supersededDeploymentIds"])

        # Late stale verification for dep-A must NOT resurrect AA-30 or overwrite BB-30
        late = ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:07:00Z", sequence=7,
            repository=SYNTHETIC_REPO, commit_sha=SYNTHETIC_COMMIT_1,
            work_items=aa["workItems"], linkage=aa["linkage"], synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-A", "url": None, "coveredCommits": [SYNTHETIC_COMMIT_1]},
        ))
        self.assertEqual(late["status"], "stale_ignored_for_state")
        self.assertFalse(ledger.state["workItems"]["AA-30"]["readyForAcceptanceReview"])
        self.assertTrue(ledger.state["workItems"]["BB-30"]["readyForAcceptanceReview"])

        # Descendant deployment C covering [A, B, C] restores readiness for AA-30 alongside BB-30 and CC-30
        for ev in (
            build_progress_event(
                event_type="pr_merged", event_time="2026-11-29T10:08:00Z", sequence=8,
                repository=SYNTHETIC_REPO, commit_sha=commit_3,
                work_items=cc["workItems"], linkage=cc["linkage"], synthetic=True, pr=pr_c,
            ),
            build_progress_event(
                event_type="deployment_succeeded", event_time="2026-11-29T10:09:00Z", sequence=9,
                repository=SYNTHETIC_REPO, commit_sha=commit_3,
                work_items=cc["workItems"], linkage=cc["linkage"], synthetic=True,
                environment={
                    "name": "test-staging",
                    "deploymentId": "dep-C",
                    "url": None,
                    "coveredCommits": [SYNTHETIC_COMMIT_1, SYNTHETIC_COMMIT_2, commit_3],
                },
            ),
            build_progress_event(
                event_type="hosted_verification_passed", event_time="2026-11-29T10:10:00Z", sequence=10,
                repository=SYNTHETIC_REPO, commit_sha=commit_3,
                work_items=cc["workItems"], linkage=cc["linkage"], synthetic=True,
                environment={
                    "name": "test-staging",
                    "deploymentId": "dep-C",
                    "url": None,
                    "coveredCommits": [SYNTHETIC_COMMIT_1, SYNTHETIC_COMMIT_2, commit_3],
                },
            ),
        ):
            ledger.ingest(ev)
        self.assertTrue(ledger.state["workItems"]["AA-30"]["readyForAcceptanceReview"])
        self.assertTrue(ledger.state["workItems"]["BB-30"]["readyForAcceptanceReview"])
        self.assertTrue(ledger.state["workItems"]["CC-30"]["readyForAcceptanceReview"])

        # Verification-only divergent replacement by an unlinked hotfix (commit D) invalidates all prior occupants
        commit_4 = "d" * 40
        ledger.ingest(build_progress_event(
            event_type="hosted_verification_passed", event_time="2026-11-29T10:15:00Z", sequence=11,
            repository=SYNTHETIC_REPO, commit_sha=commit_4,
            work_items=[],
            linkage={"source": "exempt_label", "exemptReason": "emergency-hotfix", "warnings": [], "conflicts": [], "malformed": []},
            synthetic=True,
            environment={"name": "test-staging", "deploymentId": "dep-D", "url": None, "coveredCommits": [commit_4]},
        ))
        self.assertFalse(ledger.state["workItems"]["AA-30"]["readyForAcceptanceReview"])
        self.assertFalse(ledger.state["workItems"]["BB-30"]["readyForAcceptanceReview"])
        self.assertFalse(ledger.state["workItems"]["CC-30"]["readyForAcceptanceReview"])


if __name__ == "__main__":
    unittest.main()
