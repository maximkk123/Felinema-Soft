"""Portable cache storage must preserve old response proofs and paid identities."""
import json
import os
from pathlib import Path, PureWindowsPath

import pytest

from autotube import novelty_review as module
from autotube.novelty_catalog import connect, plan, sha, script_hash, NoveltyIncomplete
from studio.runtime import atomic_json
from test_novelty_catalog_v7 import reservation
from test_novelty_review_v7 import invoke_fixture, review


SCRIPT = 'Complete candidate narration, including its last ending.'
PROFILE = {'provider': 'local_model', 'model': 'synthetic'}


def legacy_fixture(directory, *, duplicate=False, complete=True):
    with connect(directory) as db:
        reservation(db, 'prior')
    catalog = plan(directory, 'candidate', source=SCRIPT)
    binding = {'version': 2, 'group_id': catalog['group_id'], 'episode_id': 'candidate',
               'channel_id': 'new-channel', 'source_sha256': script_hash(SCRIPT), 'profile': PROFILE}
    owner = sha({'episode': 'candidate', 'channel': 'new-channel'})
    identity = sha(binding)
    legacy = directory / 'autotube' / 'novelty-reviews' / owner / identity
    if os.name == 'nt':
        legacy = Path(module._extended_windows_name(str(legacy)))
    prompt = module._canonical_prompt(SCRIPT, 'New plot')
    canonical = invoke_fixture([])(prompt, 'unused')
    page = catalog['pages'][0]
    batch_prompt = module._batch_prompt(script_hash(SCRIPT), canonical['canonical'], page)
    rows = [('canonical', prompt, canonical),
            ('batch-' + page['batch_sha256'], batch_prompt,
             invoke_fixture([], duplicate='prior' if duplicate else None)(batch_prompt, 'unused'))]
    receipts = []
    for phase, prompt, output in rows:
        expected = sha({'binding': binding, 'phase': phase, 'prompt': prompt})
        value = {'input_sha256': expected, 'output': output, 'output_sha256': sha(output)}
        path = legacy / (phase + '-' + expected + '.json')
        if phase == 'canonical' or complete:
            atomic_json(path, value)
        receipts.append({'phase': phase, 'expected': expected, 'value': value, 'path': path})
    atomic_json(legacy / 'plan.json', {'binding': binding, 'identity': identity, 'legacy': True})
    atomic_json(legacy / 'decision.json', {'legacy_uncommitted_evidence': True})
    return owner, identity, legacy, receipts


def quote(directory):
    return module.pending_requests(directory, 'candidate', 'new-channel', 'New plot', SCRIPT, PROFILE)


def no_request(*_):
    pytest.fail('Existing response evidence must never cause a repeated model request')


def test_legacy_resume_and_read_only_quote_keep_proofs_and_short_windows_paths(tmp_path):
    _, identity, legacy, receipts = legacy_fixture(tmp_path)
    before = {path.name: path.read_bytes() for path in legacy.iterdir()}
    destination = module._response_root(tmp_path, identity)
    assert quote(tmp_path) == 0
    assert not destination.exists(), 'A quote must not migrate or rewrite cache files'
    result = review(tmp_path, no_request)
    assert result['status'] == 'accepted' and result['comparison_count'] == 1
    assert result['proof_directory'] == destination.relative_to(tmp_path).as_posix()
    assert destination.name == identity and len(identity) == 64
    for proof, original in zip(result['proofs'], receipts):
        path = destination / proof['file']
        assert proof['phase'] == original['phase']
        assert proof['input_sha256'] == original['expected']
        assert json.loads(path.read_text()) == original['value']
        assert len(path.stem.rsplit('-', 1)[1]) == 64
        for username in ('Maxim', 'Пользователь с длинным именем'):
            base = PureWindowsPath('C:/Users') / username / 'AppData/Local/Felinema'
            windows = base.joinpath(*path.relative_to(tmp_path).parts)
            temporary = windows.parent / 'tmp12345678.tmp'
            assert len(str(windows)) < 260
            assert len(str(temporary)) < 260
    assert {path.name: path.read_bytes() for path in legacy.iterdir()} == before
    assert json.loads((destination / 'decision.json').read_text()) == result
    assert review(tmp_path, no_request)['cache_hit']


def test_partial_legacy_cache_calls_only_missing_batch_with_original_full_stage(tmp_path):
    owner, identity, _, receipts = legacy_fixture(tmp_path, complete=False)
    assert quote(tmp_path) == 1
    calls = []
    result = review(tmp_path, invoke_fixture(calls))
    missing = receipts[1]
    assert len(calls) == 1
    assert calls[0][0] == 'novelty:' + owner + ':' + identity + ':' + missing['phase'] + ':' + missing['expected']
    destination = module._response_root(tmp_path, identity)
    state = json.loads((destination / 'plan.json').read_text())
    assert state['identity'] == identity
    assert state['binding']['source_sha256'] == script_hash(SCRIPT)
    assert state['pending_stage'] == calls[0][0]
    assert result['proofs'][1]['input_sha256'] == missing['expected']


def test_negative_legacy_review_stays_cached_and_never_buys_a_repair(tmp_path):
    _, _, _, receipts = legacy_fixture(tmp_path, duplicate=True)
    original = receipts[1]['path'].read_bytes()
    for _ in range(2):
        assert quote(tmp_path) == 0
        with pytest.raises(NoveltyIncomplete, match='retelling'):
            review(tmp_path, no_request)
    assert receipts[1]['path'].read_bytes() == original
    assert module.accepted_review(tmp_path, 'candidate', 'new-channel', SCRIPT) is None


@pytest.mark.parametrize('damage', ['invalid-json', 'missing-output', 'wrong-input', 'wrong-output', 'conflict', 'directory'])
def test_bad_legacy_evidence_blocks_even_when_new_cache_is_valid(tmp_path, damage):
    _, identity, legacy, receipts = legacy_fixture(tmp_path)
    root = module._response_root(tmp_path, identity)
    for receipt in receipts:
        atomic_json(module._response_path(root, receipt['phase'], receipt['expected']), receipt['value'])
    receipt = receipts[1]
    damaged = receipt['path']
    if damage == 'invalid-json':
        damaged.write_text('{broken')
    elif damage == 'directory':
        damaged.unlink()
        damaged.mkdir()
    else:
        value = json.loads(damaged.read_text())
        if damage == 'missing-output':
            value['output'] = None
            value['output_sha256'] = sha(None)
        elif damage == 'wrong-input':
            value['input_sha256'] = '0' * 64
        elif damage == 'wrong-output':
            value['output_sha256'] = '0' * 64
        else:
            value['output']['reason'] = 'A different cached response with its own valid hash.'
            value['output_sha256'] = sha(value['output'])
        atomic_json(damaged, value)
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    for action in (lambda: quote(tmp_path), lambda: review(tmp_path, no_request)):
        with pytest.raises(NoveltyIncomplete, match='proof'):
            action()
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before
    assert (legacy / 'plan.json').exists()
    assert module.accepted_review(tmp_path, 'candidate', 'new-channel', SCRIPT) is None


@pytest.mark.parametrize(('source', 'expected'), [
    ('C:\\Users\\Maxim\\long file.json', '\\\\?\\C:\\Users\\Maxim\\long file.json'),
    ('\\\\server\\share\\long file.json', '\\\\?\\UNC\\server\\share\\long file.json'),
    ('\\\\?\\C:\\already\\long file.json', '\\\\?\\C:\\already\\long file.json'),
])
def test_legacy_windows_extended_names_preserve_drive_unc_and_existing_prefix(source, expected):
    assert module._extended_windows_name(source) == expected
