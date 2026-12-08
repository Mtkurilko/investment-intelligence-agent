"""
Skill loader. Each skill is a folder with a SKILL.md that has a small header:

    ---
    name: ...
    description: ...
    triggers: comma, separated, keywords
    status: active | planned
    ---

The agent calls select_skill() on the user's request. If a skill matches, its
instructions get added to the system prompt for that run (and it shows up in
the trace).

The skill is picked by KEYWORD MATCHING IN CODE, not by the LLM. I did that on
purpose because the 4B model wasn't reliable at choosing. The downside (pointed
out in the checkpoint 1 feedback) is that a request with none of the trigger words
gets no skill, e.g. "what did Nvidia say about earnings?" didn't match until I
added "earnings" to the triggers. There's a test case for that now.
If two skills match, the one with more trigger hits wins.
"""
import re
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent


def parse_skill(path):
    raw = Path(path).read_text(encoding="utf-8")
    meta, body = {}, raw
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, flags=re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        body = m.group(2).strip()
    meta["triggers"] = [t.strip().lower() for t in meta.get("triggers", "").split(",") if t.strip()]
    meta.setdefault("name", Path(path).parent.name)
    meta.setdefault("status", "active")
    meta["body"] = body
    meta["path"] = str(path)
    return meta


def list_skills(include_planned=False):
    skills = [parse_skill(p) for p in sorted(SKILLS_DIR.glob("*/SKILL.md"))]
    if not include_planned:
        skills = [s for s in skills if s["status"] == "active"]
    return skills


def select_skill(request):
    """Return (skill, matched_triggers) for the best matching active skill, or (None, [])."""
    text = request.lower()
    best, best_hits = None, []
    for skill in list_skills():
        hits = [t for t in skill["triggers"] if re.search(rf"(?<![\w-]){re.escape(t)}(?![\w-])", text)]
        if len(hits) > len(best_hits):
            best, best_hits = skill, hits
    return best, best_hits
