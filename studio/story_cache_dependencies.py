"""Record exact native Story cache dependencies without enumerating other jobs.

This receipt describes bytes read or committed during one render. It grants no
generation, billing or publication permission and never imports any cache.
"""
from __future__ import annotations

from contextvars import ContextVar
import hashlib
import json
from pathlib import Path
import re

from .paths import contained_file

_active = ContextVar('story_cache_dependencies', default=None)


def _sha(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk:=stream.read(1024*1024):value.update(chunk)
    return value.hexdigest()


class Capture:
    def __init__(self, directory):
        self.root=Path(directory).absolute()/'cache'/'story'
        self.entries={}
        self.token=None

    def __enter__(self):
        self.token=_active.set(self)
        return self

    def __exit__(self,*_):
        _active.reset(self.token)

    def record(self,directory):
        directory=Path(directory).absolute()
        try:relative=directory.relative_to(self.root).as_posix()
        except ValueError:raise ValueError('Story cache dependency lies outside its native store') from None
        manifest_path=contained_file(self.root,relative+'/manifest.json')
        manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        files={}
        for name,expected in manifest['files'].items():
            if Path(name).name!=name or name in {'.','..','manifest.json'}:
                raise ValueError('Story cache dependency has an unsafe filename')
            path=contained_file(directory,name)
            if not isinstance(expected,str) or not re.fullmatch(r'[a-f0-9]{64}',expected):
                raise ValueError('Story cache dependency has an invalid checksum')
            # The native cache read/write verifies consumed bytes. The export
            # must verify them again; recording does not add a second full I/O
            # pass to every potentially large motion clip during normal work.
            files[name]={'sha256':expected,'bytes':path.stat().st_size}
        self.entries[relative]={'directory':relative,'manifest_sha256':_sha(manifest_path),'files':files}

    def document(self):
        entries=[self.entries[key] for key in sorted(self.entries)]
        value={'schema_version':1,'scope':'exact_native_story_cache_dependencies','entries':entries}
        value['digest']=hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        return value


def record(directory):
    active=_active.get()
    if active is not None:active.record(directory)
