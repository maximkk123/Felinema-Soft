"""Native-caption readability over an existing attributed Sintel excerpt.

Run verify_subtitle_v3.py first to create the measured Russian test narration.
This replaces film sound with test speech; it is not a dialogue translation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw, ImageFont
from studio.media import probe
from studio.models import Cue
from studio.runtime import JobContext, ffmpeg
from studio.subtitle_styles import StyleStore
from studio.subtitles import write_subtitles


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    root = args.output.resolve()
    source = repo/'docs/demo/0.8/editor/action-manual-selection/output.mp4'
    audio = root/'speech/narration.wav'
    cues = [Cue.model_validate(value) for value in json.loads((root/'speech/bounce_caption/captions.json').read_text())['cues']]
    duration = probe(audio)['duration']
    metadata = probe(source)
    width, height = metadata['width'], metadata['height']
    context = JobContext(root, 'caption-footage', lambda _: None, lambda: False, lambda *_: None)
    styles = StyleStore(root/'state')
    folder = root/'footage'; folder.mkdir(exist_ok=True)
    report = {'source': str(source.relative_to(repo)), 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'copyright': 'Sintel © Blender Foundation | durian.blender.org', 'license': 'CC BY 3.0',
              'source_scope': 'Previously rendered 36.5s action excerpt; first measured narration-duration seconds reused. Existing attribution stays visible.',
              'narration': 'New Russian eSpeak test phrases for typography; replaces original soundtrack, not translation of dialogue.',
              'word_alignment': False, 'audio_source_sha256': hashlib.sha256(audio.read_bytes()).hexdigest(),
              'api_spend_usd': 0, 'outputs': [],
              'limits': ['720x720 inherited excerpt, not native 4K.', 'Phrase boundaries measured; internal splits approximate.', 'Selected frames inspected, no full film/reference/AE acceptance or listening review.']}
    times = [0.125, 0.3, 1.2, 3.2, 5.9, 8.6]
    sheet = Image.new('RGB', (1440, 780), '#16221c')
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(str(repo/'assets/fonts/DejaVuSans.ttf'), 12)
    for row, ident in enumerate(['bounce_caption', 'reveal_phrase', 'box']):
        target = folder/ident; target.mkdir(exist_ok=True)
        write_subtitles(cues, styles.apply(ident), target, width, height)
        output = target/'output.mp4'
        context.run([ffmpeg(), '-v', 'error', '-y', '-i', str(source), '-i', str(audio), '-map', '0:v:0', '-map', '1:a:0', '-t', str(duration),
                     '-vf', f"ass=captions.ass:fontsdir='{repo/'assets/fonts'}'", '-c:v', 'libx264', '-threads', '2', '-preset', 'fast', '-crf', '20',
                     '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-movflags', '+faststart', str(output)], cwd=target, timeout=120)
        context.run([ffmpeg(), '-v', 'error', '-i', str(output), '-f', 'null', '-'], timeout=60)
        report['outputs'].append({'preset': ident, 'video': str(output.relative_to(root)), 'sha256': hashlib.sha256(output.read_bytes()).hexdigest(), 'probe': probe(output), 'full_decode': True})
        for column, timestamp in enumerate(times):
            frame = target/f'frame-{timestamp}.png'
            context.run([ffmpeg(), '-v', 'error', '-y', '-ss', str(timestamp), '-i', str(output), '-frames:v', '1', str(frame)], timeout=30)
            with Image.open(frame) as image:
                sheet.paste(image.convert('RGB').resize((240, 240)), (column*240, row*260))
            draw.text((column*240+4, row*260+242), f'{ident} {timestamp:.3f}s', font=font, fill='white')
    sheet.save(folder/'contact-sheet.jpg')
    (folder/'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({'output': str(folder), 'videos': len(report['outputs']), 'duration': duration, 'api_spend_usd': 0}))


if __name__ == '__main__':
    main()
