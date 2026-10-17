"""Build a fresh completed Story with real licensed TTF, eSpeak and FFmpeg.

The two-scene procedural media is a software transport fixture. It makes no
claim about paid image/I2V quality, factual accuracy, 4K or native Windows.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]


def main():
    from test_story_font_archives_v7 import build_completed_font
    from studio.runtime import atomic_json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path,required=True)
    args=parser.parse_args();root=args.directory.resolve()
    if (root/'source').exists():raise ValueError('Refusing to overwrite existing font Story fixture data')
    root.mkdir(parents=True,exist_ok=True)
    store,job,config,output,asset=build_completed_font(root/'source')
    value={'job_id':job['id'],'source_data':str(store.directory),'font_asset_id':asset['id'],
        'font_sha256':asset['hash'],'scope':'Real licensed TTF bytes, eSpeak, FFmpeg and native completed Story; no paid provider or artistic-quality claim'}
    atomic_json(root/'source-info.json',value);print(json.dumps(value,ensure_ascii=False))
    return 0


if __name__=='__main__':raise SystemExit(main())
