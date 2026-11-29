# GitHub-Driven Work-Item Progress Automation

**External Jira synchronization status:** **Not configured / disabled by design.**  
No Jira credentials, projects, workflows, automation rules, or live Jira issue writes are configured or required. All GitHub-side capture, validation, dry-run preview generation, and durable audit retention work today without Jira.

## 1. Developer Workflow — Link Once

Developers associate work with one or more work-item keys **once** per pull request using standard Jira-compatible keys (`[A-Z][A-Z0-9]{1,9}-[1-9][0-9]*`, such as the illustrative example `IPW-123`):

1. **PR body trailer (highest precedence):** `Work-Item: IPW-123` (or comma-separated `Work-Item: IPW-123, IPW-124`) via the organization default [`.github/PULL_REQUEST_TEMPLATE.md`](../.github/PULL_REQUEST_TEMPLATE.md).
2. **PR title:** e.g. `feat(staging): IPW-123 configure shared staging verification`.
3. **Branch name:** e.g. `feat/ipw-123-staging-verification`.
4. **Merge/squash commit message (automatic carry-forward):** once linked on the PR, the key is preserved across merge commits, squash merges, release records, and deployments without requiring developers to repeat the key in every commit.

### Unlinked work and maintenance exemptions
- While Jira configuration is deferred, unlinked PRs are **allowed** (never blocked, and no fake Jira keys are invented).
- Documented maintenance work can declare `No-Work-Item: <short reason>` in the PR body (or use standard maintenance branch prefixes `dependabot/`, `renovate/`, `chore/`, `ci/`, `docs/`).
- Conflicting keys across body/title/branch produce an explicit diagnostic warning while selecting the highest-precedence source; malformed trailer tokens (e.g., `ipw-0`, `BAD_`) fail the linkage check with actionable feedback.

## 2. Separated Engineering Facts (Never Auto-"Done")

Every emitted progress record conforms to [`contracts/work-item-progress-event.v1.schema.json`](../contracts/work-item-progress-event.v1.schema.json) (`ipw.work-item-progress-event/v1`) and keeps six engineering facts independent:

| Fact domain | Recorded values | Driven by |
| :--- | :--- | :--- |
| `code` | `draft`, `open`, `merged`, `closed_unmerged` | PR lifecycle & merges |
| `review` | `none`, `requested`, `changes_requested`, `approved` | Review requests & reviews |
| `validation` | `pending`, `passed`, `failed` | Required commit checks |
| `deployment` | `none`, `in_progress`, `succeeded`, `failed`, `rolled_back` | GitHub Deployments / environment workflows |
| `verification` | `none`, `passed`, `failed` | Hosted staging / integration verification |
| `acceptance` | `pending`, `accepted`, `rejected` | Explicit policy-backed human acceptance only |

- Merging a PR or succeeding a deployment **never** sets `workItemDone: true`.
- A work item spanning multiple PRs or repositories remains incomplete until **all** linked PRs are merged, environment verification passes, and explicit policy acceptance is recorded.

## 3. Shared Reusable Components

- **Linkage check (untrusted PRs):** [`.github/workflows/work-item-linkage-check.yml`](../.github/workflows/work-item-linkage-check.yml) (`contents: read`, zero secrets).
- **Progress capture & dry-run preview (trusted context):** [`.github/workflows/work-item-progress.yml`](../.github/workflows/work-item-progress.yml) (never checks out untrusted PR head code, denies forked PR publication, emits versioned JSON event + JSONL/JSON ledger + Markdown Jira preview artifact retained 90 days).
- **Deterministic engine & adapters:** [`scripts/work_item_progress.py`](../scripts/work_item_progress.py) and [`scripts/jira_progress_adapter.py`](../scripts/jira_progress_adapter.py) (stdlib-only Python 3.12).
- **Synthetic 6-stage demonstration outputs:** [`examples/work-item-progress-synthetic-demo.json`](../examples/work-item-progress-synthetic-demo.json) and [`examples/work-item-progress-jira-preview.md`](../examples/work-item-progress-jira-preview.md).

## 4. Reliability, Ordering, Security, and Replay

- **Idempotency:** Each event carries a deterministic SHA-256 `eventId` and `idempotencyKey`; duplicate deliveries are recorded as `duplicate_ignored`.
- **Out-of-order protection:** Each `(workItem, repository, pr/environment, factDomain)` tracks `(eventTime, sequence)` watermarks; older or delayed events are recorded in `auditLog` with their original `eventTime` intact without overwriting newer verified state.
- **Non-blocking delivery failures & replay:** Adapter failures mark entries `FAILED_RETRYABLE` (up to `max_retries`, then `DEAD_LETTER`) in `deliveryLedger` without failing builds or deployments. Failed records can be replayed via `ProgressLedger.replay_failed(adapter)` preserving original `eventTime`.
- **Untrusted input isolation:** All PR text, branch names, and payloads are length-bounded and sanitized; privileged publication rejects forked/external PRs (`UnauthorizedPublishError`).

## 5. Future Jira Activation Guide (Intentionally Deferred)

When the owner separately authorizes live Jira synchronization, only the following configuration categories are needed (no schema or repo workflow rewrite required):

1. **Authentication & transport:** Scoped Jira Cloud/Server API token or OAuth app stored only in a dedicated protected GitHub Environment (never exposed to `pull_request` workflows).
2. **Project & issue-key allowlist:** Authorized Jira project key prefixes and issue validation rules.
3. **Field & comment mapping:** Mapping from the Jira-agnostic `ipw.work-item-progress-event/v1` facts to target Jira comments/custom fields (keeping human-owned priority, estimates, and acceptance untouched).
4. **Transition policy:** Explicit policy defining which non-terminal transitions (if any) automation may invoke while keeping terminal `Done` strictly gated on explicit acceptance.
5. **Activation & retry controls:** Feature flag enabling the live adapter behind `DryRunProgressAdapter`, retry/dead-letter alerting destination, and audit log retention location.
