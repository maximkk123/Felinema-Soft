"""Render the prepared 20-scene Story using local narration and one genuine LTX clip."""
from pathlib import Path
import argparse
import json
import shutil
import sys

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO))
from autotube.models import StoryConfig
from autotube.story import run_story
from studio.media import probe
from studio.runtime import JobContext


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ltx-python', required=True)
    parser.add_argument('--model-dir', required=True)
    parser.add_argument('--device', choices=['auto', 'cpu', 'cuda'], default='cpu')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--resolution', choices=['480p', '720p', '1080p', '1440p', '2160p'], default='720p')
    parser.add_argument('--reuse-cache', type=Path, help='Existing data/cache/story directory; copied without modifying its source')
    parser.add_argument('--ffmpeg-threads', type=int, choices=[1, 2, 3, 4], default=1)
    args = parser.parse_args()
    source = Path(__file__).resolve().parent
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    data = output / 'data'
    if args.reuse_cache:
        shutil.copytree(args.reuse_cache, data / 'cache' / 'story', dirs_exist_ok=True)
    raw = json.loads((source / 'production.json').read_text(encoding='utf-8'))
    # Reproduction is a standalone local render, never a channel publication.
    raw.update(local_python=args.ltx_python, local_model_dir=args.model_dir,
               local_device=args.device, output_resolution=args.resolution,
               channel_id='', episode_id='')
    config = StoryConfig.model_validate(raw)
    assets = {}
    for index, asset_id in enumerate(config.image_asset_ids, 1):
        path = source / 'images' / f'scene-{index:03d}.png'
        assets[asset_id] = {'id': asset_id, 'name': path.name, 'path': str(path), 'metadata': probe(path)}
    context = JobContext(data, 'prepared-long-story', assets.get, lambda: False,
                         lambda value, stage, message: print(f'{value:.0%} {stage}: {message}', flush=True))
    run = context.run

    def limited_run(command, **kwargs):
        command = list(command)
        if Path(command[0]).name.startswith('ffmpeg'):
            for index, arg in enumerate(command[:-1]):
                if arg in {'-threads', '-filter_threads', '-filter_complex_threads'}:
                    command[index + 1] = str(args.ffmpeg_threads)
        return run(command, **kwargs)

    context.run = limited_run
    result = run_story(config, output / 'video', context)
    (output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(output / 'video' / 'output.mp4')


if __name__ == '__main__':
    main()
