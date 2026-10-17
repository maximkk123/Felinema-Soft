"""Bounded source-bound geometry. Never actor identification or cross-cut tracking."""
from __future__ import annotations

from fractions import Fraction
import json
import math
from pathlib import Path
import re
import tempfile

from filelock import FileLock
from pydantic import Field

from .models import Crop, StrictModel
from .film_observations import digest, file_hash
from .runtime import atomic_json, ffmpeg, ffprobe

VERSION = 1
MAX_FRAMES = 600
MAX_SECONDS = 30
LIMITATION = 'One observed appearance, rigid local pixel geometry only; identity and unobserved continuity are not verified.'


class SubjectBox(Crop):
    x: float = Field(ge=0, le=1, strict=True)
    y: float = Field(ge=0, le=1, strict=True)
    w: float = Field(gt=0, le=1, strict=True)
    h: float = Field(gt=0, le=1, strict=True)


class Subject(StrictModel):
    character_index: int = Field(ge=0, le=9, strict=True)
    bbox: SubjectBox | None
    confidence: float = Field(ge=0, le=1, strict=True)


class Binding(StrictModel):
    index_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    observation_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    frame_id: str = Field(pattern=r'^(?:frame-\d{3}|detail-[a-f0-9]{20})$')
    appearance_id: str = Field(pattern=r'^appearance-[a-f0-9]{24}$')
    character_index: int = Field(ge=0, le=9, strict=True)
    source_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    image_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    at: float = Field(ge=0)
    scene_id: str = Field(min_length=1, max_length=100)


def reason_text(reason):
    return {
        'no_bound_appearance': 'В плане нет подтверждённой области выбранного появления.',
        'no_unique_localized_appearance': 'Нет однозначного появления с достаточно уверенной локализацией.',
        'ambiguous_matching_figures': 'Запрос подходит нескольким фигурам.',
        'multiple_measured_shots': 'Интервал включает несколько планов; перенос личности через склейку не подтверждён.',
        'character_selection_changed_requires_new_plan': 'Выбор персонажа изменился; нужен новый план.',
        'seed_outside_edited_interval': 'Опорный кадр остался за пределами нового интервала.',
        'span_exceeds_30_seconds': 'Интервал длиннее предела сопровождения 30 секунд.',
        'span_exceeds_600_frames': 'В интервале больше 600 исходных кадров.',
        'target_or_path_does_not_fit_safe_crop': 'Объект или его движение не помещается в выбранное окно без обрезки.',
        'appearance_changed_or_occluded': 'Вид объекта изменился или оказался перекрыт.',
        'scene_cut_or_large_change': 'Обнаружена склейка или сильное изменение изображения.',
        'appearance_left_source': 'Объект выходит за границу исходного изображения.',
        'contain_selected': 'Выбрано сохранение полного исходного ROI с полями.',
    }.get(reason, 'Не удалось надёжно сопровождать выбранное появление на всех кадрах.')


def _matches(query, label):
    value = label.casefold().strip()
    return value not in {'unknown', 'неизвестно'} and (not query or re.search(r'(?<!\w)'+re.escape(query)+r'(?!\w)', value) is not None)


def matching_appearances(index, intervals, query):
    """Retrieval evidence at sample instants, never identity or interval coverage."""
    if not query.strip():
        return []
    return [item for item in index.get('observation_registry', {}).get('appearances', [])
            if _matches(query.casefold().strip(), item['label']) and item['confidence'] >= .75
            and item['evidence']['source_sha256'] == index.get('source_sha256')
            and any(span['start'] <= item['evidence']['time'] < span['end'] for span in intervals)]


def plan_bindings(config, clips, indexes):
    """Pick one seed, without merging equal labels into a presumed identity."""
    records = []
    query = config.edits.character.casefold().strip()
    for clip in clips:
        index = next(i for i in indexes if i['asset_id'] == clip.asset_id)
        end = clip.end or index['duration']
        record = {'asset_id': clip.asset_id, 'start': clip.start, 'end': end,
                  'query': query, 'source_sha256': index['source_sha256'],
                  'status': 'unresolved', 'reason': 'no_unique_localized_appearance', 'binding': None}
        scenes = [s for s in index['scenes'] if s['start'] <= clip.start+1e-7 and s['end'] >= end-1e-7]
        if len(scenes) != 1:
            record['reason'] = 'multiple_measured_shots'
            records.append(record)
            continue
        scene = scenes[0]
        # Multiple matching figures in any candidate seed frame are ambiguous.
        # Different frames remain separate appearances; select only one seed.
        seeds = []
        for observation in scene.get('visual_observations', []):
            if not clip.start <= observation['time'] < end:
                continue
            matching = [n for n, label in enumerate(observation['characters'])
                        if _matches(query, label)]
            if len(matching) > 1:
                record['reason'] = 'ambiguous_matching_figures'
                seeds = []
                break
            if len(matching) != 1:
                continue
            number = matching[0]
            subject = next((s for s in observation.get('subjects', []) if s['character_index'] == number), None)
            if not subject or subject['bbox'] is None or min(subject['confidence'], observation['confidence']) < .75:
                continue
            binding = Binding(index_id=index['id'], observation_id=observation['id'], frame_id=observation['frame_id'],
                appearance_id='appearance-'+digest([observation['id'], number])[:24], character_index=number,
                source_sha256=index['source_sha256'], image_sha256=observation['image_sha256'],
                at=observation['time'], scene_id=scene['id'])
            seeds.append(binding)
        if seeds:
            chosen = min(seeds, key=lambda b: (abs(b.at-(clip.start+end)/2), b.at, b.appearance_id))
            record.update(status='seed_bound', reason='one_localized_appearance_in_seed_frame', binding=chosen.model_dump())
        records.append(record)
    return records


def validate_source_geometry(asset, ctx):
    geometry = json.loads(ctx.run([ffprobe(), '-v', 'error', '-select_streams', 'v:0', '-show_entries',
        'stream=width,height,sample_aspect_ratio:stream_side_data=rotation', '-of', 'json', str(asset['path'])]).stdout)['streams'][0]
    if geometry.get('sample_aspect_ratio', '1:1') not in ('1:1', '0:1', 'N/A'):
        raise ValueError('Геометрия наблюдаемого появления требует square pixels; анаморфный источник не поддержан.')
    if any(abs(float(item.get('rotation', 0))) > .01 for item in geometry.get('side_data_list', [])):
        raise ValueError('Геометрия наблюдаемого появления требует исходник без metadata rotation.')
    if any(geometry[k] != asset['metadata'][k] for k in ('width', 'height')):
        raise ValueError('Геометрия исходного фильма изменилась после импорта.')


def resolve(asset, span, config, plan, ctx):
    """Read persisted provenance before cache hits. No model requests or repair."""
    from .film_index import index_path
    from .film_observations import validate_observation
    source = file_hash(asset['path'])
    validate_source_geometry(asset, ctx)
    query = config.edits.character.casefold().strip()
    records = (plan or {}).get('subject_crop', [])
    if not isinstance(records, list) or len(records) > 1000:
        raise ValueError('Некорректная привязка выбранного появления.')
    matches = [r for r in records if isinstance(r, dict) and r.get('asset_id') == span.asset_id
               and r.get('start', float('inf')) <= span.src_in+1e-7 and r.get('end', -1) >= span.src_out-1e-7]
    base = {'version': VERSION, 'source_sha256': source, 'query': query, 'binding': None,
            'status': 'full_context', 'reason': 'no_bound_appearance', 'limitation': LIMITATION}
    if len(matches) > 1:
        raise ValueError('Несколько пересекающихся привязок выбранного появления.')
    if not matches:
        return base
    record = matches[0]
    if record.get('source_sha256') != source:
        raise ValueError('Исходный фильм изменился после выбора появления.')
    if record.get('query') != query:
        base['reason'] = 'character_selection_changed_requires_new_plan'
        return base
    if not record.get('binding'):
        base['reason'] = str(record.get('reason', 'unresolved'))[:150]
        return base
    binding = Binding.model_validate(record['binding'])
    folder = index_path(ctx, binding.index_id)
    index = json.loads((folder/'index.json').read_text(encoding='utf-8'))
    frame_record = json.loads((folder/(binding.frame_id+'.frame.json')).read_text(encoding='utf-8'))
    frame = frame_record['frame']
    observation_file = Path(ctx.data_dir)/'cache'/'film-observations'/(binding.observation_id+'.json')
    observation_record = json.loads(observation_file.read_text(encoding='utf-8'))
    identity = observation_record['identity']
    observation = validate_observation(observation_record['observation'], subject_boxes=True)
    scene = next((s for s in index['scenes'] if s['id'] == binding.scene_id), None)
    expected = 'appearance-'+digest([binding.observation_id, binding.character_index])[:24]
    if (index.get('source_sha256') != source or index.get('id') != binding.index_id or index.get('version') != 5
            or binding.source_sha256 != source or digest(identity) != binding.observation_id
            or observation_record.get('digest') != digest(observation)
            or identity.get('source_sha256') != source or identity.get('subject_boxes_version') != 1
            or identity.get('image_sha256') != binding.image_sha256
            or frame_record.get('digest') != digest(frame) or frame.get('source_sha256') != source
            or frame.get('sha256') != binding.image_sha256 or frame.get('at') != binding.at
            or frame.get('file') != binding.frame_id+'.jpg'
            or file_hash(folder/(binding.frame_id+'.jpg')) != binding.image_sha256
            or any(identity.get(k) != frame.get(k) for k in ('at', 'source_pts', 'time_base'))
            or float(frame['source_pts']*Fraction(frame['time_base']))-frame['timestamp_origin_seconds'] != binding.at
            or expected != binding.appearance_id or not scene
            or not scene['start'] <= binding.at < scene['end']):
        raise ValueError('Привязка появления не совпадает с исходными кадрами/наблюдением.')
    if not scene['start']-1e-7 <= span.src_in < span.src_out <= scene['end']+1e-7:
        base['reason'] = 'multiple_measured_shots'
        return base
    if not span.src_in <= binding.at < span.src_out:
        base['reason'] = 'seed_outside_edited_interval'
        return base
    labels = observation['characters']
    matching = [n for n, label in enumerate(labels) if _matches(query, label)]
    subjects = [s for s in observation['subjects'] if s['character_index'] == binding.character_index]
    if (matching != [binding.character_index] or len(subjects) != 1 or subjects[0]['bbox'] is None
            or min(subjects[0]['confidence'], observation['confidence']) < .75):
        raise ValueError('Выбранное появление неоднозначно или не имеет надёжной локализации.')
    base.update(binding=binding.model_dump(), bbox=subjects[0]['bbox'], seed_time=binding.at,
                timestamp_origin_seconds=frame['timestamp_origin_seconds'], status='seed_bound', reason='bound_observation')
    return base


def _fallback(resolved, reason, **details):
    return {**resolved, 'status': 'full_context', 'reason': reason, 'detected': False, **details}


def _flow(frames, seed, box, ctx):
    """Conservative translation-only local flow; any failed frame rejects the span."""
    import cv2
    import numpy as np
    initial = cv2.imread(str(frames[seed]))
    height, width = initial.shape[:2]
    x, y, w, h = box
    def patch(frame, rect):
        a, b, c, d = [int(round(v)) for v in rect]
        return frame[b:b+d, a:a+c]
    template = patch(initial, box)
    if min(template.shape[:2]) < 8:
        return None, 'seed_too_small'
    results = {seed: box}
    for direction in (-1, 1):
        previous = initial
        rectangle = box.copy()
        for number in range(seed+direction, -1 if direction < 0 else len(frames), direction):
            ctx.check_cancel()
            current = cv2.imread(str(frames[number]))
            gray = cv2.cvtColor(previous, cv2.COLOR_BGR2GRAY)
            gray_next = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
            if np.mean(cv2.absdiff(gray, gray_next)) > 35:
                return None, 'scene_cut_or_large_change'
            mask = np.zeros_like(gray)
            xx, yy, ww, hh = [int(round(v)) for v in rectangle]
            mask[yy+2:yy+hh-2, xx+2:xx+ww-2] = 255
            points = cv2.goodFeaturesToTrack(gray, 80, .03, 3, mask=mask, blockSize=3)
            if points is None or len(points) < 8:
                return None, 'insufficient_local_features'
            moved, valid, _ = cv2.calcOpticalFlowPyrLK(gray, gray_next, points, None, winSize=(21, 21), maxLevel=3)
            if moved is None:
                return None, 'optical_flow_lost'
            returned, back_valid, _ = cv2.calcOpticalFlowPyrLK(gray_next, gray, moved, None, winSize=(21, 21), maxLevel=3)
            if returned is None:
                return None, 'optical_flow_lost'
            good = (valid.ravel() != 0) & (back_valid.ravel() != 0) & (np.linalg.norm(returned-points, axis=2).ravel() < .7)
            delta = (moved-points).reshape(-1, 2)
            if good.sum() < 8 or good.mean() < .7:
                return None, 'forward_backward_flow_rejected'
            shift = np.median(delta[good], axis=0)
            inliers = np.linalg.norm(delta[good]-shift, axis=1) < 1.5
            if inliers.mean() < .85 or np.linalg.norm(shift) > width*.1:
                return None, 'non_rigid_or_ambiguous_motion'
            rectangle = [rectangle[0]+float(shift[0]), rectangle[1]+float(shift[1]), w, h]
            xx, yy, ww, hh = rectangle
            if xx < 0 or yy < 0 or xx+ww > width or yy+hh > height:
                return None, 'appearance_left_source'
            candidate = patch(current, rectangle)
            if candidate.shape != template.shape:
                return None, 'appearance_size_changed'
            # Compare the entire original patch, not only surviving feature points.
            # Occlusion, drift onto another object, scale/pose changes fail closed.
            similarity = float(cv2.matchTemplate(candidate, template, cv2.TM_CCOEFF_NORMED)[0, 0])
            difference = float(np.mean(cv2.absdiff(candidate, template)))
            if not np.isfinite(similarity) or similarity < .88 or difference > 22:
                return None, 'appearance_changed_or_occluded'
            results[number] = rectangle.copy()
            previous = current
    return [results[n] for n in range(len(frames))], None


def _camera(boxes, times, source_width, source_height, crop, aspect, target):
    """Constrain smoothing by containment, then reduce the expression with a pixel bound."""
    import numpy as np
    rx, ry, rw, rh = crop.x*source_width, crop.y*source_height, crop.w*source_width, crop.h*source_height
    width = int(min(rw, rh*aspect)//2)*2
    height = int(min(rh, rw/aspect)//2)*2
    if min(width, height) < 2:
        return None
    points = []
    last = None
    margin = max(6, min(width, height)*.06)
    for at, (x, y, w, h) in zip(times, boxes):
        # Two extra pixels cover FFmpeg's integer/subsample rounding.
        lo_x, hi_x = max(rx, x+w+margin-width), min(rx+rw-width, x-margin)
        lo_y, hi_y = max(ry, y+h+margin-height), min(ry+rh-height, y-margin)
        if lo_x > hi_x or lo_y > hi_y:
            return None
        desired = [x+w/2-width*target, y+h/2-height/2]
        if last is not None:
            desired = [.65*a+.35*b for a, b in zip(last, desired)]
        last = [float(np.clip(desired[0], lo_x, hi_x)), float(np.clip(desired[1], lo_y, hi_y))]
        points.append([at, *last])
    # Piecewise-linear simplification within 1px of the constrained path.
    keep = {0, len(points)-1}
    pending = [(0, len(points)-1)]
    while pending:
        a, b = pending.pop()
        if b <= a+1:
            continue
        errors = []
        for n in range(a+1, b):
            ratio = (times[n]-times[a])/(times[b]-times[a])
            errors.append((max(abs(points[n][k]-(points[a][k]+ratio*(points[b][k]-points[a][k]))) for k in (1, 2)), n))
        error, middle = max(errors)
        if error > 1:
            keep.add(middle)
            pending.extend([(a, middle), (middle, b)])
    if len(keep) > 100:
        return None
    return {'width': width, 'height': height, 'points': [points[n] for n in sorted(keep)], 'margin_pixels': margin}


def validate_track(value, resolved, span, asset):
    """Validate bounded derived geometry too; a JSON digest is not a typed schema."""
    def numeric(v):
        return type(v) in (int, float) and math.isfinite(v)
    try:
        if not isinstance(value, dict) or any(value.get(k) != v for k,v in resolved.items() if k not in {'status','reason'}):
            raise ValueError('Changed provenance')
        if not isinstance(value['reason'], str) or len(value['reason']) > 150:
            raise ValueError('Invalid reason')
        if value['status'] == 'full_context':
            if value['detected'] is not False or 'camera' in value:
                raise ValueError('Invalid fallback')
            if 'decoded_frames' in value and (type(value['decoded_frames']) is not int or not 0 <= value['decoded_frames'] <= MAX_FRAMES+1):
                raise ValueError('Unbounded decode')
            return value
        if value['status'] != 'tracked_local_geometry' or value['detected'] is not True:
            raise ValueError('Invalid state')
        times, boxes, camera = value['source_frame_times'], value['source_boxes'], value['camera']
        points = camera['points']
        if (type(value['decoded_frames']) is not int or not 1 <= len(times) == len(boxes) == value['decoded_frames'] <= MAX_FRAMES
                or any(not numeric(t) or not span.src_in-1e-7 <= t < span.src_out+1e-7 for t in times)
                or any(a >= b for a,b in zip(times,times[1:])) or not 1 <= len(points) <= 100):
            raise ValueError('Invalid decoded clock')
        width, height = asset['metadata']['width'], asset['metadata']['height']
        cw,ch = camera['width'],camera['height']
        if type(cw) is not int or type(ch) is not int or not 2 <= cw <= width or not 2 <= ch <= height:
            raise ValueError('Invalid camera size')
        for point in points:
            if len(point) != 3 or any(not numeric(v) for v in point) or not 0 <= point[1] <= width-cw or not 0 <= point[2] <= height-ch:
                raise ValueError('Invalid camera point')
        if (points[0][0] != times[0]-span.src_in or points[-1][0] != times[-1]-span.src_in
                or any(a[0] >= b[0] for a,b in zip(points,points[1:]))):
            raise ValueError('Invalid camera clock')
        for at,box in zip(times,boxes):
            if len(box) != 4 or any(not numeric(v) for v in box):
                raise ValueError('Invalid source box')
            x,y,w,h = box
            if min(x,y) < 0 or min(w,h) <= 0 or x+w > width+1e-6 or y+h > height+1e-6:
                raise ValueError('Source box outside image')
            position = at-span.src_in
            a,b = next(((a,b) for a,b in zip(points,points[1:]) if a[0] <= position <= b[0]), (points[0],points[0]))
            ratio = (position-a[0])/(b[0]-a[0]) if b[0] != a[0] else 0
            cx,cy = [a[k]+ratio*(b[k]-a[k]) for k in (1,2)]
            roi=span.crop
            if (cx < roi.x*width-1e-6 or cy < roi.y*height-1e-6 or cx+cw > (roi.x+roi.w)*width+1e-6
                    or cy+ch > (roi.y+roi.h)*height+1e-6 or x < cx+2 or y < cy+2 or x+w > cx+cw-2 or y+h > cy+ch-2):
                raise ValueError('Target outside safe camera')
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError('Кэш геометрии появления имеет неподтверждённую структуру/границы.') from exc
    return value


def track(asset, span, config, resolved, ctx, aspect):
    """Derived local cache. Preserve the full span if coverage cannot be established."""
    if resolved['status'] != 'seed_bound':
        return _fallback(resolved, resolved['reason'])
    identity = {'version': VERSION, 'resolved': resolved, 'start': span.src_in, 'end': span.src_out,
                'crop': span.crop.model_dump(), 'aspect': aspect, 'target_x': config.edits.face_target_x}
    root = Path(ctx.data_dir)/'cache'/'film-subject-tracks'
    root.mkdir(parents=True, exist_ok=True)
    target = root/(digest(identity)+'.json')
    with FileLock(str(target)+'.lock', timeout=300):
        ctx.check_cancel()
        if file_hash(asset['path']) != resolved['source_sha256']:
            raise ValueError('Исходный фильм изменился до сопровождения появления.')
        if target.exists():
            cached = json.loads(target.read_text(encoding='utf-8'))
            if cached.get('identity') != identity or cached.get('digest') != digest(cached.get('track')):
                raise ValueError('Кэш геометрии появления повреждён.')
            return validate_track(cached['track'], resolved, span, asset)
        if span.src_out-span.src_in > MAX_SECONDS:
            result = _fallback(resolved, 'span_exceeds_30_seconds')
        else:
            with tempfile.TemporaryDirectory(prefix='subject-', dir=root) as temporary:
                folder = Path(temporary)
                command = [ffmpeg(), '-hide_banner', '-nostdin', '-threads', '1', '-filter_threads', '1',
                    '-ss', str(span.src_in), '-t', str(span.src_out-span.src_in), '-copyts', '-i', str(asset['path']),
                    '-map', '0:v:0', '-an', '-vf', 'scale=480:480:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,showinfo', '-frames:v', str(MAX_FRAMES+1),
                    '-fps_mode', 'passthrough', '-threads', '1', '-y', str(folder/'%05d.png')]
                process = ctx.run(command)
                from .story_reference_analysis import _showinfo_times
                times = [t-resolved['timestamp_origin_seconds'] for t in _showinfo_times(process.stderr.decode('utf-8', errors='replace'))]
                frames = sorted(folder.glob('*.png'))
                if len(frames) > MAX_FRAMES:
                    result = _fallback(resolved, 'span_exceeds_600_frames', decoded_frames=len(frames))
                elif not frames or len(times) != len(frames) or any(a >= b for a, b in zip(times, times[1:])):
                    result = _fallback(resolved, 'undecodable_frame_clock')
                else:
                    seed = min(range(len(times)), key=lambda i: abs(times[i]-resolved['seed_time']))
                    if abs(times[seed]-resolved['seed_time']) > 1e-7:
                        result = _fallback(resolved, 'exact_seed_frame_not_decoded')
                    else:
                        import cv2
                        sample = cv2.imread(str(frames[seed]))
                        sh, sw = sample.shape[:2]
                        bbox = resolved['bbox']
                        box = [bbox['x']*sw, bbox['y']*sh, bbox['w']*sw, bbox['h']*sh]
                        boxes, failure = _flow(frames, seed, box, ctx)
                        if failure:
                            result = _fallback(resolved, failure, decoded_frames=len(frames))
                        else:
                            width, height = asset['metadata']['width'], asset['metadata']['height']
                            source_boxes = [[x*width/sw, y*height/sh, w*width/sw, h*height/sh] for x,y,w,h in boxes]
                            relative = [t-span.src_in for t in times]
                            camera = _camera(source_boxes, relative, width, height, span.crop, aspect, config.edits.face_target_x)
                            if camera is None:
                                result = _fallback(resolved, 'target_or_path_does_not_fit_safe_crop', decoded_frames=len(frames))
                            else:
                                result = {**resolved, 'status': 'tracked_local_geometry', 'reason': 'all_decoded_frames_passed_local_guards',
                                    'detected': True, 'camera': camera, 'decoded_frames': len(frames),
                                    'source_frame_times': times, 'source_boxes': source_boxes,
                                    'coverage': 'Every decoded frame in this bounded span; rigid pixel association, not identity proof.'}
        if file_hash(asset['path']) != resolved['source_sha256']:
            raise ValueError('Исходный фильм изменился во время сопровождения появления.')
        validate_track(result, resolved, span, asset)
        atomic_json(target, {'identity': identity, 'track': result, 'digest': digest(result)})
        return result


def crop_filter(track, width, height):
    camera = track['camera']
    def expression(axis):
        points = camera['points']
        value = f'{points[0][axis]:.6f}'
        for a, b in zip(points, points[1:]):
            delta = b[axis]-a[axis]
            if abs(delta) > .000001:
                value += f'+({delta:.6f})*clip((t-{a[0]:.9f})/{b[0]-a[0]:.9f},0,1)'
        return value
    return f"crop={camera['width']}:{camera['height']}:x='{expression(1)}':y='{expression(2)}',scale={width}:{height}"
