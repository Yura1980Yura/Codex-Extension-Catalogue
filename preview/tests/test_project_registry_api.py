from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'preview'), str(ROOT / 'app/skill-catalog/scripts')]
from project_registry import registered_projects


class ProjectRegistryAPI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.folder = self.home / 'existing'
        self.smp = self.home / 'SMP'
        self.folder.mkdir()
        self.smp.mkdir()
        state = self.home / '.codex/.codex-global-state.json'
        state.parent.mkdir()
        state.write_text(json.dumps({'local-projects': {'old': {'name': 'Old label', 'rootPaths': [str(self.folder)]}}}))
        self.state = state
        self.key = lambda path: str(path).casefold()

    def test_native_pages_override_stale_legacy_and_keep_primary_and_access_roots(self):
        before = self.state.read_bytes()
        calls = []

        def rpc(method, params, **kwargs):
            calls.append((method, params, kwargs))
            if not params.get('cursor'):
                return {'data': [{'id': 'native-existing', 'name': 'Existing', 'roots': [{'path': str(self.folder)}, {'path': str(self.home / 'access')}]}], 'nextCursor': 'page-two'}, 'client'
            return {'data': [{'id': 'native-smp', 'name': 'SMP', 'roots': [{'path': str(self.smp)}]}]}, 'client'

        rows, warning = registered_projects(self.home, self.key, request_fn=rpc)
        self.assertIsNone(warning)
        self.assertEqual([p['name'] for p in rows], ['Existing', 'SMP'])
        self.assertEqual(rows[0]['id'], self.key(self.folder))
        self.assertEqual(rows[0]['codex_id'], 'native-existing')
        self.assertEqual(rows[0]['additional_folders'], [str(self.home / 'access')])
        self.assertEqual(rows[1]['path'], str(self.smp))
        self.assertEqual(calls[0][0], 'project/list')
        self.assertTrue(calls[0][2]['experimental'])
        self.assertEqual(calls[0][2]['codex_home'], self.home / '.codex')
        self.assertEqual(calls[1][1]['cursor'], 'page-two')
        self.assertEqual(before, self.state.read_bytes())

    def test_empty_native_registry_does_not_resurrect_legacy_project(self):
        rows, warning = registered_projects(self.home, self.key, request_fn=lambda *a, **k: ({'data': []}, 'client'))
        self.assertEqual(rows, [])
        self.assertIsNone(warning)

    def test_native_aliases_share_one_card_and_keep_all_access_folders(self):
        rows = [{'id':'first','name':'Project','roots':[{'path':str(self.folder)}, {'path':str(self.home/'docs')}]},
                {'id':'second','name':'Alias','roots':[{'path':str(self.folder)}, {'path':str(self.home/'tools')}]}]
        projects, warning = registered_projects(self.home, self.key,
            request_fn=lambda *a, **k: ({'data':rows}, 'client'))
        self.assertIsNone(warning)
        self.assertEqual(len(projects), 1)
        self.assertEqual({r['id'] for r in projects[0]['registrations']}, {'first','second'})
        self.assertEqual(projects[0]['additional_folders'], [str(self.home/'docs'), str(self.home/'tools')])

    def test_unavailable_native_registry_reports_stale_source_instead_of_legacy_success(self):
        def unavailable(*args, **kwargs):
            raise TimeoutError('unavailable')
        rows, warning = registered_projects(self.home, self.key, request_fn=unavailable)
        self.assertEqual(rows, [])
        self.assertTrue(warning)

    def test_older_codex_without_project_list_uses_legacy_registry(self):
        def older(*args, **kwargs):
            raise RuntimeError("project/list: {'code': -32601, 'message': 'Method not found'}")
        rows, warning = registered_projects(self.home, self.key, request_fn=older)
        self.assertEqual([p['name'] for p in rows], ['Old label'])
        self.assertIsNone(warning)

    def test_page_failure_does_not_replace_known_projects_with_partial_result(self):
        def rpc(method, params, **kwargs):
            if params.get('cursor'):
                raise TimeoutError('page two unavailable')
            return {'data': [{'id': 'one', 'name': 'One', 'roots': [{'path': str(self.folder)}]}], 'nextCursor': 'more'}, 'client'
        rows, warning = registered_projects(self.home, self.key, request_fn=rpc)
        self.assertEqual(rows, [])
        self.assertTrue(warning)

    def test_invalid_native_response_and_repeated_cursor_are_not_accepted(self):
        for response in ({'unexpected': []}, {'data': [], 'nextCursor': 'again'}, {'data': [{'id': 'bad', 'name': 'Bad', 'roots': [{'path': 'relative'}]}]}):
            with self.subTest(response=response):
                rows, warning = registered_projects(self.home, self.key, request_fn=lambda *a, **k: (response, 'client'))
                self.assertEqual(rows, [])
                self.assertTrue(warning)

    def test_collection_keeps_previous_projects_on_native_failure(self):
        from test_collect_registry import RegistryCollection
        fixture = RegistryCollection()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        native = {'data': [{'id': 'game', 'name': 'Game', 'roots': [{'path': str(fixture.game)}]}]}
        with patch('project_registry.request', return_value=(native, 'client')):
            first = fixture.run_collect()
        with patch('project_registry.request', side_effect=TimeoutError('unavailable')):
            second = fixture.run_collect()
        self.assertEqual(first['projects'], second['projects'])
        self.assertTrue(second['coverage']['project_registry_warning'])


if __name__ == '__main__':
    unittest.main()
