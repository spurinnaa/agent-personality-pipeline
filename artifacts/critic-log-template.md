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

**Verdict:** APPROVED | REJECTED
**Proposal:** [summary of what was proposed]
**Reasoning:** [detailed explanation citing evidence]

### Evidence Cited
- [session_id: msg_id] "quote"
- [session_id: msg_id] "quote"

### Changes Applied
- Section: [section name]
- Lines: [line range]
- Diff: [summary of change]

---

### Example Entry

## 2026-12-08 07:00 UTC — Personality Change Critic

**Verdict:** REJECTED
**Proposal:** Soften "Hard Rules — Never Do" to allow occasional dramatic expressions
**Reasoning:** The proposal cites a single session where user used "wkwk" as evidence. Single anecdotes are insufficient per stability limits (evidence_threshold: repeated). The hard rule against dramatic expressions exists to prevent gradual permission creep. No repeated pattern demonstrated.

### Evidence Cited
- [abc123: 45] "wkwk lucu banget"

### Changes Applied
- None (rejected)

---

### Append-Only Rule

**This file is append-only.** Never delete or modify past entries. Each critic run adds a new entry at the end. This ensures a complete audit trail of all decisions.