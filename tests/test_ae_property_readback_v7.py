"""Adversarial generated JSX readback checks; this fixture is not Adobe."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from test_ae_vignette_v7 import vignette_spec
from test_ae_span_recipes_v7 import execute_jsx
from test_editor import media


def test_status_records_host_inventory_and_exact_applied_numeric_values(media):
    root,_,_=media;spec=vignette_spec(media)
    trace,status=execute_jsx(root,spec)
    assert status['ok'] and not trace['adobe_executed']
    report=status['runtime_properties']
    assert report['schema']=='felinema-ae-property-readback-v1' and not report['inventory_truncated']
    assert {row['match_name'] for row in report['installed_effects']}==set(spec['required_effects'])
    assert all(row['version']=='0 fixture' and row['category']=='Contract fixture' for row in report['installed_effects'])
    assert all('\t\x01' in row['display_name'] for row in report['installed_effects'])
    assert report['applied_effects'] and len(report['applied_masks'])==1
    for effect in report['applied_effects']:
        assert effect['layer'] in {layer['name'] for layer in spec['layers']}
        assert {row['match_name'] for row in effect['properties']}=={row['match_name'] for row in effect['parameters']}
        for value in effect['parameters']:assert value['actual']==value['requested']
        assert all(row['value_type']=='OneD' and row['minimum']==0 and row['maximum']==10000 for row in effect['properties'])
    mask=report['applied_masks'][0]
    assert mask['shape']['vertices']==spec['vignette']['vertices']
    assert mask['shape']['in_tangents']==spec['vignette']['in_tangents']
    assert mask['shape']['out_tangents']==spec['vignette']['out_tangents'] and mask['shape']['closed']
    assert {row['match_name'] for row in mask['parameters']}=={'ADBE Opacity','ADBE Mask Feather','ADBE Mask Opacity','ADBE Mask Offset'}
    assert all(row['actual']==row['requested'] for row in mask['parameters'])
    destination=os.environ.get('FELINEMA_AE_READBACK_EVIDENCE')
    if destination:
        folder=Path(destination);folder.mkdir(parents=True,exist_ok=True)
        (folder/'fixture-prepared-status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        (folder/'verification.json').write_text(json.dumps({'adobe_executed':False,'aep_created':False,'scope':'synthetic host property fixture; not actual Adobe inventory',
            'effects_checked':len(report['applied_effects']),'masks_checked':len(report['applied_masks']),'external_calls':0},indent=2)+'\n')


@pytest.mark.parametrize('options,reason',[
    ({'coerceProperty':'ADBE Gaussian Blur 2-0001'},'property readback differs'),
    ({'coerceProperty':'ADBE Glo2-0004'},'property readback differs'),
    ({'coerceProperty':'ADBE Mask Feather'},'property readback differs'),
    ({'coerceProperty':'ADBE Opacity'},'property readback differs'),
    ({'coerceProperty':'ADBE Glo2-0004','nonfiniteReadback':True},'property readback differs'),
    ({'wrongPropertyName':'ADBE Glo2-0003'},'Property matchName differs'),
    ({'wrongEffectName':'ADBE Glo2'},'Effect matchName differs'),
    ({'coerceShape':True},'mask shape readback differs'),
])
def test_coerced_or_misdirected_controls_fail_before_aep_save_and_keep_json_diagnostic(media,options,reason):
    root,_,_=media;spec=vignette_spec(media)
    trace,status=execute_jsx(root,spec,**options)
    assert not status['ok'] and reason in status['message'] and not trace['saved']
    assert status['runtime_properties']['installed_effects']
    if options.get('nonfiniteReadback'):
        assert any(parameter['actual']=='NaN' for effect in status['runtime_properties']['applied_effects'] for parameter in effect['parameters'])


def test_property_inventory_is_bounded_and_does_not_claim_complete_when_truncated(media):
    root,_,_=media;spec=vignette_spec(media)
    trace,status=execute_jsx(root,spec,inventoryRows=2048)
    assert status['ok'] and trace['saved']
    report=status['runtime_properties']
    assert report['inventory_truncated']
    assert sum(len(effect['properties']) for effect in report['applied_effects'])==1024
    assert all(row['actual']==row['requested'] for effect in report['applied_effects'] for row in effect['parameters'])


def test_prepare_success_without_expected_readback_protocol_cannot_start_aerender(media,monkeypatch):
    from studio.after_effects import render_source_configured, RendererSettings
    from studio.models import ProjectConfig
    from studio.timeline import build_timeline
    root,assets,ctx=media;commands=[]
    settings=RendererSettings(afterfx='controlled-AfterFX',aerender='controlled-aerender')
    output=root/'missing-readback'
    def run(command,**kwargs):
        commands.append(command)
        if command[0]==settings.afterfx:
            spec=json.loads((output/'after-effects/source-spec.json').read_text())
            Path(spec['prepared']).write_bytes(b'synthetic protocol fixture, not an Adobe project')
            Path(spec['status']).write_text(json.dumps({'ok':True,'ae_version':'24.0 fixture'}))
        return subprocess.CompletedProcess(command,0,stdout=b'',stderr=b'')
    monkeypatch.setattr(ctx,'run',run)
    timeline=build_timeline(ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':1}]),ctx.asset)
    with pytest.raises(ValueError,match='проверку свойств'):
        render_source_configured(settings,assets['video']['path'],timeline,output,ctx)
    assert not any(command[0]==settings.aerender for command in commands)
