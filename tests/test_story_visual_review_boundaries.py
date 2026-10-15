"""Independent review boundaries; real source bytes, no external model calls."""
import copy
import hashlib
import shutil

from PIL import Image

from autotube.models import StoryConfig
from autotube.story import demo_config
from studio.local_images import local_image_identity
from studio.story_visual_review import source_binding, visual_review_report
from studio.store import Store


def test_unused_cloud_model_field_cannot_waive_local_image_review(tmp_path):
    source = tmp_path / "cache" / "story" / "image" / "review-source" / "image.png"
    source.parent.mkdir(parents=True)
    Image.new("RGB", (160, 90), "red").save(source)
    config = demo_config().model_dump(mode="json")
    config.update(image_provider="local", animation_provider="camera", generation_count=1,
                  script_text="Красный куб стоит на столе.",
                  story_blocks=[{"block_id":"first", "text":"Красный куб стоит на столе.",
                                 "visual_prompt":"A red cube on a table", "image_seed":42, "motion_seed":42}])
    config["local_image"]["model_fingerprint"] = "a" * 64
    scene = {"block_id":"first", "image":{"path":str(source),
             "sha256":hashlib.sha256(source.read_bytes()).hexdigest()}, "clips":[]}
    config["story_blocks"][0]["visual_review"] = source_binding(tmp_path, "local-source", config, 0, config["story_blocks"][0], scene)
    draft = copy.deepcopy(config)
    draft["image_model"] = "fal-ai/nano-banana-pro"
    draft["script_text"] = draft["story_blocks"][0]["text"] = "Синий шар летит над океаном."
    # run_story uses model='local_diffusers' and this local identity. A field
    # intended for cloud models cannot change the actual retained PNG recipe.
    assert local_image_identity(StoryConfig.model_validate(config).local_image) == local_image_identity(StoryConfig.model_validate(draft).local_image)
    report = visual_review_report(draft, tmp_path)
    assert report["blocks"][0]["status"] == "requires_review"
    assert report["errors"]


def test_another_imported_id_with_identical_bytes_cannot_waive_review(tmp_path):
    store = Store(tmp_path)
    first = tmp_path / "assets" / "first.png"
    Image.new("RGB", (160, 90), "red").save(first)
    second = tmp_path / "assets" / "second.png"; shutil.copyfile(first, second)
    sha = hashlib.sha256(first.read_bytes()).hexdigest()
    for ident, path in (("first", first), ("second", second)):
        store.add_asset({"id":ident,"name":path.name,"path":str(path),"hash":sha,"category":"image","metadata":{}})
    config = demo_config().model_dump(mode="json")
    config.update(generation_count=1, script_text="Красный куб стоит.", animation_provider="camera",
                  story_blocks=[{"block_id":"first","text":"Красный куб стоит.","image_asset_id":"first"}])
    scene={"block_id":"first","image":{"path":str(first),"sha256":sha},"clips":[]}
    config["story_blocks"][0]["visual_review"]=source_binding(tmp_path,"source",config,0,config["story_blocks"][0],scene)
    config["script_text"]=config["story_blocks"][0]["text"]="Теперь синий шар летит."
    config["story_blocks"][0]["image_asset_id"]="second"
    report=visual_review_report(config,tmp_path)
    assert report["blocks"][0]["status"]=="requires_review"
    assert report["errors"]
