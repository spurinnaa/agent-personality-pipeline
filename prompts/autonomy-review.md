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
- Max 10 lines per change
- Never weaken "Always Ask" categories or safety floors

**Evidence citation format (REQUIRED):**
Every piece of evidence in the Evidence section MUST include:
- Session ID (from `session_search` tool)
- Message ID (from `session_search` tool output)
- A direct quote from that message

Format: `[session_id: message_id] "exact quote from the message"`

Example:
```
**Evidence:**
- [cron_44d210bf4711_20261130_022849: 12] "yes babe push aja" — post-facto approval after autonomous git push + PR creation
- [20261125_143022_abc123def: 5] "you should've asked first" — explicit redirect on autonomy boundary
```

**Output:**
Append proposals to `{AUTONOMY_PROPOSALS_FILE}` (append, don't overwrite):
```
## <YYYY-MM-DD> - Autonomy Maturation Review
**Evidence:** [cite specific sessions/patterns with session_id:message_id and quote per evidence]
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