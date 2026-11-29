#!/usr/bin/env python3
"""Jira-independent dry-run and mock progress adapters.

External Jira delivery is strictly disabled until Jira configuration and live
credentials are separately authorized. Missing Jira credentials never fail the
unrelated build, test, or deployment pipeline.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class JiraDeliveryDisabledError(RuntimeError):
    """Raised if live Jira delivery is requested while external delivery is disabled."""


class ProgressAdapter(ABC):
    """Minimal adapter boundary for future Jira (or other tracker) delivery."""

    external_delivery_enabled: bool = False

    @abstractmethod
    def deliver(
        self,
        event: dict[str, Any],
        work_item_snapshots: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Deliver or preview one progress event and return a structured delivery receipt."""


class DryRunProgressAdapter(ProgressAdapter):
    """Default adapter: renders Jira-ready previews locally without network calls or credentials."""

    external_delivery_enabled: bool = False

    def build_future_jira_payload(
        self,
        event: dict[str, Any],
        work_item_snapshots: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Return the minimal, secret-free metadata payload a future Jira adapter would receive."""
        return {
            "mode": "DRY_RUN_ONLY",
            "externalJiraConfigured": False,
            "externalJiraWriteExecuted": False,
            "synthetic": bool(event.get("synthetic", False)),
            "eventId": event["eventId"],
            "idempotencyKey": event["idempotencyKey"],
            "eventType": event["eventType"],
            "eventTime": event["eventTime"],
            "workItems": list(event["workItems"]),
            "repository": event["repository"],
            "commitSha": event["commitSha"],
            "pr": event.get("pr"),
            "environment": event.get("environment"),
            "artifact": event.get("artifact"),
            "facts": dict(event["facts"]),
            "evidenceLinks": list(event.get("evidenceLinks", [])),
            "workItemReadiness": {
                wi: {
                    "allLinkedPRsMerged": snap["allLinkedPRsMerged"],
                    "readyForAcceptanceReview": snap["readyForAcceptanceReview"],
                    "workItemDone": snap["workItemDone"],
                    "linkedPRCount": len(snap["pullRequests"]),
                    "environments": {
                        ek: {
                            "deployment": ev["facts"]["deployment"],
                            "verification": ev["facts"]["verification"],
                        }
                        for ek, ev in snap["environments"].items()
                    },
                }
                for wi, snap in work_item_snapshots.items()
            },
        }

    def render_markdown_preview(
        self,
        event: dict[str, Any],
        work_item_snapshots: dict[str, dict[str, Any]],
    ) -> str:
        """Render a human-readable comment preview for GitHub Step Summary / future Jira sync."""
        synthetic_badge = " **[SYNTHETIC]**" if event.get("synthetic") else ""
        items = ", ".join(event["workItems"]) if event["workItems"] else f"unlinked ({event['linkage']['source']})"
        lines = [
            f"### Work-Item Progress Update Preview{synthetic_badge}",
            "",
            "> External Jira synchronization is **disabled (not configured)** — dry-run preview only.",
            "",
            f"- **Work items:** `{items}` (source: `{event['linkage']['source']}`)",
            f"- **Event:** `{event['eventType']}` at `{event['eventTime']}` (`{event['eventId'][:23]}…`)",
            f"- **Repository / Commit:** `{event['repository']}` @ `{event['commitSha'][:10]}`",
        ]
        if event.get("pr"):
            pr = event["pr"]
            lines.append(
                f"- **Pull Request:** [#{pr['number']}]({pr['url']}) (`{pr['state']}`, branch `{pr['headBranch']}` -> `{pr['baseBranch']}`)"
            )
        if event.get("environment"):
            env = event["environment"]
            lines.append(f"- **Environment:** `{env['name']}` (deployment: `{env.get('deploymentId') or 'n/a'}`)")
        if event.get("artifact"):
            art = event["artifact"]
            prior = f", prior `{art['priorDigest'][:19]}…`" if art.get("priorDigest") else ""
            lines.append(f"- **Artifact:** `{art['name']}` (`{art['digest'][:19]}…`{prior})")
        facts_str = ", ".join(f"{k}={v}" for k, v in event["facts"].items() if v is not None)
        lines.append(f"- **Recorded facts:** `{facts_str or 'none'}`")
        if event.get("summary"):
            lines.append(f"- **Summary:** {event['summary']}")
        for wi, snap in work_item_snapshots.items():
            if wi == "_UNLINKED_":
                continue
            lines.append(
                f"- **Aggregate ({wi}):** linkedPRs={len(snap['pullRequests'])}, "
                f"allMerged={snap['allLinkedPRsMerged']}, "
                f"readyForAcceptanceReview={snap['readyForAcceptanceReview']}, "
                f"workItemDone={snap['workItemDone']}"
            )
        if event.get("evidenceLinks"):
            lines.append("- **Evidence links:** " + ", ".join(event["evidenceLinks"]))
        return "\n".join(lines) + "\n"

    def deliver(
        self,
        event: dict[str, Any],
        work_item_snapshots: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        payload = self.build_future_jira_payload(event, work_item_snapshots)
        preview = self.render_markdown_preview(event, work_item_snapshots)
        return {
            "status": "DRY_RUN_READY",
            "adapter": "DryRunProgressAdapter",
            "externalJiraWriteExecuted": False,
            "payload": payload,
            "previewSummary": preview,
        }


class MockJiraPreviewAdapter(DryRunProgressAdapter):
    """Test/rehearsal adapter supporting transient failure injection for retry/replay verification."""

    def __init__(self, *, fail_next_attempts: int = 0) -> None:
        self._fail_remaining = fail_next_attempts
        self.delivered_payloads: list[dict[str, Any]] = []

    def deliver(
        self,
        event: dict[str, Any],
        work_item_snapshots: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        if self._fail_remaining > 0:
            self._fail_remaining -= 1
            raise ConnectionError("simulated transient downstream Jira outage")
        result = super().deliver(event, work_item_snapshots)
        result["status"] = "DELIVERED_MOCK"
        result["adapter"] = "MockJiraPreviewAdapter"
        self.delivered_payloads.append(result["payload"])
        return result


def assert_external_jira_disabled(*, jira_enabled: bool = False) -> None:
    """Fail closed if live external Jira delivery is requested before separate authorization."""
    if jira_enabled:
        raise JiraDeliveryDisabledError(
            "External Jira delivery is intentionally disabled until separately configured and authorized."
        )
