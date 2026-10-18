import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import publication_diagnostic_094 as diagnostic


def job():
    return {'id': 1234, 'run_id': diagnostic.RUN, 'run_attempt': 1, 'head_sha': diagnostic.COMMIT,
            'name': 'publish-source', 'status': 'completed', 'conclusion': 'failure',
            'steps': [{'number': 3, 'name': 'Publish checked source preview without replacing assets',
                       'conclusion': 'failure'}]}


def test_sanitized_command_failure_is_decoded_without_arbitrary_category_or_secret():
    value = diagnostic.log_categories('2026-10-18T09:11:12.123Z scripts.release_diagnostics.CommandFailure: '
        'Release command failed: gh_release_upload; categories=http_404,not_found,secret_value\n'
        'Authorization: Bearer secret-value\nValueError: Created draft is not readable; private body')
    assert value['operations'] == ['gh_release_upload']
    assert value['exception_classes'] == ['CommandFailure', 'ValueError']
    assert value['categories'] == ['draft_unreadable', 'http_404', 'not_found']
    assert 'secret' not in json.dumps(value) and 'private' not in json.dumps(value)


def test_missing_stdlib_dependency_has_finite_diagnosis():
    result = diagnostic.log_categories("ModuleNotFoundError: No module named 'tomllib'\nSECRET")
    assert result['categories'] == ['module_tomllib_missing']
    assert result['exception_classes'] == ['ModuleNotFoundError']


@pytest.mark.parametrize('field,value', [('run_id', 123), ('head_sha', 'f' * 40), ('run_attempt', 2),
                                        ('conclusion', 'success'), ('name', 'windows')])
def test_log_cannot_read_another_job_or_nonfailure(monkeypatch, field, value):
    monkeypatch.setattr(diagnostic.subprocess, 'run', lambda *args, **kwargs: pytest.fail('No request authorized'))
    selected = job()
    selected[field] = value
    assert diagnostic.job_log(selected)['available'] is False


def test_log_404_reports_only_finite_transport_status(monkeypatch):
    def run(args, **kwargs):
        assert args == ['gh', 'api', '--method', 'GET', f'repos/{diagnostic.REPO}/actions/jobs/1234/logs']
        assert kwargs['timeout'] == 30
        kwargs['stderr'].write(b'HTTP 404 Not Found SECRET')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(diagnostic.subprocess, 'run', run)
    result = diagnostic.job_log(job())
    assert result['available'] is False
    assert result['transport']['categories'] == ['http_404', 'not_found']
    assert 'SECRET' not in json.dumps(result)


def test_snapshot_reports_exact_artifacts_and_authenticated_draft_without_private_fields(monkeypatch):
    run = {'id': diagnostic.RUN, 'run_attempt': 1, 'head_sha': diagnostic.COMMIT, 'head_branch': diagnostic.TAG,
           'path': '.github/workflows/desktop.yml', 'event': 'push', 'head_repository': {'full_name': diagnostic.REPO},
           'status': 'completed', 'conclusion': 'failure'}
    artifacts = [{'id': 91 + index, 'name': name, 'size_in_bytes': 100 + index, 'digest': 'sha256:' + 'a' * 64,
                  'expired': False, 'workflow_run': {'id': diagnostic.RUN, 'head_sha': diagnostic.COMMIT, 'head_branch': diagnostic.TAG}}
                 for index, name in enumerate(sorted(diagnostic.ARTIFACTS))]
    release = {'id': 321, 'tag_name': diagnostic.TAG, 'draft': True, 'prerelease': True,
               'body': 'PRIVATE description', 'author': {'login': 'PRIVATE'}, 'assets': []}
    responses = {diagnostic.ENDPOINTS[0]: run, diagnostic.ENDPOINTS[1]: {'total_count': 1, 'jobs': [job()]},
                 diagnostic.ENDPOINTS[2]: {'total_count': 2, 'artifacts': artifacts}, diagnostic.ENDPOINTS[3]: [release],
                 f'repos/{diagnostic.REPO}/releases/321/assets?per_page=100': [
                     {'id': 99, 'name': 'Felinema-0.9.4-source.zip', 'size': 500, 'digest': 'sha256:' + 'b' * 64, 'state': 'uploaded'},
                     {'id': 100, 'name': 'PRIVATE_NAME', 'size': 20, 'state': 'uploaded'}]}
    calls = []
    def api(endpoint, *, allowed):
        assert endpoint in allowed
        calls.append(endpoint)
        return responses[endpoint]
    monkeypatch.setattr(diagnostic, 'api', api)
    monkeypatch.setattr(diagnostic, 'job_log', lambda item: {'available': False, 'reason': 'logs_unavailable'})
    result = diagnostic.snapshot()
    assert result['available'] and result['publication_job']['steps'][0]['stage'] == 'publish'
    assert {item['name'] for item in result['artifacts']} == diagnostic.ARTIFACTS
    assert all(item['sha256'] == 'a' * 64 for item in result['artifacts'])
    assert result['release']['draft'] and result['release']['prerelease']
    assert result['release']['other_asset_count'] == 1
    assert result['release']['assets'][0]['sha256'] == 'b' * 64
    assert 'PRIVATE' not in json.dumps(result)
    assert len(calls) == 5


def test_transport_failure_still_returns_receiptable_finite_error(monkeypatch):
    def unavailable(*args, **kwargs):
        raise diagnostic.CommandFailure(('gh', 'api'), b'HTTP 403 Forbidden SECRET', 1)
    monkeypatch.setattr(diagnostic, 'api', unavailable)
    result = diagnostic.snapshot()
    assert not result['available'] and result['error']['categories'] == ['forbidden', 'http_403']
    assert 'SECRET' not in json.dumps(result)


def test_static_transports_have_only_explicit_get_and_no_release_cli():
    for module in ('publication_diagnostic_094.py', 'candidate_status_094.py'):
        tree = ast.parse((Path(diagnostic.ROOT) / 'scripts' / module).read_text())
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and isinstance(node.func.value, ast.Name) and node.func.value.id == 'subprocess']
        assert len(calls) == 1 and calls[0].func.attr == 'run'
        assert [item.value for item in calls[0].args[0].elts[:4]] == ['gh', 'api', '--method', 'GET']
