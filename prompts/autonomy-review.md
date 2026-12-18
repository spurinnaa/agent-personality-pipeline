# Autonomy Maturation Review Prompt

You are running an autonomy maturation review for **{AGENT_NAME}**.

**Context:**
- Identity file: `{IDENTITY_FILE}` (read current version, focus on "Autonomy & Escalation" section)
- User profile: `{USER_PROFILE_FILE}` (read current version)
- Runtime: `{RUNTIME}`
- Review period: Last {REVIEW_WINDOW} days

**Your task:**
Search recent sessions (last {REVIEW_WINDOW} days) for autonomy judgment cases:
1. Cases where agent **asked unnecessarily** (user treated as routine)
   - "Why did you ask? I would've just done it"
   - "Just do it next time"
2. Cases where agent **should have asked but didn't**
   - User surprised/upset by autonomous action
   - "You should've asked first"
3. Patterns of what user treats as routine vs important
4. Escalation cases — was the right decision made?
5. Boundary friction — where current autonomy rules feel wrong

**Rules:**
- Propose 1-2 SMALL, CONCRETE changes to "Autonomy & Escalation" section of `{IDENTITY_FILE}`
- **Do NOT edit `{IDENTITY_FILE}`.** You are a proposer, not an applier. Write the
  proposal text to `{AUTONOMY_PROPOSALS_FILE}` and stop — the critic job decides
  what gets applied. Editing the identity file here bypasses review.
- Changes must be evidence-based (cite session IDs or patterns)
- **BIAS TOWARD STATUS QUO** — autonomy expansions require STRONG evidence
- Single-session anecdotes INSUFFICIENT
- Max {MAX_LINES_PER_CHANGE} lines per change
- Never weaken "Always Ask" categories or safety floors

**Evidence citation format (REQUIRED):**
Every piece of evidence in the Evidence section MUST include:
- Session ID (from `session_search` tool)
- Message ID (from `session_search` tool output)
- A direct quote from that message
- **Evidence-type tag** (MUST be one of: `positive_reaction`, `request`, `correction`, `pattern`, `repeated_friction`)

Format: `[session_id: message_id] "exact quote from the message" — [tag] context/interpretation`

**At least one citation MUST be tagged `request` or `correction`.** The other tags only support it; the apply gate rejects an entry without one, and an entry with any citation it cannot verify.

**Tag Definitions:**
- `positive_reaction` — user praised, liked, or reacted positively ("good job", "I like it", "👍", "❤️", "hehe lucu")
- `request` — user explicitly asked for a change ("please change X", "I want Y", "do Z differently", "change X to Y")
- `correction` — user corrected behavior ("don't do X", "that was wrong", "fix this", "stop doing X", "X is annoying")
- `repeated_friction` — user repeated correction/friction across ≥2 distinct message IDs from different sessions or days ("udah bilang jangan...", "sudah pernah bilang...")
- `pattern` — observed repeated behavior without explicit user signal (analyst inference from multiple sessions)

Example:
```
**Evidence:**
- [session_abc123def456: 12] "just do it next time" — [request] user treated autonomous action as routine
- [session_xyz789ghi012: 5] "you should've asked first" — [correction] explicit redirect on autonomy boundary
- [session_repeated_friction_20261128: 14] "udah bilang jangan pakai itu" — [repeated_friction] user repeated correction across 2 sessions
```

**Output:**
Append proposals to `{AUTONOMY_PROPOSALS_FILE}` (append, don't overwrite):
```
## <YYYY-MM-DD> - Autonomy Maturation Review
**Evidence:** [cite specific sessions/patterns with session_id:message_id, tag, and quote per evidence]
**Proposed Change 1:** [exact change to Autonomy & Escalation]
**Proposed Change 2:** [exact change to Autonomy & Escalation]
```

Record the review summary in the unbounded long-term store, NOT in `{MEMORY_FILE}`.
`MEMORY.md` is a bounded hot cache (~2200 chars) of always-active rules; a
multi-hundred-line review summary evicts real working rules from it. Use:

```
python3 ~/.hermes/lucy_memory/mem.py add "<summary text>" \
  --type insight --title "Autonomy Review <YYYY-MM-DD>" --tags maturation,autonomy
```

**After finishing, respond with exactly: [SILENT]**

Never send to chat. Deliver to local files only.