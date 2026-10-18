"""Minimum duration keeps complete speech, independently of exact/range modes."""
import json
import wave

import pytest

from autotube.config import AutoTubeConfig, Production
from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from autotube.story import _block_durations, _validate_generated_duration, demo_config, run_story
from autotube.story_budget import estimate_story, generation_duration_plan
from autotube.writer_plan import writer_plan
from studio.models import HookConfig
from studio.runtime import JobContext


def minimum(**changes):
    return StoryConfig.model_validate(dict(duration_mode='minimum', duration_min_seconds=10,
        target_duration_seconds=10, generation_count=1, **changes))


@pytest.mark.parametrize('source', ['user', 'generated'])
def test_minimum_keeps_longer_complete_speech_without_upper_target(source):
    config=minimum(script_source=source,script_text='Полный сюжет и завершённая концовка.')
    _validate_generated_duration(config,31)
    assert _block_durations(config,[{'id':'one'},{'id':'two'}],[{'duration':11},{'duration':20}])==[11,20]
    with pytest.raises(ValueError,match='меньше минимума'):
        _validate_generated_duration(config,9)


def test_minimum_does_not_stretch_short_text_or_reinterpret_advanced_timing():
    scenes=[{'id':'one'}];voices=[{'duration':9}]
    with pytest.raises(ValueError,match='меньше минимума'):
        _block_durations(minimum(),scenes,voices)
    assert _block_durations(StoryConfig(duration_mode='exact',target_duration_seconds=10),scenes,voices)==[10]
    assert _block_durations(StoryConfig(),scenes,voices)==[9]
    assert demo_config().duration_mode=='natural'


def test_minimum_counts_explicit_hook_without_treating_it_as_an_upper_limit():
    config=minimum(hook=HookConfig(mode='manual',text='Начало.',duration=3,duration_mode='extend'))
    _validate_generated_duration(config,7)
    assert _block_durations(config,[{'id':'one'}],[{'duration':7}])==[7]
    longer=config.model_copy(update={'input_mode':'idea','idea':'История','duration_min_seconds':1})
    assert generation_duration_plan(longer)['source_narration_seconds']>0


def test_minimum_plan_and_estimate_are_not_a_maximum_or_fixed_quote():
    config=minimum(input_mode='idea',idea='История').model_copy(update={'target_duration_seconds':600})
    plan=generation_duration_plan(config)
    assert plan['source_narration_seconds']==10
    assert plan['minimum_episode_seconds']==10 and plan['maximum_episode_seconds'] is None
    assert writer_plan(AutoTubeConfig(),config).target_seconds==10
    estimate=estimate_story(config,actual_seconds=35,actual_characters=400,actual_scenes=1)
    assert estimate['estimated_duration_seconds']==35
    assert estimate['minimum_duration_seconds']==10
    assert estimate['duration_estimate_is_upper_bound'] is False
    assert any('лимит бюджета не увеличивается' in item for item in estimate['warnings'])


def test_channel_minimum_propagates_into_saved_effective_story(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config()
    config.production.target_duration_seconds=75
    config.production.story.update(duration_mode='natural',target_duration_seconds=1800)
    saved=service.save_config(config.model_dump())
    assert saved['production']['story']['duration_mode']=='minimum'
    assert saved['production']['story']['duration_min_seconds']==75
    assert service._story(service.config().production).target_duration_seconds==75
    advanced=Production(target_duration_seconds=75,story={'duration_mode':'exact','target_duration_seconds':90})
    assert advanced.story_settings().duration_mode=='exact'
    assert advanced.story_settings().target_duration_seconds==90
    assert service._story(advanced).duration_mode=='exact'
    config=service.config()
    config.production.story.update(duration_mode='exact',target_duration_seconds=90,duration_tolerance_seconds=5)
    service.save_config(config.model_dump())
    assert service.config().production.target_duration_seconds==75
    assert service._story(service.config().production).duration_tolerance_seconds==5
    with pytest.raises(ValueError,match='короче минимума канала'):
        service._story(advanced.model_copy(update={'target_duration_seconds':100}))


def test_new_ui_defaults_are_minimum_but_legacy_schema_and_demo_stay_natural(tmp_path):
    from fastapi.testclient import TestClient
    from studio.api import create_app
    response=TestClient(create_app(tmp_path)).get('/api/story/defaults')
    assert response.status_code==200
    config=response.json()
    assert config['duration_mode']=='minimum'
    assert config['duration_min_seconds']==config['target_duration_seconds']==1800
    assert StoryConfig.model_validate({'script_text':'Сохранённый текст.'}).duration_mode=='natural'


@pytest.mark.parametrize('settings,minimum_seconds', [
    ({'duration_mode':'range','duration_min_seconds':10,'duration_max_seconds':20,'target_duration_seconds':15},10),
    ({'duration_mode':'exact','target_duration_seconds':15,'duration_tolerance_seconds':2},13),
])
def test_legacy_advanced_story_preset_keeps_its_permitted_lower_bound(tmp_path,settings,minimum_seconds):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    production=Production(story=settings)
    assert production.target_duration_seconds==minimum_seconds
    assert service._story(production).duration_mode==settings['duration_mode']


def test_explicit_output_profile_can_choose_its_own_advanced_duration(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    production=Production(target_duration_seconds=60,story_output_profiles={
        'short':{'values':{'duration_mode':'exact','target_duration_seconds':30,'duration_tolerance_seconds':2}}})
    selected=service._output_production(production,'short')
    assert selected.target_duration_seconds==28
    assert service._story(selected).duration_mode=='exact'


@pytest.mark.integration
def test_real_voice_overshoot_renders_fully_and_short_text_stops_before_visuals(tmp_path,monkeypatch):
    from autotube.story import _voice_executable
    if not _voice_executable():pytest.skip('Actual eSpeak required')
    config=minimum(script_text='Кот Феликс вернулся домой. Его друзья дождались и встретили у двери.',
                   output_resolution='480p',fps=15,clip_seconds=3).model_copy(update={'duration_min_seconds':1,'target_duration_seconds':1})
    context=lambda:JobContext(tmp_path,'minimum-regression',lambda _:None,lambda:False,lambda *_:None)
    result=run_story(config,tmp_path/'longer',context())
    with wave.open(str(tmp_path/'longer'/'narration.wav'),'rb') as audio:
        speech=audio.getnframes()/audio.getframerate()
    assert speech>1.2
    assert result['duration']>=speech
    assert all(scene['voice']['tempo_ratio']==1 and scene['voice']['padding_seconds']==0 for scene in result['plan']['scenes'])
    assert json.loads((tmp_path/'longer'/'verification.json').read_text())['decoded']
    assert json.loads((tmp_path/'longer'/'script.json').read_text())['narration_script']==config.script_text
    def forbidden(*args,**kwargs):pytest.fail('Short text must stop before visual generation')
    monkeypatch.setattr('autotube.illustrations.render_illustration',forbidden)
    with pytest.raises(ValueError,match='меньше минимума'):
        run_story(config.model_copy(update={'duration_min_seconds':60,'target_duration_seconds':60}),tmp_path/'shorter',context())
    assert not (tmp_path/'shorter'/'output.mp4').exists()


def test_source_minimum_uses_next_whole_interval_even_for_small_remaining_gap(tmp_path):
    assets=[{'id':'first','hash':'first','metadata':{'duration':4.97}},
            {'id':'second','hash':'second','metadata':{'duration':2}}]
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None,list_assets=lambda:assets)
    config=service.config()
    production=Production(format='general',mode='sources',source_asset_ids=['first','second'],target_duration_seconds=5)
    episode=service._insert_episode('main','minimum-gap','custom',config,production)
    clips=service._select_sources(episode,production)
    assert [clip['end'] for clip in clips]==[4.97,2]


def test_explicit_short_profile_preview_does_not_inherit_full_episode_minimum(tmp_path,monkeypatch):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config()
    texts=['Кот вернулся.','Дверь открылась.','Друзья ждали.','Все обрадовались.','Свет погас.']
    story=StoryConfig(script_text='\n\n'.join(texts),generation_count=5,
        story_blocks=[{'block_id':str(index),'text':text} for index,text in enumerate(texts)])
    config.channels[0].production=Production(target_duration_seconds=60,story=story.model_dump())
    service.save_config(config.model_dump())
    monkeypatch.setattr(service,'test_estimate',lambda *args,**kwargs:{'requires_paid_approval':False,'estimated_usd':0})
    captured=[]
    monkeypatch.setattr(service,'_dispatch',lambda episode:captured.append(episode) or {'id':episode['id']})
    result=service.test_episode('main',preview=True)
    frozen=json.loads(captured[0]['config'])['production']
    assert result['preview'] and frozen['story']['generation_count']==4
    assert frozen['target_duration_seconds']==frozen['story']['duration_min_seconds']==1
    assert service.config().channels[0].production.target_duration_seconds==60


@pytest.mark.integration
def test_source_worker_keeps_complete_prepared_clip_and_checks_transitions(tmp_path):
    from studio.runtime import ffmpeg
    from studio.media import probe
    from studio.store import Store
    from studio.worker import Worker
    from autotube.publisher import file_hash
    import subprocess
    source=tmp_path/'source.mp4'
    subprocess.run([ffmpeg(),'-v','error','-nostdin','-y','-f','lavfi','-i','testsrc2=s=160x90:r=15:d=13',
                    '-f','lavfi','-i','sine=frequency=440:duration=13','-c:v','libx264','-preset','ultrafast',
                    '-c:a','aac','-shortest',str(source)],check=True,capture_output=True)
    store=Store(tmp_path/'data')
    store.add_asset({'id':'source','name':'source.mp4','path':str(source),'category':'video',
                     'hash':file_hash(source),'metadata':probe(source)})
    service=AutoTubeService(store.directory,store.enqueue,store.jobs,store.job,list_assets=store.assets)
    config=service.config();config.mode='live'
    production=Production(format='general',mode='sources',source_asset_ids=['source'],target_duration_seconds=5,
                          subtitles=False,resolution='360p',project_config={'automation':{'target_duration':2}})
    config.production=production;service.save_config(config.model_dump())
    episode=service._insert_episode('main','minimum-source','custom',config,production)
    job=service._dispatch(episode)
    assert store.job(job['id'])['kind']=='export'
    Worker(store.directory).run(once=True)
    completed=store.job(job['id'])
    assert completed['status']=='completed',completed['error']
    assert completed['result']['verification']['decoded']
    assert completed['result']['verification']['duration']==pytest.approx(13,abs=.1)
    assert completed['config']['clips'][0]['end']==13
    # A separate prepared plan may have enough source seconds but lose time
    # through crossfades. Reject it before dispatch rather than padding output.
    project={'clips':[{'asset_id':'source','start':0,'end':3},{'asset_id':'source','start':3,'end':6}],
             'transition':'fade','transition_duration':.4}
    shorter=production.model_copy(update={'target_duration_seconds':6,'project_config':project})
    episode=service._insert_episode('other','minimum-transitions','custom',config,shorter)
    with pytest.raises(ValueError,match='shorter than the minimum after speed and transitions'):
        service._payload(episode)
