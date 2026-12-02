"""Size guards for what opinion-manager injects into a session, kept in one place.

These are guards against silent growth, not external standards: no client documents a limit for this text. Each number is
the measured size at the time it was set plus a small margin, so that adding a sentence is a visible decision in a diff
(raise the number here, with the reason) instead of an accident.
"""
from __future__ import annotations

from pathlib import Path

# Bytes of ``inbox_text.protocol`` with a realistic long install (runtime path 120 characters, project path 80, session id
# 24), in every mode (ask / digest / quiet), with default and with non-default ``--cooldown-hours`` / ``--max-per-session``.
# zh: 3000 is the original budget; measured maximum 2935. en: the English text is longer than the Chinese one, so it has its
# own number; measured maximum 3336 (ask with options), 3298 (digest without options), set with about 2% margin.
PROTOCOL_BYTES = {"zh": 3000, "en": 3400}

# ``skills/opinion-manager/SKILL.md``: the size when the budget was set plus 400 bytes of room.
SKILL_MD_BYTES = 12554 + 400

LONG_RUNTIME = Path("/" + "r" * 119 + "/opinion_manager.py")
LONG_PROJECT = "/" + "p" * 79
SESSION = "session-0123456789abcdef"
