"""Resolve imported font bytes and offline glyph fallback without OS font identity."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import unicodedata
import zipfile

from filelock import FileLock
from fontTools.ttLib import TTFont
from PIL import ImageFont

from .paths import resource_root

VERSION = 'imported-subtitle-fonts-v1'
FILES = {'DejaVu Sans': 'DejaVuSans.ttf', 'Noto Sans Arabic': 'NotoSansArabic-Regular.ttf',
         'Noto Sans CJK SC': 'NotoSansCJK-Regular.ttc', 'Noto Sans Hebrew': 'NotoSansHebrew-Regular.ttf',
         'Noto Sans Devanagari': 'NotoSansDevanagari-Regular.ttf'}


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@dataclass(frozen=True)
class FontBundle:
    directory: Path
    source: Path
    family: str
    alias: str
    source_sha256: str
    identity: str
    asset_id: str

    def evidence(self):
        return {'version': VERSION, 'source_sha256': self.source_sha256,
                'family': self.family, 'render_family': self.alias, 'bundle_identity': self.identity}

    def export(self, output_dir, families):
        """Keep a downloaded ASS usable outside the application's font cache."""
        filenames={'imported-'+self.source_sha256+self.source.suffix.lower(), FILES['DejaVu Sans']}
        filenames.update(FILES[name] for name in families if name in FILES)
        filenames.update(path.name for path in self.directory.glob('*LICENSE.txt'))
        path=Path(output_dir)/'subtitle-fonts.zip'
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as archive:
            for name in sorted(filenames):
                info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
                info.compress_type=zipfile.ZIP_DEFLATED
                info.external_attr=0o644 << 16
                archive.writestr(info,(self.directory/name).read_bytes())
            info=zipfile.ZipInfo('font-manifest.json',date_time=(1980,1,1,0,0,0))
            archive.writestr(info,json.dumps({**self.evidence(),'files':{name:sha(self.directory/name) for name in sorted(filenames)},
                'usage':'Extract beside captions.ass; pass the extracted directory as FFmpeg ass fontsdir. Original imported font bytes are unchanged in the asset library.'},ensure_ascii=False,sort_keys=True).encode('utf-8'))
        return path.name


def prepare_imported_font(style, ctx) -> FontBundle | None:
    if not style or not style.font_asset:
        return None
    asset = ctx.asset(style.font_asset)
    if not asset or asset.get('metadata', {}).get('type') != 'font':
        raise ValueError('Импортированный шрифт должен быть проверенным TTF/OTF.')
    source = Path(asset['path'])
    if not source.is_file() or source.suffix.lower() not in {'.ttf', '.otf'}:
        raise ValueError('Исходный файл импортированного шрифта недоступен.')
    source_hash = sha(source)
    if source_hash != asset.get('hash'):
        raise ValueError('Байты импортированного шрифта изменились. Импортируйте новую версию явно.')
    with TTFont(source, recalcTimestamp=False) as font:
        family = font['name'].getDebugName(1)
        if not family:
            raise ValueError('Не удалось прочитать семейство импортированного шрифта.')
    # Keep the runtime family below Windows' legacy 31-character name limit.
    # The bundle identity and source guard still use the entire SHA-256.
    alias = 'Feln' + source_hash[:26]
    bundled = resource_root() / 'assets' / 'fonts'
    manifest = {p.name: sha(p) for p in sorted(bundled.iterdir()) if p.is_file()}
    identity = hashlib.sha256(json.dumps([VERSION, source_hash, manifest], sort_keys=True).encode()).hexdigest()
    root = Path(ctx.data_dir) / 'cache' / 'subtitle-fonts'
    root.mkdir(parents=True, exist_ok=True)
    directory = root / identity
    with FileLock(str(root / (identity + '.lock')), timeout=60):
        marker = directory / 'font-manifest.json'
        try:
            recorded = json.loads(marker.read_text(encoding='utf-8'))
            expected_files=set(manifest)|{'imported-'+source_hash+source.suffix.lower()}
            valid = recorded['identity'] == identity and isinstance(recorded['files'], dict) and set(recorded['files']) == expected_files
            valid = valid and {p.name for p in directory.iterdir()} == expected_files | {'font-manifest.json'}
            valid = valid and all((directory / name).is_file() and sha(directory / name) == digest
                                  for name,digest in recorded['files'].items())
            valid = valid and recorded['source_sha256'] == source_hash
            valid = valid and recorded['render_family'] == alias and all(recorded['files'][name] == digest for name,digest in manifest.items())
        except (OSError, ValueError, KeyError, TypeError):
            valid = False
        if not valid:
            # Only a derived runtime copy is renamed. Original bytes, metadata and
            # user-facing family remain unchanged. The hash-specific internal name
            # prevents installed or imported same-family fonts from replacing it.
            with tempfile.TemporaryDirectory(dir=root, prefix='building-') as temporary:
                stage = Path(temporary)
                for name in manifest:
                    shutil.copyfile(bundled / name, stage / name)
                target = stage / ('imported-' + source_hash + source.suffix.lower())
                with TTFont(source, recalcTimestamp=False) as font:
                    for record in font['name'].names:
                        if record.nameID in {1, 4, 6, 16, 21}:
                            record.string = alias.encode(record.getEncoding())
                    font.save(target)
                hashes = {p.name: sha(p) for p in stage.iterdir() if p.is_file()}
                (stage / 'font-manifest.json').write_text(json.dumps({'identity': identity, 'source_sha256': source_hash,
                    'render_family': alias, 'files': hashes}, sort_keys=True), encoding='utf-8')
                # Replace each derived file atomically; concurrent readers must
                # never observe a partially copied font. The manifest is last.
                # This touches only disposable cache, never the original asset.
                directory.mkdir(exist_ok=True)
                expected = {path.name for path in stage.iterdir()}
                for stale in directory.iterdir():
                    if stale.name not in expected:
                        if stale.is_dir() and not stale.is_symlink():
                            shutil.rmtree(stale)
                        else:
                            stale.unlink()
                for path in sorted(stage.iterdir(), key=lambda path: path.name == 'font-manifest.json'):
                    os.replace(path, directory / path.name)
    if sha(source) != source_hash:
        raise ValueError('Исходный шрифт изменился во время подготовки.')
    return FontBundle(directory, source, family, alias, source_hash, identity, style.font_asset)


@lru_cache(maxsize=64)
def _coverage(path, digest):
    with TTFont(path, fontNumber=0) as font:
        return frozenset((font.getBestCmap() or {}).keys())


class ImportedLayout:
    """Measure the same font runs emitted to libass, retaining logical text."""
    def __init__(self, bundle: FontBundle, size):
        self.bundle, self.size = bundle, size
        from .subtitles import fallback_ass_scale
        self.sources = {bundle.alias: bundle.directory/('imported-'+bundle.source_sha256+bundle.source.suffix.lower()), **{name: bundle.directory / filename for name, filename in FILES.items()}}
        self.hashes = {name: sha(path) for name, path in self.sources.items()}
        self.coverage = {name: _coverage(str(path), self.hashes[name]) for name, path in self.sources.items()}
        self.scales = {name: fallback_ass_scale(name, 'DejaVu Sans') if name != bundle.alias else 1.0 for name in self.sources}
        self.measuring = {}
        for name, path in self.sources.items():
            large = ImageFont.truetype(str(path), 1024)
            cell = sum(large.getmetrics())
            # ASS sizes the font cell; Pillow sizes the em. Measure in the same
            # units with fractional scaling rather than rounding tiny fonts.
            self.measuring[name] = (large, size * self.scales[name] / cell)
        self.used = set()

    def runs(self, text):
        from .subtitles import graphemes, text_script
        runs = []
        for cluster in graphemes(text):
            visible = {ord(char) for char in cluster if not char.isspace() and unicodedata.category(char) != 'Cf'}
            if not visible:
                family = runs[-1][0] if runs else self.bundle.alias
            else:
                preferred = {'cjk': 'Noto Sans CJK SC', 'rtl': 'Noto Sans Arabic',
                             'hebrew': 'Noto Sans Hebrew', 'devanagari': 'Noto Sans Devanagari'}.get(text_script(cluster), 'DejaVu Sans')
                order = [self.bundle.alias, preferred, *FILES]
                family = next((name for name in order if visible <= self.coverage[name]), None)
                if family is None:
                    raise ValueError('Нет доступного шрифта для символов: ' + ', '.join(f'U+{value:04X}' for value in sorted(visible)))
            if runs and runs[-1][0] == family:
                runs[-1] = (family, runs[-1][1] + cluster)
            else:
                runs.append((family, cluster))
        return runs

    def getlength(self, text):
        return sum(self.measuring[family][0].getlength(run) * self.measuring[family][1]
                   for family, run in self.runs(text))

    def ass(self, escaped, fitted):
        # The caller has already escaped literal source braces/backslashes.
        # Preserve karaoke, color and animation tags verbatim; only font runs
        # are added around logical text, never rewritten or reordered.
        result = []
        for token in re.split(r'(\{[^}]*\}|\\N)', escaped):
            if not token or token.startswith('{') or token == r'\N':
                result.append(token)
                continue
            for family, text in self.runs(token):
                self.used.add(family)
                result.append('{\\fn' + family + '\\fs' + f'{fitted*self.scales[family]:.2f}' + '}' + text)
        return ''.join(result)

    def evidence(self):
        return [name if name != self.bundle.alias else self.bundle.family for name in sorted(self.used)]
