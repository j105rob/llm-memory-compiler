"""Tests for the Cursor preCompact user-visible notice."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

from llm_memory import cursor_pre_compact as PC


def test_notice_mentions_turn_count():
    msg = PC._compaction_notice(12)
    assert "12 turns" in msg
    assert "LMC" in msg


def test_emit_user_message_is_valid_cursor_payload():
    buf = io.StringIO()
    with redirect_stdout(buf):
        PC._emit_user_message(PC._compaction_notice(7))
    payload = json.loads(buf.getvalue())
    # Cursor shows `user_message` to the user during compaction.
    assert set(payload) == {"user_message"}
    assert "7 turns" in payload["user_message"]
