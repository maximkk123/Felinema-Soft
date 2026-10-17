"""Exercise the desktop's real internal API entrypoint, including Pydantic models."""
import json
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def test_desktop_engine_api_can_validate_and_enqueue_story(tmp_path):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
    log=(tmp_path/'api-process.log').open('wb')
    process=subprocess.Popen([sys.executable,'-m','desktop.app','--engine','api',
        '--data-dir',str(tmp_path/'data'),'--port',str(port)],stdout=log,stderr=subprocess.STDOUT)
    client=build_opener(ProxyHandler({}))
    def request(path,value=None):
        req=Request(f'http://127.0.0.1:{port}'+path,data=None if value is None else json.dumps(value).encode(),
            headers={'Content-Type':'application/json','X-Felinema':'1'})
        try:
            with client.open(req,timeout=3) as response:return json.load(response)
        except HTTPError as exc:
            raise AssertionError(f'API {path}: HTTP {exc.code}: {exc.read().decode()}') from exc
    try:
        deadline=time.monotonic()+20
        while True:
            assert process.poll() is None,(tmp_path/'api-process.log').read_text()
            try:request('/api/health');break
            except (URLError,TimeoutError):
                if time.monotonic()>deadline:raise
                time.sleep(.05)
        config=request('/api/story/demo')
        config.update(script_text='The cat returned home.',language='en',voice='en',generation_count=1,
            target_duration_seconds=3,clip_seconds=3,output_resolution='480p')
        job=request('/api/story/run',config)
        assert job['status']=='queued' and job['mode']=='story'
        saved=request('/api/jobs/'+job['id'])
        assert saved['config']['script_text']==config['script_text']
    finally:
        process.terminate()
        try:process.wait(timeout=10)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        log.close()
