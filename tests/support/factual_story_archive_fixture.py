"""Build a real completed native-dispatch Story for the isolated browser group.

Editorial HTTP replies are declared synthetic fixtures. Media is produced by
actual eSpeak/FFmpeg. No real API key, network request, upload or payment is used.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]


def main():
    import pytest
    from test_factual_story_archives_v7 import completed_factual
    from studio.runtime import atomic_json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path,required=True,help='Fresh fixture directory; source/ must not exist')
    args=parser.parse_args();directory=args.directory.resolve()
    if (directory/'source').exists():raise ValueError('Refusing to reuse or overwrite existing source fixture data')
    directory.mkdir(parents=True,exist_ok=True)
    with pytest.MonkeyPatch.context() as patches:
        case=completed_factual(directory,patches)
    value={'job_id':case['job']['id'],'source_data':str(case['store'].directory),
           'scope':'Native _dispatch and actual eSpeak/FFmpeg; five synthetic editorial HTTP contract replies, no live truth or API quality claim'}
    atomic_json(directory/'source-info.json',value)
    print(json.dumps(value,ensure_ascii=False))
    return 0


if __name__=='__main__':raise SystemExit(main())
