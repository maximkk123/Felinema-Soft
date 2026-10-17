"""Actual SQLite onboarding/promotion and ledger; no external API call."""
import sqlite3

import pytest

from autotube.onboarding_projects import OnboardingProjects
from autotube.service import AutoTubeService
from studio.cloud import BudgetLedger
from studio.providers import ProviderError
from test_brand_generation_v7 import project, transport, response, run


def service(path):
    return AutoTubeService(path, lambda _: pytest.fail('No production job'), lambda: [], lambda _: None)


def reserve(ledger, project, ident, amount, *, stage='setup_branding_image', channel_id=None, month='2026-09', status='downloaded'):
    row, fresh = ledger.reserve(request_hash=ident, job_id='brand-setup:' + project, scene_id=ident,
        stage=stage, provider='openai', model='contract-fixture', endpoint='https://example.invalid/no-request',
        amount_usd=amount, budget_usd=20, channel_id=channel_id)
    assert fresh
    # Set actual occurrence to two historical months. Attribution must leave
    # those persisted dates and the original NULL channel completely intact.
    with ledger.connect() as db:
        db.execute('UPDATE operations SET month=?,created=?,updated=?,status=? WHERE operation_id=?',
                   (month, month+'-15T12:00:00+00:00', month+'-15T12:00:01+00:00', status, row['operation_id']))
    return row['operation_id']


def snapshot(ledger):
    with ledger.connect() as db:
        return [dict(row) for row in db.execute('SELECT * FROM operations ORDER BY operation_id')]


def test_real_promotion_attributes_original_setup_once_preserving_month_and_entire_ledger(tmp_path):
    app = service(tmp_path)
    projects = OnboardingProjects(app)
    project = projects.create({'name': 'Historical setup costs'})
    ident = project['id']
    ledger = BudgetLedger(tmp_path)
    setup = reserve(ledger, ident, 'setup-september', .2)
    reserve(ledger, ident, 'setup-october', .3, month='2026-10')
    reserve(ledger, ident, 'production-not-inherited', .4, stage='image')
    reserve(ledger, ident, 'similarly-named-stage', .5, stage='setupXbranding_image')
    reserve(ledger, ident+'-other', 'different-project', .6)
    reserve(ledger, ident, 'already-owned', .7, channel_id=ident)
    reserve(ledger, ident, 'another-channel', .8, channel_id='main')
    before = snapshot(ledger)
    workspace = {month: ledger.summary(month=month) for month in ('2026-09', '2026-10')}
    assert ledger.summary(month='2026-09', channel_id=ident)['total_accounted_usd'] == .7
    assert ledger.summary(month='2026-10', channel_id=ident)['total_accounted_usd'] == 0
    assert projects.promote(ident, 1)['channel']['id'] == ident
    for _ in range(2):
        projects = OnboardingProjects(service(tmp_path))
        assert projects.promote(ident, 1)['channel']['id'] == ident
        ledger = BudgetLedger(tmp_path)
        september = ledger.summary(month='2026-09', channel_id=ident)
        assert september['total_accounted_usd'] == .9
        assert september['operation_count'] == 2
        assert september['categories']['setup']['total_accounted_usd'] == .9
        assert september['categories']['production']['total_accounted_usd'] == 0
        assert ledger.summary(month='2026-10', channel_id=ident)['total_accounted_usd'] == .3
        assert ledger.summary(month='2026-09', channel_id='main')['total_accounted_usd'] == .8
        assert ledger.summary(job_id='brand-setup:'+ident, channel_id=ident)['total_accounted_usd'] == 1.2
        assert snapshot(ledger) == before
        assert {month: ledger.summary(month=month) for month in workspace} == workspace
    assert next(row for row in snapshot(ledger) if row['operation_id']==setup)['channel_id'] is None


def test_promotion_preserves_unknown_operations_and_does_not_count_batch_hold_as_paid_operation(tmp_path):
    projects = OnboardingProjects(service(tmp_path))
    project = projects.create()
    ident = project['id']; ledger = BudgetLedger(tmp_path)
    hold, _ = ledger.reserve_batch(request_hash='setup-hold', job_id='brand-setup:'+ident,
        amount_usd=.5, budget_usd=1, stage='setup_branding_hold')
    child, _ = ledger.reserve(request_hash='setup-unknown', job_id='brand-setup:'+ident,
        scene_id='first', stage='setup_branding_image', provider='openai', model='fixture', endpoint='local',
        amount_usd=.2, budget_usd=1, batch_credit_hash='setup-hold')
    ledger.update(child['operation_id'], status='outcome_unknown')
    workspace = ledger.summary()
    before = snapshot(ledger)
    projects.promote(ident, 1)
    attributed = BudgetLedger(tmp_path).summary(channel_id=ident)
    for key in ('total_accounted_usd', 'batch_reserved_usd', 'batch_hold_count', 'operation_count', 'unknown_operations', 'categories'):
        assert attributed[key] == workspace[key]
    assert attributed['total_accounted_usd'] == .5
    assert attributed['batch_reserved_usd'] == .3
    assert attributed['operation_count'] == attributed['batch_hold_count'] == 1
    assert attributed['unknown_operations'] == [child['operation_id']]
    assert snapshot(ledger) == before


def test_generated_brand_assets_follow_real_promotion_without_reposting_or_rewriting(project, monkeypatch):
    app, projects, row, request = project
    calls = []
    transport(monkeypatch, lambda req: (calls.append(req), response(len(calls)))[1])
    generated = run(project)
    assert generated['status'] == 'completed' and len(calls) == 3
    ledger = BudgetLedger(app.data_dir)
    before = snapshot(ledger)
    workspace = ledger.summary()
    assert ledger.summary(channel_id=row['id'])['total_accounted_usd'] == 0
    projects.promote(row['id'], row['revision'])
    attributed = BudgetLedger(app.data_dir).summary(channel_id=row['id'])
    assert attributed['total_accounted_usd'] == .3
    assert attributed['categories']['setup']['operation_count'] == 3
    assert attributed['categories']['setup']['batch_hold_count'] == 1
    from autotube.story import demo_config
    from studio.budget import calculate_budget
    forecast = calculate_budget({'month': workspace['month'], 'channels': [{
        'channel_id': row['id'], 'formats': [{'format': 'story', 'config': demo_config().model_dump(),
        'schedule': {'videos_per_day': 0}, 'production_minutes_per_video': 0,
        'power_watts': 0, 'electricity_usd_per_kwh': 0}]}]}, data_dir=app.data_dir)
    assert forecast['channels'][0]['actual']['categories']['setup']['total_accounted_usd'] == .3
    assert forecast['channels'][0]['reconciliation']['actual']['total_accounted_usd'] == .3
    assert forecast['reconciliation']['end_of_month_accounted_api_usd'] == .3
    monkeypatch.delenv('OPENAI_API_KEY')
    assert run(project) == generated and len(calls) == 3
    assert snapshot(ledger) == before
    assert ledger.summary() == workspace


def test_missing_onboarding_database_or_legacy_table_does_not_create_or_modify_it(tmp_path):
    ledger = BudgetLedger(tmp_path)
    database = tmp_path / 'autotube/state.sqlite3'
    assert ledger.summary(channel_id='main')['total_accounted_usd'] == 0
    assert not database.exists()
    database.parent.mkdir()
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE legacy_settings (name TEXT)')
    original = database.read_bytes()
    assert ledger.summary(channel_id='main')['total_accounted_usd'] == 0
    assert database.read_bytes() == original


@pytest.mark.parametrize('damage', ['sqlite', 'schema', 'invalid_link'])
def test_corrupt_onboarding_attribution_fails_explicitly_instead_of_returning_lower_cost(tmp_path, damage):
    ledger = BudgetLedger(tmp_path)
    database = tmp_path / 'autotube/state.sqlite3'; database.parent.mkdir()
    ident = 'brand-' + 'a'*24
    reserve(ledger, ident, 'setup', .2)
    if damage == 'sqlite':
        database.write_bytes(b'Not a SQLite database')
    else:
        with sqlite3.connect(database) as db:
            if damage == 'schema':
                db.execute('CREATE TABLE onboarding_projects(id TEXT)')
            else:
                db.execute('CREATE TABLE onboarding_projects(id TEXT, channel_id TEXT)')
                db.execute('INSERT INTO onboarding_projects VALUES (?,?)', ('brand-'+'b'*24, ident))
    with pytest.raises(ProviderError, match='атрибуц'):
        ledger.summary(month='2026-09', channel_id=ident)
    # Workspace spending remains visible without depending on project state.
    assert ledger.summary(month='2026-09')['total_accounted_usd'] == .2
