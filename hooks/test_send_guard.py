#!/usr/bin/env python3
"""Tests for send-guard.py and the matcher that hands it a call."""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
SENDS = ("teams_send_chat_message", "teams_send_channel_message", "teams_reply_channel_message", "teams_create_chat",
         "outlook_send_mail", "outlook_send_draft", "outlook_forward_mail", "outlook_respond_to_event",
         "outlook_create_event", "outlook_update_event", "outlook_delete_event", "outlook_set_vacation")
STAYS = ("teams_list_chats", "teams_list_channel_messages", "chat_message_search", "outlook_email_search",
         "outlook_create_draft", "outlook_create_reply_draft", "outlook_update_draft", "outlook_delete_draft",
         "outlook_create_label", "outlook_trash_thread", "read_resource")
SERVERS = ("Microsoft_365", "claude_ai_Microsoft_365")


def matcher():
    hooks = json.loads((HOOKS.parent / "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    return next(h["matcher"] for h in hooks if any("send-guard.py" in c["command"] for c in h["hooks"]))


class SendGuardTest(unittest.TestCase):
    def test_every_send_reaches_the_guard_and_nothing_else_does(self):
        held = {t for t in SENDS + STAYS for s in SERVERS if re.search(matcher(), f"mcp__{s}__{t}")}
        self.assertEqual(set(SENDS), held)

    def test_it_asks_whatever_it_is_handed(self):
        for payload in ("", "{", '{"tool_name": "x"}'):
            ran = subprocess.run([sys.executable, str(HOOKS / "send-guard.py")], input=payload, capture_output=True, text=True)
            answer = json.loads(ran.stdout)["hookSpecificOutput"]
            self.assertEqual((0, "PreToolUse", "ask"), (ran.returncode, answer["hookEventName"], answer["permissionDecision"]))


if __name__ == "__main__":
    unittest.main()
