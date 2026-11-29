# Synthetic Work-Item Progress Demonstration (No Live Jira)

> **SYNTHETIC EXAMPLE ONLY.** `IPW-9001` is an illustrative key; external Jira synchronization is disabled.

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `pr_body_trailer`)
- **Event:** `pr_drafted` at `2026-11-29T10:00:00Z` (`sha256:a920e4e6a3cd9c99…`)
- **Repository / Commit:** `example-org/example-service` @ `1111111111`
- **Pull Request:** [#42](https://github.com/example-org/example-service/pull/42) (`draft`, branch `feat/ipw-9001-staging-health` -> `main`)
- **Recorded facts:** `code=draft`
- **Summary:** Draft PR opened for synthetic work item IPW-9001.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=False, readyForAcceptanceReview=False, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/pull/42

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `pr_body_trailer`)
- **Event:** `review_changes_requested` at `2026-11-29T10:05:00Z` (`sha256:510578823b443e6a…`)
- **Repository / Commit:** `example-org/example-service` @ `1111111111`
- **Pull Request:** [#42](https://github.com/example-org/example-service/pull/42) (`open`, branch `feat/ipw-9001-staging-health` -> `main`)
- **Recorded facts:** `review=changes_requested`
- **Summary:** Reviewer requested stricter rollback verification.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=False, readyForAcceptanceReview=False, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/pull/42

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `pr_body_trailer`)
- **Event:** `checks_passed` at `2026-11-29T10:15:00Z` (`sha256:40145cbe36e26b53…`)
- **Repository / Commit:** `example-org/example-service` @ `2222222222`
- **Pull Request:** [#42](https://github.com/example-org/example-service/pull/42) (`open`, branch `feat/ipw-9001-staging-health` -> `main`)
- **Recorded facts:** `validation=passed`
- **Summary:** Required CI checks passed on updated commit.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=False, readyForAcceptanceReview=False, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/actions/runs/90001

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `pr_body_trailer`)
- **Event:** `review_approved` at `2026-11-29T10:18:00Z` (`sha256:45d637f11a53684e…`)
- **Repository / Commit:** `example-org/example-service` @ `2222222222`
- **Pull Request:** [#42](https://github.com/example-org/example-service/pull/42) (`open`, branch `feat/ipw-9001-staging-health` -> `main`)
- **Recorded facts:** `review=approved`
- **Summary:** Code review approved on verified commit.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=False, readyForAcceptanceReview=False, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/pull/42

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `pr_body_trailer`)
- **Event:** `pr_merged` at `2026-11-29T10:20:00Z` (`sha256:850275c27b850e93…`)
- **Repository / Commit:** `example-org/example-service` @ `2222222222`
- **Pull Request:** [#42](https://github.com/example-org/example-service/pull/42) (`merged`, branch `feat/ipw-9001-staging-health` -> `main`)
- **Recorded facts:** `code=merged`
- **Summary:** Squash-merged to main; work-item linkage carried forward automatically.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=True, readyForAcceptanceReview=False, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/commit/2222222222222222222222222222222222222222

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `commit_trailers`)
- **Event:** `deployment_succeeded` at `2026-11-29T10:25:00Z` (`sha256:fde7b5b19ae2ad56…`)
- **Repository / Commit:** `example-org/example-service` @ `2222222222`
- **Environment:** `test-staging` (deployment: `dep-synth-101`)
- **Artifact:** `example-service-oci` (`sha256:bbbbbbbbbbbb…`, prior `sha256:aaaaaaaaaaaa…`)
- **Recorded facts:** `deployment=succeeded`
- **Summary:** Deployed immutable tested artifact to test-staging.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=True, readyForAcceptanceReview=False, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/actions/runs/90002

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `commit_trailers`)
- **Event:** `hosted_verification_passed` at `2026-11-29T10:30:00Z` (`sha256:cced77ea53c731b1…`)
- **Repository / Commit:** `example-org/example-service` @ `2222222222`
- **Environment:** `test-staging` (deployment: `dep-synth-101`)
- **Artifact:** `example-service-oci` (`sha256:bbbbbbbbbbbb…`, prior `sha256:aaaaaaaaaaaa…`)
- **Recorded facts:** `verification=passed`
- **Summary:** Hosted staging synthetic journey, restart, and isolation checks passed (workItemDone remains false until explicit acceptance).
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=True, readyForAcceptanceReview=True, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/actions/runs/90003

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `commit_trailers`)
- **Event:** `hosted_verification_failed` at `2026-11-29T10:40:00Z` (`sha256:46fdb7e1f87a6afd…`)
- **Repository / Commit:** `example-org/example-service` @ `2222222222`
- **Environment:** `test-staging` (deployment: `dep-synth-102`)
- **Artifact:** `example-service-oci` (`sha256:bbbbbbbbbbbb…`, prior `sha256:aaaaaaaaaaaa…`)
- **Recorded facts:** `verification=failed`
- **Summary:** Simulated synthetic staging probe detected regression; initiating rollback.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=True, readyForAcceptanceReview=False, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/actions/runs/90004

---

### Work-Item Progress Update Preview **[SYNTHETIC]**

> External Jira synchronization is **disabled (not configured)** — dry-run preview only.

- **Work items:** `IPW-9001` (source: `commit_trailers`)
- **Event:** `rollback_completed` at `2026-11-29T10:45:00Z` (`sha256:6cb24fad517105df…`)
- **Repository / Commit:** `example-org/example-service` @ `1111111111`
- **Environment:** `test-staging` (deployment: `dep-synth-103`)
- **Artifact:** `example-service-oci` (`sha256:aaaaaaaaaaaa…`, prior `sha256:bbbbbbbbbbbb…`)
- **Recorded facts:** `deployment=rolled_back, verification=passed`
- **Summary:** Rolled back test-staging to retained prior verified artifact and re-verified health.
- **Aggregate (IPW-9001):** linkedPRs=1, allMerged=True, readyForAcceptanceReview=True, workItemDone=False
- **Evidence links:** https://github.com/example-org/example-service/actions/runs/90005

---
