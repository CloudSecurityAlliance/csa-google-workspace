---
audit_id: 2026-12-23-01
date_started: 2026-12-23T21:04Z
date_completed: 2026-12-23T21:08Z
target: csa-google-workspace
target_commit: bc22c35503393814a5980a975e8080ac96d0f3b8
target_version: 0.55.1 plus unreleased changes for 0.56.0

tool: codex
tool_harness: codex-exec-read-only
tool_workflow: "three separate read-only reviews: access control; sign-in and local files; tools, prompts, demonstration and supply chain"
model: gpt-6.2-astra
subagents: "none"

human_interaction: light
automation: mostly-automated
review_depth: adversarial

scope_covered:
  - "access control: policy, allowlists, raw batches, suggestions, sharing and copying"
  - "sign-in, the saved login, exports, registers and the Claude Desktop setup"
  - "what tools tell clients and people, error text, logs, the demonstration"
  - "release and test workflows, required checks, dependency locks"
  - "dependencies with pip-audit on all four locks; git history with gitleaks; code with bandit"
scope_excluded:
  - "No live Google call during the audit. Findings marked reproduced were run afterwards against in-memory backends."
  - "No test of a live model's response to injected instructions."
  - "No native Windows run by the auditor. The suite runs on Windows in CI."
  - "PyPI, GitHub settings and branch protection were checked by scripts/check_controls.py, not by the auditor."
inputs:
  - "SECURITY.md, THREAT_MODEL.md and the 2026-09-01 audit records"
  - "the change since d33034b, the last audited commit"

findings_total: 29
findings_exploitable: 9
findings_hardening: 18
findings_informational: 2

remediation_status: complete
remediation_context: "fixed before v0.56.0 was released; see REMEDIATION.md"
remediation_record: REMEDIATION.md
supersedes: null

index_label: "2026-12-23 · Codex"
modules_covered:
  - ".github/dependabot.yml"
  - ".github/workflows/api-review.yml"
  - ".github/workflows/controls.yml"
  - ".github/workflows/dependabot-auto-merge.yml"
  - ".github/workflows/doc-claims.yml"
  - ".github/workflows/release.yml"
  - ".github/workflows/relock.yml"
  - ".github/workflows/tests.yml"
  - "SECURITY.md"
  - "THREAT_MODEL.md"
  - "pyproject.toml"
  - "requirements/README.md"
  - "requirements/build-backend.in"
  - "requirements/build-backend.txt"
  - "requirements/build.in"
  - "requirements/build.txt"
  - "requirements/dev.txt"
  - "requirements/uv.in"
  - "requirements/uv.txt"
  - "scripts/api_review.py"
  - "scripts/check_controls.py"
  - "scripts/check_doc_claims.py"
  - "scripts/check_release_history.py"
  - "scripts/gen_audit_index.py"
  - "scripts/lock.sh"
  - "scripts/mcp_smoke.py"
  - "scripts/report_api_reach.py"
  - "src/csa_google_workspace/_anchoring.py"
  - "src/csa_google_workspace/_export.py"
  - "src/csa_google_workspace/_formats.py"
  - "src/csa_google_workspace/allowlist.py"
  - "src/csa_google_workspace/auth.py"
  - "src/csa_google_workspace/backend.py"
  - "src/csa_google_workspace/base.py"
  - "src/csa_google_workspace/comments.py"
  - "src/csa_google_workspace/demo/__init__.py"
  - "src/csa_google_workspace/demo/_cli.py"
  - "src/csa_google_workspace/demo/_feedback.py"
  - "src/csa_google_workspace/demo/_plan.py"
  - "src/csa_google_workspace/demo/_runner.py"
  - "src/csa_google_workspace/documents/__init__.py"
  - "src/csa_google_workspace/documents/doc.py"
  - "src/csa_google_workspace/documents/sheet.py"
  - "src/csa_google_workspace/documents/slides.py"
  - "src/csa_google_workspace/files.py"
  - "src/csa_google_workspace/mcp/_auth_flow.py"
  - "src/csa_google_workspace/mcp/_capabilities.py"
  - "src/csa_google_workspace/mcp/_config.py"
  - "src/csa_google_workspace/mcp/_desktop.py"
  - "src/csa_google_workspace/mcp/_flavours.py"
  - "src/csa_google_workspace/mcp/_inline.py"
  - "src/csa_google_workspace/mcp/_logging.py"
  - "src/csa_google_workspace/mcp/_login.py"
  - "src/csa_google_workspace/mcp/_resources.py"
  - "src/csa_google_workspace/mcp/_schemas.py"
  - "src/csa_google_workspace/mcp/_tools/__init__.py"
  - "src/csa_google_workspace/mcp/_tools/_base.py"
  - "src/csa_google_workspace/mcp/_tools/auth.py"
  - "src/csa_google_workspace/mcp/_tools/comments.py"
  - "src/csa_google_workspace/mcp/_tools/config.py"
  - "src/csa_google_workspace/mcp/_tools/content.py"
  - "src/csa_google_workspace/mcp/_tools/content_write.py"
  - "src/csa_google_workspace/mcp/_tools/demo.py"
  - "src/csa_google_workspace/mcp/_tools/feedback.py"
  - "src/csa_google_workspace/mcp/_tools/files.py"
  - "src/csa_google_workspace/mcp/_tools/suggestions.py"
  - "src/csa_google_workspace/mcp/_untrusted.py"
  - "src/csa_google_workspace/mcp/server.py"
  - "src/csa_google_workspace/permissions.py"
  - "src/csa_google_workspace/policy.py"
  - "src/csa_google_workspace/suggestions.py"
  - "src/csa_google_workspace/workspace.py"
---

# Security audit 2026-12-23-01

## 1. Summary

Three independent reviews of the code that became v0.56.0, before its release. They found 29 things, 9 of
them exploitable in the right circumstances. The most serious: read-only mode ignored the operator's list of readable
files, in every release from v0.11.0 to v0.55.1. Up to v0.30.14 it also opened reading where no list was set.

The findings stayed private until the release that fixes them.

## 2. Method

Each review got the source, the threat model and one area to cover, without network access. The author of the fixes
then checked every finding by running it where that was possible. One was disproved that way.

## 3. How far to trust it

The reviews were done by one model, and checked by another. Four earlier reviews of the same changes, each looking at one pull
request, had not found the read-only problem: it was older than any of them. What was read in full is listed above; the
rest was not covered.

See [FINDINGS.md](FINDINGS.md), [REMEDIATION.md](REMEDIATION.md) and the [threat model as it was](THREAT_MODEL.md).
