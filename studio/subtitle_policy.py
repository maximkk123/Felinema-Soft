"""Deterministic, per-video caption choice from actual timing and creative context.

Local lexical rules are inspectable heuristics, not semantic understanding or
word alignment. The selected template is frozen before rendering scene pages.
"""
from __future__ import annotations

from collections import Counter
import re

from .models import Cue, Subtitles

POLICY_VERSION = 1
FAMILIES = ('readable', 'cinematic', 'story', 'shorts', 'animated')
_LOCKS = {
    'font': ('font', 'font_asset', 'font_weight', 'bold', 'italic'),
    'colors': ('color', 'accent_color', 'outline_color', 'background_color', 'background_opacity'),
    'position': ('position', 'margin', 'margin_horizontal'),
    'size': ('size', 'spacing', 'line_spacing', 'max_lines', 'max_words'),
}
_STOP = set('этот эта это эти того тогда когда чтобы который которая которые только очень своей своего через после перед здесь каждый каждая история рассказывает новой новую begins every story this that there their with from about into your have will were been'.split())


def _tokens(text):
    return re.findall(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", text.casefold(), re.UNICODE)


def _context_text(context):
    context = context if isinstance(context, dict) else {}
    course = context.get('course_snapshot') or {}
    profile = course.get('profile') or {} if isinstance(course, dict) else {}
    if not isinstance(profile, dict):
        profile = {}
    visual = profile.get('visual_style') or {}
    values = [context.get('mode'), profile.get('niche'), profile.get('brief'), profile.get('genre'),
              visual.get('name') if isinstance(visual, dict) else None,
              visual.get('description') if isinstance(visual, dict) else None]
    return ' '.join(value[:4000] for value in values if isinstance(value, str)).casefold()


def select_subtitle_style(config: Subtitles, cues: list[Cue], width: int, height: int, context=None):
    """Return a frozen render configuration and a non-secret explanation report."""
    context = context if isinstance(context, dict) else {}
    if config.selection_mode == 'pinned':
        return config.model_copy(deep=True), {'policy_version': POLICY_VERSION, 'mode': 'pinned', 'template_id': config.template_id,
            'reason': 'Пользователь закрепил шаблон; оформление сохранено.', 'keywords': config.keywords, 'changed': False}
    from .subtitle_styles import builtin_templates
    text = ' '.join(cue.text for cue in cues)
    tokens = _tokens(text)
    spoken_seconds = sum(cue.end-cue.start for cue in cues)
    wpm = len(tokens) * 60 / spoken_seconds if spoken_seconds else 0
    cps = sum(len(cue.text.replace(' ', '')) for cue in cues) / spoken_seconds if spoken_seconds else 0
    aligned = bool(cues) and all(cue.words for cue in cues) and context.get('timing_source') != 'illustrative_not_ASR'
    portrait = height > width
    course_text = _context_text(context)
    signals = []
    scores = Counter({'clean': 5, 'box': 3, 'cinematic': 2, 'reveal_phrase': 1})
    if re.search(r'документ|науч|историч|объясн|образован|science|documentary|history|explain|education', course_text):
        scores.update({'documentary': 14, 'news_lower_third': 8, 'box': 5})
        signals.append('Документальная или объясняющая подача курса: спокойная типографика.')
    if re.search(r'сказ|вымышлен|повеств|художеств|fiction|fairy|story|storybook', course_text):
        scores.update({'storybook': 12, 'reveal_phrase': 5, 'dialogue': 3})
        signals.append('Повествовательная подача курса: единый спокойный стиль.')
    if re.search(r'кино|атмосфер|cinema|atmospher|film|edits', course_text):
        scores.update({'cinematic': 10, 'soft_focus': 5, 'minimal_outline': 3})
        signals.append('Кинематографическая подача курса: сдержанное движение текста.')
    if re.search(r'динами|экшен|спорт|игров|dynamic|action|sport|gaming', course_text):
        scores.update({'phrase_pop': 10, 'bounce_caption': 7, 'bold_shorts': 5})
        if aligned:
            scores.update({'word_highlight': 12, 'focus_word': 7})
        signals.append('Динамическая подача курса: короткие фразы с акцентом.')
    if portrait:
        scores.update({'phrase_pop': 4, 'bold_shorts': 3, 'reveal_phrase': 2})
        signals.append('Вертикальный кадр: компактные фразы, максимум две строки.')
    if len({cue.speaker for cue in cues if cue.speaker}) > 1:
        scores.update({'dialogue': 20})
        signals.append('Несколько говорящих: подписи реплик.')
    if wpm > 190 or cps > 22:
        scores.update({'documentary': 30, 'box': 30, 'clean': 25, 'reveal_phrase': 12, 'cinematic': 20, 'phrase_pop': 12})
        signals.append('Высокая плотность речи: приоритет устойчивой читаемой фразы.')
    families = set(config.allowed_families or FAMILIES)
    candidates = [item for item in builtin_templates() if item['category'] in families and (aligned or not item['requires_word_timings'])]
    if config.auto_keywords:
        candidates = [item for item in candidates if item['style']['word_mode'] == 'phrase' and item['style']['animation'] not in {'letters', 'burst'}]
    if not candidates:
        raise ValueError('Нет доступного шаблона в разрешённом семействе с текущими метками речи')
    ranked = sorted(candidates, key=lambda item: (-scores[item['id']], item['id']))
    selected = ranked[0]
    values = {**config.model_dump(), **selected['style'], 'selection_mode': 'pinned', 'allowed_families': config.allowed_families,
              'style_locks': config.style_locks, 'auto_keywords': False, 'keywords': list(config.keywords)}
    for group in config.style_locks:
        for field in _LOCKS[group]:
            values[field] = getattr(config, field)
    keyword_method = 'manual'
    if config.auto_keywords:
        # Extract existing lexical tokens only; never paraphrase the cue text.
        counts = Counter(token for token in tokens if len(token) >= 5 and token not in _STOP)
        topic = set(_tokens(course_text))
        words = sorted(counts, key=lambda token: (-(token in topic), -counts[token], -len(token), token))[:3]
        values['keywords'] = list(dict.fromkeys([*config.keywords, *words]))[:100]
        keyword_method = 'local_lexical_context_and_frequency'
    resolved = Subtitles.model_validate(values)
    report = {'policy_version': POLICY_VERSION, 'mode': 'auto', 'template_id': selected['id'], 'family': selected['category'],
              'allowed_families': sorted(families), 'style_locks': config.style_locks, 'signals': signals,
              'reason': '; '.join(signals) if signals else 'Нейтральный читаемый стиль: контекста недостаточно для более специального выбора.',
              'speech_words_per_minute': round(wpm, 2), 'speech_characters_per_second': round(cps, 2),
              'has_word_timestamps': aligned, 'keywords': resolved.keywords, 'keyword_method': keyword_method,
              'candidates': [{'id': item['id'], 'family': item['category'], 'score': scores[item['id']]} for item in ranked],
              'context_used': bool(course_text), 'scope': 'one_template_for_complete_video',
              'limits': ['Deterministic lexical/readability rules, not semantic quality or face detection.',
                         'No word timestamps are created; supplied speech intervals remain unchanged.']}
    return resolved, report
