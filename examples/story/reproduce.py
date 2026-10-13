"""Reproduce the free narrated Story demo and a source-cache-preserving 4K export."""
from __future__ import annotations

import argparse
from pathlib import Path

from autotube.story import demo_config, run_story
from studio.runtime import JobContext, atomic_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.output.resolve()
    project = demo_config()
    results = {}
    for resolution, folder in (("720p", "720p"), ("2160p", "4k")):
        config = project.model_copy(update={"output_resolution": resolution})
        ctx = JobContext(root, "demo-" + folder, lambda _: None, lambda: False,
                         lambda value, stage, message: print(f"{value:6.1%} {stage}: {message}", flush=True))
        result = run_story(config, root / folder, ctx)
        results[folder] = {"output": str(root / folder / result["output"]),
                           "duration": result["duration"], "cache_hits": result["cache_hits"]}
    if results["4k"]["cache_hits"] != {"audio": 4, "images": 4, "motion": 4}:
        raise RuntimeError("4K export did not reuse every source scene.")
    atomic_json(root / "reproduction.json", results)
    print("Verified 720p and 4K Story:", root)


if __name__ == "__main__":
    main()
