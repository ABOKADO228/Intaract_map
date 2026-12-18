import copy
import json
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/my_package'))
from offline_api import OfflineApi
from api_client import ApiError
from local_tiles import LocalTileManager


class Remote:
    base_url, token = 'http://server', 'test'
    def __init__(self):
        self.points, self.receipts, self.uploads = {}, {}, {}
        self.online, self.lose, self.during = True, False, None
    def request(self, method, path, payload=None, **kwargs):
        if not self.online:
            raise ApiError('Offline')
        if path == '/health':
            return {}
        if payload['id'] in self.receipts:
            return copy.deepcopy(self.receipts[payload['id']])
        current = self.points.get(payload['point_id'])
        same = current == payload['base']
        result = {'status': 'applied' if same else 'conflict', 'current': copy.deepcopy(payload['point'] if same else current)}
        if same:
            if payload['point'] is None:
                self.points.pop(payload['point_id'], None)
            else:
                self.points[payload['point_id']] = copy.deepcopy(payload['point'])
        self.receipts[payload['id']] = result
        if self.during:
            action, self.during = self.during, None
            action()
        if self.lose:
            self.lose = False
            raise ApiError('Lost response')
        return copy.deepcopy(result)
    def list_points(self):
        return copy.deepcopy(list(self.points.values()))
    def upload_file(self, name, data):
        self.uploads[name] = data
        return name


class OfflineTest(unittest.TestCase):
    def test_restart_offline_lost_response_and_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            remote.online = False
            api = OfflineApi(remote, directory)
            point = api.create_point({'lat': 1, 'lng': 2, 'name': 'Well'})
            api.update_point({**point, 'deep': '120'})
            api.sync()
            api = OfflineApi(remote, directory)
            self.assertEqual(api.list_points()[0]['deep'], '120')
            self.assertEqual(api.pending_count, 1)
            remote.online, remote.lose = True, True
            api.sync()
            self.assertEqual(api.pending_count, 1)
            api = OfflineApi(remote, directory)
            api.sync()
            self.assertEqual(api.pending_count, 0)
            self.assertEqual(len(remote.points), 1)
            api.delete_point(point['id'])
            api.sync()
            self.assertEqual(remote.points, {})

    def test_conflicts_and_inflight_edit(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            api = OfflineApi(remote, directory)
            p = api.create_point({'lat': 1, 'lng': 2})
            remote.during = lambda: api.update_point({**p, 'deep': '42'})
            api.sync()
            self.assertEqual(api.list_points()[0]['deep'], '42')
            api.sync()
            self.assertEqual(remote.points[p['id']]['deep'], '42')
            api.delete_point(p['id'])
            remote.points[p['id']]['deep'] = '200'
            api.sync()
            self.assertEqual(len(api.conflicts()), 1)
            api.resolve(p['id'], False)
            self.assertEqual(api.list_points()[0]['deep'], '200')
            api.delete_point(p['id'])
            remote.points[p['id']]['deep'] = '300'
            api.sync()
            api.resolve(p['id'], True)
            api.sync()
            self.assertEqual(remote.points, {})

    def test_attachments_are_durable_and_uploaded_before_points(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            api = OfflineApi(remote, directory)
            name = api.upload_file('sample.txt', b'field data')
            self.assertEqual(api.upload_file(name, b'field data'), name)
            p = api.create_point({'lat': 1, 'lng': 2, 'fileNames': [name]})
            api = OfflineApi(remote, directory)
            api.sync()
            self.assertEqual(remote.uploads[name], b'field data')
            self.assertEqual(remote.points[p['id']]['fileNames'], [name])

    def test_disk_failure_preserves_working_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            api = OfflineApi(Remote(), directory)
            p = api.create_point({'lat': 1, 'lng': 2})
            with patch('offline_api.os.replace', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    api.update_point({**p, 'deep': '42'})
            self.assertEqual(api.list_points(), [p])
            self.assertEqual(OfflineApi(Remote(), directory).list_points(), [p])

    def test_invalid_local_data_is_not_queued_and_unicode_attachment_names_fit_server_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            api = OfflineApi(Remote(), directory)
            for point in ({'lat': float('nan'), 'lng': 2}, {'lat': 1, 'lng': 2, 'fileNames': ['../settings.json']}):
                with self.assertRaises(ApiError):
                    api.create_point(point)
            self.assertEqual(api.pending_count, 0)
            name = api.upload_file('длинное_имя_' * 25 + '.txt', b'data')
            self.assertLessEqual(len(name.encode('utf-8')), 255)

    def test_form_base_is_preserved_when_background_sync_refreshes_the_point(self):
        from data_manager import DataManager
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            api = OfflineApi(remote, directory)
            original = api.create_point({'lat': 1, 'lng': 2, 'deep': '10'})
            api.sync()
            manager = DataManager(directory, api=api)
            remote.points[original['id']]['deep'] = '20'
            api.sync()  # The editor still displays the original working copy.
            manager.update_point(original['id'], {'name': 'User edit'})
            api.sync()
            self.assertEqual(len(api.conflicts()), 1)
            self.assertEqual(remote.points[original['id']]['deep'], '20')

    def test_multiple_windows_preserve_all_queued_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = OfflineApi(Remote(), directory), OfflineApi(Remote(), directory)
            a.create_point({'lat': 1, 'lng': 2, 'name': 'A'})
            b.create_point({'lat': 3, 'lng': 4, 'name': 'B'})
            self.assertEqual(a.pending_count, 2)
            self.assertEqual(len(b.list_points()), 2)

    def test_separate_processes_serialize_disk_transactions(self):
        with tempfile.TemporaryDirectory() as directory:
            code="import sys; sys.path.insert(0,sys.argv[1]); from offline_api import OfflineApi; from api_client import ApiClient; api=OfflineApi(ApiClient('http://server',token='test'),sys.argv[2]); [api.create_point({'id':sys.argv[3]+str(i),'lat':1,'lng':2}) for i in range(20)]"
            args=[sys.executable,'-B','-c',code,str(Path(__file__).resolve().parents[1]/'src/my_package'),directory]
            processes=[subprocess.Popen([*args,prefix],stdout=subprocess.PIPE,stderr=subprocess.PIPE) for prefix in ('a','b')]
            for process in processes:
                output,error=process.communicate(timeout=30)
                self.assertEqual(process.returncode,0,error.decode(errors='replace'))
            self.assertEqual(OfflineApi(Remote(),directory).pending_count,40)

    def test_lost_response_with_new_edit_replays_immutable_request(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            api = OfflineApi(remote, directory)
            original = api.create_point({'lat': 1, 'lng': 2})
            remote.during = lambda: api.update_point({**original, 'deep': '42'})
            remote.lose = True
            api.sync()
            api = OfflineApi(remote, directory)
            api.sync()
            api.sync()
            self.assertEqual(api.conflicts(), [])
            self.assertEqual(remote.points[original['id']]['deep'], '42')
            self.assertEqual(api.pending_count, 0)

    def test_invalid_sync_response_keeps_request_for_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            remote = Remote()
            api = OfflineApi(remote, directory)
            api.create_point({'lat': 1, 'lng': 2})
            with patch.object(remote, 'request', return_value={'status': 'unexpected'}):
                api.sync()
            self.assertEqual(api.pending_count, 1)
            self.assertEqual(len(api.state['outbox']), 1)

    def test_deletion_keeps_unsynced_attachment_for_conflict_recovery(self):
        from data_manager import DataManager
        with tempfile.TemporaryDirectory() as directory:
            api = OfflineApi(Remote(), directory)
            manager = DataManager(directory, api=api)
            (manager.file_dir/'sample.txt').write_bytes(b'local sample')
            point = {'lat':1,'lng':2,'fileNames':['sample.txt']}
            point_id = manager.add_point(point)
            manager.remove_point(point_id)
            self.assertTrue((manager.file_dir/point['fileNames'][0]).is_file())

    def test_map_package_survives_restart_and_removal_without_server(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'offline_areas').mkdir()
            package = {'name': 'Field', 'maxZoom': 14, 'bounds': [1,2,3,4], 'tiles': {'0/0/0': 'data'}, 'bytes': 5}
            (root/'offline_areas'/'area.json').write_text(json.dumps(package))
            tiles = LocalTileManager(directory, api=Remote())
            self.assertEqual(tiles.get_vector_tile('0/0/0'), 'data')
            self.assertEqual(tiles.get_stats()['total_tiles'], 1)
            tiles.remove_tileset('Field')
            self.assertEqual(LocalTileManager(directory, api=Remote()).get_stats()['total_tiles'], 0)

if __name__ == '__main__':
    unittest.main()
