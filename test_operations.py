from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from operations import WRITES, apply_operation, get_context
from storage import BACKUP_DIR, REPORT_FIELDS, Repository, blank_handoff, blank_week, encode


def report_payload(**overrides):
    report = dict.fromkeys(REPORT_FIELDS, '')
    report.update(completed='整理示例', verification='未验证', nextStep='核对输出')
    return {**dict(week=1, day=1, summary='示例摘要', status='已完成', report=report), **overrides}


class OperationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "独立 资料 '测试'"
        self.repo = Repository(self.root)
        self.id = 'demo'
        self.project = dict(schemaVersion=2, kind='project', id=self.id, name='示例',
                            current=dict(week=1, day=1), future={'key': True},
                            runtime=dict(start='启动', test='测试'), collaboration=['共同约定'],
                            agentRoles=[dict(id=key, title=key, summary='职责', reads=['project'],
                                             sections=[dict(title='规则', items=['旧规则'], custom=1),
                                                       dict(title='其他', items=['保留'])])
                                        for key in ['writer', 'reviewer']])
        week = blank_week(1)
        week['days'][0].update(goals=['整理'], completionCriteria='可复查', custom=42)
        week['days'].append(dict(day=2, goals=['第二日'], status='未完成', summary='', reports=[]))
        self.path = 'current/week01.json'
        self.handoff = 'current/week01-handoff.json'
        self.repo.install({'project.json': self.project, self.path: week, self.handoff: blank_handoff(1)})
        self.version = self.context()['version']

    def context(self, **options):
        return get_context(self.repo, self.id, **options)

    def execute(self, action, body, version=None, **options):
        return apply_operation(self.repo, self.id, action, body,
                               self.version if version is None else version, **options)

    def backups(self):
        return list((self.repo.project_directory(self.id) / BACKUP_DIR).rglob('*.json'))

    def change(self, path, modify):
        doc, revision = self.repo.read(self.id, path)
        modify(doc)
        self.repo.save(self.id, path, doc, revision)

    def test_context_is_compact_role_specific_and_does_not_load_history(self):
        with patch.object(self.repo, 'files', side_effect=AssertionError('full project read')):
            context = self.context(role='writer')
        self.assertEqual(context['role'], self.project['agentRoles'][0])
        self.assertNotIn('reviewer', json.dumps(context))
        self.assertNotIn('days', context)
        self.assertEqual(context['completionCriteria'], '可复查')
        self.assertIsNone(context['latestReport'])
        self.assertEqual(context['nextDay'], 2)
        self.assertEqual(self.context()['roleIds'], ['writer', 'reviewer'])
        with self.assertRaises(ValueError):
            self.context(role='missing')
        self.assertFalse(self.backups())

    def test_only_outdated_flags_are_compact_and_both_modes_share_the_write_version(self):
        review = dict(id='check', subject='端口', reason='核对实际监听地址', status='needs_review',
                      week=1, day=1, extension='保留')
        old = dict(review, id='old', subject='旧地址', status='outdated',
                   replacement='runtime.start', reason='已迁移' * 100)
        flags = [old, review, dict(old, id='another', replacement='')]
        self.change('project.json', lambda doc: doc.update(informationFlags=flags))
        original = self.repo.read(self.id, 'project.json')
        summary = self.context(role='writer')
        full = self.context(role='writer', flags='all')
        self.assertEqual(summary['informationFlagsMode'], 'summary')
        self.assertEqual(summary['informationFlags'][0],
                         dict(id='old', subject='旧地址', status='outdated', replacement='runtime.start'))
        self.assertEqual(summary['informationFlags'][1], review)
        self.assertEqual(len(summary['informationFlags']), len(flags))
        self.assertEqual(full['informationFlags'], flags)
        self.assertEqual(summary['version'], full['version'])
        self.assertEqual(self.repo.read(self.id, 'project.json'), original)
        self.change('project.json', lambda doc: doc['informationFlags'][0].update(reason='新依据'))
        self.assertEqual(self.context()['informationFlags'], summary['informationFlags'])
        with self.assertRaises(FileExistsError):
            self.execute('add-report', report_payload(), summary['version'])
        with self.assertRaises(ValueError):
            self.context(flags='none')

    def test_current_agent_operations_and_preview_never_scan_history(self):
        broken = self.repo.path(self.id, 'history/week02.json')
        broken.parent.mkdir()
        broken.write_bytes(b'{invalid')
        with patch.object(self.repo, '_history_pairs', side_effect=AssertionError('history scan')):
            preview = self.execute('add-report', report_payload(), dry_run=True)
            self.assertFalse(preview['saved'])
            self.assertFalse(self.backups())
            saved = self.execute('add-report', report_payload())
            self.assertEqual(self.context()['latestReport']['id'], saved['reportId'])
            self.execute('advance-day', dict(week=1, day=1), saved['version'])
            self.assertEqual(self.context()['day'], 2)
        self.assertEqual(len(self.backups()), 2)
        self.assertEqual(broken.read_bytes(), b'{invalid')

    def test_append_reports_unique_ids_time_readback_and_exact_backup(self):
        old = dict(report_payload()['report'], id='W01D01-part02', completed='之前', custom=True)
        self.change(self.path, lambda doc: doc['days'][0]['reports'].append(old))
        before = self.repo.path(self.id, self.path).read_bytes()
        original = self.repo.read(self.id, 'project.json')
        handoff = self.repo.read(self.id, self.handoff)
        payload = report_payload()
        result = self.execute('add-report', payload, self.context()['version'])
        self.assertEqual(result['reportId'], 'W01D01-part03')
        self.assertTrue(result['backup'] and result['saved'])
        self.assertEqual(self.context()['latestReport']['id'], result['reportId'])
        self.assertEqual(self.context()['version'], result['version'])
        self.assertEqual(self.context()['reportCount'], 2)
        self.assertNotIn('reports', self.context())
        reports = self.context(reports=True)['reports']
        self.assertEqual(reports[0], old)
        self.assertIsNotNone(datetime.fromisoformat(reports[1]['submittedAt']).utcoffset())
        self.assertEqual(self.repo.read(self.id, self.path)[0]['days'][0]['custom'], 42)
        self.assertEqual(self.repo.read(self.id, 'project.json'), original)
        self.assertEqual(self.repo.read(self.id, self.handoff), handoff)
        self.assertIn(before, [p.read_bytes() for p in self.backups()])
        self.assertEqual(self.context()['day'], 1)
        self.assertEqual(self.context()['status'], '已完成')
        self.assertEqual(self.context()['summary'], payload['summary'])

    def test_retry_stale_or_duplicate_including_old_reports_cannot_change_day(self):
        first = self.execute('add-report', report_payload())
        with self.assertRaises(FileExistsError):
            self.execute('add-report', report_payload())
        second = report_payload()
        second['report']['completed'] = '新增事实'
        result = self.execute('add-report', second, first['version'])
        retry = report_payload(status='进行中', summary='换一个摘要')
        retry['report']['completed'] += ' \r\n'
        with self.assertRaisesRegex(FileExistsError, first['reportId']):
            self.execute('add-report', retry, result['version'])
        self.assertEqual(len(self.backups()), 2)
        self.assertEqual(self.context()['version'], result['version'])

    def test_independent_repositories_compete_only_one_can_commit(self):
        def writer(i):
            cli = Path(__file__).resolve().with_name('agent_cli.py')
            payload = report_payload(version=self.version)
            payload['report']['completed'] = str(i)
            result = subprocess.run([sys.executable, '-B', str(cli), 'add-report', self.id, '--data-dir', str(self.root)],
                                    input=json.dumps(payload).encode(), capture_output=True, timeout=10)
            if result.returncode:
                self.assertTrue(json.loads(result.stderr)['conflict'])
                return False
            return json.loads(result.stdout)['saved']
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(writer, range(2))), [False, True])
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(self.context()['reportCount'], 1)

    def test_malformed_wrong_target_and_disallowed_fields_leave_no_backup(self):
        for changes in ({'week': True}, {'week': 2}, {'day': 2}, {'projectId': 'other'},
                        {'summary': ' '}, {'status': '完成'}, {'report': {}}, {'extra': 'no'},
                        {'report': dict.fromkeys(REPORT_FIELDS, ' ')},
                        {'report': dict(report_payload()['report'], id='custom')}):
            with self.subTest(changes=changes), self.assertRaises((ValueError, FileExistsError)):
                self.execute('add-report', report_payload(**changes))
        for key in ('current', 'readOnly', 'agentRoles', 'id', 'informationFlags'):
            with self.assertRaises(ValueError):
                self.execute('update-project', dict(week=1, day=1, changes={key: []}))
        self.assertEqual(self.context()['version'], self.version)
        self.assertFalse(self.backups())

    def test_preview_validates_all_fields_and_never_writes(self):
        before = self.repo.bundle()
        for action, payload in [('add-report', report_payload()),
                                ('update-project', dict(week=1, day=1, changes={'description': '调整'})),
                                ('update-rules', dict(week=1, day=1, roleId='writer', changes={'summary': '新职责'}))]:
            preview = self.execute(action, payload, dry_run=True)
            self.assertFalse(preview['saved'] or preview['backup'])
            self.assertEqual(preview['version'], self.version)
        with self.assertRaises(ValueError):
            self.execute('update-project', dict(week=1, day=1, changes={'structure': 'bad'}), dry_run=True)
        self.assertEqual(self.repo.bundle(), before)
        self.assertFalse(self.backups())

    def test_advance_requires_completed_or_rest_and_existing_consecutive_plan(self):
        body = dict(week=1, day=1)
        with self.assertRaises(ValueError):
            self.execute('advance-day', body)
        result = self.execute('add-report', report_payload(status='休息'))
        week = self.repo.read(self.id, self.path)
        preview = self.execute('advance-day', body, result['version'], dry_run=True)
        self.assertEqual((preview['day'], preview['toDay']), (1, 2))
        advanced = self.execute('advance-day', body, result['version'])
        self.assertEqual(self.context()['day'], 2)
        self.assertEqual(self.context()['goals'], ['第二日'])
        self.assertIsNone(self.context()['latestReport'])
        self.assertEqual(self.context()['previousDayHandoff'],
                         dict(day=1, reportId=result['reportId'], nextStep='核对输出'))
        self.assertEqual(self.repo.read(self.id, self.path), week)
        with self.assertRaises(FileExistsError):
            self.execute('advance-day', body, result['version'])
        end = self.execute('add-report', report_payload(day=2), advanced['version'])
        self.assertNotIn('previousDayHandoff', self.context())
        with self.assertRaisesRegex(ValueError, '没有下一逻辑日'):
            self.execute('advance-day', dict(week=1, day=2), end['version'])
        self.assertEqual((self.context()['week'], self.context()['day']), (1, 2))

    def test_cross_file_conflict_and_final_handoff(self):
        self.change('project.json', lambda doc: doc.update(contextNotes='另一个窗口'))
        with self.assertRaises(FileExistsError):
            self.execute('add-report', report_payload())
        version = self.context()['version']
        self.change(self.path, lambda doc: [d.update(status='已完成') for d in doc['days']])
        with self.assertRaises(FileExistsError):
            self.execute('update-project', dict(week=1, day=1, changes={'contextNotes': '覆盖'}), version)
        version = self.context()['version']
        self.change(self.handoff, lambda doc: doc.update(status='已完成'))
        with self.assertRaises(FileExistsError):
            self.execute('add-report', report_payload(), version)
        with self.assertRaisesRegex(FileExistsError, '定稿'):
            self.execute('add-report', report_payload(), self.context()['version'])

    def test_update_project_merges_runtime_and_single_flag_without_touching_roles(self):
        flag = dict(id='port', subject='端口', status='needs_review', reason='待核对')
        common = dict(week=1, day=1)
        changes = dict(contextNotes='状态', runtime={'test': '新测试'}, structure=[dict(path='src', description='代码')])
        result = self.execute('update-project', dict(common, changes=changes, upsertFlag=flag))
        project = self.repo.read(self.id, 'project.json')[0]
        self.assertEqual(project['runtime'], dict(start='启动', test='新测试'))
        self.assertEqual(project['informationFlags'], [dict(flag, **common)])
        for key in ('agentRoles', 'future', 'current'):
            self.assertEqual(project[key], self.project[key])
        changed = self.execute('update-project', dict(common, upsertFlag=dict(id='port', status='outdated', reason='已替换')), result['version'])
        self.assertEqual(self.context()['informationFlags'][0]['subject'], '端口')
        self.execute('update-project', dict(common, removeFlag='port'), changed['version'])
        self.assertEqual(self.context()['informationFlags'], [])

    def test_same_patch_has_no_second_backup(self):
        payload = dict(week=1, day=1, changes=dict(contextNotes='已核对'))
        result = self.execute('update-project', payload)
        repeat = self.execute('update-project', payload, result['version'])
        self.assertFalse(repeat['saved'] or repeat['backup'] or repeat['dryRun'])
        self.assertEqual(len(self.backups()), 1)

    def test_role_patch_does_not_replace_other_sections_or_other_roles(self):
        common = dict(week=1, day=1, roleId='writer')
        section = dict(title='规则', items=['新约定'])
        for change in (dict(roleId='unknown', section=section), dict(changes={'id': 'bad'}),
                       dict(section=dict(title='缺失', items=[])), dict(changes={'reads': 'bad'})):
            with self.assertRaises(ValueError):
                self.execute('update-rules', {**common, **change})
        self.execute('update-rules', dict(common, section=section))
        expected = deepcopy(self.project)
        expected['agentRoles'][0]['sections'][0]['items'] = ['新约定']
        self.assertEqual(self.repo.read(self.id, 'project.json')[0], expected)

    def test_read_only_is_honored_for_all_actions(self):
        self.repo.path(self.id, 'project.json').write_bytes(encode(dict(self.project, readOnly=True)))
        for action in WRITES:
            with self.assertRaises(PermissionError):
                self.execute(action, dict(week=1, day=1), self.context()['version'])
        self.assertFalse(self.backups())

    def test_cli_offline_json_utf8_version_errors_and_preview(self):
        def run(action, *options, payload=None):
            cli = Path(__file__).resolve().with_name('agent_cli.py')
            return subprocess.run([sys.executable, '-B', str(cli), action, self.id, '--data-dir', str(self.root), *options],
                                  cwd=self.root.parent, capture_output=True, timeout=5,
                                  input=json.dumps(payload, ensure_ascii=False).encode() if payload else b'')
        context = json.loads(run('get-context', '--role', 'writer').stdout)
        self.assertEqual(context['role']['id'], 'writer')
        self.assertEqual(context['version'], self.version)
        payload = report_payload(version=context['version'])
        full = run('get-context', '--flags', 'all', '--reports', '--role', 'writer')
        self.assertEqual(json.loads(full.stdout)['informationFlagsMode'], 'all')
        self.assertNotEqual(run('get-context', '--flags', 'unknown').returncode, 0)
        self.assertNotEqual(run('add-report', '--flags', 'all', payload=payload).returncode, 0)
        result = run('add-report', '--dry-run', payload=payload)
        self.assertFalse(json.loads(result.stdout)['saved'])
        self.assertFalse(self.backups())
        self.assertEqual(run('add-report', payload=payload).returncode, 0)
        retry = run('add-report', payload=payload)
        self.assertNotEqual(retry.returncode, 0)
        self.assertTrue(json.loads(retry.stderr)['conflict'])
        self.assertEqual(json.loads(run('get-context', '--reports').stdout)['reports'][0]['completed'], '整理示例')
        missing = run('advance-day', payload={'week': 1, 'day': 1})
        self.assertIn('version', json.loads(missing.stderr)['error'])


if __name__ == '__main__':
    unittest.main()
