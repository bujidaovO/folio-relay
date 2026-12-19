"""Offline Agent operations. Only JSON is written to stdout."""
import argparse
import json
from pathlib import Path
import sys

from app_paths import default_data_directory
from operations import FLAG_MODES, WRITES, apply_operation, get_context
from storage import MAX_BYTES, Repository


def main(argv=None):
    parser = argparse.ArgumentParser(description='项目札记 · 先 get-context，再按版本提交单次操作')
    parser.add_argument('action', choices=('get-context', *WRITES))
    parser.add_argument('project_id', help='项目 ID')
    parser.add_argument('--data-dir', type=Path, default=default_data_directory(), help='包含 projects 的资料根目录')
    parser.add_argument('--role', help='读取指定角色职责')
    parser.add_argument('--reports', action='store_true', help='读取当天全部报告')
    parser.add_argument('--flags', choices=FLAG_MODES, help='默认精简已失效标记，all 读取完整标记')
    parser.add_argument('--dry-run', action='store_true', help='校验标准输入中的写入请求，不保存或备份')
    args = parser.parse_args(argv)
    try:
        if not (args.data_dir / 'projects').is_dir():
            raise FileNotFoundError('没有找到资料目录，请用 --data-dir 指定包含 projects 的目录')
        repo = Repository(args.data_dir)
        if args.action == 'get-context':
            if args.dry_run:
                raise ValueError('get-context 只读，无需 --dry-run')
            result = get_context(repo, args.project_id, role=args.role, reports=args.reports,
                                 flags=args.flags or 'summary')
        else:
            if args.role is not None or args.reports or args.flags is not None:
                raise ValueError('--role、--reports 和 --flags 仅用于 get-context')
            if sys.stdin.isatty():
                raise ValueError('请通过标准输入提交一个 JSON 对象，包含 version、week 和 day')
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
            if not 0 < len(raw) <= MAX_BYTES:
                raise ValueError('提交资料应为 1 字节至 5 MB')
            body = json.loads(raw.decode('utf-8-sig'))
            if not isinstance(body, dict):
                raise ValueError('请提交 JSON 对象')
            version = body.pop('version', None)
            preview = body.pop('dryRun', False)
            result = apply_operation(repo, args.project_id, args.action, body, version,
                                     dry_run=args.dry_run or preview)
        output = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        sys.stdout.buffer.write((output + '\n').encode('utf-8'))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        failure = dict(success=False, error=str(error), conflict=isinstance(error, FileExistsError))
        sys.stderr.buffer.write((json.dumps(failure, ensure_ascii=False) + '\n').encode('utf-8'))
        return 1


if __name__ == '__main__':
    sys.exit(main())
