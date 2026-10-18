"""Real portable voice and demo regressions for Unicode Windows installations."""
from io import BytesIO
from pathlib import Path
import re
import shutil
import sys
import time
import wave

from fastapi.testclient import TestClient
import pytest

from autotube.models import StoryConfig
from autotube.story import _local_speech
from studio.api import create_app
from studio.languages import espeak_executable,espeak_invocation,local_voices,validate_voice
from studio.processes import run as run_process
from studio.providers import ProviderError
from studio.runtime import Cancelled,JobContext,ffmpeg
from studio.system_voices import espeak_text_input,write_streamed_wave
from studio.worker import Worker


@pytest.fixture
def portable_voice(tmp_path,monkeypatch):
    executable=espeak_executable()
    if not executable:
        pytest.skip('Real installed eSpeak is required')
    command,cwd=espeak_invocation(executable)
    version=run_process([*command,'--version'],cwd=cwd,capture_output=True,text=True,
                        encoding='utf-8',errors='replace',check=True,timeout=10)
    match=re.search(r'Data at:\s*([^\r\n]+)',version.stdout+version.stderr)
    assert match,'The real eSpeak engine must report its runtime data directory'
    original_data=Path(match[1])
    if not original_data.is_absolute():
        original_data=Path(cwd or Path.cwd())/original_data
    assert (original_data/'phondata').is_file()
    folder=tmp_path/'Программа Кот 日本語'/'desktop'/'bin'
    folder.mkdir(parents=True)
    copied=folder/'espeak-ng.exe'
    shutil.copy2(executable,copied)
    for library in Path(executable).parent.glob('*.dll'):
        shutil.copy2(library,folder/library.name)
    data=folder/'espeak-ng-data'
    shutil.copytree(original_data,data)
    # A unique catalogue name proves the copied payload is read; another
    # system installation or a wrapper's environment cannot mask the test.
    russian=data/'lang'/'zle'/'ru'
    contents=russian.read_text(encoding='utf-8')
    russian.write_text(re.sub(r'^name .*$', 'name Russian_Portable_Fixture',contents,flags=re.MULTILINE),encoding='utf-8')
    unrelated=tmp_path/'старый каталог'
    unrelated.mkdir()
    monkeypatch.setenv('FELINEMA_ESPEAK',str(copied))
    monkeypatch.setenv('ESPEAK_DATA_PATH',str(unrelated))
    return copied,folder


def test_catalogue_and_synthesis_use_copied_ru_data_under_unicode_install_path(portable_voice,tmp_path):
    executable,folder=portable_voice
    command,cwd=espeak_invocation(executable)
    assert command==[str(executable),'--path=.'] and cwd==folder
    russian=next(voice for voice in local_voices() if voice['id']=='ru')
    assert russian['name']=='Russian Portable Fixture' and russian['locale']=='ru'
    assert validate_voice('local','espeak-ng','ru','ru')['voice']=='ru'
    with pytest.raises(ProviderError,match='не меняется автоматически'):
        validate_voice('local','espeak-ng','ru','en-us')
    directory=tmp_path/'Данные и проекты 猫'
    directory.mkdir()
    output=directory/'Русская речь.wav'
    ctx=JobContext(directory,'unicode-voice',lambda _:None,lambda:False,lambda *_:None)
    original_run=ctx.run;calls=[]
    def capture(command,**options):
        calls.append((command,options))
        return original_run(command,**options)
    ctx.run=capture
    text='Это русский голос'
    config=StoryConfig(language='ru',voice='ru')
    _local_speech(text,output,config,ctx)
    spoken,options=calls[0]
    assert spoken[1:]==['--path=.','-b','1','-v','ru','-s','160','--stdin','--stdout']
    assert options['cwd']==folder and options['stdin_file'].read_bytes()==(text+'\n').encode('utf-8')
    assert config.language==config.voice=='ru'
    with wave.open(str(output),'rb') as audio:
        samples=audio.readframes(audio.getnframes())
        assert 0<audio.getnframes()/audio.getframerate()<30
        assert len(samples)==audio.getnframes()*audio.getnchannels()*audio.getsampwidth()
        assert any(samples)
    assert int.from_bytes(output.read_bytes()[4:8],'little')==output.stat().st_size-8


def test_ru_preview_and_default_demo_render_from_unicode_payload_without_cloud(portable_voice,tmp_path,monkeypatch):
    from studio.cloud import ProviderClient
    monkeypatch.setattr(ProviderClient,'__init__',lambda *args,**kwargs:pytest.fail('Local Russian demo called a cloud provider'))
    directory=tmp_path/'Проекты 猫'
    with TestClient(create_app(directory),headers={'X-Felinema':'1'}) as client:
        catalogue=client.get('/api/voices',params={'provider':'local','language':'ru'})
        assert catalogue.status_code==200
        assert any(row['id']=='ru' and row['name']=='Russian Portable Fixture' for row in catalogue.json())
        assert client.post('/api/autotube/story/local-status').json()['offline_speech'] is True
        text='Это русский голос'
        response=client.post('/api/voices/preview',json={'provider':'local','language':'ru','voice':'ru','text':text})
        assert response.status_code==200,response.text
        preview=response.json()
        assert preview['language']==preview['voice']=='ru' and preview['text']==text
        assert preview['api_cost_usd']==0 and 0<preview['duration']<30
        data=client.get(preview['audio_url']).content
        with wave.open(BytesIO(data),'rb') as audio:
            assert len(audio.readframes(audio.getnframes()))==audio.getnframes()*audio.getnchannels()*audio.getsampwidth()
        config=client.get('/api/story/demo').json()
        assert config['language']==config['voice']=='ru'
        config.update(script_text='Кот вернулся домой.',generation_count=1,output_resolution='480p',orientation='landscape')
        estimate=client.post('/api/story/estimate',json=config)
        assert estimate.status_code==200 and estimate.json()['total']==0
        response=client.post('/api/autotube/demo',json={'kind':'short','config':config})
        assert response.status_code==200,response.text
        job_id=response.json()['id']
        Worker(directory).run(once=True)
        job=client.get('/api/jobs/'+job_id).json()
        assert job['status']=='completed',job.get('error')
        assert job['config']['language']==job['config']['voice']=='ru'
        output=directory/'jobs'/job_id/job['result']['output']
        run_process([ffmpeg(),'-v','error','-nostdin','-i',str(output),'-f','null','-'],check=True,capture_output=True,timeout=30)
        assert 'Кот вернулся домой.' in (output.parent/'captions.srt').read_text(encoding='utf-8')
        assert client.get('/api/provider-budgets').json()['total_accounted_usd']==0


@pytest.mark.parametrize('text',['Я','Кот дома','Речь\n'])
def test_streamed_input_preserves_final_utf8_character(text):
    supplied=espeak_text_input(text)
    assert supplied.endswith(b'\n')
    assert supplied[:-1].decode('utf-8')==text.removesuffix('\n')


def test_streamed_wav_rewrites_unknown_lengths_without_changing_pcm(tmp_path):
    buffer=BytesIO()
    with wave.open(buffer,'wb') as audio:
        audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(22050)
        audio.writeframes(b'\x01\x02'*22050)
    streamed=bytearray(buffer.getvalue())
    streamed[4:8]=(0x7ffff024).to_bytes(4,'little')
    streamed[40:44]=(0x7ffff000).to_bytes(4,'little')
    output=tmp_path/'Русский.wav'
    write_streamed_wave(output,bytes(streamed))
    assert output.read_bytes()==buffer.getvalue()
    with pytest.raises(ValueError,match='WAV'):
        write_streamed_wave(tmp_path/'invalid.wav',b'broken')


def test_stdin_file_stays_cancellable_and_closes_after_completion(tmp_path):
    source=tmp_path/'Русский ввод.txt';source.write_bytes(espeak_text_input('Последняя буква Я'))
    context=JobContext(tmp_path,'stdin',lambda _:None,lambda:False,lambda *_:None)
    echo=context.run([sys.executable,'-c','import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())'],stdin_file=source,timeout=10)
    assert echo.stdout==source.read_bytes()
    start=time.monotonic()
    context=JobContext(tmp_path,'stdin-cancel',lambda _:None,lambda:time.monotonic()-start>.3,lambda *_:None)
    with pytest.raises(Cancelled):
        context.run([sys.executable,'-c','import sys,time;sys.stdin.buffer.read();time.sleep(30)'],stdin_file=source,timeout=10)
    assert time.monotonic()-start<5
    source.unlink()  # Windows rejects deletion if either parent/child retained its handle.
    assert not list((tmp_path/'cache').glob('process-*'))
