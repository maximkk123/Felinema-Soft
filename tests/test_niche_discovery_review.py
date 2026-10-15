"""Independent regression probes for discovery cancellation and course authority."""
from concurrent.futures import ThreadPoolExecutor
import threading
import uuid

import pytest

from autotube.niche_discovery import NicheDiscovery
from autotube.course_feasibility import assess_course
from autotube.workflows import Workflow
from test_niche_research_v7 import Service
from test_niche_discovery_v7 import upstream
from test_course_feasibility_v7 import configured


def test_cancel_during_final_feasibility_cannot_publish_selectable_report(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []
    service = Service(tmp_path, upstream(calls))
    discovery = NicheDiscovery(service)
    ident = str(uuid.uuid4())
    def slow_feasibility(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return {"admissible": True, "status": "ready_for_authorized_attempt", "reasons": [], "unknowns": []}
    monkeypatch.setattr("autotube.course_feasibility.assess_course", slow_feasibility)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(discovery.run, "one", request_id=ident)
        assert entered.wait(10)
        assert discovery.cancel("one", ident)["cancelled"]
        release.set()
        result = future.result(timeout=10)
    assert result["cancelled"]
    assert result["status"] == "cancelled"
    assert result["report"]["status"] == "cancelled"
    assert not result["report"]["selection_ready"]


def test_expired_discovery_id_cannot_be_reused_after_observation_purge(tmp_path):
    calls = []
    service = Service(tmp_path, upstream(calls))
    discovery = NicheDiscovery(service)
    ident = str(uuid.uuid4())
    discovery.run("one", request_id=ident)
    before = len(calls)
    with service.db() as db:
        db.execute("UPDATE niche_discovery_runs SET expires='2000-01-01T00:00:00+00:00' WHERE id=?", (ident,))
    assert discovery.latest("one") is None
    with pytest.raises(ValueError, match="истек|использован"):
        discovery.run("one", request_id=ident)
    assert len(calls) == before


def test_course_cannot_approve_evidence_that_expires_during_feasibility(configured, monkeypatch):
    service, profile, _ = configured
    monkeypatch.setattr(Workflow, "call", lambda *args: profile)
    candidate = service.courses.propose("main", method="api", approve_if_trusted=False)["candidate"]
    import autotube.course_feasibility as module
    original = module.assess_research_candidate
    def expire(*args):
        facts = original(*args)
        assert facts["admissible"], facts
        with service.db() as db:
            db.execute("UPDATE niche_research SET expires='2000-01-01T00:00:00+00:00'")
        return facts
    monkeypatch.setattr(module, "assess_research_candidate", expire)
    with pytest.raises(ValueError, match="истек|изменил|недоступ"):
        service.courses.approve("main", candidate["id"], candidate["version"])
    assert service.courses.state("main")["active"] is None


def test_provided_media_requirement_rejects_ids_in_inactive_asset_setting(configured):
    service, profile, _ = configured
    config = service.config()
    story = config.channels[0].production.story
    assert story["image_asset_ids"]
    story["image_provider"] = "demo"
    service.save_config(config.model_dump())
    facts = assess_course(service, "main", {**profile["production_requirements"], "media_origin": "provided"})
    assert not facts["admissible"], "Inactive image_asset_ids do not become inputs of the demo renderer"


def test_recurring_subject_requirement_rejects_style_only_reference(configured, monkeypatch):
    service, profile, _ = configured
    config = service.config()
    story = config.channels[0].production.story
    story["visual_references"] = [{"asset_id": story["image_asset_ids"][0], "role": "style", "version": 1}]
    service.save_config(config.model_dump())
    # Isolate the requirements gate from provider account/readiness validation:
    # even a working image provider cannot turn a style reference into a subject.
    monkeypatch.setattr("studio.pipelines.assess_pipeline", lambda *args, **kwargs: {"reasons": [], "unknowns": [], "motion": "camera", "status": "ready_for_authorized_attempt"})
    facts = assess_course(service, "main", {**profile["production_requirements"], "recurring_subject_required": True})
    assert not facts["admissible"], "A style reference alone does not establish a recurring subject"


def test_production_changed_during_readiness_stops_before_course_model_call(configured, monkeypatch):
    service, profile, _ = configured
    import autotube.course_feasibility as module
    original = module.assess_course
    changed = []
    def change_production(*args, **kwargs):
        facts = original(*args, **kwargs)
        if not changed:
            assert facts["admissible"], facts
            config = service.config()
            config.channels[0].production.story.update(image_provider="fal", image_asset_ids=[], paid_generation_approved=False)
            service.save_config(config.model_dump())
            changed.append(True)
        return facts
    monkeypatch.setattr(module, "assess_course", change_production)
    called = []
    monkeypatch.setattr(Workflow, "call", lambda *args: called.append(True) or profile)
    with pytest.raises(ValueError, match="измен|недоступ"):
        service.courses.propose("main", method="api", approve_if_trusted=False)
    assert not called, "Current production prerequisites must be rechecked before the editorial request"
