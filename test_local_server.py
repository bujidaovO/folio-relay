import json
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_server import make_server, running_url
from storage import Repository


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Repository(self.temp.name)
        self.id = self.repo.create('接口测试')
        self.server = make_server(self.repo, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.file = f'/api/projects/{self.id}/files/current/week01.json'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, path, method='GET', data=None, headers=None):
        h = dict(headers or {})
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            h['Content-Type'] = 'application/json'
        try:
            with urlopen(Request(self.url + path, data=body, headers=h, method=method), timeout=3) as r:
                return r.status, dict(r.headers), r.read()
        except HTTPError as r:
            return r.code, dict(r.headers), r.read()

    def test_no_login_and_standalone_week_json(self):
        self.assertEqual(self.request('/')[0], 200)
        self.assertEqual(self.request('/help.js')[0], 200)
        self.assertEqual(self.request('/theme.js')[0], 200)
        self.assertEqual(self.request('/brand.svg')[0], 200)
        status, _, raw = self.request(self.file)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['kind'], 'week')
        self.assertEqual(self.request(self.file.replace('.json', '-handoff.json'))[0], 200)

    def test_scripts_use_javascript_mime_even_when_platform_mapping_is_wrong(self):
        with patch.object(SimpleHTTPRequestHandler, 'guess_type', return_value='text/plain'):
            for name in ('theme.js', 'reading-plan.js', 'app.js', 'help.js'):
                with self.subTest(name=name):
                    status, headers, _ = self.request('/' + name)
                    self.assertEqual(status, 200)
                    normalized = {key.lower(): value for key, value in headers.items()}
                    self.assertEqual(normalized['content-type'], 'text/javascript')
                    self.assertEqual(normalized['x-content-type-options'], 'nosniff')

    def test_conditional_read_and_conflicting_write(self):
        _, headers, _ = self.request('/api/workspace')
        self.assertEqual(self.request('/api/workspace', headers={'If-None-Match': headers['ETag']})[0], 304)
        _, headers, raw = self.request(self.file)
        data = json.loads(raw)
        data['days'][0]['summary'] = '已保存'
        self.assertEqual(self.request(self.file, 'PUT', data, {'If-Match': headers['ETag']})[0], 200)
        self.assertEqual(self.request(self.file, 'PUT', data, {'If-Match': headers['ETag']})[0], 409)
        self.assertEqual(self.request(self.file, 'PUT', data)[0], 428)

    def test_agent_context_and_write_preconditions(self):
        base = f'/api/projects/{self.id}/agent/'
        path = base + 'get-context'
        status, headers, raw = self.request(path)
        self.assertEqual(status, 200)
        context = json.loads(raw)
        self.assertEqual(headers['ETag'], '"' + context['version'] + '"')
        self.assertEqual(context['projectId'], self.id)
        self.assertEqual(self.request(path + '?role=unknown')[0], 400)
        self.assertEqual(self.request(path + '?reports=all&reports=latest')[0], 400)
        self.assertEqual(self.request(path, headers={'Origin': 'https://example.com'})[0], 403)
        target = base + 'add-report'
        payload = dict(week=1, day=1, summary='新交接', status='进行中',
                       report=dict(completed='整理', verification='未验证', understanding='',
                                   issues='', codeState='', nextStep='核对'))
        match = {'If-Match': headers['ETag']}
        self.assertEqual(self.request(target, 'POST', payload)[0], 428)
        self.assertEqual(self.request(target, 'POST', payload, {'If-Match': '*'})[0], 400)
        self.assertEqual(self.request(target, 'POST', payload, {**match, 'Origin': 'https://example.com'})[0], 403)
        preview = self.request(target, 'POST', dict(payload, dryRun=True), match)
        self.assertEqual(preview[1]['ETag'], headers['ETag'])
        self.assertFalse(json.loads(preview[2])['saved'])
        status, saved, raw = self.request(target, 'POST', payload, match)
        self.assertEqual(status, 200)
        self.assertNotEqual(saved['ETag'], headers['ETag'])
        self.assertEqual(json.loads(raw)['reportId'], 'W01D01-part01')
        self.assertEqual(self.request(target, 'POST', payload, match)[0], 409)
        current = self.request(path + '?reports=all')
        self.assertEqual(current[1]['ETag'], saved['ETag'])
        self.assertEqual(len(json.loads(current[2])['reports']), 1)
        self.assertEqual(self.request(base + 'unknown', 'POST', {}, match)[0], 404)

    def test_write_options_cannot_be_silently_ignored(self):
        base = f'/api/projects/{self.id}/agent/'
        _, headers, _ = self.request(base + 'get-context')
        match = {'If-Match': headers['ETag']}
        payload = dict(week=1, day=1, summary='预演', status='进行中',
                       report=dict(completed='示例', verification='', understanding='',
                                   issues='', codeState='', nextStep='核对'))
        before = self.repo.bundle()
        for query in ('?dryRun=true', '?dryRun=false', '?dryRun', '?dryrun=1',
                      '?dryRun=true&dryRun=false', '?other=value'):
            with self.subTest(query=query):
                status, _, raw = self.request(base + 'add-report' + query, 'POST', payload, match)
                self.assertEqual(status, 400)
                self.assertIn('dryRun', json.loads(raw)['error'])
        for option in ({'dryRun': 'true'}, {'dryRun': 1}, {'dryRun': None}, {'dryrun': True}):
            with self.subTest(option=option):
                self.assertEqual(self.request(base + 'add-report', 'POST', {**payload, **option}, match)[0], 400)
        _, file_headers, raw = self.request(self.file)
        week = json.loads(raw)
        week['days'][0]['summary'] = '不应写入'
        file_match = {'If-Match': file_headers['ETag']}
        self.assertEqual(self.request(self.file + '?dryRun=true', 'PUT', week, file_match)[0], 400)
        self.assertEqual(self.request(self.file, 'PUT', dict(week, dryRun=True), file_match)[0], 400)
        preview = self.request(base + 'add-report', 'POST', dict(payload, dryRun=True), match)
        self.assertEqual(preview[0], 200)
        self.assertTrue(json.loads(preview[2])['dryRun'])
        self.assertFalse(json.loads(preview[2])['saved'])
        self.assertEqual(self.repo.bundle(), before)
        self.assertFalse(list((self.repo.project_directory(self.id) / '备份资料').rglob('*.json')))

    def test_open_page_cannot_write_after_another_client_finalizes_handoff(self):
        week, revision = self.repo.read(self.id, 'current/week01.json')
        week['days'][0]['status'] = '已完成'
        self.repo.save(self.id, 'current/week01.json', week, revision)
        _, headers, raw = self.request(self.file)
        match = {'If-Match': headers['ETag']}
        path = self.file.replace('.json', '-handoff.json')
        _, h, body = self.request(path)
        handoff = dict(json.loads(body), status='已完成')
        status, final, _ = self.request(path, 'PUT', handoff, {'If-Match': h['ETag']})
        self.assertEqual(status, 200)
        before = self.repo.bundle()
        archive = f'/api/projects/{self.id}/next-week'
        self.assertEqual(self.request(archive + '?dryRun=true', 'POST', {})[0], 400)
        self.assertEqual(self.request(archive, 'POST', {'dryRun': True})[0], 400)
        report = dict(id='new', completed='补记', verification='', understanding='',
                      issues='', codeState='', nextStep='')
        for change in (dict(reports=[report]), dict(status='进行中'), dict(summary='修改')):
            changed = json.loads(raw)
            changed['days'][0].update(change)
            status, _, body = self.request(self.file, 'PUT', changed, match)
            self.assertEqual(status, 409)
            self.assertIn('定稿', json.loads(body)['error'])
        self.assertEqual(self.repo.bundle(), before)
        handoff['status'] = '进行中'
        self.assertEqual(self.request(path, 'PUT', handoff, {'If-Match': final['ETag']})[0], 200)
        week['days'][0]['reports'].append(report)
        self.assertEqual(self.request(self.file, 'PUT', week, match)[0], 200)

    def test_agent_updates_and_advance_preserve_file_api(self):
        project, tag = self.repo.read(self.id, 'project.json')
        project['agentRoles'] = [dict(id='writer', title='记录', summary='维护', sections=[])]
        self.repo.save(self.id, 'project.json', project, tag)
        week, tag = self.repo.read(self.id, 'current/week01.json')
        week['days'][0]['status'] = '已完成'
        week['days'].append(dict(day=2, status='未完成', goals=[], summary='', reports=[]))
        self.repo.save(self.id, 'current/week01.json', week, tag)
        base = f'/api/projects/{self.id}/agent/'
        path = base + 'get-context?role=writer'
        tag = self.request(path)[1]['ETag']
        for action, body in [('update-project', dict(changes=dict(contextNotes='已核对'))),
                             ('update-rules', dict(roleId='writer', changes=dict(summary='整理报告'))),
                             ('advance-day', {})]:
            status, headers, raw = self.request(base + action, 'POST', dict(body, week=1, day=1),
                                                {'If-Match': tag})
            self.assertEqual(status, 200, raw)
            tag = headers['ETag']
        current = json.loads(self.request(path)[2])
        self.assertEqual(current['day'], 2)
        self.assertEqual(current['role']['summary'], '整理报告')
        self.assertEqual(current['contextNotes'], '已核对')
        self.assertEqual(json.loads(self.request(self.file)[2]), week)

    def test_static_resource_types_do_not_depend_on_os_associations(self):
        with patch('mimetypes.guess_type', return_value=('text/plain', None)):
            for path, expected in [('/index.html', 'text/html'), ('/style.css', 'text/css'),
                                   ('/brand.svg', 'image/svg+xml')]:
                status, headers, _ = self.request(path)
                self.assertEqual(status, 200)
                self.assertEqual({k.lower(): v for k, v in headers.items()}['content-type'], expected)

    def test_locations_are_local_readonly_metadata(self):
        _, before, _ = self.request('/api/workspace')
        path = f'/api/projects/{self.id}/locations'
        status, _, raw = self.request(path)
        self.assertEqual(status, 200)
        locations = json.loads(raw)
        self.assertEqual(locations['project_directory'], str(self.repo.project_directory(self.id).resolve()))
        self.assertEqual(locations['active_directory'], str(self.repo.path(self.id, 'project.json').parent.resolve()))
        self.assertEqual(locations['current'], {'week': 1, 'day': 1})
        self.assertEqual(locations['reading_files'][0]['key'], 'agent-guide')
        self.assertEqual(Path(locations['reading_files'][0]['path']).name, '记录读写说明.md')
        self.assertEqual(self.request('/api/workspace')[1]['ETag'], before['ETag'])
        self.assertEqual(self.request(path, headers={'Origin': 'https://example.com'})[0], 403)

    @patch('local_server.open_path')
    def test_open_location_launches_the_selected_file_or_directory_without_writes(self, run):
        path = f'/api/projects/{self.id}/open-location'
        _, before, _ = self.request('/api/workspace')
        self.assertEqual(self.request(path, 'POST', {'key': 'current-week'})[0], 200)
        self.assertEqual(run.call_args.args[0], self.repo.path(self.id, 'current/week01.json'))
        status, _, raw = self.request(path, 'POST', {'key': 'project-directory'})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['kind'], 'directory')
        self.assertEqual(run.call_args.args[0], self.repo.project_directory(self.id))
        self.assertEqual(self.request(path, 'POST', {'key': 'backup-directory'})[0], 200)
        self.assertEqual(run.call_args.args[0], self.repo.project_directory(self.id) / '备份资料')
        self.assertEqual(self.request(path, 'POST', {'key': 'active-directory'})[0], 200)
        self.assertEqual(run.call_args.args[0], self.repo.path(self.id, 'project.json').parent)
        self.assertEqual(self.request(path, 'POST', {'key': 'agent-guide'})[0], 200)
        self.assertEqual(run.call_args.args[0], Path(__file__).resolve().parent / '记录读写说明.md')
        self.assertEqual(self.request('/api/workspace')[1]['ETag'], before['ETag'])

    @patch('local_server.open_path')
    def test_open_location_rejects_unknown_paths_foreign_origins_and_missing_files(self, run):
        path = f'/api/projects/{self.id}/open-location'
        self.assertEqual(self.request(path, 'POST', {'key': '/tmp/anything.command', 'path': '/tmp/anything.command'})[0], 400)
        self.assertEqual(self.request(path, 'POST', {'key': 'project'}, {'Origin': 'https://example.com'})[0], 403)
        missing = {'project_directory': self.temp.name, 'reading_files': [{'key': 'current-week', 'path': str(Path(self.temp.name) / 'missing.json'), 'exists': False, 'kind': 'file'}], 'other_locations': []}
        with patch.object(self.repo, 'locations', return_value=missing):
            self.assertEqual(self.request(path, 'POST', {'key': 'current-week'})[0], 404)
        run.assert_not_called()

    @patch('local_server.open_path', side_effect=subprocess.CalledProcessError(1, 'open'))
    def test_open_location_reports_default_application_failure(self, run):
        status, _, raw = self.request(f'/api/projects/{self.id}/open-location', 'POST', {'key': 'project'})
        self.assertEqual(status, 400)
        self.assertIn('默认应用', json.loads(raw)['error'])

    def test_loopback_origin_and_source_directory_boundary(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.assertEqual(self.request('/api/workspace', headers={'Origin': 'https://example.com'})[0], 403)
        self.assertEqual(self.request('/api/workspace', headers={'Host': 'example.com'})[0], 403)
        self.assertEqual(self.request(f'/api/projects/{self.id}/files/source-backups/source.md')[0], 400)
        self.assertEqual(self.request('/data/workspace.json')[0], 404)
        self.assertEqual(self.request('/storage.py')[0], 404)
        self.assertEqual(running_url(self.repo, self.server.server_address[1]), self.url)

    def test_application_and_records_work_after_directory_relocation(self):
        source = Path(__file__).resolve().parent
        moved = Path(self.temp.name) / '迁移后的目录 有空格' / 'trial'
        moved.mkdir(parents=True)
        for name in ('local_server.py', 'operations.py', 'agent_cli.py', 'storage.py', 'app_paths.py', 'platform_support.py', '记录读写说明.md'):
            shutil.copy2(source / name, moved / name)
        shutil.copytree(source / 'dist', moved / 'dist')
        files = {name: file['data'] for name, file in self.repo.files(self.id).items()}
        relocated = Repository(moved.parent / '项目资料')
        relocated.install(files)
        process = subprocess.Popen([sys.executable, '-u', str(moved / 'local_server.py'), '--port', '0'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = process.stdout.readline().strip()
            self.assertTrue(line.startswith('项目札记已启动：http://127.0.0.1:'), line)
            url = line.split('：', 1)[1]
            with urlopen(url + f'/api/projects/{self.id}/locations', timeout=3) as response:
                locations = json.load(response)
            self.assertEqual(Path(locations['project_directory']), relocated.project_directory(self.id))
            guide = next(item for item in locations['reading_files'] if item['key'] == 'agent-guide')
            self.assertEqual(Path(guide['path']), (moved / '记录读写说明.md').resolve())
            self.assertFalse((moved.parent / 'AGENTS.md').exists())
            with urlopen(url + '/reading-plan.js', timeout=3) as response:
                self.assertEqual(response.status, 200)
            file_url = url + f'/api/projects/{self.id}/files/current/week01.json'
            with urlopen(file_url, timeout=3) as response:
                week, revision = json.load(response), response.headers['ETag']
            week['days'][0]['summary'] = '迁移后继续写入'
            request = Request(file_url, data=json.dumps(week).encode(), method='PUT', headers={'Content-Type': 'application/json', 'If-Match': revision})
            with urlopen(request, timeout=3) as response:
                self.assertEqual(response.status, 200)
            self.assertEqual(relocated.read(self.id, 'current/week01.json')[0]['days'][0]['summary'], '迁移后继续写入')
            self.assertEqual(self.repo.read(self.id, 'current/week01.json')[0]['days'][0]['summary'], '')
        finally:
            process.terminate()
            process.communicate(timeout=3)


if __name__ == '__main__':
    unittest.main()
