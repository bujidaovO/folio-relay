"""Project goals, weekly plans and handoffs live in local JSON files."""
import contextlib
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import uuid

from app_paths import resource_directory
from platform_support import file_lock

VERSION = 2
ACTIVE_DIR = '正在使用文件'
BACKUP_DIR = '备份资料'
MAX_BYTES = 5_000_000
MAX_PACKAGE_BYTES = 100_000_000
STATUSES = {'未完成', '进行中', '已完成', '休息'}
INFORMATION_FLAG_STATUSES = ('needs_review', 'outdated')
REPORT_FIELDS = ('completed', 'verification', 'understanding', 'issues', 'codeState', 'nextStep')
HANDOFF_FIELDS = ('summary', 'completed', 'verification', 'projectState', 'openItems', 'notes', 'nextStep')
FILE_RE = re.compile(r'^(current|history)/week(\d{2,3})(-handoff)?\.json$')
ID_RE = re.compile(r'^[a-z][a-z0-9-]{0,63}$')
RECORD_GUIDE = resource_directory() / '记录读写说明.md'


def text(value):
    return isinstance(value, str) and len(value) <= 100000


def number(value):
    return type(value) is int and 1 <= value <= 999


def strings(value):
    return isinstance(value, list) and len(value) <= 500 and all(text(v) for v in value)


def validate_condition(item):
    if 'condition' in item and not text(item['condition']):
        raise ValueError('适用条件必须为文本')


def validate_document(path, data):
    if not isinstance(data, dict) or data.get('schemaVersion') != VERSION:
        raise ValueError('JSON 必须声明 schemaVersion: 2')
    if path == 'roadmap.json':
        goal = data.get('goal')
        if data.get('kind') != 'roadmap' or not isinstance(goal, dict) or not all(text(goal.get(k)) for k in ('title', 'summary')) or not strings(goal.get('outcomes')):
            raise ValueError('长期目标需要标题、说明与成果列表')
        stages = data.get('stages')
        if not isinstance(stages, list) or len(stages) > 100:
            raise ValueError('阶段成果应为列表')
        ids = set()
        for stage in stages:
            if not isinstance(stage, dict) or not isinstance(stage.get('id'), str) or not ID_RE.fullmatch(stage['id']) or stage['id'] in ids:
                raise ValueError('阶段 ID 必须有效且不能重复')
            ids.add(stage['id'])
            validate_condition(stage)
            if stage.get('status') not in STATUSES - {'休息'} or not all(text(stage.get(k)) for k in ('title', 'outcome', 'acceptance')):
                raise ValueError('阶段须包含名称、状态、成果与验收条件')
            weeks = stage.get('plannedWeeks', [])
            if not isinstance(weeks, list) or not all(number(w) for w in weeks) or len(set(weeks)) != len(weeks):
                raise ValueError('阶段的计划周编号不能重复')
            sections = stage.get('sections', [])
            if not isinstance(sections, list) or not all(isinstance(s, dict) and text(s.get('title')) and text(s.get('body')) for s in sections):
                raise ValueError('阶段说明格式不正确')
        plans = data.get('weeklyPlans', [])
        if not isinstance(plans, list) or len(plans) > 999:
            raise ValueError('每周目标应为列表')
        weeks = set()
        for plan in plans:
            if not isinstance(plan, dict) or not number(plan.get('week')) or plan['week'] in weeks:
                raise ValueError('每周目标的周编号必须有效且不能重复')
            weeks.add(plan['week'])
            validate_condition(plan)
            if not all(text(plan.get(k)) for k in ('title', 'outcome', 'acceptance', 'scope')) or not strings(plan.get('goals')):
                raise ValueError('每周目标需要主题、目标、成果、验收与边界')
            if 'stageId' in plan and (not isinstance(plan['stageId'], str) or not ID_RE.fullmatch(plan['stageId'])):
                raise ValueError('每周目标的阶段 ID 不正确')
        return data
    if path == 'project.json':
        current = data.get('current')
        if data.get('kind') != 'project' or not ID_RE.fullmatch(data.get('id', '')) or not text(data.get('name')) or not data['name'].strip():
            raise ValueError('项目名称或 ID 格式不正确')
        if not isinstance(current, dict) or not number(current.get('week')) or not number(current.get('day')):
            raise ValueError('当前进度必须包含有效的 week 和 day')
        if not isinstance(data.get('readOnly', False), bool):
            raise ValueError('readOnly 必须为布尔值')
        if 'collaboration' in data and not strings(data['collaboration']):
            raise ValueError('协作约定应为文本列表')
        roles = data.get('agentRoles', [])
        if not isinstance(roles, list) or len(roles) > 50:
            raise ValueError('角色说明应为列表')
        role_ids = set()
        for role in roles:
            if not isinstance(role, dict) or not isinstance(role.get('id'), str) or not ID_RE.fullmatch(role['id']) or role['id'] in role_ids:
                raise ValueError('角色 ID 必须有效且不能重复')
            role_ids.add(role['id'])
            if not all(text(role.get(k)) and role[k].strip() for k in ('title', 'summary')) or not strings(role.get('reads', [])):
                raise ValueError('角色说明需要名称、职责概述和读取清单')
            sections = role.get('sections')
            if not isinstance(sections, list) or len(sections) > 50 or not all(isinstance(section, dict) and text(section.get('title')) and strings(section.get('items')) for section in sections):
                raise ValueError('角色说明的章节需要标题与规则列表')
            scenarios = role.get('scenarios', [])
            if not isinstance(scenarios, list) or len(scenarios) > 30:
                raise ValueError('接续场景应为列表')
            scenario_ids = set()
            for scenario in scenarios:
                if not isinstance(scenario, dict) or not isinstance(scenario.get('id'), str) or not ID_RE.fullmatch(scenario['id']) or scenario['id'] in scenario_ids:
                    raise ValueError('接续场景 ID 必须有效且不能重复')
                scenario_ids.add(scenario['id'])
                if not all(text(scenario.get(k)) for k in ('title', 'description')) or not strings(scenario.get('additionalReads', [])):
                    raise ValueError('场景需要名称、说明和额外必读清单')
                optional = scenario.get('optionalReads', [])
                if not isinstance(optional, list) or not all(isinstance(item, dict) and text(item.get('key')) and text(item.get('when')) for item in optional):
                    raise ValueError('按需文件需要读取标识和读取时机')
        for key in ('description', 'contextNotes', 'constraints'):
            if key in data and not text(data[key]):
                raise ValueError('项目说明格式不正确：' + key)
        if 'structure' in data and (not isinstance(data['structure'], list) or not all(isinstance(f, dict) and text(f.get('path')) and text(f.get('description')) for f in data['structure'])):
            raise ValueError('项目结构格式不正确')
        if 'runtime' in data and (not isinstance(data['runtime'], dict) or not all(text(v) for v in data['runtime'].values())):
            raise ValueError('运行说明必须使用文本字段')
        flags = data.get('informationFlags', [])
        if not isinstance(flags, list):
            raise ValueError('信息标记必须为列表')
        flag_ids = set()
        for flag in flags:
            if not isinstance(flag, dict) or not isinstance(flag.get('id'), str) or not ID_RE.fullmatch(flag['id']) or flag['id'] in flag_ids:
                raise ValueError('信息标记需要独立且有效的 ID')
            if flag.get('status') not in INFORMATION_FLAG_STATUSES:
                raise ValueError('信息标记状态必须为待复核或已失效')
            if not all(text(flag.get(key)) and flag[key].strip() for key in ('subject', 'reason')) or not text(flag.get('replacement', '')):
                raise ValueError('信息标记需要写明条目、出处和依据或核对事项')
            if not number(flag.get('week')) or not number(flag.get('day')):
                raise ValueError('信息标记需要有效的逻辑周和逻辑日')
            flag_ids.add(flag['id'])
        return data
    match = FILE_RE.fullmatch(path)
    if not match or not number(data.get('week')) or data['week'] != int(match[2]):
        raise ValueError('周编号必须与 JSON 文件名一致')
    if match[3]:
        if data.get('kind') != 'week-handoff' or data.get('status') not in STATUSES - {'休息'}:
            raise ValueError('周交接的类型或状态不正确')
        if not all(text(data.get(k)) for k in HANDOFF_FIELDS):
            raise ValueError('周交接字段不完整')
    else:
        if data.get('kind') != 'week' or data.get('status') not in STATUSES - {'休息'} or not strings(data.get('goals')):
            raise ValueError('周记录的类型、状态或目标格式不正确')
        if 'stageId' in data and (not isinstance(data['stageId'], str) or not ID_RE.fullmatch(data['stageId'])):
            raise ValueError('周目标的关联阶段 ID 不正确')
        days = data.get('days')
        if not isinstance(days, list) or not days or len(days) > 999:
            raise ValueError('每周至少保存一个逻辑日')
        ids = set()
        for day in days:
            if not isinstance(day, dict) or not number(day.get('day')) or day['day'] in ids or day.get('status') not in STATUSES:
                raise ValueError('逻辑日编号不能重复，状态请用已完成、未完成、进行中或休息')
            ids.add(day['day'])
            if not strings(day.get('goals')) or not text(day.get('summary')) or not isinstance(day.get('reports'), list):
                raise ValueError('每日目标、摘要或详细交接格式不正确')
            reports = set()
            for report in day['reports']:
                if not isinstance(report, dict) or not text(report.get('id')) or report['id'] in reports or not all(text(report.get(k)) for k in REPORT_FIELDS):
                    raise ValueError('日交接须有独立 ID 和完整六项字段')
                reports.add(report['id'])
    return data


def encode(data):
    raw = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    if len(raw) > MAX_BYTES:
        raise ValueError('单份 JSON 不能超过 5 MB')
    return raw


def encode_export(data):
    """Keep native and HTTP downloads byte-identical and safe to reimport."""
    files = data.get('files') if isinstance(data, dict) and data.get('schemaVersion') == VERSION else None
    if not isinstance(files, dict) or 'project.json' not in files:
        return encode(data)
    for record in files.values():
        encode(record)
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_PACKAGE_BYTES:
        raise ValueError('整项目 JSON 超过 100 MB，请复制整个项目目录迁移')
    return raw


def etag(raw):
    return '"' + hashlib.sha256(raw).hexdigest() + '"'


def atomic_write(path, raw):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.saving-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def blank_week(week):
    return dict(schemaVersion=VERSION, kind='week', week=week, status='未完成', goals=[], days=[dict(day=1, status='未完成', goals=[], summary='', reports=[])])


def blank_handoff(week):
    return dict(schemaVersion=VERSION, kind='week-handoff', week=week, status='未完成', **{k: '' for k in HANDOFF_FIELDS})


def blank_roadmap():
    return dict(schemaVersion=VERSION, kind='roadmap', goal={'title': '', 'summary': '', 'outcomes': []}, stages=[], weeklyPlans=[])


def require_draft_handoff(handoff):
    if handoff['status'] == '已完成':
        raise FileExistsError('周交接已定稿。需要修改每日记录或当前进度时，请先将周交接改为“进行中”并保存')


def validate_week_pair(week, handoff):
    """Document validation has already matched both week numbers to their filenames."""
    if handoff['status'] == '已完成' and any(day['status'] not in {'已完成', '休息'} for day in week['days']):
        raise ValueError('周交接已定稿，但仍有未完成的逻辑日。请先将交接改为“进行中”并核对每日状态')


def validate_current_day(week, current):
    if not any(d['day'] == current['day'] for d in week['days']):
        raise ValueError('当前 Day 在当前周文件中不存在')


def stage_ids(roadmap):
    return {s['id'] for s in roadmap.get('stages', [])}


def validate_week_stage(name, week, ids):
    if 'stageId' in week and week['stageId'] not in ids:
        raise ValueError('周目标关联的阶段不存在：' + name)


def validate_plan_stages(roadmap):
    ids = stage_ids(roadmap)
    for plan in roadmap.get('weeklyPlans', []):
        if 'stageId' in plan and plan['stageId'] not in ids:
            raise ValueError('每周目标关联的阶段不存在：Week ' + str(plan['week']))


def record_error(error):
    if isinstance(error, json.JSONDecodeError):
        return f'JSON 格式错误，请检查第 {error.lineno} 行第 {error.colno} 列附近'
    if isinstance(error, UnicodeError):
        return '文字编码有误，请检查 JSON 的 UTF-8 编码'
    if isinstance(error, FileNotFoundError):
        return '缺少文件，请核对原件和备份'
    if isinstance(error, OSError):
        return '无法读取，请检查文件类型与权限'
    if isinstance(error, ValueError):
        return str(error)
    return 'JSON 字段类型或嵌套层级不正确'


class ProjectDataError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        first = issues[0]
        super().__init__(f"{first['projectId']} / {first['path']} · {first['message']}")


def require_complete(issues):
    if issues:
        raise ProjectDataError(issues)


class Repository:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.projects_dir = self.directory / 'projects'
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.mutex = threading.RLock()

    @contextlib.contextmanager
    def locked(self):
        with self.mutex, file_lock(self.directory / '.files.lock'):
            yield

    def project_directory(self, project_id):
        if not ID_RE.fullmatch(project_id):
            raise ValueError('项目 ID 格式不正确')
        root = self.projects_dir / project_id
        if self.projects_dir.resolve() not in root.resolve().parents:
            raise ValueError('文件路径超出项目目录')
        return root

    def path(self, project_id, name):
        if name not in {'project.json', 'roadmap.json'} and not FILE_RE.fullmatch(name):
            raise ValueError('不是可读写的项目 JSON 路径')
        root = self.project_directory(project_id)
        base = root / ACTIVE_DIR
        target = base / name
        if base.resolve() not in target.resolve().parents or root.resolve() not in base.resolve().parents:
            raise ValueError('文件路径超出项目目录')
        return target

    def read(self, project_id, name):
        raw = self.path(project_id, name).read_bytes()
        if len(raw) > MAX_BYTES:
            raise ValueError('单份 JSON 不能超过 5 MB')
        data = validate_document(name, json.loads(raw))
        return data, etag(raw)

    def _record(self, project_id, name, issues, overrides):
        """Read one document for a scan, without losing the name on parse errors."""
        try:
            if name in overrides:
                data = validate_document(name, overrides[name])
                revision = etag(encode(data))
            else:
                data, revision = self.read(project_id, name)
                # Reject non-portable values (e.g. NaN, lone surrogates) here,
                # before one malformed file can break the entire HTTP response.
                encode(data)
            if name == 'project.json' and data['id'] != project_id:
                raise ValueError('项目 ID 必须与所在目录一致')
            return dict(data=data, etag=revision)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            issues.append(dict(projectId=project_id, path=name, message=record_error(error)))

    def _current_files(self, project_id, issues, overrides, *, handoff_issues=None):
        result = {}
        base = self.path(project_id, 'project.json').parent
        names = ['project.json']
        if (base / 'roadmap.json').exists() or 'roadmap.json' in overrides:
            names.append('roadmap.json')
        for name in names:
            record = self._record(project_id, name, issues, overrides)
            if record:
                result[name] = record
        roadmap = result.get('roadmap.json', {}).get('data', {})
        try:
            validate_plan_stages(roadmap)
        except ValueError as error:
            issues.append(dict(projectId=project_id, path='roadmap.json', message=str(error)))
        if 'project.json' in result:
            current = result['project.json']['data']['current']
            prefix = f"current/week{current['week']:02}"
            for name in (prefix + '.json', prefix + '-handoff.json'):
                record = self._record(project_id, name, issues, overrides)
                if record:
                    result[name] = record
            week = result.get(prefix + '.json')
            if week:
                try:
                    validate_current_day(week['data'], current)
                    validate_week_stage(prefix + '.json', week['data'], stage_ids(roadmap))
                except ValueError as error:
                    issues.append(dict(projectId=project_id, path=prefix + '.json', message=str(error)))
                name = prefix + '-handoff.json'
                if name in result:
                    try:
                        validate_week_pair(week['data'], result[name]['data'])
                    except ValueError as error:
                        # The workspace can still offer "reopen handoff" for this specific issue.
                        target = issues if handoff_issues is None else handoff_issues
                        target.append(dict(projectId=project_id, path=name, message=str(error)))
        return result

    def _history_index(self, project_id, current, issues):
        """Check filenames and chronology without loading any historical documents."""
        base = self.path(project_id, 'project.json').parent
        history = base / 'history'
        try:
            if base.resolve() not in history.resolve().parents:
                raise ValueError('历史目录超出项目范围')
            paths = sorted(history.iterdir())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RuntimeError) as error:
            issues.append(dict(projectId=project_id, path='history', message=record_error(error)))
            return {}
        weeks = {}
        for path in paths:
            if not path.match('week*.json'):
                continue
            name = 'history/' + path.name
            match = FILE_RE.fullmatch(name)
            if not match or int(match[2]) < 1:
                issues.append(dict(projectId=project_id, path=name, message='历史周文件名不符合周编号格式'))
            elif current is not None and int(match[2]) >= current:
                issues.append(dict(projectId=project_id, path=name, message=f'历史周编号冲突，必须早于第 {current} 周，请核对归档'))
            else:
                weeks.setdefault(int(match[2]), set()).add(match[2])
        return weeks

    def _history_pairs(self, project_id, files, issues, overrides):
        """Yield usable pairs newest first. A bad member excludes only its own pair."""
        current = files['project.json']['data']['current']['week'] if 'project.json' in files else None
        ids = stage_ids(files.get('roadmap.json', {}).get('data', {}))
        weeks = self._history_index(project_id, current, issues)
        for week in sorted(weeks, reverse=True):
            if len(weeks[week]) > 1:
                issues.append(dict(projectId=project_id, path='history',
                                   message=f'同一周出现多个编号写法：{", ".join(sorted(weeks[week]))}'))
                continue
            digits = next(iter(weeks[week]))
            name = f'history/week{digits}.json'
            handoff = f'history/week{digits}-handoff.json'
            record = self._record(project_id, name, issues, overrides)
            summary = self._record(project_id, handoff, issues, overrides)
            if not record or not summary:
                continue
            try:
                validate_week_stage(name, record['data'], ids)
            except ValueError as error:
                issues.append(dict(projectId=project_id, path=name, message=str(error)))
                continue
            try:
                validate_week_pair(record['data'], summary['data'])
            except ValueError as error:
                issues.append(dict(projectId=project_id, path=handoff, message=str(error)))
                continue
            yield {name: record, handoff: summary}

    def files(self, project_id, overrides=None, *, include_history=True, history_issues=None, handoff_issues=None):
        """Strict unless the caller explicitly accepts a partial history and its issues."""
        overrides = overrides or {}
        issues = []
        result = self._current_files(project_id, issues, overrides, handoff_issues=handoff_issues)
        require_complete(issues)
        if include_history:
            for pair in self._history_pairs(project_id, result, issues, overrides):
                result.update(pair)
            if history_issues is None:
                require_complete(issues)
            else:
                history_issues.extend(issues)
        return result

    def _projects(self):
        for folder in sorted(self.projects_dir.iterdir()):
            if not ID_RE.fullmatch(folder.name):
                continue
            try:
                managed = (folder / ACTIVE_DIR).is_dir() or (folder / BACKUP_DIR).is_dir()
            except OSError:
                # Let the per-project scan report the underlying read error.
                managed = True
            if managed:
                yield folder.name

    def _check_current_directory(self, project_id, files, issues):
        """Catch leftover week files that a strict export would otherwise omit."""
        base = self.path(project_id, 'project.json').parent
        directory = base / 'current'
        if base.resolve() not in directory.resolve().parents:
            raise ValueError('当前周目录超出项目范围')
        if not directory.is_dir():
            return
        checked = set(files) | {i['path'] for i in issues if i['projectId'] == project_id}
        for path in sorted(directory.glob('week*.json')):
            name = 'current/' + path.name
            if name in checked:
                continue
            # Still diagnose broken documents, but we cannot identify leftover weeks
            # until the project actually tells us which week is current.
            record = self._record(project_id, name, issues, {})
            if record and 'project.json' in files:
                issues.append(dict(projectId=project_id, path=name, message='无法与项目当前周对应，请核对周编号和目录'))

    def _inspect_project(self, project_id, *, collect=False):
        """Common full validation for diagnostics, staged imports and strict exports."""
        issues = []
        files = self._current_files(project_id, issues, {})
        self._check_current_directory(project_id, files, issues)
        for pair in self._history_pairs(project_id, files, issues, {}):
            if collect:
                files.update(pair)
        return files, issues

    def check_integrity(self):
        """Inspect all projects without changing any record, backup or setting."""
        with self.locked():
            issues = []
            projects = list(self._projects())
            for project_id in projects:
                try:
                    _, problems = self._inspect_project(project_id)
                    issues.extend(problems)
                except (OSError, ValueError, RuntimeError) as error:
                    issues.append(dict(projectId=project_id, path='.', message=record_error(error)))
            return dict(ok=not issues, projectCount=len(projects), issues=issues)

    def export_project(self, project_id):
        with self.locked():
            files, issues = self._inspect_project(project_id, collect=True)
            require_complete(issues)
            return dict(schemaVersion=VERSION, files={name: item['data'] for name, item in files.items()})

    def export_bytes(self, project_id):
        return encode_export(self.export_project(project_id))

    def locations(self, project_id):
        """Resolve current file locations at read time; never persist machine paths in a copy."""
        with self.locked():
            files = self.files(project_id, include_history=False)
            project = files['project.json']['data']
            current = project['current']['week']
            directory = self.project_directory(project_id).resolve()
            active = self.path(project_id, 'project.json').parent.resolve()
            backups = directory / BACKUP_DIR

            def file_location(key, label, name, note):
                return dict(key=key, label=label, path=str(self.path(project_id, name).resolve()), note=note, exists=True, kind='file')

            reading = []
            if RECORD_GUIDE.is_file():
                reading.append(dict(key='agent-guide', label='记录读写说明', path=str(RECORD_GUIDE), note='规定记录字段、更新职责和保存方式；供负责写入的管理者使用。', exists=True, kind='file'))
            reading.append(file_location('project', '项目概况与结构', 'project.json', '了解结构、运行方式、共同约定、选定角色及当前 Week/Day。'))
            if 'roadmap.json' in files:
                reading.append(file_location('roadmap', '整体目标与阶段', 'roadmap.json', '规划新周或调整方向时核对长期目标、阶段成果和周规划。'))
            reading.append(file_location('current-week', '本周记录', f'current/week{current:02}.json', '读取本周目标、当前日状态及最新报告，确定准确的下一步。'))
            issues = []
            for pair in self._history_pairs(project_id, files, issues, {}):
                name = next(key for key in pair if key.endswith('-handoff.json'))
                handoff = pair[name]['data']
                if handoff['status'] == '已完成' and handoff['week'] < current:
                    reading.append(file_location('previous-handoff', f"最近完成周交接 · Week {handoff['week']:02}", name, '承接背景、遗留问题和本周起点；当前状态看本周记录。'))
                    break
            handoff_name = f'current/week{current:02}-handoff.json'
            draft = files[handoff_name]['data']['status'] != '已完成'
            others = [file_location('current-handoff', '本周交接' + ('草稿' if draft else ''), handoff_name, '本周汇总；草稿不代表本周已验收完成。' if draft else '本周已保存的交接汇总。')]
            others.extend([
                dict(key='active-directory', label=ACTIVE_DIR, path=str(active), note='项目概况、目标、本周记录和历史周；日常交接读取这里。', exists=True, kind='directory'),
                dict(key='backup-directory', label=BACKUP_DIR, path=str(backups), note='保存前及专项备份，可按需手动清理；不自动删除。', exists=backups.is_dir(), kind='directory', unavailable='尚无备份；下次保存时会创建。')])
            history = active / 'history'
            if history.is_dir() and active in history.resolve().parents:
                others.append(dict(key='history', label='历史周目录', path=str(history.resolve()), note='往期每日记录与周交接。', exists=True, kind='directory'))
            return dict(project_id=project_id, project_name=project['name'], project_directory=str(directory), active_directory=str(active), backup_directory=str(backups), current=project['current'], read_only=project.get('readOnly', False), reading_files=reading, other_locations=others, historyIssues=issues)

    def bundle(self, *, include_history=True, tolerate_history=False, tolerate_projects=False):
        with self.locked():
            projects = []
            unavailable = []
            for project_id in self._projects():
                issues, handoff_issues = [], []
                try:
                    files = self.files(project_id, include_history=include_history,
                                       history_issues=issues if tolerate_history else None,
                                       handoff_issues=handoff_issues if tolerate_projects else None)
                except (OSError, ValueError, RuntimeError) as error:
                    if not tolerate_projects:
                        raise
                    if isinstance(error, ProjectDataError):
                        unavailable.extend(error.issues)
                    else:
                        unavailable.append(dict(projectId=project_id, path='.', message=record_error(error)))
                    continue
                meta = files['project.json']['data']
                project = dict(id=project_id, name=meta['name'], files=files)
                if issues:
                    project['historyIssues'] = issues
                if handoff_issues:
                    project['handoffIssues'] = handoff_issues
                projects.append(project)
            # Imported real records appear before newly created test projects.
            projects.sort(key=lambda p: not p['files']['project.json']['data'].get('readOnly', False))
            data = dict(schemaVersion=VERSION, projects=projects, projectPackageMaxBytes=MAX_PACKAGE_BYTES)
            if unavailable:
                data['projectIssues'] = unavailable
            return data, etag(json.dumps(data, ensure_ascii=False, sort_keys=True).encode('utf-8'))

    def workspace(self, *, include_history=True):
        """Only display operations may return partial results, always with diagnostics."""
        return self.bundle(include_history=include_history, tolerate_history=True, tolerate_projects=True)

    def backup(self, project_id, name, raw):
        self.path(project_id, name)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        root = self.project_directory(project_id)
        target = root / BACKUP_DIR / '保存前备份' / stamp / name
        if root.resolve() not in target.resolve().parents:
            raise ValueError('备份路径超出项目目录')
        atomic_write(target, raw)

    def save(self, project_id, name, data, expected):
        with self.locked():
            return self.save_locked(project_id, name, data, expected)

    def save_locked(self, project_id, name, data, expected, *, dry_run=False):
        """Caller holds locked() across the complete read, check and write."""
        validate_document(name, data)
        raw = encode(data)
        meta, _ = self.read(project_id, 'project.json')
        if meta['id'] != project_id:
            raise ValueError('project.json 的 ID 必须与所在目录一致')
        if meta.get('readOnly'):
            raise PermissionError('该项目当前为只读；可新建项目试写 JSON')
        path = self.path(project_id, name)
        old = path.read_bytes()
        if expected != etag(old):
            raise FileExistsError('JSON 已被其他窗口或 agent 更新，请重新读取后保存')
        current_prefix = f"current/week{meta['current']['week']:02}"
        if name.startswith('current/') and name not in (current_prefix + '.json', current_prefix + '-handoff.json'):
            raise FileExistsError('周次已变化，请重新读取当前周')
        # The handoff has a separate ETag. It may have been finalized since
        # the editor opened, even when this file's version is still current.
        if data['kind'] == 'week':
            handoff, _ = self.read(project_id, name.replace('.json', '-handoff.json'))
            require_draft_handoff(handoff)
        if name == 'project.json':
            if data['id'] != project_id:
                raise ValueError('不能通过编辑文件更改项目 ID')
            if data['current']['week'] != meta['current']['week']:
                raise ValueError('请通过归档流程换周，不能直接更改当前周编号')
            if data['current'] != meta['current']:
                handoff, _ = self.read(project_id, current_prefix + '-handoff.json')
                require_draft_handoff(handoff)
            week, _ = self.read(project_id, current_prefix + '.json')
            validate_current_day(week, data['current'])
        elif name == current_prefix + '.json':
            validate_current_day(data, meta['current'])
            if 'stageId' in data:
                roadmap, _ = self.read(project_id, 'roadmap.json')
                validate_week_stage(name, data, stage_ids(roadmap))
        if name.endswith('-handoff.json'):
            week, _ = self.read(project_id, name.replace('-handoff.json', '.json'))
            validate_week_pair(week, data)
        if name == 'roadmap.json' or name.startswith('history/'):
            self.files(project_id, overrides={name: data})
        if dry_run or old == raw:
            return expected
        self.backup(project_id, name, old)
        atomic_write(path, raw)
        return etag(raw)

    def install(self, files):
        if not isinstance(files, dict) or 'project.json' not in files:
            raise ValueError('导入内容缺少 project.json')
        files = dict(files)
        files.setdefault('roadmap.json', blank_roadmap())
        meta = validate_document('project.json', files['project.json'])
        project_id = meta['id']
        with self.locked():
            target = self.project_directory(project_id)
            if os.path.lexists(target):
                raise FileExistsError('项目 ID 已存在；导入不会覆盖已有项目')
            # Validate the exact bytes and filenames that would be installed.
            # The private staging root is on the same volume and never enumerated as a project.
            with tempfile.TemporaryDirectory(prefix='.import-', dir=self.projects_dir) as directory:
                staged = Repository(directory)
                for name, data in files.items():
                    path = staged.path(project_id, name)
                    if path.exists():
                        raise ValueError('导入文件名重复：' + name)
                    atomic_write(path, encode(data))
                _, issues = staged._inspect_project(project_id)
                require_complete(issues)
                incoming = staged.project_directory(project_id)
                (incoming / BACKUP_DIR).mkdir()
                os.rename(incoming, target)
        return project_id

    def create(self, name):
        if not text(name) or not name.strip():
            raise ValueError('请填写项目名称')
        project_id = 'project-' + uuid.uuid4().hex[:10]
        meta = dict(schemaVersion=VERSION, kind='project', id=project_id, name=name.strip(), description='', current={'week': 1, 'day': 1}, readOnly=False, structure=[], runtime={'start': '', 'test': '', 'configuration': ''}, contextNotes='', constraints='', collaboration=[], agentRoles=[])
        self.install({'project.json': meta, 'current/week01.json': blank_week(1), 'current/week01-handoff.json': blank_handoff(1)})
        return project_id

    def next_week(self, project_id):
        with self.locked():
            files = self.files(project_id, include_history=False)
            meta = files['project.json']['data']
            if meta.get('readOnly'):
                raise PermissionError('只读项目不能推进进度')
            old_week = meta['current']['week']
            prefix = f'week{old_week:02}'
            week = files['current/' + prefix + '.json']['data']
            handoff = files['current/' + prefix + '-handoff.json']['data']
            if handoff['status'] != '已完成':
                raise ValueError('请先完成本周所有逻辑日并定稿周交接')
            new_week = old_week + 1
            if not number(new_week):
                raise ValueError('周编号超出范围')

            # Check chronology against the proposed state, without reading older weeks.
            issues = []
            index = self._history_index(project_id, new_week, issues)
            if issues:
                first = issues[0]
                raise FileExistsError(f"{first['path']} · {first['message']}，未归档")
            if index.get(old_week, set()) - {f'{old_week:02}'}:
                raise FileExistsError('历史目录已有同周的其他编号写法，未归档')
            project_path = self.path(project_id, 'project.json')
            old_paths = [self.path(project_id, 'current/' + prefix + suffix)
                         for suffix in ('.json', '-handoff.json')]
            week['status'] = '已完成'
            targets = {
                'history/' + prefix + '.json': encode(week),
                'history/' + prefix + '-handoff.json': old_paths[1].read_bytes(),
                f'current/week{new_week:02}.json': encode(blank_week(new_week)),
                f'current/week{new_week:02}-handoff.json': encode(blank_handoff(new_week))}
            # Allow an exact match from an interrupted attempt, never replace different data.
            pending = {}
            for name, raw in targets.items():
                path = self.path(project_id, name)
                if not os.path.lexists(path):
                    pending[path] = raw
                elif path.is_symlink() or not path.is_file() or path.read_bytes() != raw:
                    raise FileExistsError(name + ' 已有其他内容，未归档')
            for path in old_paths[0].parent.glob('week*.json'):
                if path not in old_paths and 'current/' + path.name not in targets:
                    raise FileExistsError('当前周目录还有其他周文件，未归档：' + path.name)
            meta['current'] = {'week': new_week, 'day': 1}
            updated = encode(meta)
            self.backup(project_id, 'project.json', project_path.read_bytes())
            self._commit_archive(project_path, old_paths, pending, updated)
            return new_week

    @staticmethod
    def _commit_archive(project_path, old_paths, pending, updated):
        """Commit progress last. Undo only changes made by this attempt on failure."""
        created = []
        moved = []
        staging = Path(tempfile.mkdtemp(prefix='.archive-', dir=project_path.parent))
        try:
            for path, raw in pending.items():
                atomic_write(path, raw)
                created.append(path)
            for path in old_paths:
                held = staging / path.name
                os.replace(path, held)
                moved.append((path, held))
            atomic_write(project_path, updated)
        except BaseException:
            # If restoration itself fails, keep the original files in staging for recovery.
            for path, held in reversed(moved):
                os.replace(held, path)
            for path in reversed(created):
                path.unlink()
            staging.rmdir()
            raise
        shutil.rmtree(staging, ignore_errors=True)
