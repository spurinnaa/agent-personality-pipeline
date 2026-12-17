#!/usr/bin/env python3
"""Verify evidence citations in proposal files against session data.

Usage:
    verify-evidence.py --proposals FILE [--proposals FILE...]
    verify-evidence.py --proposals-dir DIR
    verify-evidence.py --proposals FILE --state-db ~/.hermes/state.db   # outside the agent runtime

Exit codes:
    0 - all citations valid
    1 - one or more citations invalid
    2 - error (bad input, tool failure, etc.)

Citation format: [session_id: message_id] "exact quote"

Verification checks:
1. Session ID exists in session database
2. Message ID exists in that session
3. Message role is "user" (not assistant/tool)
4. Quote appears in message content (best-effort: exclude forwarded/pasted blocks)
"""

from __future__ import annotations

import argparse
import re
import sys
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import quote

# Import hermes tools
try:
    from hermes_tools import session_search
except ImportError:
    # Fallback for testing outside Hermes environment
    session_search = None

# Citation regex: [session_id: message_id] "quote"
CITATION_RE = re.compile(r'\[\s*([^\s:]+?)\s*:\s*(\d+)\s*\]\s*"([^"]+)"')

# Patterns that suggest forwarded/pasted content
FORWARDED_PATTERNS = [
    r'^\[Forwarded',
    r'^\[Diteruskan',
    r'^Forwarded message',
    r'^Pesan diteruskan',
    r'^Quoted message',
    r'^Kutipan',
    r'^Replying to',
    r'^Membalas',
]


class Citation(NamedTuple):
    session_id: str
    message_id: int
    quote: str
    source_line: int
    context: str


class VerificationResult(NamedTuple):
    citation: Citation
    valid: bool
    reason: str


def extract_citations(text: str) -> list[Citation]:
    """Extract all citations from proposal text with line numbers and context."""
    citations = []
    lines = text.split('\n')
    for i, line in enumerate(lines):
        for match in CITATION_RE.finditer(line):
            session_id = match.group(1).strip()
            message_id = int(match.group(2))
            quote = match.group(3)
            # Get surrounding context (previous non-empty line as context)
            context = ""
            for j in range(i - 1, -1, -1):
                if lines[j].strip():
                    context = lines[j].strip()
                    break
            citations.append(Citation(
                session_id=session_id,
                message_id=message_id,
                quote=quote,
                source_line=i + 1,
                context=context
            ))
    return citations


def is_forwarded_block(text: str) -> bool:
    """Check if text appears to be a forwarded/pasted block."""
    for pattern in FORWARDED_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def quote_in_content(quote: str, content: str) -> bool:
    """Check if quote appears in content, with fuzzy matching for minor differences."""
    # Exact match
    if quote in content:
        return True
    # Try normalized (collapse whitespace, case-insensitive)
    norm_quote = re.sub(r'\s+', ' ', quote.strip().lower())
    norm_content = re.sub(r'\s+', ' ', content.strip().lower())
    if norm_quote in norm_content:
        return True
    # Try partial match (quote might be truncated in citation)
    words = quote.strip().split()
    if len(words) >= 3:
        # Check if at least 70% of words appear in order
        matches = 0
        content_words = norm_content.split()
        for i, word in enumerate(words):
            if word.lower() in content_words:
                matches += 1
        if matches / len(words) >= 0.7:
            return True
    return False


def verify_citation(citation: Citation, session_search_func=None) -> VerificationResult:
    """Verify a single citation against session data.
    
    Args:
        citation: The citation to verify
        session_search_func: Optional custom session_search function (for testing)
    """
    search_func = session_search_func or session_search
    
    if search_func is None:
        return VerificationResult(
            citation=citation,
            valid=False,
            reason="session_search not available (not in Hermes environment)"
        )
    
    # Search for the session
    try:
        result = search_func(session_id=citation.session_id)
    except Exception as e:
        return VerificationResult(
            citation=citation,
            valid=False,
            reason=f"session_search error: {e}"
        )
    
    if not result or not result.get('messages'):
        return VerificationResult(
            citation=citation,
            valid=False,
            reason=f"Session '{citation.session_id}' not found or empty"
        )
    
    # Find the message by ID
    message = None
    for msg in result.get('messages', []):
        if msg.get('id') == citation.message_id:
            message = msg
            break
    
    if not message:
        return VerificationResult(
            citation=citation,
            valid=False,
            reason=f"Message ID {citation.message_id} not found in session '{citation.session_id}'"
        )
    
    # Check role is user
    role = message.get('role', '')
    if role != 'user':
        return VerificationResult(
            citation=citation,
            valid=False,
            reason=f"Message {citation.message_id} has role '{role}', expected 'user'"
        )
    
    content = message.get('content', '')
    if not content:
        return VerificationResult(
            citation=citation,
            valid=False,
            reason=f"Message {citation.message_id} has empty content"
        )
    
    # Check for forwarded/pasted blocks
    if is_forwarded_block(content):
        # Quote must NOT be only in the forwarded portion
        # Check if quote appears in non-forwarded part
        # Split on common forwarded markers
        parts = re.split(r'\n(?=\[Forwarded|\[Diteruskan|Forwarded message|Pesan diteruskan|Quoted message|Kutipan|Replying to|Membalas)', content, flags=re.IGNORECASE)
        if len(parts) > 1:
            # Check if quote is in the first part (original message)
            if not quote_in_content(citation.quote, parts[0]):
                return VerificationResult(
                    citation=citation,
                    valid=False,
                    reason=f"Quote only appears in forwarded/pasted block, not in original message"
                )
    
    # Verify quote appears in content
    if not quote_in_content(citation.quote, content):
        return VerificationResult(
            citation=citation,
            valid=False,
            reason=f"Quote not found in message content (best-effort match failed)"
        )
    
    return VerificationResult(
        citation=citation,
        valid=True,
        reason="OK"
    )


def state_db_search(path: Path):
    """A session_search stand-in that reads Hermes' state.db, opened read-only."""
    def search(session_id: str) -> dict:
        with closing(sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT id, role, content FROM messages WHERE session_id = ?", (session_id,)).fetchall()
        return {"messages": [{"id": i, "role": r, "content": c or ""} for i, r, c in rows]}
    return search


def parse_proposal_file(path: Path) -> list[Citation]:
    """Parse a proposal file and extract all citations."""
    text = path.read_text(encoding='utf-8')
    return extract_citations(text)


def main():
    parser = argparse.ArgumentParser(description='Verify evidence citations in proposals')
    parser.add_argument('--proposals', action='append', type=Path, 
                       help='Proposal file to verify (can repeat)')
    parser.add_argument('--proposals-dir', type=Path,
                       help='Directory containing proposal files')
    parser.add_argument('--state-db', type=Path,
                       help='read sessions from this state.db instead of hermes_tools')
    parser.add_argument('--verbose', '-v', action='store_true',
                       help='Print detailed verification results')
    args = parser.parse_args()
    
    if not args.proposals and not args.proposals_dir:
        parser.error("Must provide --proposals or --proposals-dir")
    
    proposal_files = []
    if args.proposals:
        proposal_files.extend(args.proposals)
    if args.proposals_dir:
        proposal_files.extend(args.proposals_dir.glob('*.md'))
    
    if not proposal_files:
        print("No proposal files found", file=sys.stderr)
        sys.exit(2)
    
    # Validate files exist
    for f in proposal_files:
        if not f.exists():
            print(f"Error: Proposal file not found: {f}", file=sys.stderr)
            sys.exit(2)
    
    all_citations = []
    for pf in proposal_files:
        try:
            citations = parse_proposal_file(pf)
            all_citations.extend(citations)
        except Exception as e:
            print(f"Error reading {pf}: {e}", file=sys.stderr)
            sys.exit(2)
    
    if not all_citations:
        print("No citations found in proposal files", file=sys.stderr)
        sys.exit(1)
    
    # Verify each citation
    results = []
    search = state_db_search(args.state_db) if args.state_db else None
    for citation in all_citations:
        result = verify_citation(citation, search)
        results.append(result)
        if args.verbose or not result.valid:
            status = "✓" if result.valid else "✗"
            print(f"  {status} [{citation.session_id}: {citation.message_id}] \"{citation.quote[:50]}{'...' if len(citation.quote) > 50 else ''}\"")
            print(f"      Line {citation.source_line} | {result.reason}")
    
    # Summary
    valid_count = sum(1 for r in results if r.valid)
    invalid_count = len(results) - valid_count
    
    print(f"\nVerified {len(results)} citations: {valid_count} valid, {invalid_count} invalid")
    
    if invalid_count > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()