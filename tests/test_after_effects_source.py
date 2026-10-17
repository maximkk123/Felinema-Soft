"""Source compositor contracts; these are not Adobe execution/visual tests."""
import json
import shutil
import subprocess

import pytest

from studio.after_effects import (build_source_spec,build_source_jsx,diagnose,
                                  preflight_configured,validate_source_config)
from studio.models import ProjectConfig
from studio.timeline import build_timeline,output_to_source
from test_editor import media


def spec_for(config,ctx,root):
    timeline=build_timeline(config,ctx.asset)
    return build_source_spec(timeline.model_dump(),ctx,audio_path=root/'audio.wav',
                             prepared_path=root/'result.aep',status_path=root/'status.json'),timeline


def test_source_layers_reference_originals_and_preserve_exact_time_mapping(media):
    root,assets,ctx=media
    config=ProjectConfig(mode='edits',format='9:16',resolution=1080,fps=24,source_volume=0,
                         clips=[{'asset_id':'video','start':.1,'end':.9,'crop':{'x':.1,'y':.1,'w':.8,'h':.8},
                                 'speed_curve':[{'at':0,'speed':.5},{'at':.4,'speed':2},{'at':1,'speed':1}]},
                                {'asset_id':'video','start':1.1,'end':1.9}],
                         transition='fade',transition_duration=.1,effects={'zoom':.12,'shake':.2,'blur':2,'glow':.3})
    spec,timeline=spec_for(config,ctx,root)
    assert len(spec['sources'])==1 and len(spec['layers'])==2
    assert spec['sources'][0]['path']==assets['video']['path']
    assert spec['width']==1080 and spec['height']==1920
    assert spec['layers'][0]['crop']==config.clips[0].crop.model_dump()
    assert spec['layers'][1]['fade_in']>0
    for row,span in zip(spec['layers'],timeline.spans):
        assert row['start']==span.out_in and row['end']==span.out_out
        for at,value in zip(row['remap_times'],row['remap_values']):
            assert value==pytest.approx(output_to_source(span,span.out_in+at),abs=1e-10)
        assert row['zoom_times'][0]==span.out_in
        assert row['zoom_multipliers'][0]==row['zoom_multipliers'][-1]==1
        assert max(row['zoom_multipliers'])>1.115
        assert len(row['zoom_times'])==round((span.out_out-span.out_in)*config.fps)
    assert len(spec['layers'][0]['remap_times'])>2
    assert spec['required_effects']==['ADBE Gaussian Blur 2','ADBE Glo2']
    assert not spec['adobe_execution_verified']


@pytest.mark.parametrize('changes',[
    {'effects':{'rgb_split':.3}}, {'effects':{'contrast':1.1}},
    {'edits':{'face_tracking':True}}, {'effects':{'dynamic_accents':True}},
    {'transition':'wipeleft'}, {'subtitles':{'enabled':True,'animation':'bounce'}},
    {'subtitles':{'enabled':True,'shadow':1}}, {'overlays':[{'text':'not mapped'}]},
    {'subtitles':{'enabled':True,'shadow':0,'keywords':['accent']}},
    {'subtitles':{'enabled':True,'shadow':0,'cues':[{'start':0,'end':1,'text':'accent','accent':True}]}},
    {'subtitles':{'enabled':True,'shadow':0,'font_asset':'imported-font'}},
])
def test_unsupported_operations_are_blocked_instead_of_flattened_or_ignored(changes):
    with pytest.raises(ValueError):
        validate_source_config(ProjectConfig(mode='edits',**changes))


def test_basic_clean_caption_contract_is_available():
    config=ProjectConfig(mode='edits',subtitles={'enabled':True,'shadow':0,'outline':2,'bold':True})
    assert validate_source_config(config).subtitles.enabled


def test_generated_jsx_uses_trusted_recipe_and_data_only(media):
    root,_,ctx=media
    title='Quoted "; app.quit(); //\n\u2028 data'
    config=ProjectConfig(mode='edits',name=title,clips=[{'asset_id':'video','end':1}])
    spec,_=spec_for(config,ctx,root)
    script=build_source_jsx(spec)
    literal=script.split('var spec = ',1)[1].split(';\n',1)[0]
    assert json.loads(literal)['name']==title and '\u2028' not in script
    assert 'project.importFile(new ImportOptions(file))' in script
    assert 'ADBE Time Remapping' in script and 'remap.setValuesAtTimes' in script
    assert 'project.save(new File(spec.prepared))' in script
    assert 'existing project preserved' in script and 'app.project.close(' not in script
    assert 'Missing effect parameter matchName' in script and 'Missing caption font' in script
    assert 'replaceSource' not in script and 'native.mp4' not in script
    if shutil.which('node'):
        path=root/'source-bridge.js';path.write_text(script,encoding='utf-8')
        subprocess.run(['node','--check',str(path)],check=True,capture_output=True)


def test_source_mode_detects_tools_without_requiring_prebuilt_template(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.after_effects.platform.system',lambda:'Windows')
    paths={}
    for key,name in [('afterfx','AfterFX.exe'),('aerender','aerender.exe')]:
        path=tmp_path/name;path.write_bytes(b'contract fixture, never executed');paths[key]=str(path)
    report=preflight_configured(paths)
    assert report['automatic_source_available'] and not report['automatic_template_available']
    assert not report['windows_execution_verified']
    assert not report['source_composition_support']['live_adobe_verified']
    monkeypatch.setattr('studio.after_effects.platform.system',lambda:'Linux')
    assert not diagnose(paths)['automatic_source_available']
    with pytest.raises(ValueError,match='Windows'):preflight_configured(paths)


def test_old_success_marker_cannot_validate_a_new_source_attempt(media,monkeypatch):
    """No Adobe is executed; this tests the process/status protocol failure path."""
    from studio.after_effects import render_configured
    root,assets,ctx=media
    monkeypatch.setattr('studio.after_effects.platform.system',lambda:'Windows')
    settings={}
    for key,name in [('afterfx','AfterFX.exe'),('aerender','aerender.exe')]:
        path=root/name;path.write_bytes(b'controlled transport fixture');settings[key]=str(path)
    work=root/'attempt'/'after-effects';work.mkdir(parents=True)
    (work/'prepare-status.json').write_text('{"ok":true,"ae_version":"24.0"}')
    (work/'sources.aep').write_bytes(b'stale old artifact')
    config=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':1}])
    timeline=build_timeline(config,ctx.asset)
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command,0,stdout=b'',stderr=b'')
    monkeypatch.setattr(ctx,'run',run)
    with pytest.raises(ValueError,match='не подтвердил'):
        render_configured(settings,assets['video']['path'],timeline.model_dump(),root/'attempt',ctx)
    assert any(command[0]==settings['afterfx'] for command in commands)
    assert not any(command[0]==settings['aerender'] for command in commands)
    assert not (work/'output.mp4').exists()
