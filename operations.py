"""Project-scoped operations shared by the local Agent CLI and HTTP server."""
from datetime import datetime

from storage import REPORT_FIELDS, STATUSES, etag, number, require_draft_handoff, text

WRITES = ('add-report', 'advance-day', 'update-project', 'update-rules')
FLAG_MODES = ('summary', 'all')
PROJECT_FIELDS = {'description', 'contextNotes', 'constraints', 'runtime', 'structure', 'collaboration'}
ROLE_FIELDS = {'title', 'summary', 'reads', 'sections', 'scenarios'}


def fields(value, allowed, required=()):
    if not isinstance(value, dict):
        raise ValueError('请提交 JSON 对象')
    extra = value.keys() - allowed
    missing = set(required) - value.keys()
    if extra:
        raise ValueError('不支持的字段：' + ', '.join(sorted(extra)))
    if missing:
        raise ValueError('缺少字段：' + ', '.join(sorted(missing)))


def find_role(project, role_id):
    for role in project.get('agentRoles', []):
        if role['id'] == role_id:
            return role
    raise ValueError('指定角色不存在，请核对 roleId')


class Current:
    """Read only the files determining today's context, under the repository lock."""
    def __init__(self, repo, project_id):
        self.project, self.project_tag = repo.read(project_id, 'project.json')
        if self.project['id'] != project_id:
            raise ValueError('project.json 的 ID 必须与所在目录一致')
        current = self.project['current']
        prefix = f"current/week{current['week']:02}"
        self.path = prefix + '.json'
        self.week, self.week_tag = repo.read(project_id, self.path)
        self.handoff, self.handoff_tag = repo.read(project_id, prefix + '-handoff.json')
        days = {day['day']: day for day in self.week['days']}
        if current['day'] not in days:
            raise ValueError('当前逻辑日不存在')
        self.day = days[current['day']]
        self.next_day = days.get(current['day'] + 1)

    @property
    def version(self):
        tags = (self.project_tag, self.week_tag, self.handoff_tag)
        return etag('|'.join(tags).encode('ascii')).strip('"')


def get_context(repo, project_id, *, role=None, reports=False, flags='summary'):
    if flags not in FLAG_MODES:
        raise ValueError('flags 须为 summary 或 all')
    with repo.locked():
        state = Current(repo, project_id)
    project, day = state.project, state.day
    records = day['reports']
    markers = project.get('informationFlags', [])
    if flags == 'summary':
        # Keep actionable warnings intact. Only project confirmed obsolete entries.
        markers = [item if item['status'] != 'outdated' else
                   {key: item[key] for key in ('id', 'status', 'subject', 'replacement') if key in item}
                   for item in markers]
    result = dict(projectId=project_id, name=project['name'], readOnly=project.get('readOnly', False),
                  version=state.version, week=state.week['week'], day=day['day'],
                  weekGoals=state.week['goals'], handoffStatus=state.handoff['status'],
                  status=day['status'], goals=day['goals'], summary=day['summary'],
                  completionCriteria=day.get('completionCriteria', ''),
                  reportCount=len(records), nextDay=state.next_day and state.next_day['day'],
                  constraints=project.get('constraints', ''), contextNotes=project.get('contextNotes', ''),
                  collaboration=project.get('collaboration', []),
                  informationFlagsMode=flags, informationFlags=markers)
    if not records:
        previous = next((d for d in state.week['days'] if d['day'] == day['day'] - 1), None)
        if previous and previous['reports']:
            last = previous['reports'][-1]
            if last['nextStep'].strip():
                result['previousDayHandoff'] = dict(day=previous['day'], reportId=last['id'],
                                                    nextStep=last['nextStep'])
    if role is not None:
        result['role'] = find_role(project, role)
    else:
        result['roleIds'] = [item['id'] for item in project.get('agentRoles', [])]
    if reports:
        result['reports'] = records
    else:
        result['latestReport'] = records[-1] if records else None
    return result


def add_report(state, body):
    fields(body, {'status', 'summary', 'report'}, {'status', 'summary', 'report'})
    report = body['report']
    fields(report, set(REPORT_FIELDS), REPORT_FIELDS)
    if not all(text(v) for v in report.values()) or not any(v.strip() for v in report.values()):
        raise ValueError('交接六项须为文本，不能全部留空')
    if not text(body['summary']) or not body['summary'].strip() or not text(body['status']) or body['status'] not in STATUSES:
        raise ValueError('请提供当日摘要与有效状态')

    def content(item):
        return tuple(item[key].replace('\r\n', '\n').strip() for key in REPORT_FIELDS)

    day = state.day
    existing = day['reports']
    submitted = content(report)
    for old in existing:
        if content(old) == submitted:
            raise FileExistsError('当天已记录相同交接：' + old['id'])
    ids = {item['id'] for item in existing}
    prefix = f"W{state.week['week']:02}D{day['day']:02}-part"
    part = len(existing) + 1
    while f'{prefix}{part:02}' in ids:
        part += 1
    report_id = f'{prefix}{part:02}'
    timestamp = datetime.now().astimezone().isoformat(timespec='seconds')
    existing.append(dict(id=report_id, submittedAt=timestamp, **report))
    day.update(status=body['status'], summary=body['summary'])
    statuses = {item['status'] for item in state.week['days']}
    state.week['status'] = ('已完成' if statuses <= {'已完成', '休息'} else
                            '进行中' if statuses & {'进行中', '已完成'} else '未完成')
    return dict(reportId=report_id, status=day['status'])


def update_project(project, body):
    fields(body, {'changes', 'upsertFlag', 'removeFlag'})
    changes = body.get('changes', {})
    fields(changes, PROJECT_FIELDS)
    if not changes and 'upsertFlag' not in body and 'removeFlag' not in body:
        raise ValueError('请指定要更新的项目字段或信息标记')
    if 'runtime' in changes:
        runtime = changes['runtime']
        fields(runtime, {'start', 'test', 'configuration'} | project.get('runtime', {}).keys())
        changes = {**changes, 'runtime': {**project.get('runtime', {}), **runtime}}
    project.update(changes)
    if 'upsertFlag' in body and 'removeFlag' in body:
        raise ValueError('一次只能新增、更新或移除一条信息标记')
    flags = project.get('informationFlags', [])
    if 'upsertFlag' in body:
        flag = body['upsertFlag']
        fields(flag, {'id', 'subject', 'status', 'reason', 'replacement'}, {'id'})
        old = next((item for item in flags if item['id'] == flag['id']), None)
        if old is None:
            old = {}
            flags.append(old)
        old.update(flag)
        old.update(week=project['current']['week'], day=project['current']['day'])
        project['informationFlags'] = flags
    if 'removeFlag' in body:
        kept = [item for item in flags if item['id'] != body['removeFlag']]
        if len(kept) == len(flags):
            raise ValueError('要移除的信息标记不存在')
        project['informationFlags'] = kept
    return dict(updated=sorted(changes) + (['informationFlags'] if body.keys() - {'changes'} else []))


def update_rules(project, body):
    fields(body, {'roleId', 'changes', 'section'}, {'roleId'})
    role = find_role(project, body['roleId'])
    changes = body.get('changes', {})
    fields(changes, ROLE_FIELDS)
    if not changes and 'section' not in body:
        raise ValueError('请指定要修改的角色字段或章节')
    if 'section' in body:
        section = body['section']
        fields(section, {'title', 'items'}, {'title', 'items'})
        matches = [s for s in role['sections'] if s['title'] == section['title']]
        if 'sections' in changes or len(matches) != 1:
            raise ValueError('请指定唯一的已有章节，且不要同时替换全部章节')
        matches[0]['items'] = section['items']
    role.update(changes)
    return dict(roleId=role['id'], updated=sorted(changes) + (['sections'] if 'section' in body else []))


def apply_operation(repo, project_id, action, payload, version, *, dry_run=False):
    """All checks, backup, one-file replacement and readback share one lock."""
    if action not in WRITES or not isinstance(payload, dict):
        raise ValueError('请指定有效的操作并提交 JSON 对象')
    body = dict(payload)
    if body.pop('projectId', project_id) != project_id:
        raise ValueError('请求中的项目 ID 不匹配')
    week, day = body.pop('week', None), body.pop('day', None)
    if not number(week) or not number(day) or type(dry_run) is not bool:
        raise ValueError('请提供当前 week、day 整数，dryRun 须为布尔值')
    if not version:
        raise ValueError('请先用 get-context 读取 version')
    with repo.locked():
        state = Current(repo, project_id)
        project = state.project
        if project.get('readOnly'):
            raise PermissionError('只读项目不能执行写入')
        if state.version != version or (week, day) != (state.week['week'], state.day['day']):
            raise FileExistsError('版本或当前逻辑日已变化，请重新 get-context 后核对')
        if action in ('add-report', 'advance-day'):
            require_draft_handoff(state.handoff)

        path, data, expected = 'project.json', project, state.project_tag
        if action == 'add-report':
            path, data, expected = state.path, state.week, state.week_tag
            details = add_report(state, body)
        elif action == 'advance-day':
            fields(body, set())
            if state.day['status'] not in {'已完成', '休息'}:
                raise ValueError('当前逻辑日尚未完成，请先核对当日状态')
            if not state.next_day:
                raise ValueError('本周没有下一逻辑日，请先补齐计划或使用原有换周流程')
            project['current']['day'] = day + 1
            details = dict(fromDay=day, toDay=day + 1)
        elif action == 'update-project':
            details = update_project(project, body)
        else:
            details = update_rules(project, body)

        revision = repo.save_locked(project_id, path, data, expected, dry_run=dry_run)
        saved = revision != expected
        if saved:
            _, actual = repo.read(project_id, path)
            if actual != revision:
                raise OSError('保存后回读不一致，请重新读取并核对记录')
            if path == 'project.json':
                state.project_tag = actual
            else:
                state.week_tag = actual
        return dict(success=True, projectId=project_id, week=week,
                    day=day if dry_run else project['current']['day'], file=path,
                    dryRun=dry_run, saved=saved, backup=saved, version=state.version, **details)
