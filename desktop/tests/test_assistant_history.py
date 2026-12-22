import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))
from assistant_history import AssistantHistory, HistoryError


class AssistantHistoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "history.json"
        self.reply = {"answer": "Ответ", "points": [{"id": "draft", "lat": 1, "lng": 2}], "demo": True, "api_key": "never-save-this"}

    def test_restart_continue_delete_selected_and_clear_without_saving_credentials(self):
        store = AssistantHistory(self.path)
        first = store.append(None, "Первая сессия", "create", self.reply)
        second = store.append(None, "Другая сессия", "analyze", self.reply)
        store = AssistantHistory(self.path)
        self.assertEqual(len(store.sessions), 2)
        store.append(first, "Продолжение", "analyze", self.reply)
        self.assertEqual(len(store.get(first)["messages"]), 4)
        self.assertEqual(len(store.get(second)["messages"]), 2)
        self.assertNotIn("never-save-this", self.path.read_text(encoding="utf-8"))
        self.assertNotIn("api_key", self.path.read_text(encoding="utf-8"))
        store.mark_applied(first, 1)
        store = AssistantHistory(self.path)
        self.assertTrue(store.get(first)["messages"][-1]["applied"])
        store.delete(first)
        self.assertEqual([s["id"] for s in AssistantHistory(self.path).sessions], [second])
        store.clear()
        self.assertEqual(AssistantHistory(self.path).sessions, [])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["sessions"], [])

    def test_failed_write_preserves_previous_history_and_allows_retry(self):
        store = AssistantHistory(self.path)
        session_id = store.append(None, "Вопрос", "analyze", self.reply)
        before = self.path.read_bytes()
        with patch("assistant_history.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(HistoryError):
                store.append(session_id, "Ещё вопрос", "analyze", self.reply)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(store.get(session_id)["messages"]), 2)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
        store.append(session_id, "Повтор", "analyze", self.reply)
        self.assertEqual(len(AssistantHistory(self.path).get(session_id)["messages"]), 4)

    def test_corrupt_file_is_preserved_until_explicit_clear(self):
        self.path.write_text("damaged history", encoding="utf-8")
        store = AssistantHistory(self.path)
        self.assertTrue(store.error)
        with self.assertRaises(HistoryError):
            store.append(None, "Вопрос", "analyze", self.reply)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "damaged history")
        store.clear()
        self.assertFalse(store.error)
        store.append(None, "Вопрос", "analyze", self.reply)
        self.assertEqual(len(AssistantHistory(self.path).sessions), 1)

    def test_context_is_bounded_without_truncating_saved_transcript(self):
        store = AssistantHistory(self.path)
        session_id = None
        for i in range(15):
            session_id = store.append(session_id, str(i) + "я" * 2000, "analyze", self.reply)
        context = store.context(session_id)
        self.assertLessEqual(len(context), 20)
        self.assertLessEqual(sum(len(m["content"].encode("utf-8")) for m in context), 48000)
        self.assertEqual(len(store.get(session_id)["messages"]), 30)
        self.assertEqual(context[-1]["role"], "assistant")
        self.assertEqual(json.loads(context[-1]["content"])["points"][0]["id"], "draft")

    def test_per_session_drafts_survive_restart_and_failed_write(self):
        store = AssistantHistory(self.path)
        session_id = store.append(None, "Вопрос", "analyze", self.reply)
        store.set_draft(session_id, "Незаконченный вопрос")
        store.set_draft(None, "Новый разговор")
        restored = AssistantHistory(self.path)
        self.assertEqual(restored.draft(session_id), "Незаконченный вопрос")
        self.assertEqual(restored.draft(None), "Новый разговор")
        before = self.path.read_bytes()
        with patch("assistant_history.os.replace", side_effect=OSError("disk error")), self.assertRaises(HistoryError):
            restored.set_draft(session_id, "Нельзя потерять прежний")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(restored.draft(session_id), "Незаконченный вопрос")
