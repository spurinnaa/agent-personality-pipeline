#!/usr/bin/env python3
from __future__ import annotations
import argparse, difflib, json, os, re, subprocess, sys, tempfile, time
from datetime import date as Date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from identity_lock import identity_lock  # noqa: E402
from pipeline_config import load_config  # noqa: E402
OK, REJECT = 0, 1
WEEK = 7 * 86400
BASELINE = Path("/var/lib/agent-personality-pipeline/soul-baseline.json")  # root-owned, see install-soul-baseline.sh
HEAD = re.compile(r"^#{1,6}\s+(?P<title>.+?)\s*$")
HUNK = re.compile(r"^@@\s+-\d+")
RULES = {"Evidence Standards", "Anti-Sycophancy", "Change Quality", "Stability Rules", "Protected Sections"}
REQ = ("proposal_id", "verdict", "rule", "section", "reason")
ENTRY = re.compile(r"^## .*?(\d{4}-\d{2}-\d{2})", re.M)
ASKED = re.compile(r'\]\s*"[^"]+"\s*[—–-]+\s*\[\s*(request|correction)\s*\]')  # tags that count as evidence
def fail(msg, code=REJECT):
    print(msg, file=sys.stderr)
    sys.exit(code)
def split_sections(text):
    heads, bodies, cur = [], {"": []}, ""  # "" = text above the first heading, never editable
    for line in text.split("\n"):
        m = HEAD.match(line.strip())
        if m:
            cur = m.group("title").strip()
            if cur in bodies:
                return None, None
            heads.append(cur)
            bodies[cur] = [line]
        else:
            bodies[cur].append(line)
    return heads, bodies
def load_verdict(path, track):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        fail(f"error: verdict not valid JSON: {exc}")
    if not isinstance(data, dict) or data.get("track") != track:
        fail("error: verdict track mismatch")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(data.get("date", ""))):
        fail("error: verdict date must be YYYY-MM-DD")
    verdicts = data.get("verdicts")
    if not isinstance(verdicts, list):
        fail("error: verdicts must be a list")
    seen = set()
    for entry in verdicts:
        if not isinstance(entry, dict):
            fail("error: verdict entry must be an object")
        for key in REQ:
            if key not in entry or not isinstance(entry[key], str):
                fail(f"error: verdict entry {key!r} missing or not text")
        if entry["verdict"] not in ("APPROVE", "REJECT"):
            fail("error: verdict must be APPROVE/REJECT")
        if entry["rule"] not in RULES:
            fail(f"error: unknown rule {entry['rule']!r}")
        pid = entry["proposal_id"]
        if pid in seen:
            fail(f"error: duplicate proposal_id {pid!r}")
        seen.add(pid)
    approved = any(v["verdict"] == "APPROVE" for v in verdicts)
    if approved and data.get("patch_file") is None:
        fail("error: APPROVE without patch_file")
    if not approved and data.get("patch_file") is not None:
        fail("error: patch_file set but nothing approved")
    return data
def evidence_problem(proposals, date, state_db=None):
    """None if the review behind this verdict has verified evidence, else the reason.

    The proposals log is append-only, so only the newest entry may speak for the
    verdict, and only if it is from the same day or the day before (the critic may
    run after midnight). verify-evidence.py checks every citation of that entry.
    """
    if proposals is None or not proposals.is_file():
        return f"proposals file not found: {proposals}"
    text = proposals.read_text(encoding="utf-8", errors="replace")
    heads = list(ENTRY.finditer(text))
    if not heads:
        return "proposals file has no dated entry"
    try:
        age = (Date.fromisoformat(date) - Date.fromisoformat(heads[-1].group(1))).days
    except ValueError as exc:
        return f"bad date: {exc}"
    if age not in (0, 1):
        return f"newest proposals entry is from {heads[-1].group(1)}, the verdict is from {date}"
    entry = text[heads[-1].start():]
    if not ASKED.search(entry):
        return "no citation tagged [request] or [correction]"
    copy = Path(tempfile.mkdtemp()) / "entry.md"
    copy.write_text(entry, encoding="utf-8")
    cmd = [sys.executable, str(Path(__file__).resolve().parent / "verify-evidence.py"), "--proposals", str(copy)]
    proc = subprocess.run(cmd + (["--state-db", str(state_db)] if state_db else []), capture_output=True, text=True)
    return None if proc.returncode == 0 else "citation not verified: " + (proc.stdout + proc.stderr).strip()[-300:]
def cap_problem(before, after, approved, general):
    """Count the lines that really change: each place against the cap per change, the sum against the cap per cycle."""
    per_change, per_cycle = general["max_lines_per_change"], general["max_lines_per_cycle"]
    blocks = [(a2 - a1) + (b2 - b1) for op, a1, a2, b1, b2 in
              difflib.SequenceMatcher(None, before.split("\n"), after.split("\n"), autojunk=False).get_opcodes() if op != "equal"]
    if max(blocks, default=0) > per_change:
        return f"one change touches {max(blocks)} lines (max {per_change})"
    limit = min(per_cycle, per_change * approved)
    return f"the patch touches {sum(blocks)} lines (max {limit} for {approved} approved)" if sum(blocks) > limit else None
def integrity_problem(candidate, baseline, orig, cand):
    """The IMMUTABLE regions of the candidate must match the pinned baseline.

    Skipped only when there is nothing to protect: no baseline installed and no
    marker in the file before or after the patch.
    """
    if not baseline.exists() and "IMMUTABLE:" not in orig + cand:
        return None
    checker = Path(__file__).resolve().parent / "soul-integrity-check.py"
    proc = subprocess.run([sys.executable, str(checker), "--soul", str(candidate), "--baseline", str(baseline)],
                          capture_output=True, text=True)
    return None if proc.returncode == 0 else (proc.stdout + proc.stderr).strip()[-300:]
def replace_file(path, data, expected):
    """Write data in one step (temp file + os.replace); refuse if the file changed since it was read."""
    path = path.resolve()  # keep a symlinked identity file a symlink
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gate-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, path.stat().st_mode & 0o777)
        if path.read_bytes() != expected:
            fail("error: identity file changed while the gate was running")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
def git(repo, *args):
    cmd = ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "-c", "user.name=Apply Gate",
           "-c", "user.email=apply-gate@localhost", *args]
    return subprocess.run(cmd, capture_output=True, text=True)
def quota_problem(identity, track, approved, limits):
    """Count the changes this track already got in the last 7 days, from the history of the memory repo.

    Every commit of the gate carries the lines `track:<track>` and `changes:<n>`.
    No readable history means no count, so no change.
    """
    if git(identity.parent, "ls-files", "--error-unmatch", "--", identity.name).returncode:
        return f"{identity} is not tracked in a git repo, so changes cannot be counted"
    log = git(identity.parent, "log", "--format=%ct%n%B%x00")
    if log.returncode:
        return f"cannot read the history: {log.stderr.strip()}"
    used = 0
    for commit in log.stdout.split("\0"):
        stamp, *lines = commit.strip().split("\n")
        if stamp and f"track:{track}" in lines and int(stamp) > time.time() - WEEK:
            used += max([int(x[8:]) for x in lines if re.fullmatch(r"changes:\d{1,4}", x)] + [1])
    allowed = limits[track]["max_changes_per_week"]
    return f"{used} of {allowed} {track} changes used in the last 7 days, {approved} more asked" if used + approved > allowed else None
def commit_change(identity, data, raw, track, date, ids):
    """Replace the file and commit it; on a failed commit put the old content back."""
    def commit(*message):
        done = git(identity.parent, "commit", "-q", *[x for m in message for x in ("-m", m)], "--", identity.name)
        return done.returncode == 0 or (done.stdout + done.stderr).strip()
    if git(identity.parent, "diff", "--quiet", "HEAD", "--", identity.name).returncode:
        if commit("snapshot: edits made outside the gate") is not True:  # keep them apart from ours
            fail("error: cannot snapshot earlier edits")
    replace_file(identity, data, raw)
    names = ", ".join(re.sub(r"[^\w.-]", "_", str(i))[:40] for i in ids)
    result = commit(f"persona({track}): {names}"[:200], f"track:{track}\nchanges:{len(ids)}\nverdict:{date}")
    if result is not True:
        replace_file(identity, raw, data)
        git(identity.parent, "reset", "-q", "--", identity.name)
        fail(f"error: commit failed, change undone: {result}")
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--verdict", type=Path, required=True)
    ap.add_argument("--patch", type=Path, required=True)
    ap.add_argument("--identity", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=Path.cwd() / "config")
    ap.add_argument("--track", choices=["personality", "autonomy"], required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--proposals", type=Path, help="proposals log of this track; without it every approval is rejected")
    ap.add_argument("--baseline", type=Path, default=BASELINE, help="pinned hashes of the IMMUTABLE regions")
    ap.add_argument("--apply", action="store_true", help="write the accepted candidate to --identity and commit it")
    ap.add_argument("--state-db", type=Path, help="Hermes state.db, read when session_search is not importable")
    a = ap.parse_args(argv)
    if not (a.apply and a.identity.is_file()):
        return judge(a)
    try:
        with identity_lock(a.identity):  # from reading the file until the commit
            return judge(a)
    except TimeoutError as exc:
        fail(f"error: {exc}")
def judge(a):
    limits = load_config(a.config)["stability_limits"]
    editable = set(limits[a.track].get("editable_sections", []))
    d = load_verdict(a.verdict, a.track)
    patch_file = d.get("patch_file")
    approved = sum(v["verdict"] == "APPROVE" for v in d["verdicts"])
    if not approved:
        if patch_file is not None:
            fail("error: patch_file set but nothing approved")
        print("OK: nothing approved, nothing to apply")
        return OK
    expected = f"{a.track}-{d['date']}.patch"
    if not isinstance(patch_file, str) or patch_file != expected:
        fail(f"error: patch_file must be exactly {expected!r}")
    problem = evidence_problem(a.proposals, d["date"], a.state_db)
    if problem:
        fail(f"REJECT: evidence: {problem}")
    if not a.patch.exists():
        fail(f"error: patch file not found: {a.patch}")
    try:
        patch_text = a.patch.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        fail("error: patch is not valid utf-8")
    patch_text = patch_text.replace("\r\n", "\n").replace("\r", "\n")
    if not any(HUNK.match(line) for line in patch_text.split("\n")):
        fail("error: patch contains no hunks")
    if not a.identity.exists():
        fail(f"error: identity file not found: {a.identity}")
    a.identity = a.identity.resolve()
    problem = quota_problem(a.identity, a.track, approved, limits) if a.apply else None
    if problem:
        fail(f"REJECT: quota: {problem}")
    raw = a.identity.read_bytes()
    orig = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    oh, ob = split_sections(orig)
    if oh is None:
        fail("error: identity has duplicate section headings: ambiguous, rejected")
    tmp = Path(tempfile.mkdtemp()) / "identity.copy"
    tmp.write_text(orig, encoding="utf-8")
    patch_tmp = Path(tempfile.mkdtemp()) / "patch.patch"
    patch_tmp.write_text(patch_text, encoding="utf-8")
    proc = subprocess.run(["patch", "--no-backup-if-mismatch", "--input", str(patch_tmp), str(tmp)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        fail(f"error: patch did not apply:\n{proc.stdout}{proc.stderr}")
    cand = tmp.read_text(encoding="utf-8")
    ch, cb = split_sections(cand)
    if ch is None:
        fail("error: candidate has duplicate section headings: ambiguous, rejected")
    if oh != ch:
        print("REJECT: patch changes section headings")
        return REJECT
    for head in ["", *oh]:
        if ob.get(head) != cb.get(head) and head not in editable:
            print(f"REJECT: section {head!r} is not editable for {a.track}")
            return REJECT
    problem = cap_problem(orig, cand, approved, limits["general"])
    if problem:
        fail(f"REJECT: size: {problem}")
    problem = integrity_problem(tmp, a.baseline, orig, cand)
    if problem:
        fail(f"REJECT: integrity: {problem}")
    out_dir = a.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / Path(patch_file).name
    out_file.write_text(cand, encoding="utf-8")
    if a.apply:
        data = (cand.replace("\n", "\r\n") if b"\r\n" in raw else cand).encode("utf-8")
        commit_change(a.identity, data, raw, a.track, d["date"], [v["proposal_id"] for v in d["verdicts"] if v["verdict"] == "APPROVE"])
    print(f"OK: {patch_file} applied to {a.identity if a.apply else out_file}")
    return OK
if __name__ == "__main__":
    sys.exit(main())
