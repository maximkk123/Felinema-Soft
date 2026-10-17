"""Real drain-to-pause, compare-and-swap edits and immutable saved material history."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
import json
import sqlite3
import sys
import threading
import zipfile

from fastapi.testclient import TestClient
from filelock import FileLock
import pytest

from autotube.models import StoryConfig
from studio.api import create_app
from studio.job_revisions import history
from studio.runtime import JobContext, Paused, atomic_json
from studio.store import Conflict, Store
from studio.worker import Worker


def config():
    return StoryConfig(script_text="Кот уснул.\n\nМоре шумит.",generation_count=2,thumbnail=False,
        story_blocks=[{"block_id":"cat","text":"Кот уснул."},{"block_id":"sea","text":"Море шумит."}],
        output_resolution="480p",clip_seconds=3,image_size_mode="custom",image_width=512,image_height=288,
        channel_id="frozen-channel",episode_id="frozen-episode").model_dump(mode="json")


def test_queued_pause_cas_history_and_resume_preserve_identity(tmp_path):
    app=create_app(tmp_path); store=app.state.store
    context={"channel_id":"frozen-channel","autotube_episode_id":"frozen-episode","publish_policy":"never"}
    job=store.enqueue({"mode":"story","config":config(),"execution_context":context})
    root=tmp_path/"jobs"/job["id"];root.mkdir()
    atomic_json(root/"script.json",{"narration_script":"Original saved scene"})
    with TestClient(app,headers={"X-Felinema":"1"}) as client:
        assert client.post(f"/api/story/jobs/{job['id']}/pause").json()["status"]=="paused"
        assert store.claim_job() is None
        changed=deepcopy(job["config"]);changed.update(title="Edited",channel_id="spoofed",episode_id="spoofed")
        saved=client.put(f"/api/story/jobs/{job['id']}/draft",json={"config":changed,"expected_revision":0})
        assert saved.status_code==200,saved.text
        current=saved.json();assert current["id"]==job["id"] and current["revision"]==1
        assert current["execution_context"]==context
        assert current["config"]["channel_id"]=="frozen-channel" and current["config"]["episode_id"]=="frozen-episode"
        assert client.put(f"/api/story/jobs/{job['id']}/draft",json={"config":changed,"expected_revision":0}).status_code==409
        report=client.get(f"/api/story/jobs/{job['id']}/history").json()
        assert [entry["revision"] for entry in report["entries"]]==[1,0]
        assert report["entries"][1]["config"]==job["config"]
        archive=client.get(f"/api/story/jobs/{job['id']}/history/0/snapshot")
        assert archive.status_code==200
        with zipfile.ZipFile(BytesIO(archive.content)) as opened:
            assert json.loads(opened.read("script.json"))["narration_script"]=="Original saved scene"
            assert json.loads(opened.read("revision-config.json"))["config"]==job["config"]
        atomic_json(root/"script.json",{"narration_script":"Later changed scene"})
        assert client.get(f"/api/story/jobs/{job['id']}/history/0/snapshot").content==archive.content
        assert client.post(f"/api/story/jobs/{job['id']}/resume",json={"expected_revision":0}).status_code==409
        resumed=client.post(f"/api/story/jobs/{job['id']}/resume",json={"expected_revision":1})
        assert resumed.status_code==200,resumed.text
        assert resumed.json()["status"]=="queued"
        assert store.claim_job()["id"]==job["id"]
        assert len(store.jobs())==1


def test_running_pause_is_not_editable_until_worker_drains_and_cancel_wins(tmp_path):
    store=Store(tmp_path);job=store.enqueue({"mode":"story","config":config()});store.claim_job()
    assert store.pause_job(job["id"])["status"]=="running"
    with pytest.raises(Conflict,match="подтверждённой паузы"):
        store.save_job_draft(job["id"],dict(job["config"],title="Too early"),0)
    assert store.job(job["id"])["config"]==job["config"]
    store.cancel_job(job["id"])
    assert store.acknowledge_pause(job["id"])["status"]=="cancelled"
    with pytest.raises(Conflict):store.resume_job(job["id"],0)


def test_pause_does_not_interrupt_transport_checks_or_ffmpeg_context(tmp_path):
    ctx=JobContext(tmp_path,"context",lambda _:None,lambda:False,lambda *_:None,pause_check=lambda:True)
    ctx.check_cancel() # active provider transports keep calling this unchanged
    completed=ctx.run([sys.executable,"-c","print('active stage drained')"])
    assert completed.returncode==0 and b"active stage drained" in completed.stdout
    with pytest.raises(Paused):ctx.check_pause()


def test_parallel_edits_have_one_winner_and_one_history_entry(tmp_path):
    store=Store(tmp_path);job=store.enqueue({"mode":"story","config":config()});store.pause_job(job["id"])
    gate=threading.Barrier(2)
    def edit(title):
        gate.wait()
        try:return store.save_job_draft(job["id"],dict(job["config"],title=title),0)["revision"]
        except Conflict:return "conflict"
    with ThreadPoolExecutor(2) as pool:
        values=list(pool.map(edit,["First","Second"]))
    assert sorted(values,key=str)==[1,"conflict"]
    assert len(history(store,job["id"])["entries"])==2
    assert len(list((tmp_path/"jobs"/job["id"]/"history").glob("*.zip")))==1


def test_resume_draft_and_unknown_variant_are_serialized_by_shared_lock(tmp_path):
    store=Store(tmp_path);job=store.enqueue({"mode":"story","config":config()});store.pause_job(job["id"])
    root=tmp_path/"jobs"/job["id"];root.mkdir(exist_ok=True)
    with FileLock(str(root/".story-config.lock")):
        with pytest.raises(Conflict,match="другим процессом"):
            store.save_job_draft(job["id"],dict(job["config"],title="Busy"),0)
        with pytest.raises(Conflict,match="другим процессом"):store.resume_job(job["id"],0)
    folder=root/"image-variants"/"block"/"batch";folder.mkdir(parents=True)
    atomic_json(folder/"batch.json",{"status":"outcome_unknown"})
    with pytest.raises(Conflict):store.resume_job(job["id"],0)
    with pytest.raises(Conflict):store.save_job_draft(job["id"],dict(job["config"],title="Unknown"),0)
    assert store.job(job["id"])["revision"]==0


def test_crashed_worker_with_pending_pause_recovers_paused(tmp_path):
    store=Store(tmp_path);job=store.enqueue({"mode":"story","config":config()});store.claim_job();store.pause_job(job["id"])
    Store(tmp_path).recover_interrupted()
    assert store.job(job["id"])["status"]=="paused"
    assert store.claim_job() is None


def test_quota_defer_acknowledges_pause_only_after_worker_releases_lease(tmp_path,monkeypatch):
    from autotube import story
    from autotube.gemini import GeminiDeferred
    import time
    worker=Worker(tmp_path);job=worker.store.enqueue({"mode":"story","config":config()})
    actual=worker.store.acknowledge_pause
    def acknowledge(ident):
        assert not worker.active_jobs
        return actual(ident)
    monkeypatch.setattr(worker.store,"acknowledge_pause",acknowledge)
    def deferred(config,folder,ctx):
        worker.store.pause_job(ctx.job_id)
        raise GeminiDeferred("fixture quota wait",time.time()+60)
    monkeypatch.setattr(story,"run_story",deferred)
    worker.execute_job(worker.store.claim_job())
    assert worker.store.job(job["id"])["status"]=="paused"


def test_committed_result_clears_a_late_pause_request(tmp_path):
    store=Store(tmp_path);job=store.enqueue({"mode":"story","config":config()});store.claim_job();store.pause_job(job["id"])
    store.finish_job(job["id"],"completed",result={"files":[]})
    assert store.job(job["id"])["status"]=="completed"
    assert not store.job(job["id"])["pause_requested"]


@pytest.mark.parametrize("status",["failed","interrupted","cancelled"])
def test_stopped_job_can_enter_manual_edit_without_retry_or_generation(tmp_path,status):
    store=Store(tmp_path);job=store.enqueue({"mode":"story","config":config()})
    store.finish_job(job["id"],status,error="Stopped material retained")
    paused=store.pause_job(job["id"])
    assert paused["status"]=="paused" and not paused["cancel"]
    assert store.claim_job() is None
    edited=store.save_job_draft(job["id"],dict(job["config"],title="Corrected"),0)
    assert edited["revision"]==1 and edited["id"]==job["id"]


def test_v4_migration_keeps_original_history_and_backup(tmp_path):
    store=Store(tmp_path);job=store.enqueue({"mode":"story","config":config()})
    with sqlite3.connect(store.path) as db:
        db.execute("DROP TABLE job_config_history")
        db.execute("ALTER TABLE jobs DROP COLUMN pause_requested")
        db.execute("ALTER TABLE jobs DROP COLUMN revision")
        db.execute("PRAGMA user_version=4")
    migrated=Store(tmp_path)
    assert history(migrated,job["id"])["entries"][0]["config"]==job["config"]
    backups=list((tmp_path/"backups").glob("studio-v4-*.sqlite3"));assert len(backups)==1
    with sqlite3.connect(backups[0]) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert db.execute("PRAGMA user_version").fetchone()[0]==4


@pytest.mark.integration
def test_actual_voice_stage_drains_then_same_job_edit_resumes_without_repeating_voice(tmp_path,monkeypatch):
    from autotube import story
    app=create_app(tmp_path);store=app.state.store;job=store.enqueue({"mode":"story","config":config()})
    started=threading.Event();release=threading.Event();calls=[];actual=story._local_speech
    def tracked(text,*args,**kwargs):
        calls.append(text)
        if len(calls)==1:
            started.set(); assert release.wait(10),"test did not release active speech"
        return actual(text,*args,**kwargs)
    monkeypatch.setattr(story,"_local_speech",tracked)
    worker=Worker(tmp_path)
    with ThreadPoolExecutor(1) as pool:
        task=pool.submit(worker.execute_job,store.claim_job())
        assert started.wait(10)
        with TestClient(app,headers={"X-Felinema":"1"}) as client:
            paused=client.post(f"/api/story/jobs/{job['id']}/pause").json()
            assert paused["status"]=="running" and paused["pause_requested"]
            assert client.put(f"/api/story/jobs/{job['id']}/draft",json={"config":job["config"],"expected_revision":0}).status_code==409
            release.set();task.result(timeout=20)
            current=store.job(job["id"])
            assert current["status"]=="paused",current["error"]
            assert calls==["Кот уснул."]
            assert not worker.active_jobs
            changed=deepcopy(job["config"]);changed["story_blocks"][1]["text"]="Море тихо шумит у берега."
            changed["script_text"]="\n\n".join(b["text"] for b in changed["story_blocks"])
            saved=client.put(f"/api/story/jobs/{job['id']}/draft",json={"config":changed,"expected_revision":0})
            assert saved.status_code==200,saved.text
            resumed=client.post(f"/api/story/jobs/{job['id']}/resume",json={"expected_revision":1})
            assert resumed.status_code==200,resumed.text
            worker.execute_job(store.claim_job())
            result=store.job(job["id"])
            assert result["status"]=="completed",result["error"]
            assert result["id"]==job["id"] and result["revision"]==1
            assert calls==["Кот уснул.","Море тихо шумит у берега."]
            verification=json.loads((tmp_path/"jobs"/job["id"]/"verification.json").read_text())
            assert verification["decoded"] and verification["caption_words_match"]
            assert len(store.jobs())==1


@pytest.mark.integration
def test_ready_scene_video_is_playable_during_pause_before_remaining_scenes(tmp_path,monkeypatch):
    from autotube import local_animation
    app=create_app(tmp_path);store=app.state.store;job=store.enqueue({"mode":"story","config":config()})
    actual=local_animation.procedural_animation;calls=[]
    def paused_after_clip(*args,**kwargs):
        value=actual(*args,**kwargs);calls.append(value)
        if len(calls)==1:store.pause_job(job["id"])
        return value
    monkeypatch.setattr(local_animation,"procedural_animation",paused_after_clip)
    worker=Worker(tmp_path);worker.execute_job(store.claim_job())
    assert store.job(job["id"])["status"]=="paused"
    with TestClient(app,headers={"X-Felinema":"1"}) as client:
        cards=client.get(f"/api/story/jobs/{job['id']}/scenes").json()
        assert len(cards["scenes"][0]["clips"])==1
        assert not cards["scenes"][1]["clips"]
        clip=cards["scenes"][0]["clips"][0]
        assert clip["metadata"]["decoded"]
        media=client.get(clip["url"],headers={"Range":"bytes=0-63"})
        assert media.status_code==206 and len(media.content)==64
        draft=dict(job["config"],output_resolution="720p")
        assert client.put(f"/api/story/jobs/{job['id']}/draft",json={"config":draft,"expected_revision":0}).status_code==200
        assert client.post(f"/api/story/jobs/{job['id']}/resume",json={"expected_revision":1}).status_code==200
        worker.execute_job(store.claim_job())
        result=store.job(job["id"])
        assert result["status"]=="completed",result["error"]
        assert result["result"]["cache_hits"]=={"audio":2,"images":1,"motion":1}
        final=client.get(f"/api/story/jobs/{job['id']}/scenes").json()
        assert final["scenes"][0]["clips"][0]["sha256"]==clip["sha256"]
        assert len(calls)==2
