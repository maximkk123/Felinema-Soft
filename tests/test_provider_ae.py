import json
import subprocess
from pathlib import Path

import pytest

from studio.after_effects import build_jsx,diagnose,export_bridge,start_render,RendererSettings,_configured_file
from studio.runtime import ffmpeg
from studio.store import Store


def test_jsx_preserves_untrusted_title_as_data_and_relative_media():
    title='Кот "; app.quit(); //\n\u2028 quote \\ end'
    script=build_jsx(name=title,width=1920,height=1080,fps=30,duration=10)
    literal=script.split('var spec = ',1)[1].split(';\n',1)[0]
    assert json.loads(literal)['name']==title
    assert '\u2028' not in script and '\n' in title
    assert 'home.fsName + "/native.mp4"' in script
    assert 'if (!app.project) { app.newProject(); }' in script
    assert '.save(' not in script and '.remove(' not in script


def test_ae_linux_status_is_honest_and_requires_explicit_render(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.after_effects.platform.system',lambda:'Linux')
    status=diagnose()
    assert status['bridge_export_available'] and not status['render_available']
    assert not status['plugins_checked'] and not status['windows_execution_verified']
    with pytest.raises(ValueError,match='Подтвердите'):
        start_render(tmp_path,Store(tmp_path),'job',RendererSettings())


def test_ae_config_rejects_arbitrary_executable_and_symlink(tmp_path):
    file=tmp_path/'other.exe';file.write_bytes(b'fake')
    with pytest.raises(ValueError,match='исполняемый'):
        _configured_file(str(file),names=('aerender.exe',))
    link=tmp_path/'aerender.exe';link.symlink_to(file)
    with pytest.raises(ValueError,match='абсолютный'):
        _configured_file(str(link),names=('aerender.exe',))


@pytest.mark.integration
def test_bridge_copies_actual_verified_video_and_preserves_native(tmp_path):
    store=Store(tmp_path)
    job=store.enqueue({'mode':'general','kind':'export','config':{'name':'Кот " Studio','fps':24}})
    job_root=tmp_path/'jobs'/job['id'];job_root.mkdir(parents=True)
    native=job_root/'output.mp4'
    subprocess.run([ffmpeg(),'-y','-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=red:s=160x90:r=24',
                    '-t','0.5','-c:v','libx264','-pix_fmt','yuv420p',str(native)],check=True,capture_output=True)
    original=native.read_bytes()
    (job_root/'timeline.json').write_text('{"version":1,"spans":[]}',encoding='utf-8')
    store.finish_job(job['id'],'completed',result={'output':'output.mp4'})
    result=export_bridge(tmp_path,store,job['id'])
    assert result['handoff']=='flattened_native_layer'
    assert result['sources_preserved'] and not result['ae_execution_verified']
    root=tmp_path/'after-effects'/job['id']
    assert (root/'native.mp4').read_bytes()==original==native.read_bytes()
    assert 'Кот' not in (root/'Felinema-import.jsx').read_text(encoding='utf-8') # safely escaped Unicode
    assert result['media']['width']==160


def test_automatic_template_jsx_escaped_data_and_preserves_open_project(tmp_path):
    from studio.after_effects import build_template_jsx
    import shutil
    spec={'template':'C:\\Projects\\template-copy.aep','comp':'unsafe "; app.quit(); //\n\u2028','placeholder':'FELINEMA_EDIT',
          'required_effects':['ADBE Gaussian Blur 2'],'minimum_version':'24.0'}
    script=build_template_jsx(spec)
    literal=script.split('var spec = ',1)[1].split(';\n',1)[0]
    assert json.loads(literal)==spec
    assert 'project.save(new File(spec.prepared))' in script
    assert 'layer.replaceSource(footage, false)' in script
    assert 'app.project.numItems > 0 || app.project.file' in script
    assert 'app.project.close(' not in script
    if shutil.which('node'):
        path=tmp_path/'bridge.js';path.write_text(script,encoding='utf-8')
        subprocess.run(['node','--check',str(path)],check=True,capture_output=True)


def test_automatic_preflight_rejects_linux_before_subprocess(tmp_path,monkeypatch):
    from studio.after_effects import preflight_configured,render_configured
    monkeypatch.setattr('studio.after_effects.platform.system',lambda:'Linux')
    with pytest.raises(ValueError,match='Windows'):
        preflight_configured({'engine':'after_effects'})
    with pytest.raises(ValueError,match='Windows'):
        render_configured({'engine':'after_effects'},tmp_path/'missing.mp4',{},tmp_path,None)
