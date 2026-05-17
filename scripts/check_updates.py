#!/usr/bin/env python3
"""
检查 Frida 是否有新版本，对比本地 VERSION 文件。

不依赖 frida-tools，纯 Python stdlib。
不自动修改任何文档；仅输出 stdout 报告。

退出码：
  0  up-to-date
  10 MAJOR update available
  11 MINOR update available
  12 PATCH update available
  2  network / API error
  1  configuration error (VERSION 文件缺失或格式不对)

按 [UPDATE.md](../UPDATE.md) 接着走。
"""
import json
import sys
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

SKILL_DIR = Path(__file__).resolve().parent.parent
VERSION_FILE = SKILL_DIR / 'VERSION'
GITHUB_API = 'https://api.github.com/repos/frida/frida/releases/latest'


def parse_semver(v: str) -> tuple[int, int, int]:
    """'17.9.10' or 'v17.9.10' → (17, 9, 10). 截到前三段，多余忽略。"""
    v = v.lstrip('v').split('-')[0]   # strip leading 'v' and any '-beta' tail
    parts = v.split('.')
    nums = []
    for p in parts[:3]:
        try:
            nums.append(int(p))
        except ValueError:
            nums.append(0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)   # type: ignore[return-value]


def main() -> int:
    if not VERSION_FILE.exists():
        print(f'[ERROR] VERSION file missing: {VERSION_FILE}', file=sys.stderr)
        return 1

    try:
        with open(VERSION_FILE, encoding='utf-8') as f:
            local = json.load(f)
    except json.JSONDecodeError as e:
        print(f'[ERROR] VERSION malformed: {e}', file=sys.stderr)
        return 1

    local_ver = local.get('frida_version')
    aligned_at = local.get('aligned_at', '?')
    if not local_ver:
        print('[ERROR] VERSION.frida_version missing', file=sys.stderr)
        return 1

    print(f'Local : {local_ver}   (aligned {aligned_at})')

    # 拉 GitHub latest release
    req = urllib.request.Request(
        GITHUB_API,
        headers={
            'User-Agent': 'frida-skill-updater/1.0',
            'Accept': 'application/vnd.github+json',
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        print(f'[ERROR] GitHub API HTTP {e.code}: {e.reason}', file=sys.stderr)
        return 2
    except (urllib.error.URLError, TimeoutError) as e:
        print(f'[ERROR] network: {e}', file=sys.stderr)
        return 2

    latest_tag = data.get('tag_name', '?').lstrip('v')
    published = (data.get('published_at') or '')[:10]
    notes = data.get('body') or ''

    print(f'Latest: {latest_tag}   (published {published})')

    if local_ver == latest_tag:
        print('[OK] up to date')
        return 0

    l = parse_semver(local_ver)
    r = parse_semver(latest_tag)

    if r <= l:
        # 本地比远端新（罕见，比如本地用了 prerelease）
        print('[INFO] local is ahead of or equal to latest tag; nothing to do')
        return 0

    if r[0] > l[0]:
        kind = 'MAJOR'
        rc = 10
        hint = ('Likely breaking changes (recall 17.0 moved Java/ObjC bridge to npm). '
                'Full re-review of references/ recommended. '
                'See UPDATE.md → "MAJOR 更新" branch.')
    elif r[1] > l[1]:
        kind = 'MINOR'
        rc = 11
        hint = ('New APIs and/or deprecations possible. '
                'Read release notes carefully and update affected references. '
                'See UPDATE.md → "MINOR 更新" branch.')
    else:
        kind = 'PATCH'
        rc = 12
        hint = ('Bug fixes only — usually safe to just bump VERSION and run regression. '
                'See UPDATE.md → "PATCH 更新" branch.')

    print(f'\n[UPDATE-AVAILABLE] {kind}: {local_ver} -> {latest_tag}')
    print(f'\nHint: {hint}')

    # 输出 release notes（最多 80 行，避免 console 淹没）
    print('\n--- release notes (truncated) ---')
    for line in notes.splitlines()[:80]:
        print(line)
    if len(notes.splitlines()) > 80:
        print(f'... (truncated; full notes at https://github.com/frida/frida/releases/tag/{latest_tag})')
    print('--- end notes ---')

    print(f'\nNext step: read UPDATE.md and follow the playbook.')
    print(f'  After applying patches, update VERSION.frida_version to "{latest_tag}"')
    print(f'  and run real-device-tests/ regression (C0-C5).')

    return rc


if __name__ == '__main__':
    sys.exit(main())
