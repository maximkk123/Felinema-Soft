"""Actual Native operation receipts, local output binding and current declarations.

A readable JSON file is evidence, not authority. Only the current render worker
can register its in-memory receipt; an imported archive cannot register a grant.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import json
import hashlib
from pathlib import Path
import sqlite3

from filelock import FileLock

from .asset_rights import AssetRights, assess, file_hash
from .paths import contained_file
from .runtime import atomic_json

CONTRACT = 'felinema-native-material-use-v1'
SEGMENT_CONTRACT = 'felinema-native-segment-material-use-v1'
MANIFEST = 'asset-usage.json'


class MaterialAuthorizationError(ValueError):
    """A new external mutation has no current exact material authorization."""


class NativeUsage:
    def __init__(self, ctx, config, timeline):
        self.ctx, self.timeline = ctx, timeline
        self.mode = config.mode
        self.uses, self.missing = [], []
        self.replaced_roles = set()
        self._observed_hashes = {}
        if config.mode not in {'general', 'edits', 'autocut'}:
            self.unknown('unsupported_production_route')
        if config.renderer.engine != 'native':
            self.unknown('adobe_output_has_no_material_closure')

    def unknown(self, reason):
        if reason not in self.missing:
            self.missing.append(reason)
        if getattr(self, '_segment_missing', None) is not None and reason not in self._segment_missing:
            self._segment_missing.append(reason)

    def use(self, asset, role, start, end, *, source_start=None, source_end=None,
            clock='content', loop=False):
        duration = self.timeline.final_duration if clock == 'final' else self.timeline.content_duration
        start, end = max(0., float(start)), min(duration, float(end))
        if end <= start:
            return
        try:
            digest = self.observed_hash(asset)
            if digest != asset.get('hash'):
                self.unknown('source_bytes_differ_from_import:'+asset['id'])
            self.uses.append({'asset_id':asset['id'], 'sha256':digest, 'role':role,
                              'clock':clock, 'start':start, 'end':end,
                              'source_start':source_start, 'source_end':source_end,
                              'source_looped':loop})
        except (OSError, KeyError):
            self.unknown('unresolved_actual_input:'+role)

    def observed_hash(self, asset):
        key=(asset['id'],str(Path(asset['path']).resolve()))
        if key not in self._observed_hashes:
            self._observed_hashes[key]=file_hash(asset['path'])
        return self._observed_hashes[key]

    def segment_start(self):
        self._segment_missing = []
        return len(self.uses)

    def segment_receipt(self, mark, key, path):
        value = {'contract':SEGMENT_CONTRACT, 'recipe_key':key, 'sha256':file_hash(path),
                 'uses':deepcopy(self.uses[mark:]), 'missing':self._segment_missing}
        self._segment_missing = None
        OutputBindings(self.ctx.data_dir).bind_segment(value)
        return value

    def reuse_segment(self, receipt, key, path):
        try:
            if (not isinstance(receipt, dict) or receipt.get('contract') != SEGMENT_CONTRACT
                    or receipt.get('recipe_key') != key or receipt.get('sha256') != file_hash(path)):
                raise ValueError('unverified_segment_receipt')
            if not OutputBindings(self.ctx.data_dir).verified_segment(receipt):
                raise ValueError('unbound_segment_receipt')
            for row in receipt['uses']:
                asset = self.ctx.asset(row['asset_id'])
                if self.observed_hash(asset) != row['sha256'] or asset.get('hash') != row['sha256']:
                    raise ValueError('cached_input_bytes_changed')
            self.uses.extend(deepcopy(receipt['uses']))
            for reason in receipt['missing']:
                self.unknown(reason)
        except (OSError, ValueError, KeyError, TypeError, LookupError):
            self.unknown('legacy_or_changed_segment_receipt:'+key)

    def finish(self, output):
        # Source files can change while a render is running. Such an output is
        # still local media, but cannot claim an exact imported-byte closure.
        if not self.uses:
            self.unknown('no_observed_native_inputs')
        final_hashes={}
        for row in self.uses:
            try:
                asset = self.ctx.asset(row['asset_id'])
                if row['asset_id'] not in final_hashes:final_hashes[row['asset_id']]=file_hash(asset['path'])
                if asset.get('hash') != row['sha256'] or final_hashes[row['asset_id']] != row['sha256']:
                    self.unknown('source_changed_during_render:'+row['asset_id'])
            except (OSError, KeyError, LookupError):
                self.unknown('source_missing_after_render:'+row['asset_id'])
        uses = [deepcopy(row) for row in self.uses if row['role'] not in self.replaced_roles]
        for row in uses:
            start, end = row.pop('start'), row.pop('end')
            clock = row.pop('clock')
            at, duration = self.timeline.ad_start, self.timeline.ad_duration
            if clock == 'content' and at is not None:
                intervals = []
                if start < at:
                    intervals.append([start, min(end, at)])
                if end > at:
                    intervals.append([max(start, at)+duration, end+duration])
                # The ad renderer holds the already composed preceding frame.
                # Retain the dependency of that frame during the inserted hold.
                hold = max(0, at-1/self.timeline.fps)
                if start <= hold < end and 'audio' not in row['role']:
                    intervals.append([at, at+duration])
                row['output_intervals'] = sorted(intervals)
            else:
                row['output_intervals'] = [[start, end]]
        value = {'contract':CONTRACT, 'job_id':self.ctx.job_id, 'mode':self.mode,
                 'coverage':'incomplete' if self.missing else 'complete',
                 'missing':list(self.missing), 'uses':uses,
                 'output':{'filename':Path(output).name, 'sha256':file_hash(output),
                           'size':Path(output).stat().st_size},
                 'rights_assessed':False, 'legal_verification':False}
        manifest = Path(output).parent/MANIFEST
        atomic_json(manifest, value)
        fresh = getattr(self.ctx, '_rights_rendered', {})
        fresh[str(Path(output).resolve())] = {'manifest_sha256':file_hash(manifest), 'value':value}
        self.ctx._rights_rendered = fresh
        return MANIFEST


def use(ctx, *args, **kwargs):
    collector = getattr(ctx, '_rights_usage', None)
    if collector is not None:
        collector.use(*args, **kwargs)


def unknown(ctx, reason):
    collector = getattr(ctx, '_rights_usage', None)
    if collector is not None:
        collector.unknown(reason)


class OutputBindings:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = self.directory/'material-output-bindings.sqlite3'
        with FileLock(str(self.path)+'.init.lock', timeout=30):
            with self.db() as db:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('''CREATE TABLE IF NOT EXISTS bindings(
                    job_id TEXT NOT NULL, output TEXT NOT NULL, revision INTEGER NOT NULL,
                    document TEXT NOT NULL, created TEXT NOT NULL,
                    PRIMARY KEY(job_id,output,revision))''')
                db.execute('''CREATE TABLE IF NOT EXISTS segment_receipts(
                    recipe_key TEXT NOT NULL, sha256 TEXT NOT NULL, receipt_sha256 TEXT NOT NULL,
                    PRIMARY KEY(recipe_key,sha256,receipt_sha256))''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def segment_digest(receipt):
        return hashlib.sha256(json.dumps(receipt,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()

    def bind_segment(self, receipt):
        # Called only after this process rendered and verified actual segment
        # bytes. Editable cache sidecars cannot introduce new authoritative uses.
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO segment_receipts VALUES(?,?,?)',
                       (receipt['recipe_key'],receipt['sha256'],self.segment_digest(receipt)))

    def verified_segment(self, receipt):
        with self.db() as db:
            return db.execute('SELECT 1 FROM segment_receipts WHERE recipe_key=? AND sha256=? AND receipt_sha256=?',
                (receipt['recipe_key'],receipt['sha256'],self.segment_digest(receipt))).fetchone() is not None

    def bind_current(self, ctx, result):
        fresh = getattr(ctx, '_rights_rendered', {})
        for output in result.get('outputs', []):
            filename = output.get('filename')
            if not filename:
                continue
            path = contained_file(self.directory/'jobs'/ctx.job_id, filename)
            receipt = fresh.get(str(path.resolve()))
            if receipt is None:
                continue  # Never authorize an imported/Story/Adobe JSON file.
            manifest = path.parent/MANIFEST
            value = receipt['value']
            if (file_hash(manifest) != receipt['manifest_sha256']
                    or file_hash(path) != value['output']['sha256']
                    or path.stat().st_size != value['output']['size']):
                raise ValueError('Результат изменился до привязки перечня материалов.')
            document = {'manifest_sha256':receipt['manifest_sha256'], 'manifest':value,
                        'filename':filename}
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                revision = db.execute('SELECT coalesce(max(revision),0)+1 FROM bindings WHERE job_id=? AND output=?',
                                      (ctx.job_id, filename)).fetchone()[0]
                db.execute('INSERT INTO bindings VALUES(?,?,?,?,?)',
                           (ctx.job_id, filename, revision, json.dumps(document, ensure_ascii=False, sort_keys=True),
                            datetime.now(timezone.utc).isoformat()))

    def checked(self, job_id, path):
        relative = str(Path(path).resolve().relative_to((self.directory/'jobs'/job_id).resolve())).replace('\\','/')
        with self.db() as db:
            row = db.execute('SELECT document FROM bindings WHERE job_id=? AND output=? ORDER BY revision DESC LIMIT 1',
                             (job_id, relative)).fetchone()
        if row is None:
            raise ValueError('Нет серверной привязки фактически использованных материалов; локальное видео сохранено, отправка недоступна.')
        document = json.loads(row['document']); value = document['manifest']
        if (value.get('contract') != CONTRACT or value.get('job_id') != job_id
                or file_hash(Path(path).parent/MANIFEST) != document['manifest_sha256']
                or file_hash(path) != value['output']['sha256']
                or Path(path).stat().st_size != value['output']['size']):
            raise ValueError('Видео или перечень материалов изменились после проверенного рендера.')
        if value['coverage'] != 'complete':
            raise ValueError('Неполный перечень использованных материалов: '+', '.join(value['missing']))
        return value


def publication_materials(store, job_id, path, *, extra_assets=(), commercial=False):
    manifest = OutputBindings(store.directory).checked(job_id, path)
    entries = [(row['asset_id'], row['sha256']) for row in manifest['uses']]
    entries.extend((asset['id'], asset['hash']) for asset in extra_assets)
    rights = AssetRights(store.directory); records = []; attribution = []
    for asset_id, expected in sorted(set(entries)):
        asset = store.asset(asset_id)
        if rights.current_hash(asset) != expected:
            raise ValueError('Использованные байты материала изменились: '+asset_id)
        record = rights.latest(asset_id)
        if record and record['sha256'] != expected:
            record = None
        assessment = assess(record, commercial=commercial)
        if assessment['status'] != 'declared_permitted':
            raise ValueError('Нет действующего основания для '+asset['name']+': '+', '.join(assessment['reasons']))
        records.append({'asset_id':asset_id, 'sha256':expected, 'revision':record['revision']})
        text = record['declaration']['attribution']
        if text and text not in attribution:
            attribution.append(text)
    return {'records':records, 'attribution':attribution, 'legal_verification':False}


def require_attribution(description, materials):
    missing = [text for text in materials['attribution'] if text not in description]
    if missing:
        raise ValueError('В точном описании отсутствует обязательная атрибуция: '+'; '.join(missing))
    if len(description.encode('utf-8')) > 5000:
        raise ValueError('Описание с атрибуцией превышает 5000 UTF-8 bytes; усечение запрещено.')


def authorize_publication(store, job_id, path, description, *, extra_assets=(), commercial=False):
    try:
        materials = publication_materials(store, job_id, path, extra_assets=extra_assets, commercial=commercial)
        require_attribution(description, materials)
        return materials
    except (ValueError, OSError, KeyError, LookupError) as exc:
        raise MaterialAuthorizationError(str(exc)) from exc
