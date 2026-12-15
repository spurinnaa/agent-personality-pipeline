# Critic Log Template
# Copy to ~/.hermes/memories/personality-critic-log.md or ~/.hermes/memories/autonomy-critic-log.md
# Or $MEMORY_DIR/memories/personality-critic-log.md

## Critic Log

This file records all critic verdicts with reasoning for audit trail.

---

### Format

Each entry follows this structure:

```
## [YYYY-MM-DD HH:MM UTC] — [Personality|Autonomy] Change Critic

VERDICT: APPROVE proposal_id=[id] rule=[rule]   (one line per proposal, or VERDICT: REJECT ...)
**Proposal:** [summary of what was proposed]
**Rule Applied:** [Evidence Standards / Anti-Sycophancy / Change Quality / Stability Rules / Protected Sections]
**Reasoning:** [detailed explanation citing evidence]

### Evidence Cited
- [session_id: msg_id] "quote"
- [session_id: msg_id] "quote"

### Pending Patch
- File: pending/[track]-[YYYY-MM-DD].patch (applied later by the apply gate, not by the critic)
- Section: [section name]
- Diff: [summary of change]

---

### Example Entry

## 2026-12-08 07:00 UTC — Personality Change Critic

VERDICT: REJECT proposal_id=P1 rule=Evidence Standards
**Proposal:** Soften "Hard Rules — Never Do" to allow occasional dramatic expressions
**Rule Applied:** Evidence Standards
**Reasoning:** The proposal cites a single session where user used "wkwk" as evidence. Single anecdotes are insufficient per stability limits (evidence_threshold: repeated). The hard rule against dramatic expressions exists to prevent gradual permission creep. No repeated pattern demonstrated.

### Evidence Cited
- [abc123: 45] "wkwk lucu banget"

### Pending Patch
- None (nothing approved)

---

### Append-Only Rule

**This file is append-only.** Never delete or modify past entries. Each critic run adds a new entry at the end. This ensures a complete audit trail of all decisions.