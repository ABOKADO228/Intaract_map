import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/my_package'))
from api_client import ApiError
from data_manager import DataManager
from gddf import write_gddf_file
from offline_api import OfflineApi
from test_offline import Remote


class BackupReliabilityTest(unittest.TestCase):
    def test_failed_gddf_overwrite_preserves_previous_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'backup.gddf'
            path.write_bytes(b'previous valid backup')
            with patch('gddf.json.dump', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    write_gddf_file(path, [])
            self.assertEqual(path.read_bytes(), b'previous valid backup')
            self.assertEqual(list(Path(directory).glob('*.tmp')), [])

    def test_bulk_import_is_one_durable_commit_and_rolls_back_on_invalid_row(self):
        with tempfile.TemporaryDirectory() as directory:
            api = OfflineApi(Remote(), directory)
            points = [{'id': 'first', 'lat': 1, 'lng': 2}, {'id': 'second', 'lat': 3, 'lng': 4}]
            with patch.object(api, '_commit', wraps=api._commit) as commit:
                self.assertEqual(api.import_points(points), points)
                self.assertEqual(commit.call_count, 1)
            before = api.path.read_bytes()
            with self.assertRaises(ApiError):
                api.import_points([{'id': 'third', 'lat': 5, 'lng': 6}, {'id': 'x' * 256, 'lat': 7, 'lng': 8}])
            self.assertEqual(api.path.read_bytes(), before)
            with patch('offline_api.os.replace', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    api.import_points([{'id': 'third', 'lat': 5, 'lng': 6}])
            self.assertEqual(OfflineApi(Remote(), directory).list_points(), points)

    def test_gddf_invalid_id_is_reported_without_poisoning_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            api = OfflineApi(Remote(), root / 'client')
            manager = DataManager(root / 'client', api=api)
            path = root / 'input.gddf'
            path.write_text(json.dumps({'format': 'GDDF', 'version': 1, 'points': [
                {'id': 'x' * 256, 'lat': 1, 'lng': 2}, {'id': 'ok', 'lat': 3, 'lng': 4}]}), encoding='utf-8')
            result = manager.import_points(path)
            self.assertEqual((result['imported'], result['invalid']), (1, 1))
            api.sync()
            self.assertEqual(api.pending_count, 0)

    def test_legacy_import_hydrates_local_copy_before_immediate_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote = Remote()
            point = {'id': 'legacy', 'lat': 1, 'lng': 2, 'name': 'Old ZIP', 'fileNames': []}
            def import_legacy(database, files):
                self.assertEqual(database, b'legacy sqlite bytes')
                remote.points[point['id']] = point
                return {'imported': 1, 'points': [point]}
            remote.import_legacy_archive = import_legacy
            api = OfflineApi(remote, root / 'client')
            result = api.import_legacy_archive(b'legacy sqlite bytes', {})
            manager = DataManager(root / 'client', api=api)
            path = root / 'immediate.gddf'
            manager.export_points(path)
            self.assertEqual(result['points'], api.list_points())
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['points'][0]['id'], 'legacy')
            remote.online = False
            self.assertEqual(OfflineApi(remote, root / 'client').list_points(), [point])

    def test_legacy_import_does_not_bypass_pending_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            remote.online = False
            api = OfflineApi(remote, directory)
            api.create_point({'id': 'pending', 'lat': 1, 'lng': 2})
            with self.assertRaises(ApiError):
                api.import_legacy_archive(b'bytes', {})
            self.assertEqual(api.pending_count, 1)

    def test_gddf_invalid_attachment_names_including_c1_control_do_not_poison_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            api = OfflineApi(Remote(), root / 'client')
            manager = DataManager(root / 'client', api=api)
            path = root / 'bad_files.gddf'
            path.write_text(json.dumps({'format': 'GDDF', 'version': 1, 'points': [
                {'id': 'bad-c1', 'lat': 1, 'lng': 2, 'fileNames': ['bad\x85name.car']},
                {'id': 'bad-colon', 'lat': 1, 'lng': 2, 'fileNames': ['a:b.car']},
                {'id': 'ok', 'lat': 3, 'lng': 4, 'fileNames': ['well.car']},
            ]}), encoding='utf-8')
            result = manager.import_points(path)
            self.assertEqual((result['imported'], result['invalid']), (1, 2))
            api.sync()
            self.assertEqual(api.pending_count, 0)

    def test_deleting_unsynced_local_point_cancels_queue_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            remote.online = False
            api = OfflineApi(remote, directory)
            p = api.create_point({'id': 'local-only', 'lat': 1, 'lng': 2})
            self.assertEqual(api.pending_count, 1)
            api.delete_point(p['id'])
            self.assertEqual(api.pending_count, 0)
            self.assertEqual(api.list_points(), [])

    def test_legacy_zip_with_uppercase_data_db_hydrates_for_immediate_zip_export(self):
        import zipfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote = Remote()
            point = {'id': 'legacy-1', 'lat': 59.93, 'lng': 30.34, 'name': 'Old Well',
                     'fileName': 'log.car', 'fileNames': ['log.car']}
            remote.files = {}
            def import_legacy(database, files):
                self.assertEqual(database, b'legacy sqlite')
                self.assertEqual(files, {'log.car': b'car-bytes'})
                remote.points[point['id']] = point
                remote.files['log.car'] = b'car-bytes'
                return {'total': 1, 'imported': 1, 'skipped': 0, 'invalid': 0,
                        'files_imported': 1, 'missing_files': 0, 'points': [point]}
            remote.import_legacy_archive = import_legacy
            remote.download_file = lambda name: remote.files.get(name)
            archive_in = root / 'old_backup.zip'
            with zipfile.ZipFile(archive_in, 'w') as zf:
                zf.writestr('backup/DATA.DB', b'legacy sqlite')
                zf.writestr('backup/files/log.car', b'car-bytes')
            api = OfflineApi(remote, root / 'client')
            manager = DataManager(root / 'client', api=api)
            res = manager.import_points(str(archive_in))
            self.assertEqual(res['imported'], 1)
            self.assertEqual(len(manager.current_data), 1)
            archive_out = root / 'reexported.zip'
            exported = manager.export_archive(str(archive_out))
            self.assertEqual((exported['exported'], exported['files_exported']), (1, 1))
            with zipfile.ZipFile(archive_out, 'r') as zf:
                self.assertEqual(zf.read('files/log.car'), b'car-bytes')

    def test_failed_archive_import_rolls_back_copied_files(self):
        import zipfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            api = OfflineApi(Remote(), root / 'client')
            manager = DataManager(root / 'client', api=api)
            archive = root / 'fail.zip'
            payload = {'format': 'GDDF', 'version': 1, 'points': [
                {'id': 'p1', 'lat': 1, 'lng': 2, 'fileNames': ['a.car']},
            ]}
            with zipfile.ZipFile(archive, 'w') as zf:
                zf.writestr('points.gddf', json.dumps(payload))
                zf.writestr('files/a.car', b'data')
            with patch.object(api, 'import_points', side_effect=ApiError('boom')):
                with self.assertRaises(ApiError):
                    manager.import_points(str(archive))
            self.assertFalse((manager.file_dir / 'a.car').exists())
            self.assertEqual(api.list_points(), [])
            self.assertEqual(api.pending_count, 0)

    def test_duplicate_review_rejects_unmatched_or_malformed_targets(self):
        from assistant_import_review import import_problem
        base_row = {'action': 'create', 'target': '', 'matches': [], 'previous': [],
                    'point': {'lat': 59.93, 'lng': 30.34}}
        bad_attach = {'action': 'attach', 'target': 'unknown-id', 'matches': [{'id': 'other'}],
                      'previous': [], 'point': {'lat': None, 'lng': None}}
        self.assertTrue(import_problem({'rows': [base_row, bad_attach]}))
        bad_row_ref = {'action': 'attach', 'target': 'row:0', 'matches': [],
                       'previous': [], 'point': {'lat': None, 'lng': None}}
        self.assertTrue(import_problem({'rows': [base_row, bad_row_ref]}))
        good_row_ref = {**bad_row_ref, 'previous': ['row:0']}
        self.assertEqual(import_problem({'rows': [base_row, good_row_ref]}), '')
