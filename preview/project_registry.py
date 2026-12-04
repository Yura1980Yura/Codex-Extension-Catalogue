"""Read Codex projects through project/list, retaining older-client support."""
from runtime_paths import codex_dir
from pathlib import Path
import json
from discovery import request
from model import norm


def registered_projects(home, project_id, explicit=None, request_fn=None):
    rpc = request_fn or request
    projects, cursors, identifiers = [], set(), set()
    params = {'limit': 100, 'sortKey': 'position', 'sortDirection': 'asc'}
    try:
        while True:
            page, _ = rpc('project/list', params, explicit=explicit,
                          codex_home=codex_dir(home), experimental=True)
            if not isinstance(page, dict) or not isinstance(page.get('data'), list):
                raise ValueError('Invalid project/list response')
            for raw in page['data']:
                if not isinstance(raw, dict) or not isinstance(raw.get('id'), str) or not isinstance(raw.get('name'), str):
                    raise ValueError('Invalid project')
                if raw['id'] in identifiers or not isinstance(raw.get('roots'), list):
                    raise ValueError('Invalid or duplicate project')
                identifiers.add(raw['id'])
                roots = raw['roots']
                if not roots:
                    continue
                if any(not isinstance(root, dict) or not isinstance(root.get('path'), str)
                       or not Path(root['path']).is_absolute() for root in roots):
                    raise ValueError('Invalid project root')
                folder = Path(roots[0]['path'])
                projects.append({'id': project_id(str(folder)), 'name': raw['name'] or folder.name,
                    'path': str(folder), 'codex_id': raw['id'], 'source': 'codex',
                    'available': folder.is_dir(), 'additional_folders': [r['path'] for r in roots[1:]]})
            cursor = page.get('nextCursor')
            if cursor is None:
                return merge_projects([], projects), None
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise ValueError('Invalid project cursor')
            cursors.add(cursor)
            params = {**params, 'cursor': cursor}
    except RuntimeError as error:
        message = str(error).lower()
        unsupported = '-32601' in message or ('unknown variant' in message and 'project/list' in message)
        if unsupported and not cursors:
            return legacy_projects(home, project_id)
    except (OSError, TimeoutError, ValueError, TypeError, KeyError):
        pass
    # A timeout, invalid response or incomplete page must not silently revive
    # the stale desktop file. collect() retains the last successful snapshot.
    return [], 'Список проектов Codex сейчас недоступен. Показан последний подтверждённый список.'


def legacy_projects(home, project_id):
    path = codex_dir(home)/'.codex-global-state.json'
    try:
        state = json.loads(path.read_text('utf-8-sig'))
    except (OSError, ValueError):
        return [], 'Список проектов Codex сейчас недоступен. Показан последний подтверждённый список.'
    values = state.get('local-projects')
    if not isinstance(values, dict):
        return [], 'Формат списка проектов Codex изменился.'
    order = state.get('project-order', [])
    result = []
    for key in list(dict.fromkeys([*order, *values])):
        raw = values.get(key, {})
        roots = raw.get('rootPaths', [])
        if not roots or not isinstance(roots[0], str):
            continue
        folder = Path(roots[0])
        if not folder.is_absolute():
            continue
        result.append({'id': project_id(str(folder)), 'name': raw.get('name') or folder.name,
            'path': str(folder), 'codex_id': key, 'source': 'codex',
            'available': folder.is_dir(), 'additional_folders': [r for r in roots[1:] if isinstance(r, str)]})
    return result, None

def merge_projects(existing, registry):
    # Only the native registry establishes project membership, names and order.
    grouped = {}
    for row in registry:
        key = norm(row['path'])
        item = grouped.setdefault(key, {**row, 'registrations': [], 'additional_folders': []})
        registrations = row.get('registrations') or [{'id': row.get('codex_id'), 'name': row['name']}]
        for registration in registrations:
            if registration not in item['registrations']:
                item['registrations'].append(registration)
        for directory in row.get('additional_folders', []):
            if directory not in item['additional_folders']:
                item['additional_folders'].append(directory)
    return list(grouped.values())
