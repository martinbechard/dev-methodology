# Copyright (c) 2026 Martin.Bechard@DevConsult.ca
# Responsibility: Validate candidate-bound UI screenshots and preserve their item links.
"""Shared UI screenshot gate. Run with --help for the delivery check."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import subprocess
from urllib.parse import urlsplit
import zlib

MAX_IMAGE = 20_000_000
MAX_JSON = 1_000_000
CONTRACT = 'UI Screenshot Contract'
EVIDENCE = 'UI Screenshot Evidence'
DASHBOARD_CAPTURE_VIEWPORTS = {'desktop': {'width': 1440, 'height': 1000}}
LINK = re.compile(r'\[([^\]\n]+)\]\(([^)\s]+)\)')
MUTABLE_SECTIONS = {EVIDENCE, 'Execution History', 'Activity Update', 'Delivery Acceptance',
                    'Delivery Action Receipt', 'LangGraph Execution Evidence', 'Delivery Handoff',
                    'Verification Results', 'Implementation Progress'}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sections(text: str) -> list[tuple[str, str]]:
    parts = re.split(r'^## ([^\n]+)\n', text, flags=re.M)
    return [('', parts[0])] + list(zip(parts[1::2], parts[2::2]))


def section(text: str, title: str) -> str | None:
    matches = [body for name, body in sections(text) if name == title]
    if len(matches) > 1:
        raise ValueError(f'Duplicate {title} section')
    return matches[0] if matches else None


def object_json(raw: str) -> dict:
    def pairs(entries):
        result = {}
        for key, value in entries:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    value = json.loads(raw, object_pairs_hook=pairs)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value


def requirements_digest(text: str) -> str:
    """Bind the human requirements used by the independent contract reviewer."""
    required = ('Summary', 'Source Evidence', 'Requirements', 'Acceptance Criteria', 'Verification')
    values = {name: section(text, name) for name in required}
    if not all(isinstance(value, str) and value.strip() for value in values.values()):
        raise ValueError('Accepted requirement sections are missing')
    return digest(json.dumps({key: value.strip() for key, value in values.items()},
                             sort_keys=True, separators=(',', ':')).encode())


def contract(text: str, item_id: str) -> dict | None:
    body = section(text, CONTRACT)
    if body is None:
        return None
    match = re.fullmatch(r'\s*```json\n(.*?)\n```\s*', body, re.S)
    if not match:
        raise ValueError('Screenshot contract must contain one JSON object')
    value = object_json(match[1])
    if value.get('schema_version') != 1 or value.get('item_id') != item_id:
        raise ValueError('Screenshot contract identity mismatch')
    required = value.get('cases')
    if not isinstance(required, list) or not required:
        raise ValueError('Screenshot contract has no acceptance cases')
    seen = set()
    for case in required:
        if not isinstance(case, dict) or not all(isinstance(case.get(k), str) and case[k].strip()
                                               for k in ('id', 'scenario')):
            raise ValueError('Each acceptance case needs an ID and scenario')
        if case['id'] in seen:
            raise ValueError('Duplicate acceptance case')
        seen.add(case['id'])
    viewports = value.get('viewports')
    if (not isinstance(viewports, dict) or not viewports
            or not set(viewports).issubset({'desktop', 'narrow'})):
        raise ValueError('At least one desktop or narrow viewport is required')
    for viewport in viewports.values():
        if (not isinstance(viewport, dict) or set(viewport) != {'width', 'height'}
                or any(type(v) is not int or not 1 <= v <= 10000 for v in viewport.values())):
            raise ValueError('Invalid required viewport')
    if not isinstance(value.get('implementer'), str) or not value['implementer'].strip():
        raise ValueError('Screenshot contract must name the implementer')
    if value.get('requirements_sha256') != requirements_digest(text):
        raise ValueError('Screenshot contract differs from the accepted work-item requirements')
    acceptance = value.get('acceptance', {})
    accepted_contract = {key: entry for key, entry in value.items() if key != 'acceptance'}
    if (not isinstance(acceptance, dict) or acceptance.get('result') != 'accepted'
            or not isinstance(acceptance.get('reviewer'), str) or not acceptance['reviewer'].strip()
            or acceptance['reviewer'] == value['implementer']
            or acceptance.get('case_ids') != [case['id'] for case in required]
            or acceptance.get('contract_sha256') != contract_digest(accepted_contract)):
        raise ValueError('Independent accepted screenshot contract is missing or differs')
    return value


def contract_digest(value: dict) -> str:
    return digest(json.dumps(value, sort_keys=True, separators=(',', ':')).encode())


def relative_path(parent: str, reference: str) -> str:
    if (not isinstance(reference, str) or not reference or '\\' in reference
            or urlsplit(reference).scheme or reference.startswith('/') or '#' in reference or '?' in reference):
        raise ValueError('Evidence links must be relative file paths')
    normalized = os.path.normpath(str(PurePosixPath(parent) / reference))
    if normalized == '..' or normalized.startswith('../'):
        raise ValueError('Evidence link escapes the repository')
    return normalized


def evidence_links(text: str, item_path: str, item_id: str) -> dict[str, str]:
    body = section(text, EVIDENCE)
    if body is None:
        raise ValueError('Required screenshots are missing')
    links = {}
    root = f'backlog/evidence/{item_id}/'
    for label, reference in LINK.findall(body):
        target = relative_path(str(PurePosixPath(item_path).parent), reference)
        if not target.startswith(root):
            raise ValueError('Screenshot link is outside the item evidence folder')
        if label in links:
            raise ValueError('Duplicate screenshot link label')
        links[label] = target
    if 'Screenshot manifest' not in links:
        raise ValueError('Screenshot manifest link is missing')
    return links


def rebase_links(text: str, source: str, target: str, item_id: str) -> str:
    """Rebase only stable evidence links; keep other record bytes unchanged."""
    if source == target:
        return text
    root = f'backlog/evidence/{item_id}/'
    def replace(match):
        reference = match[2]
        if urlsplit(reference).scheme or reference.startswith('/') or '\\' in reference:
            return match[0]
        resolved = relative_path(str(PurePosixPath(source).parent), reference)
        if not resolved.startswith(root):
            return match[0]
        rebased = os.path.relpath(resolved, str(PurePosixPath(target).parent))
        if relative_path(str(PurePosixPath(target).parent), rebased) != resolved:
            raise ValueError('Evidence link rebase failed')
        return f'[{match[1]}]({rebased})'
    return LINK.sub(replace, text)


def read_file(repository: Path, path: str, limit: int) -> bytes:
    parts = PurePosixPath(path).parts
    if not parts or PurePosixPath(path).is_absolute() or '..' in parts:
        raise ValueError('Evidence file escapes the repository')
    descriptor = os.open(repository, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
        with os.fdopen(fd, 'rb') as stream:
            import stat
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('Evidence must be a regular file')
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Evidence file exceeds its size limit')
        return data
    except OSError as error:
        raise ValueError(f'Evidence file unavailable (missing, symlink or unreadable): {path}') from error
    finally:
        os.close(descriptor)


def png_dimensions(data: bytes) -> tuple[int, int]:
    """Check PNG framing, chunk integrity and dimensions, without executing image content."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('Screenshot is not a PNG')
    offset, dimensions, image_data, ended = 8, None, bytearray(), False
    row_size = 0
    while offset + 12 <= len(data):
        size = struct.unpack('>I', data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        end = offset + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[offset + 4:end]) != struct.unpack('>I', data[end:end + 4])[0]:
            raise ValueError('Screenshot PNG is truncated or corrupt')
        if offset == 8:
            if kind != b'IHDR' or size != 13:
                raise ValueError('Screenshot PNG header is invalid')
            dimensions = struct.unpack('>II', data[offset + 8:offset + 16])
            if any(not 1 <= n <= 20000 for n in dimensions):
                raise ValueError('Screenshot dimensions are invalid')
            depth, color, compression, filtering, interlace = data[offset + 16:offset + 21]
            channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
            if not channels or depth not in {1, 2, 4, 8, 16} or compression or filtering or interlace:
                raise ValueError('Unsupported screenshot PNG encoding')
            row_size = (dimensions[0] * channels * depth + 7) // 8 + 1
            if row_size * dimensions[1] > 100_000_000:
                raise ValueError('Screenshot decoded size exceeds its limit')
        if kind == b'IDAT':
            image_data.extend(data[offset + 8:end])
        offset = end + 4
        if kind == b'IEND':
            ended = size == 0 and offset == len(data)
            break
    if not dimensions or not image_data or not ended:
        raise ValueError('Screenshot PNG is incomplete')
    expected_size = row_size * dimensions[1]
    try:
        decoder = zlib.decompressobj()
        decoded = decoder.decompress(image_data, expected_size + 1)
    except zlib.error as error:
        raise ValueError('Screenshot PNG pixel data is corrupt') from error
    if (len(decoded) != expected_size or not decoder.eof or decoder.unused_data
            or any(decoded[index] > 4 for index in range(0, len(decoded), row_size))):
        raise ValueError('Screenshot PNG pixel data is incomplete or invalid')
    return dimensions


def load_bundle(text: str, item_path: str, item_id: str, read) -> dict:
    """Validate the same bundle for delivery, gallery metadata and bounded image reads."""
    required = contract(text, item_id)
    if required is None:
        return {'state': 'not_required', 'images': []}
    links = evidence_links(text, item_path, item_id)
    manifest_path = links['Screenshot manifest']
    bundle = str(PurePosixPath(manifest_path).parent)
    if PurePosixPath(manifest_path).name != 'manifest.json' or len(PurePosixPath(bundle).parts) != 4:
        raise ValueError('Manifest must be in one stable item run folder')
    manifest = object_json(read(manifest_path, MAX_JSON).decode())
    if (manifest.get('schema_version') != 1 or manifest.get('item_id') != item_id
            or manifest.get('run_id') != PurePosixPath(bundle).name
            or manifest.get('contract_sha256') != contract_digest(required)):
        raise ValueError('Screenshot manifest does not match the accepted contract')
    if not re.fullmatch('[0-9a-f]{40}', str(manifest.get('source_commit', ''))):
        raise ValueError('Exact source commit is required')
    for field in ('data_identity', 'command', 'verifier', 'completed_at'):
        if not isinstance(manifest.get(field), str) or not manifest[field].strip():
            raise ValueError(f'Missing Playwright run {field}')
    if datetime.fromisoformat(manifest['completed_at'].replace('Z', '+00:00')).tzinfo is None:
        raise ValueError('Run completion time must include its timezone')
    preview = urlsplit(manifest.get('preview_url', ''))
    if preview.scheme not in {'http', 'https'} or not preview.netloc:
        raise ValueError('Playwright preview must use HTTP or HTTPS')
    if manifest.get('runner') != 'playwright' or manifest.get('result') != 'passed':
        raise ValueError('Playwright run did not pass')
    visual = manifest.get('visual_acceptance', {})
    if (not isinstance(visual, dict) or visual.get('result') != 'accepted'
            or visual.get('reviewer') != manifest['verifier']
            or visual.get('reviewer') == required['implementer']):
        raise ValueError('Independent visual acceptance is missing')
    images, seen, paths = [], set(), set()
    cases = {case['id']: case for case in required['cases']}
    records = manifest.get('screenshots')
    if not isinstance(records, list) or not records or len(records) > 200:
        raise ValueError('Screenshot coverage is missing or too large')
    for entry in records:
        if not isinstance(entry, dict):
            raise ValueError('Invalid screenshot entry')
        key = (entry.get('case_id'), entry.get('viewport_name'))
        if key in seen or key[0] not in cases or key[1] not in required['viewports']:
            raise ValueError('Duplicate or unknown screenshot case/viewport')
        seen.add(key)
        if (entry.get('viewport') != required['viewports'][key[1]] or entry.get('result') != 'passed'
                or entry.get('scenario') != cases[key[0]]['scenario']
                or not isinstance(entry.get('interactions'), list) or not entry['interactions']
                or not all(isinstance(step, str) and step.strip() for step in entry['interactions'])):
            raise ValueError('Screenshot case, interactions or viewport does not match')
        name = entry.get('path')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.png', name):
            raise ValueError('Screenshot must be a bundle-relative PNG filename')
        path = f'{bundle}/{name}'
        if path in paths:
            raise ValueError('Duplicate screenshot path')
        paths.add(path)
        if path not in links.values():
            raise ValueError('Work item is missing a relative screenshot link')
        data = read(path, MAX_IMAGE)
        width, height = png_dimensions(data)
        if (width, height) != (entry['viewport']['width'], entry['viewport']['height']):
            raise ValueError('Screenshot dimensions do not match the required viewport')
        if (entry.get('media_type') != 'image/png' or entry.get('width') != width or entry.get('height') != height
                or entry.get('sha256') != digest(data)):
            raise ValueError('Screenshot dimensions, type or digest mismatch')
        images.append({**entry, 'repository_path': path})
    if seen != {(case, viewport) for case in cases for viewport in required['viewports']}:
        raise ValueError('Required acceptance case/viewport screenshots are missing')
    artifacts = []
    for artifact in manifest.get('artifacts', []):
        if not isinstance(artifact, dict) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.(json|log|txt)', str(artifact.get('path', ''))):
            raise ValueError('Invalid supporting artifact path')
        artifact_path = f"{bundle}/{artifact['path']}"
        if artifact_path == manifest_path or artifact_path in artifacts:
            raise ValueError('Duplicate supporting artifact')
        if digest(read(artifact_path, MAX_JSON)) != artifact.get('sha256'):
            raise ValueError('Supporting artifact digest mismatch')
        artifacts.append(artifact_path)
    return {'state': 'available', 'images': images, 'manifest': manifest,
            'manifest_path': manifest_path, 'artifacts': artifacts}


def git(repository: Path, *args: str) -> bytes:
    result = subprocess.run(['git', '-C', str(repository), *args], capture_output=True, check=False)
    if result.returncode:
        raise ValueError('Git evidence cannot be resolved: ' + result.stderr.decode(errors='replace').strip())
    return result.stdout


def committed_reader(repository: Path, commit: str):
    def read(path, limit):
        mode = git(repository, 'ls-tree', commit, '--', path).decode().split(' ', 1)[0]
        if mode != '100644':
            raise ValueError('Evidence must be a regular committed file')
        if int(git(repository, 'cat-file', '-s', f'{commit}:{path}')) > limit:
            raise ValueError('Committed evidence exceeds its size limit')
        return git(repository, 'show', f'{commit}:{path}')
    return read


def item_at(repository: Path, commit: str, item_id: str) -> str:
    paths = [p for p in git(repository, 'ls-tree', '-r', '--name-only', commit, '--', 'backlog').decode().splitlines()
             if PurePosixPath(p).name == item_id + '.md' and not p.startswith('backlog/evidence/')]
    if len(paths) != 1:
        raise ValueError('Candidate must contain exactly one work item')
    return paths[0]


def immutable_record(text: str, path: str, item_id: str) -> str:
    text = rebase_links(text, path, f'backlog/feature-backlog/{item_id}.md', item_id)
    parts = []
    for title, body in sections(text):
        if title in MUTABLE_SECTIONS:
            continue
        if not title:
            body = re.sub(r'^(Status|Owner):[^\n]*\n', '', body, flags=re.M)
        parts.append(title + '\n' + body.strip())
    return '\n'.join(parts)


def validate_delivery(repository: Path, item_id: str, evidence_commit: str, candidate_commit: str | None = None) -> dict:
    """Read pinned Git objects, never mutable files, before an integration decision."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', item_id):
        raise ValueError('Invalid item ID')
    if not re.fullmatch('[0-9a-f]{40}', evidence_commit):
        raise ValueError('Evidence commit must be a full commit ID')
    candidate_commit = candidate_commit or git(repository, 'rev-parse', 'HEAD').decode().strip()
    if candidate_commit != evidence_commit:
        raise ValueError('Consumed candidate differs from the accepted evidence commit; reverify the candidate')
    read = committed_reader(repository, evidence_commit)
    path = item_at(repository, evidence_commit, item_id)
    text = read(path, MAX_JSON).decode()
    bundle = load_bundle(text, path, item_id, read)
    if bundle['state'] == 'not_required':
        raise ValueError('UI screenshot requirement contract is missing')
    source = bundle['manifest']['source_commit']
    git(repository, 'merge-base', '--is-ancestor', source, evidence_commit)
    source_path = item_at(repository, source, item_id)
    source_text = committed_reader(repository, source)(source_path, MAX_JSON).decode()
    if immutable_record(source_text, source_path, item_id) != immutable_record(text, path, item_id):
        raise ValueError('Accepted requirements changed after the screenshot source commit')
    allowed = {path, source_path, bundle['manifest_path'], *bundle['artifacts'],
               *[entry['repository_path'] for entry in bundle['images']]}
    changed = set(git(repository, 'diff', '--no-renames', '--name-only', source, evidence_commit).decode().splitlines())
    if changed - allowed:
        raise ValueError('Product or unrelated files changed after screenshot capture: ' + ', '.join(sorted(changed - allowed))
                         + '. If this is an integration result, validate the original pinned handoff instead; '
                         'then separately verify retained evidence and affected integrated/deployed behavior. '
                         'An original-handoff PASS does not accept changed product behavior.')
    return {'result': 'PASS', 'item_id': item_id, 'source_commit': source,
            'evidence_commit': evidence_commit, 'manifest': bundle['manifest_path'],
            'screenshots': len(bundle['images']), 'verifier': bundle['manifest']['verifier']}


def gallery(repository: Path, item: dict) -> dict:
    try:
        path = item['path']
        text = read_file(repository, path, MAX_JSON).decode()
        return load_bundle(text, path, item['item_id'], lambda name, limit: read_file(repository, name, limit))
    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as error:
        return {'state': 'unavailable', 'reason': str(error), 'images': []}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, default=Path.cwd())
    parser.add_argument('--item', required=True)
    parser.add_argument('--evidence-commit', required=True)
    parser.add_argument('--candidate-commit', required=True,
                        help='Full original handoff candidate pinned by the delivery consumer, not a later integration result')
    args = parser.parse_args()
    try:
        result = validate_delivery(args.repository.resolve(), args.item, args.evidence_commit, args.candidate_commit)
    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as error:
        print(json.dumps({'result': 'FAIL', 'reason': str(error)}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
