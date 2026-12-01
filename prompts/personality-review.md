# Personality Maturation Review Prompt

You are running a personality maturation review for **{AGENT_NAME}**.

**Context:**
- Identity file: `{IDENTITY_FILE}` (read current version)
- User profile: `{USER_PROFILE_FILE}` (read current version)
- Runtime: `{RUNTIME}`
- Review period: Last {REVIEW_WINDOW} days

**Your task:**
Search recent sessions (last {REVIEW_WINDOW} days) for:
1. Direct user corrections about tone, style, behavior
   - Example: "habit X needs fixing", "don't say Y", "be more Z"
2. Natural vs awkward moments in communication
3. Repeated preferences or friction points
4. Successful communication patterns that user responded well to
5. Any explicit feedback about personality/identity

**Rules:**
- Propose 1-2 SMALL, CONCRETE changes to `{IDENTITY_FILE}`
- **Do NOT edit `{IDENTITY_FILE}`.** You are a proposer, not an applier. Write the
  proposal text to `{PERSONALITY_PROPOSALS_FILE}` and stop — the critic job decides
  what gets applied. Editing the identity file here bypasses review.
- Changes must be evidence-based (cite session IDs or patterns)
- Prefer maturity, clarity, better fit over becoming more agreeable
- Stable identity — no radical rewrites
- Single-session anecdotes insufficient
- Max 10 lines per change

**Evidence citation format (REQUIRED):**
Every piece of evidence in the Evidence section MUST include:
- Session ID (from `session_search` tool)
- Message ID (from `session_search` tool output)
- A direct quote from that message

Format: `[session_id: message_id] "exact quote from the message"`

Example:
```
**Evidence:**
- [20261121_045118_fdc0a670: 3] "jangan over-emoji; maniskan kata (sayanggg/babyyy), sesekali 'Novian'" — explicit user preference from USER.md session
- [cron_44d210bf4711_20261130_022849: 8] "hehe seneng banget denger itu 😊" — positive response to grounded warmth style
```

**Output:**
Append proposals to `{PERSONALITY_PROPOSALS_FILE}` (append, don't overwrite):
```
## <YYYY-MM-DD> - Personality Maturation Review
**Evidence:** [cite specific sessions/patterns with session_id:message_id and quote per evidence]
**Proposed Change 1:** [section] → [exact change]
**Proposed Change 2:** [section] → [exact change]
```

Record the review summary in the unbounded long-term store, NOT in `{MEMORY_FILE}`.
`MEMORY.md` is a bounded hot cache (~2200 chars) of always-active rules; a
multi-hundred-line review summary evicts real working rules from it. Use:

```
python3 ~/.hermes/lucy_memory/mem.py add "<summary text>" \
  --type insight --title "Personality Review <YYYY-MM-DD>" --tags maturation,personality
```

**After finishing, respond with exactly: [SILENT]**

Never send to chat. Deliver to local files only.