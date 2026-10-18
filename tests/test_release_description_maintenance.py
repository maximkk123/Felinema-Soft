import copy
import json
from types import SimpleNamespace

import pytest

from scripts import release_description_maintenance as maintenance
from scripts.release_diagnostics import CommandFailure


BODY = '# Felinema 0.9.3\n\nСкачать установщик Windows.\n'
DESCRIPTION = 'Felinema — настольная видеостудия.'
PLAN = {'docs_commit': 'a' * 40, 'body_sha256': maintenance.sha(BODY), 'description': DESCRIPTION}


def release_api(monkeypatch, *, changed=None, about_denied=False, ignore_body_patch=False):
    state = {'body': 'Previous description', 'description': 'Previous About', 'patches': []}
    def api(endpoint, payload=None):
        if payload is not None:
            state['patches'].append((endpoint, payload))
            if 'body' in payload:
                assert endpoint == f'repos/{maintenance.REPO}/releases/{maintenance.RELEASE_ID}'
                if not ignore_body_patch: state['body'] = payload['body']
            else:
                assert endpoint == f'repos/{maintenance.REPO}' and set(payload) == {'description'}
                if about_denied:
                    raise CommandFailure(['gh', 'api'], 'Resource not accessible by integration (HTTP 403) SECRET', 1)
                state['description'] = payload['description']
            return {}
        if '/git/ref/' in endpoint:
            return {'ref': 'refs/tags/v0.9.3', 'object': {'type': 'commit',
                    'sha': 'b' * 40 if changed == 'tag' else maintenance.COMMIT}}
        if '/assets?' in endpoint:
            rows = [{'id': value[0], 'name': name, 'size': value[1], 'digest': 'sha256:' + value[2],
                     'state': 'uploaded', 'browser_download_url':
                     f'https://github.com/{maintenance.REPO}/releases/download/v0.9.3/{name}'}
                    for name, value in maintenance.ASSETS.items()]
            if changed == 'digest': rows[0]['digest'] = 'sha256:' + 'b' * 64
            if changed == 'size': rows[0]['size'] += 1
            if changed == 'extra': rows.append(copy.deepcopy(rows[0]))
            if changed == 'url': rows[0]['browser_download_url'] = 'https://other.invalid/file'
            return rows
        if '/releases/' in endpoint:
            return {'id': maintenance.RELEASE_ID, 'tag_name': 'v0.9.3', 'draft': changed == 'draft',
                    'prerelease': True, 'body': state['body'],
                    'html_url': f'https://github.com/{maintenance.REPO}/releases/tag/v0.9.3'}
        assert endpoint == f'repos/{maintenance.REPO}'
        return {'full_name': maintenance.REPO, 'description': state['description']}
    monkeypatch.setattr(maintenance, 'api', api)
    monkeypatch.setattr(maintenance, 'approved_content', lambda plan, root: BODY)
    return state


def test_only_descriptions_change_and_verified_assets_are_preserved(monkeypatch, tmp_path):
    state = release_api(monkeypatch)
    result = maintenance.maintain(PLAN, tmp_path)
    assert result['release_body']['body_sha256'] == maintenance.sha(BODY)
    assert result['assets_unchanged'] and result['asset_count'] == 10
    assert result['repository_description']['status'] == 'verified'
    assert state['patches'] == [
        (f'repos/{maintenance.REPO}/releases/{maintenance.RELEASE_ID}', {'body': BODY}),
        (f'repos/{maintenance.REPO}', {'description': DESCRIPTION})]
    maintenance.maintain(PLAN, tmp_path)
    assert len(state['patches']) == 2  # Readback makes repeated execution idempotent.


@pytest.mark.parametrize('changed', ['tag', 'digest', 'size', 'extra', 'url', 'draft'])
def test_immutable_identity_or_assets_block_all_mutations(monkeypatch, tmp_path, changed):
    state = release_api(monkeypatch, changed=changed)
    with pytest.raises(ValueError):
        maintenance.maintain(PLAN, tmp_path)
    assert state['patches'] == []


def test_about_permission_failure_preserves_successful_release_readback(monkeypatch, tmp_path):
    state = release_api(monkeypatch, about_denied=True)
    result = maintenance.maintain(PLAN, tmp_path)
    assert result['release_body']['status'] == 'verified' and result['assets_unchanged']
    assert result['repository_description']['status'] == 'not_applied'
    assert result['repository_description']['diagnostic']['categories'] == ['http_403', 'integration_permission']
    assert 'SECRET' not in json.dumps(result)
    assert state['body'] == BODY and state['description'] == 'Previous About'


def test_successful_patch_response_requires_actual_body_readback(monkeypatch, tmp_path):
    state = release_api(monkeypatch, ignore_body_patch=True)
    with pytest.raises(ValueError, match='readback differs'):
        maintenance.maintain(PLAN, tmp_path)
    assert len(state['patches']) == 1 and state['description'] == 'Previous About'


@pytest.mark.parametrize('mismatch', [None, 'commit', 'dirty', 'body'])
def test_only_approved_clean_documentation_bytes_are_accepted(monkeypatch, tmp_path, mismatch):
    def git(root, *args):
        assert root == tmp_path
        if args[0] == 'rev-parse': return (('b' if mismatch == 'commit' else 'a') * 40).encode() + b'\n'
        if args[0] == 'status': return b'M docs/releases/v0.9.3.md\n' if mismatch == 'dirty' else b''
        assert args == ('show', 'HEAD:docs/releases/v0.9.3.md')
        return b'Unapproved body' if mismatch == 'body' else BODY.encode('utf-8')
    monkeypatch.setattr(maintenance, 'git', git)
    if mismatch:
        with pytest.raises(ValueError): maintenance.approved_content(PLAN, tmp_path)
    else:
        assert maintenance.approved_content(PLAN, tmp_path) == BODY


@pytest.mark.parametrize('endpoint,payload', [
    ('repos/other/repository', {'description': 'text'}),
    (f'repos/{maintenance.REPO}/releases/assets/652611263', {'body': 'text'}),
    (f'repos/{maintenance.REPO}/releases/{maintenance.RELEASE_ID}', {'draft': True}),
])
def test_mutation_transport_rejects_unapproved_endpoint_or_fields(monkeypatch, endpoint, payload):
    monkeypatch.setattr(maintenance.subprocess, 'run', lambda *a, **kw: pytest.fail('No external mutation'))
    with pytest.raises(ValueError): maintenance.api(endpoint, payload)


def test_patch_uses_structured_utf8_stdin_and_preserves_newlines(monkeypatch):
    def run(command, **kwargs):
        assert command == ['gh', 'api', f'repos/{maintenance.REPO}/releases/{maintenance.RELEASE_ID}',
                           '--method', 'PATCH', '--input', '-']
        assert json.loads(kwargs['input']) == {'body': BODY}
        assert kwargs['timeout'] == 30
        return SimpleNamespace(returncode=0, stdout=b'{}')
    monkeypatch.setattr(maintenance.subprocess, 'run', run)
    assert maintenance.api(f'repos/{maintenance.REPO}/releases/{maintenance.RELEASE_ID}', {'body': BODY}) == {}
