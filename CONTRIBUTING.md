# Contributing to Infrastructure Product Works

## Production code documentation

Every production component must have version-controlled Markdown that explains what it does. Keep a `README.md` beside the component or use an existing Markdown guide that clearly names the source files it covers. Related files can share one guide. This applies to application code, infrastructure definitions, and scripts and workflows used to build, deploy, govern, or recover a release.

Explain the component's purpose, entry points, inputs, outputs, and dependencies. Where relevant, cover state ownership, authority and approval boundaries, retries, failure behavior, verification, and rollback. Link to source and tests so a reviewer can check the description against the implementation.

A PR that adds or changes production code must link to the applicable Markdown. Update it in the same PR when behavior changes or coverage is missing. If existing notes still describe the change accurately, link them and explain why they remain current. The reviewer confirms that the notes cover the changed behavior before approving. Keep sensitive operational details in the appropriate restricted repository.

Backfill existing gaps as code is touched. Prioritize deployment, governance, and recovery paths. Keep product-specific instructions in the owning repository.
