"""Physical image variants with HTTP fixtures; no external paid API is invoked."""
import base64
from datetime import datetime, timezone
import hashlib
import io
import json

from fastapi.testclient import TestClient
import httpx
from PIL import Image
import pytest

from autotube.models import StoryConfig
from studio.api import create_app
from studio.cloud import BudgetLedger
from studio.openai_images import image_allowance_scope
from studio.runtime import atomic_json
from test_local_images_v7 import snapshot, connected, fixture_worker


def hashfile(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def project(tmp_path, monkeypatch):
    app = create_app(tmp_path)
    store = app.state.store
    monkeypatch.setenv("OPENAI_API_KEY", "offline-variant-contract")
    original = tmp_path / "assets" / "source.png"
    Image.new("RGB", (256, 256), "#305076").save(original)
    config = StoryConfig(script_text="The gate opens. A light glows.", generation_count=2,
                         story_blocks=[{"block_id": "gate", "text": "The gate opens.", "visual_prompt": "An open gate."},
                                       {"block_id": "light", "text": "A light glows.", "visual_prompt": "A bright light."}],
                         image_provider="openai", image_size_mode="custom", image_width=256, image_height=256,
                         max_video_budget_usd=1, paid_generation_approved=True,
                         openai_image={"request_cost_usd": .1, "full_cost_allowance_confirmed": True,
                                       "price_verified_at": datetime.now(timezone.utc).isoformat()})
    config.openai_image.allowance_scope = image_allowance_scope(config.openai_image, width=256, height=256)
    job = store.enqueue({"mode": "story", "kind": "automatic", "config": config.model_dump()})
    store.finish_job(job["id"], "completed", result={"fixture": "saved scene cards"})
    root = tmp_path / "jobs" / job["id"]
    root.mkdir()
    scenes = [{"id": f"scene-{index+1:03d}", "block_id": block.block_id, "narration": block.text,
               "visual_prompt": block.visual_prompt, "heading": block.block_id, "duration": 2,
               "image": {"path": str(original), "sha256": hashfile(original), "cache_key": "saved-image-key"},
               "voice": {}, "clips": []} for index, block in enumerate(config.story_blocks)]
    atomic_json(root / "blocks.json", {"scenes": scenes})
    return app, store, job, root, original, config


def endpoint(job):
    return f"/api/story/jobs/{job['id']}/scenes/gate/image-variants"


def payload(**changes):
    return {"batch_id": "test-batch-123", "count": 3, "expected_image_identity": "saved-image-key", "paid_approved": True, **changes}


def patch_transport(monkeypatch, transport):
    import studio.openai_images as adapter
    actual = adapter.generate_openai_image
    monkeypatch.setattr(adapter, "generate_openai_image", lambda *args, **kwargs: actual(*args, **kwargs, transport=httpx.MockTransport(transport)))


def image_response(index):
    output = io.BytesIO()
    Image.new("RGB", (256, 256), (40 + index * 35, 80, 150)).save(output, "PNG")
    return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(output.getvalue()).decode()}]})


def test_local_variants_generate_without_paid_approval_then_replay_without_runtime(project, connected, tmp_path, monkeypatch):
    app, store, job, root, original, config = project
    fixture_worker(tmp_path, monkeypatch)
    updated = config.model_copy(update={"image_provider": "local", "local_image": connected, "paid_generation_approved": False})
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (json.dumps(updated.model_dump(mode="json")), job["id"]))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        report = client.get(endpoint(job)).json()
        assert report["quote"]["batch_allowance_usd"] == 0 and not report["quote"]["errors"]
        response = client.post(endpoint(job), json=payload(count=2, paid_approved=False))
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "ready" and len(result["variants"]) == 2
        assert all(row["provider"] == "local_diffusers" for row in result["variants"])
        assert result["variants"][0]["asset"]["hash"] != result["variants"][1]["asset"]["hash"]
        monkeypatch.setattr("studio.local_images.generate_local_image", lambda *args, **kwargs: pytest.fail("Replay must not generate"))
        assert client.post(endpoint(job), json=payload(count=2, paid_approved=False)).json() == result
        assert BudgetLedger(tmp_path).summary(job["id"])["operation_count"] == 0


@pytest.fixture
def committed_local_variant_crash(project, connected, tmp_path, monkeypatch):
    """Real fixture child commits its PNG/receipt, then batch journal is lost."""
    import studio.story_variants as variants
    app, store, job, root, original, config = project
    fixture_worker(tmp_path, monkeypatch)
    config = config.model_copy(update={"image_provider": "local", "local_image": connected, "paid_generation_approved": False})
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (config.model_dump_json(), job["id"]))
    original_digest = variants._digest
    def crash(path):
        if path.name == "variant-1.png":
            raise SystemExit("Fixture hard exit after adapter receipt, before batch digest")
        return original_digest(path)
    monkeypatch.setattr(variants, "_digest", crash)
    with pytest.raises(SystemExit):
        variants.generate_variants(app.state.data_dir, store, job["id"], "gate", payload(count=1, paid_approved=False))
    monkeypatch.setattr(variants, "_digest", original_digest)
    path = variants._batch_root(root, "gate") / "test-batch-123/batch.json"
    saved = json.loads(path.read_text())
    assert saved["variants"][0]["local_image_request"]["cache_key"]
    assert "output_sha256" not in saved["variants"][0]
    cache = tmp_path / "cache/local-images"
    receipts = list(cache.glob("*.json"))
    assert len(receipts) == 1
    config.local_image.python = "/removed/runtime"
    config.local_image.model_dir = "/removed/weights"
    # Also alter current generation settings to prove recovery uses the saved
    # request, rather than a mutable job recipe or recomputation.
    config.local_image.steps += 1
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (config.model_dump_json(), job["id"]))
    for name in ("generate_local_image", "inspect_model", "_runtime"):
        monkeypatch.setattr("studio.local_images." + name, lambda *args, **kwargs: pytest.fail("Receipt recovery must not probe models or generate"))
    return project, path, receipts[0]


@pytest.mark.parametrize("missing_output", [False, True])
def test_local_variant_recovers_committed_receipt_before_batch_hash_without_runtime(committed_local_variant_crash, missing_output):
    from studio.story_variants import recover_variants
    project, path, receipt = committed_local_variant_crash
    app, store, job, root, original, config = project
    output = path.parent / "variant-1.png"
    expected = output.read_bytes()
    if missing_output:
        output.unlink()
    result = recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    assert result["status"] == "ready" and result["count"] == 1
    assert output.read_bytes() == expected
    row = result["variants"][0]
    assert row["provider"] == "local_diffusers" and row["asset"]["hash"] == hashlib.sha256(expected).hexdigest()
    with store.connection() as db:
        before = db.execute("SELECT count(*) FROM assets").fetchone()[0]
    assert recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123") == result
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM assets").fetchone()[0] == before
    assert BudgetLedger(app.state.data_dir).summary(job["id"])["operation_count"] == 0


@pytest.mark.parametrize("damage", ["receipt_hash", "receipt_identity", "missing_receipt", "cache_bytes", "destination_changed", "batch_recipe"])
def test_local_variant_recovery_rejects_damage_without_overwriting_or_generating(committed_local_variant_crash, damage):
    from studio.story_variants import recover_variants
    project, path, receipt = committed_local_variant_crash
    app, store, job, root, original, config = project
    cache_image = receipt.with_suffix(".png")
    output = path.parent / "variant-1.png"
    if damage in {"receipt_hash", "receipt_identity"}:
        saved = json.loads(receipt.read_text())
        if damage == "receipt_hash": saved["sha256"] = "0" * 64
        else: saved["identity"]["prompt"] = "A different scene"
        atomic_json(receipt, saved)
    elif damage == "missing_receipt": receipt.unlink()
    elif damage == "cache_bytes": cache_image.write_bytes(b"corrupt fixture")
    elif damage == "destination_changed": Image.new("RGB", (256, 256), "red").save(output)
    else:
        saved = json.loads(path.read_text()); saved["recipe_hash"] = "0" * 64; atomic_json(path, saved)
    preserved = output.read_bytes()
    result = recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    assert result["status"] == "failed" and result["variants"][0]["error"]
    assert "asset" not in result["variants"][0]
    assert output.read_bytes() == preserved


def test_local_variant_known_batch_hash_recovers_without_deleted_secondary_cache(committed_local_variant_crash):
    from studio.story_variants import recover_variants
    project, path, receipt = committed_local_variant_crash
    app, store, job, root, original, config = project
    saved = json.loads(path.read_text())
    saved["variants"][0]["output_sha256"] = hashfile(path.parent / "variant-1.png")
    atomic_json(path, saved)
    receipt.with_suffix(".png").unlink()
    receipt.unlink()
    changed = store.job(job["id"])["config"]
    changed["image_provider"] = "openai"
    changed["openai_image"]["output_format"] = "jpeg"
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (json.dumps(changed), job["id"]))
    result = recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    assert result["status"] == "ready"
    assert result["variants"][0]["provider"] == "local_diffusers"
    assert result["variants"][0]["asset"]["hash"] == saved["variants"][0]["output_sha256"]


def test_generated_faceless_variants_use_nested_frozen_story_config(project):
    app, store, job, root, original, config = project
    config = config.model_copy(update={"image_provider": "demo", "mode": "faceless"})
    saved = {"mode": "faceless", "faceless": {"source_mode": "generated", "story_config": config.model_dump(mode="json")}}
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET mode='faceless', config=? WHERE id=?", (json.dumps(saved), job["id"]))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        report = client.get(endpoint(job)).json()
        assert report["quote"]["provider"] == "demo" and not report["quote"]["errors"]
        response = client.post(endpoint(job), json=payload(count=1, paid_approved=False))
        assert response.status_code == 200 and response.json()["status"] == "ready", response.text
        assert store.job(job["id"])["config"] == saved


def test_paused_scene_replays_existing_variants_but_rejects_new_batch(project):
    app, store, job, root, original, config = project
    config = config.model_copy(update={"image_provider": "demo"})
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (config.model_dump_json(), job["id"]))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        result = client.post(endpoint(job), json=payload(count=1, paid_approved=False)).json()
        assert result["status"] == "ready"
        with store.connection(write=True) as db:
            db.execute("UPDATE jobs SET status='paused' WHERE id=?", (job["id"],))
        assert client.post(endpoint(job), json=payload(count=1, paid_approved=False)).json() == result
        assert client.post(endpoint(job), json=payload(batch_id="new-paused-batch", count=1, paid_approved=False)).status_code == 409


def test_shared_job_revision_lock_rejects_variants_and_unsettled_guard_is_readonly(project):
    from filelock import FileLock
    from studio.story_variants import assert_variants_settled, _batch_root
    from studio.store import Conflict
    app, store, job, root, original, config = project
    with FileLock(str(root / ".story-config.lock")):
        with TestClient(app, headers={"X-Felinema": "1"}) as client:
            response = client.post(endpoint(job), json=payload())
            assert response.status_code == 409 and "не отправлен" in response.text
    path = _batch_root(root, "gate") / "uncertain-test" / "batch.json"
    atomic_json(path, {"status": "outcome_unknown"})
    before = path.read_bytes()
    with pytest.raises(Conflict, match="неопределённый"):
        assert_variants_settled(app.state.data_dir, job["id"])
    assert path.read_bytes() == before


def test_variants_reserve_whole_batch_then_register_real_images_and_replay_keylessly(project, monkeypatch):
    app, store, job, root, original, config = project
    original_hash, scene_hash = hashfile(original), hashfile(root / "blocks.json")
    calls = []
    def transport(request):
        body = json.loads(request.content)
        assert request.url == "https://api.openai.com/v1/images/generations"
        assert body["n"] == 1 and body["prompt"] == "An open gate."
        ledger = BudgetLedger(app.state.data_dir)
        assert ledger.summary(job["id"])["total_accounted_usd"] == .3
        with ledger.connect() as db:
            hold = dict(db.execute("SELECT * FROM operations WHERE stage='image_variants_hold'").fetchone())
        assert hold["reservation_micros"] == (2 - len(calls)) * 100000
        calls.append(request)
        return image_response(len(calls))
    patch_transport(monkeypatch, transport)
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        report = client.get(endpoint(job) + "?count=3").json()
        assert report["quote"]["batch_allowance_usd"] == .3
        response = client.post(endpoint(job), json=payload())
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "ready", result
        assert len(result["variants"]) == len(calls) == 3
        assert len({row["asset"]["hash"] for row in result["variants"]}) == 3
        chosen = result["variants"][1]["asset"]
        downloaded = client.get(chosen["url"])
        with Image.open(io.BytesIO(downloaded.content)) as image:
            assert image.size == (256, 256)
        selected = config.model_copy(deep=True)
        selected.story_blocks[0].image_asset_id = chosen["id"]
        assert selected.generation_count == 2 and selected.story_blocks[1] == config.story_blocks[1]
        assert selected.story_blocks[0].text == config.story_blocks[0].text
        assert hashfile(original) == original_hash and hashfile(root / "blocks.json") == scene_hash
        assert store.job(job["id"])["config"] == config.model_dump(mode="json")
        before = BudgetLedger(app.state.data_dir).summary(job["id"])
        monkeypatch.delenv("OPENAI_API_KEY")
        monkeypatch.setattr("studio.openai_images.generate_openai_image", lambda *args, **kwargs: pytest.fail("Replay must not enter image adapter"))
        repeated = client.post(endpoint(job), json=payload(paid_approved=False))
        assert repeated.status_code == 200 and repeated.json() == result
        assert client.get(endpoint(job)).json()["batches"][0] == result
        assert BudgetLedger(app.state.data_dir).summary(job["id"]) == before
        assert len(calls) == 3


def test_full_batch_budget_failure_prevents_first_request(project, monkeypatch):
    app, store, job, root, original, config = project
    ledger = BudgetLedger(app.state.data_dir)
    ledger.reserve(request_hash="earlier-voice", job_id=job["id"], scene_id=None, stage="tts", provider="fixture", model="fixture", endpoint="fixture", amount_usd=.8, budget_usd=1)
    patch_transport(monkeypatch, lambda request: pytest.fail("Insufficient full batch budget must send zero requests"))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        response = client.post(endpoint(job), json=payload())
        assert response.status_code == 409 and "Бюджет" in response.text
    assert ledger.summary(job["id"])["total_accounted_usd"] == .8
    saved = [json.loads(path.read_text()) for path in (root / "image-variants").glob("*/*/batch.json")]
    assert len(saved) == 1 and saved[0]["status"] == "failed" and saved[0]["variants"] == []


def test_unknown_first_variant_keeps_actual_reserve_and_never_submits_remainder(project, monkeypatch):
    app, store, job, root, original, config = project
    calls = []
    def lost(request):
        calls.append(request)
        raise httpx.ReadTimeout("Offline fixture unknown outcome", request=request)
    patch_transport(monkeypatch, lost)
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        result = client.post(endpoint(job), json=payload()).json()
        assert result["status"] == "outcome_unknown" and len(calls) == 1
        summary = BudgetLedger(app.state.data_dir).summary(job["id"])
        assert summary["total_accounted_usd"] == .1 and len(summary["unknown_operations"]) == 1
        assert client.post(endpoint(job), json=payload()).json() == result
        assert client.post(endpoint(job), json=payload(batch_id="another-batch-456")).status_code == 409
        assert len(calls) == 1


def test_corrupt_variant_is_unavailable_and_source_files_are_never_overwritten(project, monkeypatch):
    app, store, job, root, original, config = project
    patch_transport(monkeypatch, lambda request: image_response(1))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        result = client.post(endpoint(job), json=payload(count=1)).json()
        from pathlib import Path
        asset = store.asset(result["variants"][0]["asset"]["id"])
        Path(asset["path"]).write_bytes(b"externally changed image")
        monkeypatch.setattr("studio.openai_images.generate_openai_image", lambda *args, **kwargs: pytest.fail("Corruption must not trigger paid regeneration"))
        repeated = client.post(endpoint(job), json=payload(count=1)).json()
        assert repeated["variants"][0]["status"] == "unavailable"
        assert "asset" not in repeated["variants"][0]
        assert Path(asset["path"]).read_bytes() == b"externally changed image"
        assert original.is_file()


@pytest.mark.parametrize("change,status", [({"count": 5}, 422), ({"count": True}, 422), ({"batch_id": "../outside"}, 422), ({"expected_image_identity": "stale"}, 409), ({"paid_approved": False}, 400), ({"paid_approved": "yes"}, 422)])
def test_invalid_or_unapproved_new_batch_never_calls_provider(project, monkeypatch, change, status):
    app, store, job, root, original, config = project
    patch_transport(monkeypatch, lambda request: pytest.fail("Validation must precede HTTP"))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        response = client.post(endpoint(job), json=payload(**change))
        assert response.status_code == status, response.text


def test_local_demo_variants_are_real_distinct_png_with_zero_api_cost(project, monkeypatch):
    app, store, job, root, original, config = project
    updated = config.model_copy(update={"image_provider": "demo", "paid_generation_approved": False})
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (json.dumps(updated.model_dump()), job["id"]))
    patch_transport(monkeypatch, lambda request: pytest.fail("Procedural variants must be local"))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        response = client.post(endpoint(job), json=payload(paid_approved=False))
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "ready", result
        assert result["quote"]["batch_allowance_usd"] == 0
        assert len({row["asset"]["hash"] for row in result["variants"]}) == 3
        for row in result["variants"]:
            image = Image.open(io.BytesIO(client.get(row["asset"]["url"]).content))
            assert image.format == "PNG" and image.size == (256, 256)


def reference_config(store, job, original, config, provider="openai"):
    store.add_asset({"id": "object-reference", "name": "Brass object.png", "path": str(original), "hash": hashfile(original),
                     "category": "image", "metadata": {"type": "image", "width": 256, "height": 256}})
    updated = StoryConfig.model_validate({**config.model_dump(), "image_provider": provider,
                                         "visual_references": [{"asset_id": "object-reference", "role": "object", "sha256": hashfile(original)}]})
    updated.openai_image.allowance_scope = image_allowance_scope(updated.openai_image, width=256, height=256,
                                                               reference_sha256=[hashfile(original)], max_reference_count=1)
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (updated.model_dump_json(), job["id"]))
    return updated


def test_openai_variants_send_actual_reference_bytes_and_role_for_every_request(project, monkeypatch):
    app, store, job, root, original, config = project
    reference_config(store, job, original, config)
    calls = []
    def transport(request):
        assert request.url == "https://api.openai.com/v1/images/edits"
        assert original.read_bytes() in request.content
        assert b"object design, material, shape" in request.content
        assert b'name="n"\r\n\r\n1\r\n' in request.content
        calls.append(request)
        return image_response(len(calls))
    patch_transport(monkeypatch, transport)
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        response = client.post(endpoint(job), json=payload(count=2))
        assert response.status_code == 200 and response.json()["status"] == "ready", response.text
        assert response.json()["quote"]["reference_count"] == 1
    assert len(calls) == 2


def test_nano_variants_charge_actual_edit_endpoint_and_use_separate_single_image_requests(project, monkeypatch):
    import studio.story_variants as variants
    from studio.cloud import ProviderClient, set_model_tariff
    app, store, job, root, original, config = project
    updated = reference_config(store, job, original, config, provider="fal")
    updated.image_model = "fal-ai/nano-banana-pro"
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (updated.model_dump_json(), job["id"]))
    monkeypatch.setenv("FAL_KEY", "offline-fal-variant-key")
    for model, cost in [("fal-ai/nano-banana-pro", .1), ("fal-ai/nano-banana-pro/edit", .2)]:
        set_model_tariff(app.state.data_dir, model, usd=cost, unit="image_1k_2k", source="https://fal.ai", checked_at=datetime.now(timezone.utc).date().isoformat(), reviewed=True, usd_4k=cost*2)
    posts, uploads = [], []
    def transport(request):
        if request.url.host == "rest.fal.ai":
            return httpx.Response(200, json={"upload_url": "https://storage.googleapis.com/fal-test/signed", "file_url": "https://v3.fal.media/files/ref.png"})
        if request.method == "PUT":
            uploads.append(request)
            assert request.content == original.read_bytes()
            return httpx.Response(200)
        if request.method == "POST":
            assert str(request.url) == "https://queue.fal.run/fal-ai/nano-banana-pro/edit"
            body = json.loads(request.content)
            assert body["num_images"] == 1 and body["image_urls"] == ["https://v3.fal.media/files/ref.png"]
            assert "object design, material, shape" in body["prompt"]
            assert BudgetLedger(app.state.data_dir).summary(job["id"])["total_accounted_usd"] == .46
            posts.append(body)
            return httpx.Response(200, json={"request_id": f"fixture-{len(posts)}"})
        if request.url.host == "queue.fal.run":
            if request.url.path.endswith("/status"):
                return httpx.Response(200, json={"status": "COMPLETED"})
            return httpx.Response(200, json={"images": [{"url": f"https://v3.fal.media/files/output-{len(posts)}.png"}]})
        assert request.url.host == "v3.fal.media" and "Authorization" not in request.headers
        raw = io.BytesIO()
        Image.new("RGB", (256, 256), (35*len(posts), 80, 130)).save(raw, "PNG")
        return httpx.Response(200, content=raw.getvalue(), headers={"Content-Type": "image/png"})
    monkeypatch.setattr(variants, "ProviderClient", lambda *args, **kwargs: ProviderClient(*args, **kwargs, transport=httpx.MockTransport(transport)))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        response = client.post(endpoint(job), json=payload(count=2))
        assert response.status_code == 200 and response.json()["status"] == "ready", response.text
        assert response.json()["quote"]["model"].endswith("/edit")
        assert response.json()["quote"]["batch_allowance_usd"] == .46
    assert len(posts) == 2 and posts[0]["seed"] != posts[1]["seed"]
    assert len(uploads) == 1


def test_cancel_is_nonblocking_and_recovers_accepted_openai_response_without_http(project, monkeypatch):
    import threading
    from studio.story_variants import generate_variants
    app, store, job, root, original, config = project
    entered, release = threading.Event(), threading.Event()
    calls, results = [], []
    def transport(request):
        calls.append(request); entered.set()
        assert release.wait(5)
        return image_response(1)
    patch_transport(monkeypatch, transport)
    worker = threading.Thread(target=lambda: results.append(generate_variants(app.state.data_dir, store, job["id"], "gate", payload())), daemon=True)
    worker.start()
    assert entered.wait(5)
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        cancelled = client.post(endpoint(job) + "/test-batch-123/cancel")
        assert cancelled.status_code == 200 and cancelled.json()["provider_cancel_sent"] is False
        # Recovery must never block behind the active batch or enter an adapter.
        assert client.post(endpoint(job) + "/test-batch-123/recover").status_code == 409
        release.set(); worker.join(5)
        assert not worker.is_alive()
        assert len(calls) == 1 and results[0]["status"] == "cancelled"
        assert results[0]["count"] == 3
        summary = BudgetLedger(app.state.data_dir).summary(job["id"])
        assert summary["total_accounted_usd"] == .1 and summary["batch_reserved_usd"] == 0
        monkeypatch.delenv("OPENAI_API_KEY")
        monkeypatch.setattr("studio.openai_images.generate_openai_image", lambda *args, **kwargs: pytest.fail("Recovery cannot call an adapter"))
        recovered = client.post(endpoint(job) + "/test-batch-123/recover").json()
        assert recovered["status"] == "partial" and recovered["count"] == 3
        assert recovered["variants"][0]["status"] == "ready"
        assert client.get(recovered["variants"][0]["asset"]["url"]).status_code == 200
        assert client.post(endpoint(job), json=payload(paid_approved=False)).json() == recovered
        assert len(calls) == 1
        assert BudgetLedger(app.state.data_dir).summary(job["id"])["total_accounted_usd"] == .1


def test_cancel_before_first_request_uses_no_reservation_or_provider(project, monkeypatch):
    app, store, job, root, original, config = project
    patch_transport(monkeypatch, lambda request: pytest.fail("Pre-cancelled batch cannot submit"))
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        assert client.post(endpoint(job) + "/test-batch-123/cancel").status_code == 200
        result = client.post(endpoint(job), json=payload()).json()
        assert result["status"] == "cancelled" and result["variants"] == []
    assert BudgetLedger(app.state.data_dir).summary(job["id"])["total_accounted_usd"] == 0


def test_cancel_between_images_preserves_ready_variant_and_stops_next_request(project, monkeypatch):
    import studio.story_variants as variants
    app, store, job, root, original, config = project
    calls = []
    patch_transport(monkeypatch, lambda request: calls.append(request) or image_response(1))
    original_register = variants._register_asset
    def register(*args, **kwargs):
        asset = original_register(*args, **kwargs)
        variants.cancel_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
        return asset
    monkeypatch.setattr(variants, "_register_asset", register)
    result = variants.generate_variants(app.state.data_dir, store, job["id"], "gate", payload())
    assert result["status"] == "cancelled" and len(calls) == 1
    assert len(result["variants"]) == 1 and result["variants"][0]["status"] == "ready"
    assert BudgetLedger(app.state.data_dir).summary(job["id"])["total_accounted_usd"] == .1


def test_fal_accepted_request_cancellation_sends_no_poll_or_provider_cancel(project, monkeypatch):
    import threading
    import studio.story_variants as variants
    from studio.cloud import ProviderClient, set_model_tariff
    from studio.providers import get_model
    app, store, job, root, original, config = project
    updated = config.model_copy(update={"image_provider": "fal", "image_model": "fal-ai/flux/schnell"})
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (updated.model_dump_json(), job["id"]))
    monkeypatch.setenv("FAL_KEY", "offline-fal-cancel")
    set_model_tariff(app.state.data_dir, updated.image_model, usd=.1, unit=get_model(updated.image_model)["price"]["unit"], source="https://fal.ai", checked_at=datetime.now(timezone.utc).date().isoformat(), reviewed=True)
    entered, release = threading.Event(), threading.Event()
    calls, results = [], []
    def transport(request):
        calls.append(request)
        assert request.method == "POST" and str(request.url) == "https://queue.fal.run/fal-ai/flux/schnell"
        entered.set(); assert release.wait(5)
        return httpx.Response(200, json={"request_id": "accepted-before-local-cancel"})
    monkeypatch.setattr(variants, "ProviderClient", lambda *args, **kwargs: ProviderClient(*args, **kwargs, transport=httpx.MockTransport(transport)))
    worker = threading.Thread(target=lambda: results.append(variants.generate_variants(app.state.data_dir, store, job["id"], "gate", payload(count=2))), daemon=True)
    worker.start(); assert entered.wait(5)
    variants.cancel_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    release.set(); worker.join(5)
    assert not worker.is_alive() and len(calls) == 1
    assert results[0]["status"] == "outcome_unknown"
    summary = BudgetLedger(app.state.data_dir).summary(job["id"])
    assert summary["total_accounted_usd"] == .115 and summary["batch_reserved_usd"] == 0
    monkeypatch.setattr(variants, "ProviderClient", lambda *args, **kwargs: pytest.fail("Read-only recovery cannot enter a provider client"))
    recovered = variants.recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    assert recovered["status"] == "outcome_unknown" and len(calls) == 1


def test_crash_after_verified_download_recovers_file_without_new_requests(project, monkeypatch):
    import studio.story_variants as variants
    app, store, job, root, original, config = project
    calls = []
    patch_transport(monkeypatch, lambda request: calls.append(request) or image_response(1))
    original_register = variants._register_asset
    monkeypatch.setattr(variants, "_register_asset", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("fixture registration interruption")))
    result = variants.generate_variants(app.state.data_dir, store, job["id"], "gate", payload(count=1))
    assert result["status"] == "failed" and len(calls) == 1
    monkeypatch.setattr(variants, "_register_asset", original_register)
    monkeypatch.setattr("studio.openai_images.generate_openai_image", lambda *args, **kwargs: pytest.fail("Downloaded recovery cannot enter adapter"))
    monkeypatch.delenv("OPENAI_API_KEY")
    recovered = variants.recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    assert recovered["status"] == "ready" and recovered["variants"][0]["asset"]["metadata"]["width"] == 256
    assert len(calls) == 1 and original.is_file()


def test_recovery_uses_ledger_verified_provider_cache_before_asset_registration(project, monkeypatch):
    import studio.story_variants as variants
    from studio.cloud import _hash
    app, store, job, root, original, config = project
    updated = config.model_copy(update={"image_provider": "fal", "image_model": "fal-ai/flux/schnell"})
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?", (updated.model_dump_json(), job["id"]))
    ledger = BudgetLedger(app.state.data_dir)
    hold, _ = ledger.reserve_batch(request_hash="crash-cache-hold", job_id=job["id"], amount_usd=.2, budget_usd=1)
    operation, _ = ledger.reserve(request_hash="crash-cache-image", job_id=job["id"], scene_id="variant-gate-test-batch-123-1", stage="image", provider="fal", model=updated.image_model,
                                  endpoint="fixture", amount_usd=.1, budget_usd=1, batch_credit_hash=hold["request_hash"])
    cached = app.state.data_dir / "provider-cache" / "verified.png"
    cached.parent.mkdir(); Image.new("RGB", (256, 256), "#a87624").save(cached)
    ledger.update(operation["operation_id"], status="downloaded", output_path=str(cached), output_hash=hashfile(cached))
    folder = root / "image-variants" / _hash("gate") / "test-batch-123"
    atomic_json(folder / "batch.json", {"job_id": job["id"], "batch_id": "test-batch-123", "block_id": "gate", "count": 2,
                "source_image_identity": "saved-image-key", "status": "generating", "budget_hold_request_hash": hold["request_hash"],
                "quote": {"provider": "fal", "width": 256, "height": 256}, "variants": [{"index": 0, "status": "generating"}]})
    monkeypatch.setattr(variants, "ProviderClient", lambda *args, **kwargs: pytest.fail("Recovery must be local"))
    result = variants.recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    assert result["status"] == "partial" and result["count"] == 2
    assert result["variants"][0]["asset"]["hash"] == hashfile(cached)
    assert ledger.summary(job["id"])["total_accounted_usd"] == .1
    assert ledger.summary(job["id"])["batch_reserved_usd"] == 0


def test_hard_exit_immediately_after_batch_reserve_keeps_recoverable_hold_identity(project, monkeypatch):
    import studio.story_variants as variants
    app, store, job, root, original, config = project
    class ProcessExit(BaseException):
        pass
    actual_reserve = BudgetLedger.reserve_batch
    def reserve_then_exit(self, **kwargs):
        actual_reserve(self, **kwargs)
        raise ProcessExit("fixture hard process exit before next instruction")
    monkeypatch.setattr(BudgetLedger, "reserve_batch", reserve_then_exit)
    patch_transport(monkeypatch, lambda request: pytest.fail("No first paid request before crash"))
    with pytest.raises(ProcessExit):
        variants.generate_variants(app.state.data_dir, store, job["id"], "gate", payload())
    ledger = BudgetLedger(app.state.data_dir)
    assert ledger.summary(job["id"])["batch_reserved_usd"] == .3
    recovered = variants.recover_variants(app.state.data_dir, store, job["id"], "gate", "test-batch-123")
    assert recovered["status"] == "failed" and recovered["variants"] == []
    assert ledger.summary(job["id"])["batch_reserved_usd"] == 0
    assert ledger.summary(job["id"])["total_accounted_usd"] == 0
