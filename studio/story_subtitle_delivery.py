"""Deliver existing final Story cues; this module never translates or generates media."""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .models import Cue, StrictModel, Subtitles
from .runtime import atomic_json, ffmpeg, ffprobe


class SubtitleTrackDelivery(StrictModel):
    files: list[Literal['srt', 'vtt', 'ass']] = Field(default_factory=list, max_length=3)
    embed: bool = False

    @model_validator(mode='after')
    def unique_formats(self):
        if len(set(self.files)) != len(self.files):
            raise ValueError('Форматы одной дорожки не должны повторяться.')
        return self


class StorySubtitleDelivery(StrictModel):
    spoken: SubtitleTrackDelivery = Field(default_factory=SubtitleTrackDelivery)
    display: SubtitleTrackDelivery = Field(default_factory=lambda: SubtitleTrackDelivery(files=['srt', 'vtt', 'ass']))
    default_track: Literal['none', 'spoken', 'display'] = 'none'

    @model_validator(mode='after')
    def default_is_embedded(self):
        if self.default_track != 'none' and not getattr(self, self.default_track).embed:
            raise ValueError('Дорожка по умолчанию должна быть включена в MP4.')
        return self


# ISO 639-2/T is the three-letter language tag supported by the MP4 muxer.
# Unlisted locales remain explicit in the title/manifest, with an honest und tag.
_ISO = dict(pair.split(':') for pair in (
    'ru:rus be:bel uk:ukr en:eng es:spa pt:por fr:fra de:deu it:ita pl:pol '
    'nl:nld sv:swe no:nor da:dan fi:fin cs:ces sk:slk hu:hun ro:ron bg:bul '
    'hr:hrv sr:srp sl:slv el:ell tr:tur ar:ara he:heb fa:fas ur:urd hi:hin '
    'bn:ben zh:zho ja:jpn ko:kor vi:vie id:ind ta:tam te:tel mr:mar gu:guj '
    'kn:kan ml:mal th:tha ms:msa fil:fil sw:swa af:afr is:isl ga:gle cy:cym '
    'ca:cat eu:eus gl:glg sq:sqi hy:hye ka:kat az:aze kk:kaz uz:uzb ne:nep'
).split())


def mp4_language(locale):
    base = locale.split('-')[0].lower()
    return _ISO.get(base, 'und')


def _read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def delivery_cues(raw, duration):
    """Retain full overlapping speech using explicit simultaneous text intervals.

    mov_text cannot reliably retain overlapping independent packets. Split at
    their measured boundaries and display all active phrases, without inventing
    word alignment or truncating either voice. Original cues remain in manifest.
    """
    cues = [Cue.model_validate({key: value for key, value in row.items() if key in Cue.model_fields}) for row in raw]
    if not cues:
        raise ValueError('Пустую дорожку субтитров нельзя экспортировать.')
    if any(not math.isfinite(cue.start) or not math.isfinite(cue.end) or cue.end > duration + .001 for cue in cues):
        raise ValueError('Субтитры выходят за полный финальный таймлайн; обрезание запрещено.')
    cues.sort(key=lambda cue: (cue.start, cue.end))
    if not any(a.end > b.start + 1e-9 for a, b in zip(cues, cues[1:])):
        return cues
    boundaries = sorted({value for cue in cues for value in (cue.start, cue.end)})
    output = []
    for start, end in zip(boundaries, boundaries[1:]):
        active = [cue for cue in cues if cue.start < end and cue.end > start]
        if active:
            output.append(Cue(start=start, end=end, text='\n'.join(cue.text for cue in active)))
    return output


def _track_enabled_flags(path, defaults):
    """Set only tkhd's ISO BMFF track_enabled bit, preserving all sample offsets.

    The MP4 muxer enables its first subtitle when no default was requested, even
    with explicit -disposition 0. A fixed-size flag update restores that choice.
    Read/validate every target before writing any bytes. This only touches our
    newly muxed temporary output; user-owned input files never enter this path.
    """
    with path.open('r+b') as stream:
        def boxes(start, end):
            while start < end:
                stream.seek(start)
                header = stream.read(8)
                if len(header) != 8:
                    raise ValueError('Incomplete MP4 box header')
                size, kind = int.from_bytes(header[:4], 'big'), header[4:]
                offset = start + 8
                if size == 1:
                    extended = stream.read(8)
                    if len(extended) != 8: raise ValueError('Incomplete extended MP4 size')
                    size = int.from_bytes(extended, 'big'); offset += 8
                elif size == 0:
                    size = end - start
                if size < offset-start or start+size > end:
                    raise ValueError('Invalid MP4 box size')
                yield kind, offset, start+size
                start += size
        top = list(boxes(0, path.stat().st_size))
        moov = [row for row in top if row[0] == b'moov']
        if len(moov) != 1: raise ValueError('Expected one complete MP4 moov')
        edits = []
        for kind, start, end in list(boxes(moov[0][1], moov[0][2])):
            if kind != b'trak': continue
            children = list(boxes(start, end))
            headers = [row for row in children if row[0] == b'tkhd']
            media = [row for row in children if row[0] == b'mdia']
            if len(headers) != 1 or len(media) != 1: raise ValueError('Incomplete MP4 track')
            handlers = [row for row in boxes(media[0][1], media[0][2]) if row[0] == b'hdlr']
            if len(handlers) != 1 or handlers[0][2]-handlers[0][1] < 12: raise ValueError('Incomplete MP4 handler')
            stream.seek(handlers[0][1]+8)
            if stream.read(4) not in {b'text', b'sbtl', b'subt'}: continue
            position = headers[0][1]
            if headers[0][2]-position < 4: raise ValueError('Incomplete MP4 track flags')
            stream.seek(position)
            flags = stream.read(4)
            if flags[0] not in {0,1}: raise ValueError('Unsupported MP4 track header version')
            edits.append((position+1, int.from_bytes(flags[1:], 'big')))
        if len(edits) != len(defaults): raise ValueError('Unexpected subtitle track count')
        for (position, flags), enabled in zip(edits, defaults):
            stream.seek(position)
            stream.write(((flags & ~1) | int(enabled)).to_bytes(3, 'big'))
        stream.flush(); os.fsync(stream.fileno())


def _verify_tracks(path, embedded, ctx):
    """Verify actual muxed language/default and every literal UTF-8 text packet."""
    data = json.loads(ctx.run([ffprobe(), '-v', 'error', '-select_streams', 's', '-show_streams',
                              '-show_packets', '-of', 'json', str(path)], timeout=120).stdout)
    streams = data.get('streams', [])
    if len(streams) != len(embedded): raise ValueError('MP4 lost a subtitle track')
    report = []
    with path.open('rb') as video:
        for stream, (track, _) in zip(streams, embedded):
            if (stream['codec_name'] != 'mov_text' or stream.get('tags', {}).get('language') != track['language']
                or stream.get('tags', {}).get('handler_name') != track['title'] or bool(stream['disposition']['default']) != track['default']):
                raise ValueError('MP4 subtitle language/title/default differs from requested delivery')
            actual = []
            for packet in data.get('packets', []):
                if packet['stream_index'] != stream['index']: continue
                size, position = int(packet['size']), int(packet['pos'])
                if size < 2 or position < 0 or position+size > path.stat().st_size: raise ValueError('Invalid MP4 text packet')
                video.seek(position)
                payload = video.read(size)
                length = int.from_bytes(payload[:2], 'big')
                if length > len(payload)-2: raise ValueError('Incomplete MP4 subtitle text')
                if length:
                    actual.append({'text': payload[2:2+length].decode('utf-8'), 'start': float(packet['pts_time']),
                                   'end': float(packet['pts_time'])+float(packet['duration_time'])})
            expected = track['export_cues']
            if len(actual) != len(expected) or any(a['text'] != e['text'] or abs(a['start']-e['start'])>.0011 or abs(a['end']-e['end'])>.0011 for a,e in zip(actual, expected)):
                raise ValueError('MP4 изменил текст или полный тайминг субтитров; результат не принят. Проверьте неподдерживаемую разметку/точность формата.')
            report.append({'id':track['id'], 'packets_checked':len(actual), 'literal_utf8_text_match':True,
                           'timing_tolerance_seconds':.0011,'language':track['language'],'default':track['default']})
    return report


def deliver_story_subtitles(config, directory, video, duration, ctx, *, display_cues, hook=None, hook_voice=None):
    """Sidecars and stream-copy remux of already approved words and final timing."""
    delivery = config.subtitle_delivery
    if delivery is None:
        return None
    from .language_profiles import resolve_languages
    from .subtitles import write_subtitles

    languages = resolve_languages(config.language_profile, config.language)
    spoken = _read(directory / 'spoken-cues.json')
    narration = _read(directory / 'narration-translation.json')
    rows = {'spoken': spoken['cues'], 'display': list(display_cues)}
    # The within hook is an independent overlay, not part of the normal subtitle
    # render. Export both concurrent utterances rather than losing either one.
    if hook and config.hook.duration_mode == 'within':
        if hook_voice:
            rows['spoken'] = [*rows['spoken'], *hook_voice['cues']]
        if hook.get('display_text'):
            rows['display'].append({'start': 0, 'end': config.hook.duration, 'text': hook['display_text']})
    style = config.subtitle_style or Subtitles(size=config.subtitle_font_size, color=config.subtitle_color,
                                               position=config.subtitle_position, animation='fade')
    from .subtitle_fonts import FILES, prepare_imported_font
    font_bundle = getattr(ctx, '_subtitle_font_bundle', None)
    if style.font_asset and font_bundle is None:
        font_bundle = prepare_imported_font(style, ctx)
    manifest = {
        'schema': 'story-subtitle-delivery-v1', 'settings': delivery.model_dump(),
        'duration_seconds': duration, 'burned_display': config.subtitles, 'tracks': [],
        'provenance': {'original_script_language': languages['script_language'],
            'original_script_sha256': hashlib.sha256(narration['original_text'].encode('utf-8')).hexdigest(),
            'original_script_source': 'narration-translation.json.original_text',
            'spoken_text_kind': 'canonical_narration_and_audible_hook_before_pronunciation',
            'synthesis_text_kind': 'provider_input_after_pronunciation_not_asr_transcript',
            'source_files': {name: _sha(directory / name) for name in ('narration-translation.json',
                'pronunciation.json', 'subtitle-translation.json', 'spoken-cues.json', 'hook.json', 'spoken-review.json') if (directory / name).is_file()}},
        'format_limits': {'srt': 'plain_text_millisecond_timing', 'vtt': 'plain_text_millisecond_timing',
                          'ass': 'saved_style_libass_project', 'mov_text': 'selectable_plain_text_no_ass_animation'},
        'new_translation_requests': 0, 'new_media_requests': 0,
    }
    embedded = []
    for role, locale in (('spoken', languages['voice_locale']), ('display', languages['subtitle_language'])):
        choice = getattr(delivery, role)
        if not choice.embed and not choice.files:
            continue
        cues = delivery_cues(rows[role], duration)
        folder = directory / 'subtitle-delivery-work' / role
        write_subtitles(cues, style, folder, *config.output_size(),
                        font_bundle=font_bundle, export_fonts=False)
        files = []
        for extension in choice.files:
            target = directory / f'captions-{role}.{extension}'
            shutil.copyfile(folder / f'captions.{extension}', target)
            files.append({'name': target.name, 'sha256': _sha(target)})
        track = {'id': role, 'locale': locale, 'language': mp4_language(locale),
                 'title': f'{locale} — {"Narration" if role == "spoken" else "Display captions"}',
                 'files': files, 'embedded': choice.embed, 'default': delivery.default_track == role,
                 'source_cues': rows[role], 'export_cues': [cue.model_dump() for cue in cues],
                 'overlap_policy': 'all_simultaneous_phrases',
                 'word_alignment': 'measured_if_present_otherwise_phrase_fallback'}
        manifest['tracks'].append(track)
        if choice.embed:
            embedded.append((track, folder / 'captions.srt'))
    if font_bundle and any(item['name'].endswith('.ass') for track in manifest['tracks'] for item in track['files']):
        # One portable bundle serves both languages and the native captions.
        # Preserve all bundled fallback families even when the spoken track
        # uses a different script from the display track.
        filename = font_bundle.export(directory, FILES.keys())
        manifest['font_bundle'] = {'name': filename, 'sha256': _sha(directory / filename),
                                   **font_bundle.evidence(),
                                   'scope': 'ASS sidecars; MP4 text tracks use player fonts'}
    if embedded:
        output = video.with_name('subtitle-delivery.partial.mp4')
        command = [ffmpeg(), '-nostdin', '-v', 'error', '-y', '-i', str(video)]
        for _, source in embedded:
            # Decode literal text, not user-supplied HTML/ASS formatting commands.
            command.extend(['-sub_charenc', 'UTF-8', '-c:s', 'text', '-i', str(source)])
        command.extend(['-map', '0:v:0', '-map', '0:a:0'])
        for index in range(len(embedded)):
            command.extend(['-map', f'{index+1}:s:0'])
        command.extend(['-c:v', 'copy', '-c:a', 'copy', '-c:s', 'mov_text'])
        for index, (track, _) in enumerate(embedded):
            track['subtitle_stream_index'] = index
            command.extend([f'-metadata:s:s:{index}', f'language={track["language"]}',
                            f'-metadata:s:s:{index}', f'handler_name={track["title"]}',
                            f'-metadata:s:s:{index}', f'title={track["title"]}',
                            f'-disposition:s:{index}', 'default' if track['default'] else '0'])
        command.extend(['-movflags', '+faststart', str(output)])
        ctx.run(command, timeout=7200)
        _track_enabled_flags(output, [track['default'] for track, _ in embedded])
        manifest['embedded_verification'] = _verify_tracks(output, embedded, ctx)
        os.replace(output, video)
    atomic_json(directory / 'subtitle-delivery.json', manifest)
    return manifest
