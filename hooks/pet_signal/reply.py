"""Reading Claude's last reply and finding a question at its end."""
import json
import os
import re


def last_reply(payload):
    text = payload.get("last_assistant_message")
    if isinstance(text, str) and text.strip():
        return text
    path = payload.get("transcript_path")
    if not path or not os.path.exists(path):
        return ""
    with open(path) as f:
        lines = f.readlines()[-200:]
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        msg = entry.get("message") or {}
        if entry.get("type") == "assistant" and msg.get("role") == "assistant":
            parts = [c.get("text", "") for c in msg.get("content", [])
                     if isinstance(c, dict) and c.get("type") == "text"]
            if any(p.strip() for p in parts):
                return "\n".join(parts)
    return ""


def closing_question(text):
    """The last question in the reply's last paragraph, or None.

    A sentence ends at '.', '!' or '?' only when whitespace follows it, so dots
    in file names (README.md) and '?' in URLs don't split or end sentences."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", (text or "").strip()) if p.strip()]
    if not paragraphs:
        return None
    sentences = re.split(r"(?<=[.!?])\s+|\n", paragraphs[-1])
    questions = [s.strip() for s in sentences if re.search(r"\?[\"')\]`*_]*$", s.strip())]
    return questions[-1] if questions else None
