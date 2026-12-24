import os
from pathlib import Path
import sys
import threading
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/my_package"))

from PyQt5.QtCore import QElapsedTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLineEdit, QMessageBox
from api_client import ApiClient, ApiError
from assistant_dialog import AssistantDialog


class AssistantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.api = Mock()
        self.api.ai_status.return_value = {"requires_user_key": True, "model": "", "provider": "https://api.openai.com/v1"}
        self.point = {"id": "draft", "lat": 0, "lng": 30.34, "name": "A", "deep": "120", "fileNames": []}
        self.api.ai_chat.return_value = {"demo": False, "answer": "Проверьте предложение", "points": [self.point]}
        self.api.import_points.return_value = [self.point]
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.history_path = Path(self.temp.name) / "assistant_history.json"
        self.dialog = AssistantDialog(self.api, history_path=self.history_path)
        self.addCleanup(self.dialog.deleteLater)
        self.wait_finished()
        self.dialog.api_key.setText("user-key")
        self.dialog.model.setText("user-model")

    def wait_finished(self):
        timer = QElapsedTimer()
        timer.start()
        while self.dialog.worker is not None and timer.elapsed() < 5000:
            QTest.qWait(10)
        self.assertIsNone(self.dialog.worker, "Background request did not finish")

    def ask(self):
        self.dialog.mode.setCurrentIndex(1)
        self.dialog.prompt.setPlainText("A;0;30.34;120")
        self.dialog.ask()
        self.wait_finished()

    def test_preview_requires_apply_and_cannot_apply_twice(self):
        added = []
        self.dialog.points_added.connect(added.extend)
        self.ask()
        self.api.import_points.assert_not_called()
        self.assertEqual(self.dialog.table.item(0, 1).text(), "0")
        self.assertTrue(self.dialog.apply.isEnabled())
        self.dialog.save_points()
        self.wait_finished()
        self.assertEqual(added, [self.point])
        self.assertFalse(self.dialog.apply.isEnabled())
        self.dialog.save_points()
        self.api.import_points.assert_called_once_with([self.point])

    def test_file_import_asks_for_coordinates_and_duplicate_decisions_before_apply(self):
        from assistant_import_review import import_problem
        file_path = Path(self.temp.name) / "a.car"
        file_path.write_text("no coordinates", encoding="utf-8")
        plan = {"id": "batch", "rows": [{"source": "a.car", "point": {"name": "A", "lat": None, "lng": None}, "files": ["a"], "issues": ["Укажите координаты"], "matches": [], "previous": [], "action": "", "target": ""}], "files": {"a": {"name": "a.car", "data": "bm8="}}, "file_versions": {"a.car": None}, "warnings": []}
        self.api.ai_import_preview.return_value = plan
        self.api.ai_import_apply.return_value = {"created": 1, "updated": 0, "attached": 0, "skipped": 0, "points": [self.point]}
        self.dialog.attachment_paths = [str(file_path)]
        self.dialog.ask()
        self.wait_finished()
        self.api.ai_import_apply.assert_not_called()
        review = self.dialog.import_review
        self.assertIn("действие", import_problem(review.plan))
        review.actions[0].setCurrentIndex(review.actions[0].findData("create"))
        self.assertFalse(review.apply.isEnabled())
        review.fields[0]["lat"].setText("0")
        review.fields[0]["lng"].setText("30,34")
        self.assertTrue(review.apply.isEnabled())
        self.assertEqual(review.plan["rows"][0]["point"]["lat"], 0)
        self.dialog.apply_import()
        self.wait_finished()
        self.assertIsNone(review.plan)
        self.assertEqual(self.dialog.attachment_paths, [])
        self.assertIn("Создано: 1", self.dialog.answer.toPlainText())
        self.assertNotIn("bm8=", self.history_path.read_text(encoding="utf-8"))
        self.dialog.apply_import()
        self.api.ai_import_apply.assert_called_once()

    def test_file_review_retains_choices_when_server_reports_conflict(self):
        plan = {"id": "batch", "rows": [{"source": "a.car", "point": self.point, "files": [], "issues": [], "matches": [], "previous": [], "action": "create", "target": ""}], "files": {}, "file_versions": {}, "warnings": []}
        self.dialog.import_review.show_plan(plan)
        self.api.ai_import_apply.side_effect = ApiError("Точки изменились. Повторите разбор.")
        self.dialog.apply_import()
        self.wait_finished()
        self.assertIsNotNone(self.dialog.import_review.plan)
        self.assertTrue(self.dialog.import_review.apply.isEnabled())
        self.assertIn("Точки изменились", self.dialog.status.text())

    def test_chat_file_picker_accepts_rar_and_sevenz(self):
        paths = [str(Path(self.temp.name) / "points.rar"), str(Path(self.temp.name) / "points.7z")]
        with patch("assistant_dialog.QFileDialog.getOpenFileNames", return_value=(paths,"")) as picker:
            self.dialog.choose_files()
        self.assertEqual(self.dialog.attachment_paths, paths)
        file_filter = picker.call_args.args[3]
        self.assertIn("*.rar", file_filter)
        self.assertIn("*.7z", file_filter)
        self.api.ai_import_apply.assert_not_called()

    def test_editing_request_keeps_the_original_proposal_bound_to_its_message(self):
        self.ask()
        original = list(self.dialog.proposals)
        self.dialog.prompt.setPlainText("Other point")
        self.assertEqual(self.dialog.proposals, original)
        self.assertTrue(self.dialog.apply.isEnabled())

    def test_api_error_allows_retry(self):
        self.api.ai_chat.side_effect = ApiError("API ИИ вернул HTTP 429")
        self.ask()
        self.assertIn("429", self.dialog.status.text())
        self.assertTrue(self.dialog.send.isEnabled())
        self.assertFalse(self.dialog.apply.isEnabled())
        self.api.ai_chat.side_effect = None
        self.ask()
        self.assertTrue(self.dialog.apply.isEnabled())

    def test_provider_comes_from_server_and_filled_fields_do_not_claim_success(self):
        self.dialog.model.clear()
        model = "gpt://new-folder/qwen4-35b-a3b"
        self.dialog.show_status({"provider":"https://ai.api.cloud.yandex.net/v1", "model":model})
        self.assertIn("Yandex AI Studio", self.dialog.provider.text())
        self.assertIn("https://ai.api.cloud.yandex.net/v1", self.dialog.provider.text())
        self.assertEqual(self.dialog.model.text(), model)
        self.assertNotIn("ИИ подключён", self.dialog.status.text())
        self.dialog.model.setText("gpt://another-folder/qwen4-35b-a3b")
        self.dialog.show_status({"provider":"https://ai.api.cloud.yandex.net/v1", "model":model})
        self.assertIn("another-folder", self.dialog.model.text())

    def test_yandex_model_with_openai_server_does_not_send_key_to_wrong_provider(self):
        self.dialog.model.setText("gpt://new-folder/qwen4-35b-a3b")
        self.dialog.prompt.setPlainText("Проверь данные")
        self.dialog.ask()
        self.api.ai_chat.assert_not_called()
        self.assertEqual(self.dialog.tabs.currentIndex(), 2)
        self.assertIn("MAP_AI_BASE_URL", self.dialog.status.text())
        self.dialog.show_status({"provider":"https://ai.api.cloud.yandex.net/v1", "model":""})
        self.dialog.ask()
        self.wait_finished()
        self.api.ai_chat.assert_called_once()

    def test_close_during_request_keeps_worker_alive(self):
        release = threading.Event()
        self.api.ai_chat.side_effect = lambda *args, **kwargs: (release.wait(3), {"demo":True,"answer":"ok","points":[]})[1]
        self.dialog.prompt.setPlainText("Анализ")
        self.dialog.show()
        self.dialog.ask()
        try:
            self.dialog.reject()
            self.assertTrue(self.dialog.isVisible())
            self.assertFalse(self.dialog.close_button.isEnabled())
        finally:
            release.set()
            self.wait_finished()
        self.dialog.reject()
        self.assertFalse(self.dialog.isVisible())

    def test_user_key_is_masked_passed_per_request_and_cleared_on_close(self):
        self.dialog.api_key.setText("user-key")
        self.dialog.model.setText("user-model")
        self.assertEqual(self.dialog.api_key.echoMode(), QLineEdit.Password)
        self.ask()
        self.api.ai_chat.assert_called_once_with("A;0;30.34;120", "create", api_key="user-key", model="user-model", history=[])
        self.dialog.api_key.clear()
        previous_calls = self.api.ai_chat.call_count
        self.ask()
        self.assertEqual(self.api.ai_chat.call_count, previous_calls)
        self.assertIn("API-ключ", self.dialog.status.text())
        self.dialog.api_key.setText("user-key")
        self.dialog.reject()
        self.assertEqual(self.dialog.api_key.text(), "")

    def test_model_required_when_user_enters_key(self):
        self.dialog.model.clear()
        self.dialog.api_key.setText("user-key")
        self.dialog.prompt.setPlainText("Анализ")
        self.dialog.ask()
        self.api.ai_chat.assert_not_called()
        self.assertIn("Укажите модель", self.dialog.status.text())
        self.assertEqual(self.dialog.tabs.currentIndex(), 2)

    def reopen_assistant(self, path=None):
        self.dialog.reject()
        self.dialog = AssistantDialog(self.api, history_path=path or self.history_path)
        self.addCleanup(self.dialog.deleteLater)
        self.wait_finished()

    def test_remembered_key_and_model_survive_reopening_without_entering_history(self):
        self.dialog.remember_api_key.setChecked(True)
        self.dialog.prompt.setPlainText("Несохранённый запрос")
        self.reopen_assistant()
        self.assertEqual(self.dialog.api_key.text(), "user-key")
        self.assertEqual(self.dialog.model.text(), "user-model")
        self.assertTrue(self.dialog.remember_api_key.isChecked())
        self.assertNotIn("user-key", self.history_path.read_text(encoding="utf-8"))
        self.api.ai_chat.assert_not_called()

    def test_key_is_removed_immediately_on_opt_out_and_model_is_retained(self):
        self.dialog.remember_api_key.setChecked(True)
        self.dialog.remember_api_key.setChecked(False)
        self.assertNotIn("user-key", self.dialog.settings_path.read_text(encoding="utf-8"))
        self.reopen_assistant()
        self.assertEqual(self.dialog.api_key.text(), "")
        self.assertEqual(self.dialog.model.text(), "user-model")
        self.assertFalse(self.dialog.remember_api_key.isChecked())

    def test_other_server_does_not_inherit_the_key(self):
        self.dialog.remember_api_key.setChecked(True)
        self.reopen_assistant(Path(self.temp.name) / "other-server" / "assistant_history.json")
        self.assertEqual(self.dialog.api_key.text(), "")
        self.assertFalse(self.dialog.remember_api_key.isChecked())

    def test_settings_write_failure_is_visible_and_preserves_saved_preferences(self):
        self.dialog.remember_api_key.setChecked(True)
        saved = self.dialog.settings_path.read_bytes()
        self.dialog.api_key.setText("changed-key")
        with patch("assistant_settings.os.replace", side_effect=OSError("disk error")):
            self.assertFalse(self.dialog.save_connection_settings())
        self.assertIn("Не удалось сохранить", self.dialog.status.text())
        self.assertEqual(self.dialog.settings_path.read_bytes(), saved)

    def test_close_clears_memory_without_overwriting_remembered_key(self):
        self.dialog.remember_api_key.setChecked(True)
        self.dialog.show()
        self.dialog.api_key.setFocus()
        self.dialog.close()
        self.assertEqual(self.dialog.api_key.text(), "")
        # A late focus-out signal must not save the now-cleared password field.
        self.dialog.api_key.editingFinished.emit()
        self.reopen_assistant()
        self.assertEqual(self.dialog.api_key.text(), "user-key")

    def test_failed_followup_preserves_transcript_and_retry_draft(self):
        self.ask()
        before = self.dialog.answer.toPlainText()
        self.dialog.prompt.setPlainText("Уточните дебит")
        self.api.ai_chat.side_effect = ApiError("ИИ временно недоступен")
        self.dialog.ask()
        self.wait_finished()
        self.assertEqual(self.dialog.answer.toPlainText(), before)
        self.assertEqual(self.dialog.prompt.toPlainText(), "Уточните дебит")
        self.assertIn("недоступен", self.dialog.status.text())

    def test_same_session_keeps_draft_and_earlier_proposal_applies_to_exact_message(self):
        self.ask()
        session_id = self.dialog.session_id
        self.dialog.prompt.setPlainText("Черновик продолжения")
        self.dialog.select_session()
        self.assertEqual(self.dialog.prompt.toPlainText(), "Черновик продолжения")
        self.api.ai_chat.return_value = {"answer": "Пояснение", "points": [], "demo": False}
        self.dialog.ask()
        self.wait_finished()
        self.assertEqual(self.dialog.proposal_messages.currentData(), 1)
        self.dialog.save_points()
        self.wait_finished()
        messages = self.dialog.history.get(session_id)["messages"]
        self.assertTrue(messages[1]["applied"])
        self.assertFalse(messages[3]["applied"])

    def test_review_target_and_summary_stay_consistent(self):
        plan = {"id": "batch", "rows": [{"source": "a.car", "point": self.point, "files": [], "issues": [], "matches": [self.point], "previous": [], "action": "update", "target": "draft"}], "files": {}, "file_versions": {}, "warnings": []}
        self.dialog.import_review.show_plan(plan)
        self.assertEqual(self.dialog.import_review.targets[0].currentData(), "draft")
        self.api.ai_import_apply.return_value = {"created": 0, "updated": 1, "attached": 0, "skipped": 0, "points": [self.point]}
        self.dialog.apply_import()
        self.wait_finished()
        self.assertEqual(self.dialog.answer.toPlainText().count("Обновлено: 1"), 1)

    def test_chat_starts_without_settings_and_examples_prepare_request(self):
        self.dialog.show()
        self.assertEqual(self.dialog.tabs.currentIndex(), 0)
        self.assertFalse(self.dialog.api_key.isVisible())
        self.assertFalse(self.dialog.table.isVisible())
        self.dialog.use_example(False)
        self.assertEqual(self.dialog.mode.currentData(), "analyze")
        self.assertIn("сводку", self.dialog.prompt.toPlainText())
        self.dialog.use_example(True)
        self.assertEqual(self.dialog.mode.currentData(), "create")
        self.assertIn("59.93", self.dialog.prompt.toPlainText())
        self.api.ai_chat.assert_not_called()
        self.dialog.tabs.setCurrentIndex(2)
        self.assertTrue(self.dialog.api_key.isVisible())
        self.dialog.reject()

    def test_saved_session_reopens_and_continuation_sends_previous_messages(self):
        self.ask()
        first = self.dialog.session_id
        self.dialog.reject()
        self.dialog = AssistantDialog(self.api, history_path=self.history_path)
        self.addCleanup(self.dialog.deleteLater)
        self.wait_finished()
        self.dialog.api_key.setText("user-key")
        self.dialog.model.setText("user-model")
        self.dialog.sessions.setCurrentIndex(self.dialog.sessions.findData(first))
        self.assertIn("A;0;30.34;120", self.dialog.answer.toPlainText())
        self.assertTrue(self.dialog.apply.isEnabled())
        self.dialog.prompt.setPlainText("Продолжение")
        self.dialog.ask()
        self.wait_finished()
        history = self.api.ai_chat.call_args.kwargs["history"]
        self.assertEqual([m["role"] for m in history], ["user", "assistant"])
        self.assertIn("A;0;30.34;120", history[0]["content"])
        self.assertEqual(len(self.dialog.history.get(first)["messages"]), 4)

    def test_delete_selected_cancel_and_clear_history_do_not_touch_map_or_key(self):
        self.ask()
        first = self.dialog.session_id
        self.dialog.start_session()
        self.ask()
        second = self.dialog.session_id
        self.assertNotEqual(first, second)
        self.dialog.api_key.setText("user-key")
        self.dialog.sessions.setCurrentIndex(self.dialog.sessions.findData(first))
        with patch("assistant_dialog.QMessageBox.question", return_value=QMessageBox.No):
            self.dialog.remove_session()
        self.assertEqual(len(self.dialog.history.sessions), 2)
        with patch("assistant_dialog.QMessageBox.question", return_value=QMessageBox.Yes):
            self.dialog.remove_session()
        self.assertEqual([s["id"] for s in self.dialog.history.sessions], [second])
        with patch("assistant_dialog.QMessageBox.question", return_value=QMessageBox.Yes):
            self.dialog.remove_history()
        self.assertEqual(self.dialog.history.sessions, [])
        self.assertEqual(self.dialog.api_key.text(), "user-key")
        self.api.import_points.assert_not_called()

    def test_user_key_is_sent_only_for_ai_and_requires_https_for_remote_server(self):
        response = Mock(ok=True, status_code=200)
        response.json.return_value = {"demo": False, "answer": "ok", "points": []}
        with patch("api_client.requests.request", return_value=response) as request:
            api = ApiClient("https://map.example", token="map-token")
            api.ai_chat("Анализ", "analyze", api_key=" user-key ", model="user-model")
            self.assertEqual(request.call_args.kwargs["json"]["api_key"], "user-key")
            self.assertFalse(request.call_args.kwargs["allow_redirects"])
            api.list_points()
            self.assertIsNone(request.call_args.kwargs["json"])
            with self.assertRaisesRegex(ApiError, "HTTPS"):
                ApiClient("http://map.example").ai_chat("Анализ", "analyze", api_key="user-key", model="user-model")

    def test_http_boundary_uses_longer_ai_timeout_and_same_map_token(self):
        response = Mock(ok=True, status_code=200)
        response.json.return_value = {"demo": True, "answer": "ok", "points": []}
        with patch("api_client.requests.request", return_value=response) as request:
            ApiClient("http://localhost:8080", token="map-token").ai_chat("Анализ", "analyze")
        self.assertEqual(request.call_args.args, ("POST", "http://localhost:8080/ai/chat"))
        self.assertEqual(request.call_args.kwargs["json"], {"prompt": "Анализ", "mode": "analyze"})
        self.assertEqual(request.call_args.kwargs["timeout"], (5, 90))
        self.assertEqual(request.call_args.kwargs["headers"], {"Authorization": "Basic bWFwOm1hcC10b2tlbg=="})

    def test_folder_selection_collects_car_recursively_accumulates_and_batches_large_sets(self):
        root = Path(self.temp.name) / "car_folders"
        (root / "a" / "nested").mkdir(parents=True)
        (root / "b").mkdir(parents=True)
        f1 = root / "a" / "one.car"
        f2 = root / "a" / "nested" / "two.CAR"
        f3 = root / "a" / "ignore.txt"
        f4 = root / "b" / "three.car"
        for f in (f1, f2, f3, f4):
            f.write_bytes(b"data")

        dialog = self.dialog
        with patch("assistant_dialog.QFileDialog.getExistingDirectory", return_value=str(root / "a")):
            dialog.choose_folder()
        self.assertEqual(len(dialog.attachment_paths), 2)
        with patch("assistant_dialog.QFileDialog.getExistingDirectory", return_value=str(root / "b")):
            dialog.choose_folder()
        self.assertEqual(len(dialog.attachment_paths), 3)
        # Adding an already-present file does not duplicate it.
        dialog.add_attachments([str(f1)])
        self.assertEqual(len(dialog.attachment_paths), 3)

        # More than 40 files splits into sequential batches.
        many_dir = Path(self.temp.name) / "many_cars"
        many_dir.mkdir()
        many = []
        for i in range(45):
            p = many_dir / f"well_{i:02d}.car"
            p.write_bytes(b"x")
            many.append(str(p))
        batches = dialog._prepare_import_batches(many)
        self.assertEqual([len(b) for b in batches], [40, 5])

        from assistant_import_review import import_summary
        summary = import_summary({"total": 5, "created": 2, "updated": 1, "attached": 1, "updated_points": 2, "skipped": 1})
        self.assertIn("Создано: 2", summary)
        self.assertIn("Обновлено: 2", summary)
        self.assertIn("прикреплено .car: 1", summary)
        self.assertIn("Пропущено: 1", summary)

    def test_mcp_focus_ids_and_action_proposals_apply_flow(self):
        actions = [
            {"type": "update", "point_id": "p1", "patch": {"deep": "60 м"}, "summary": "Обновить «Рекково»: глубина → 60 м"},
            {"type": "recolor", "point_ids": ["p1", "p2"], "color": "#ff4757", "summary": "Перекрасить 2 точ. в цвет #ff4757"},
        ]
        self.api.ai_chat.return_value = {
            "demo": False,
            "answer": "Показал точки и подготовил изменения.",
            "points": [],
            "focus_ids": ["p1", "p2"],
            "actions": actions,
            "tools_used": ["search_points", "show_points", "propose_update_point"],
        }
        self.api.ai_actions_apply.return_value = {
            "created": [],
            "updated": [{"id": "p1", "lat": 59.45, "lng": 29.28, "deep": "60 м"}],
            "recolored": ["p1", "p2"],
            "deleted": [],
            "focus_ids": ["p1", "p2"],
            "summary": "Применено — обновлено: 1, перекрашено: 2.",
        }

        focused = []
        changed = []
        self.dialog.points_focused.connect(focused.append)
        self.dialog.map_changed.connect(changed.append)

        self.dialog.api_key.setText("test-key")
        self.dialog.model.setText("test-model")
        self.dialog.mode.setCurrentIndex(1)
        self.dialog.prompt.setPlainText("Покажи и обнови Рекково")
        self.ask()

        self.assertEqual(focused, [["p1", "p2"]])
        self.assertFalse(self.dialog.focus_bar.isHidden())
        self.assertIn("Показать на карте (2)", self.dialog.focus_button.text())
        self.dialog.focus_button.click()
        self.assertEqual(focused, [["p1", "p2"], ["p1", "p2"]])

        self.assertEqual(self.dialog.apply.text(), "Применить изменения")
        self.assertTrue(self.dialog.apply.isEnabled())
        self.assertIn("Обновить «Рекково»", self.dialog.actions_summary.text())

        self.dialog.save_points()
        self.wait_finished()
        self.api.ai_actions_apply.assert_called_once_with(actions)
        self.assertEqual(changed, [["p1", "p2"]])
        self.assertIn("Применено — обновлено: 1, перекрашено: 2.", self.dialog.answer.toPlainText())

    def test_chat_transcript_highlights_user_and_assistant_in_different_colors(self):
        self.ask()
        doc = self.dialog.answer.document()
        user_color = None
        assistant_color = None
        block = doc.begin()
        while block.isValid():
            text = block.text()
            if text.startswith("Вы: "):
                it = block.begin()
                user_color = it.fragment().charFormat().foreground().color().name().lower()
            elif text.startswith("Помощник: "):
                it = block.begin()
                assistant_color = it.fragment().charFormat().foreground().color().name().lower()
            block = block.next()
        self.assertIsNotNone(user_color)
        self.assertIsNotNone(assistant_color)
        self.assertNotEqual(user_color, assistant_color)

    def test_import_review_accept_all_resolves_pending_rows_and_enables_apply(self):
        from assistant_import_review import import_problem
        plan = {
            "id": "bulk-accept",
            "warnings": [],
            "files": {
                "f1": {"name": "a.car", "data": "MQ=="},
                "f2": {"name": "b.car", "data": "Mg=="},
                "f3": {"name": "c.car", "data": "Mw=="},
                "f4": {"name": "d.car", "data": "NA=="},
            },
            "file_versions": {},
            "rows": [
                # 1. Geocoded point with valid coords, undecided -> create
                {"source": "a.car", "point": {"name": "СНТ Нева", "lat": 59.4, "lng": 30.1}, "files": ["f1"], "issues": ["Координаты определены приблизительно"], "matches": [], "previous": [], "action": "", "target": ""},
                # 2. Ambiguous matches with attachment, undecided -> attach to first match
                {"source": "b.car", "point": {"name": "Лужки", "lat": 59.05, "lng": 30.1}, "files": ["f2"], "issues": [], "matches": [{"id": "m1", "name": "Лужки 1", "lat": 59.05, "lng": 30.1, "fileNames": []}, {"id": "m2", "name": "Лужки 2", "lat": 59.05, "lng": 30.1, "fileNames": []}], "previous": [], "action": "", "target": ""},
                # 3. Duplicate of row 0 in same batch -> attach to row:0
                {"source": "c.car", "point": {"name": "СНТ Нева", "lat": 59.4, "lng": 30.1}, "files": ["f3"], "issues": [], "matches": [], "previous": ["row:0"], "action": "", "target": ""},
                # 4. Missing coordinates and no matches -> skip
                {"source": "d.car", "point": {"name": "Неизвестно", "lat": None, "lng": None}, "files": ["f4"], "issues": ["Не найдены координаты"], "matches": [], "previous": [], "action": "", "target": ""},
            ],
        }
        review = self.dialog.import_review
        review.show_plan(plan)
        self.assertFalse(review.apply.isEnabled())
        self.assertFalse(review.accept_all.isHidden())
        self.assertFalse(review.only_pending.isHidden())
        self.assertIn("4", review.accept_all.text())

        # Test "only pending" filter: mark row 0 created, then toggle filter
        review.actions[0].setCurrentIndex(review.actions[0].findData("create"))
        review.only_pending.setChecked(True)
        self.assertTrue(review.row_groups[0].isHidden())
        self.assertFalse(review.row_groups[1].isHidden())
        review.only_pending.setChecked(False)
        self.assertFalse(review.row_groups[0].isHidden())

        review.accept_all.click()
        self.assertEqual(import_problem(review.plan), "")
        self.assertTrue(review.apply.isEnabled())
        self.assertTrue(review.accept_all.isHidden())
        self.assertTrue(review.only_pending.isHidden())
        self.assertEqual([r["action"] for r in review.plan["rows"]], ["create", "attach", "attach", "skip"])
        self.assertEqual(review.plan["rows"][1]["target"], "m1")
        self.assertEqual(review.plan["rows"][2]["target"], "row:0")

        # Verify MCP URL scheme normalization (Https:// -> https://)
        self.api.base_url = "Https://31.76.230.250:9443/"
        self.dialog.show_status({"provider": "https://ai.api.cloud.yandex.net/v1", "model": "", "mcp_endpoint": "/mcp"})
        self.assertIn("MCP-сервер: https://31.76.230.250:9443/mcp", self.dialog.provider.text())


if __name__ == "__main__":
    unittest.main()
