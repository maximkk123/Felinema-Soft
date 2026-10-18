"""Read-only recipes for implemented media pipelines; never probes or applies them."""
from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter

from autotube.config import effective_llm_config
from autotube.gemini import selected_key as gemini_key, _recent as recent_gemini_price, PRICING_SOURCE as GEMINI_PRICING
from .cloud import pricing_model
from .languages import espeak_executable
from .pipelines import _credential_present
from .providers import _SERVICE_LINKS, PROVIDERS
from .runtime import ffmpeg, ffprobe

Mode = Literal['all', 'general', 'edits', 'autocut', 'story', 'faceless']
STORY = ['story', 'faceless']
SEMANTIC = ['edits', 'autocut']


def _url(value):
    try:
        parsed = urlsplit(value or '')
        return value if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password else None
    except ValueError:
        return None


def _price(*, amount=None, unit='не указан', source=None, verified=False,
           observed=None, status='unknown', basis=None, note=None):
    return dict(amount=amount, currency='USD', unit=unit, source_url=_url(source),
                verified=verified, observed_at=observed, status=status, basis=basis,
                unknown_reason=note)


def _local_price():
    return _price(amount=0, unit='API', verified=True, status='local',
                  basis='no_external_api', note='Без оплаты API. Оборудование, электричество и лицензии материалов не включены.')


def model_price(directory, model_id):
    item = pricing_model(directory, model_id)
    quote = item['price']
    reserve = quote['unit'] == 'reserved_call'
    return _price(amount=quote['usd'], unit=quote['unit'], source=item.get('source'),
                  verified=bool(item.get('pricing_verified')), observed=item.get('pricing_checked_at'),
                  status=item.get('pricing_status', 'unknown'), basis=item.get('verification_basis'),
                  note=('Резерв на запрос, не фактический тариф за токены. Сверьте цену перед запуском.' if reserve
                        else 'Тариф сверялся по официальному источнику; доступ и счёт аккаунта не проверялись.' if item.get('pricing_verified')
                        else 'Текущая цена требует проверки по официальному источнику; доступ и счёт аккаунта не проверялись.'))


def _gemini_price(settings):
    current = bool(recent_gemini_price(settings.price_confirmed_at) and settings.price_source == GEMINI_PRICING
                   and settings.input_usd_per_million is not None and settings.output_usd_per_million is not None)
    return _price(amount=settings.input_usd_per_million, unit='1M input tokens', source=settings.price_source,
                  verified=current, observed=settings.price_confirmed_at or None,
                  status='user_reviewed' if current else 'unverified', basis='user_project_attestation',
                  note=f'Выход: {settings.output_usd_per_million if settings.output_usd_per_million is not None else "не указан"} USD / 1M output tokens. Бесплатная квота и политика проекта проверяются отдельно.')


def _dependency(ident, name, *, role=None, provider='local', model=None, state='unknown',
                note='', required=True, when='Для этого набора', price=None, setup=()):
    service = _SERVICE_LINKS.get(provider, {})
    return dict(id=ident, role=role or name, name=name, provider=provider, model=model,
                required=required, when=when, readiness=state, readiness_note=note,
                price=price or (_local_price() if provider == 'local' else _price()), setup=list(setup),
                links=[dict(label=label, url=service[key]) for key, label in
                       [('keys', 'Подключение'), ('pricing', 'Тарифы'), ('docs', 'Документация')]
                       if service.get(key)])


def catalogue(directory: Path, service, mode: Mode = 'all', channel_id: str | None = None):
    """Filesystem/key-presence reads only. Account/model execution stays unverified."""
    config = service.config()
    channel = None
    warning = None
    if channel_id:
        if any(item.id == channel_id for item in config.channels):
            config, channel = service.channel_config(channel_id, config=config)
        else:
            warning = 'Канал ещё не сохранён или удалён: показаны общие настройки AutoTube, без проверки черновика.'
    production = config.production
    story = production.story_settings()
    credential_cache = {}

    def credential(provider, env=None):
        key = (provider, env)
        if key not in credential_cache:
            credential_cache[key] = _credential_present(provider, env)
        return credential_cache[key]

    def cloud(ident, name, model, *, required=True, when='Для этого набора'):
        item = pricing_model(directory, model)
        present = credential(item['provider'])
        return _dependency(ident, name, provider=item['provider'], model=model,
                           state='configured' if present else 'missing', required=required, when=when,
                           note=('Ключ сохранён; доступ к модели, баланс и генерация не проверялись.' if present
                                 else 'Сохраните ключ провайдера в подключениях. Подписка на чат не заменяет API-баланс.'),
                           price=model_price(directory, model),
                           setup=('Сверьте тариф и доступность точной модели.', 'Перед генерацией подтвердите смету и лимит расходов.'))

    try:
        ffmpeg(); ffprobe()
        media_state = 'configured'
    except RuntimeError:
        media_state = 'missing'
    renderer = _dependency('renderer', 'Сборка видео · FFmpeg и ffprobe', model='FFmpeg', state=media_state,
                           note='Проверено только наличие файлов. Фактический экспорт проверяется в проекте.',
                           setup=('Используйте полную сборку приложения с FFmpeg и ffprobe.',))
    voice = _dependency('local-voice', 'Локальная озвучка · eSpeak NG', model='eSpeak NG',
                        state='configured' if espeak_executable() else 'missing',
                        note='Нужен установленный голос языка сценария. Прослушайте пробу в настройках Story.',
                        setup=('Выберите «Локальный голос» и язык текста; проверьте пробу.',))
    assets = _dependency('source-assets', 'Свои исходники и права на них',
                         state='configured' if channel and production.source_asset_ids else 'unknown',
                         note='Выберите файлы в конкретном проекте/канале и подтвердите права. Каталог не анализирует содержимое.')
    transcript = _dependency('transcript', 'Расшифровка: свой SRT или локальное ASR',
                             state='configured' if channel and production.transcript_asset_ids else 'unknown',
                             note='Для анализа сюжета нужны реплики. Импортируйте SRT либо установите совместимую модель faster-whisper.',
                             setup=('Локальные модели → ASR: установите модель и проверьте распознавание, либо добавьте SRT.',))
    local_llm = _dependency('local-text', 'Локальная языковая модель', model=story.local_text_model or None,
                            state='configured' if story.local_text_model else 'missing',
                            note='Нужны точный ID модели и запущенный локальный OpenAI-compatible сервер. Соединение не проверялось.',
                            setup=('Story → Текст: локальная модель; укажите ID и локальный endpoint.',))
    semantic_local = _dependency('local-planner', 'Локальная модель смыслового анализа',
                                 note='Выберите local_model, точную модель и локальный endpoint в проекте. Правила сцен/громкости не заменяют понимание сюжета.',
                                 setup=('Edits/AutoCut → Автоматика: локальная модель; подключите расшифровку.',))
    semantic_cloud = _dependency('api-planner', 'Смысловой анализ · OpenAI', provider='openai', model='gpt-4.1-mini',
                                 state='configured' if credential('openai') else 'missing',
                                 note='Нужны ключ, точная модель, расшифровка и подтверждённый резерв. Доступ к модели не проверялся.',
                                 price=_price(unit='input/output tokens', source='https://openai.com/api/pricing/',
                                              note='Адаптер поддерживается; текущая токеновая цена не подтверждена. Резерв задаётся отдельно.'),
                                 setup=('Edits/AutoCut → Автоматика: облачный планировщик, OpenAI, gpt-4.1-mini.',))
    local_image = story.local_image
    image_ready = bool(local_image.model_dir and local_image.python and
                       Path(local_image.model_dir).is_dir() and Path(local_image.python).is_file())
    offline_images = _dependency('local-images', 'Локальные изображения · SD 1.5 safetensors', model='SD 1.5',
                                 state='configured' if image_ready else 'missing',
                                 note='Нужны совместимые веса и отдельная Python-среда. Наличие путей не подтверждает успешную генерацию.',
                                 setup=('Локальные изображения: подключите совместимую модель и среду; выполните пробу.',))
    own_images = _dependency('own-images', 'Свои изображения для всех блоков',
                             state='configured' if channel and story.image_asset_ids else 'unknown',
                             note='Назначьте изображения блокам и подтвердите права; заглушки Demo не являются генерацией.')
    manual_text = _dependency('manual-text', 'Готовый сценарий без API текста', model='local_rules',
                              note='Вставьте готовый текст, выключите адаптацию и выберите local_rules. Разбиение по правилам не дописывает и не исследует факты.',
                              setup=('Текст: «Свой сценарий», адаптация выключена, обработка по локальным правилам.',))
    camera = _dependency('camera', 'Локальное движение камеры', model='camera', state='configured',
                         note='Панорама/приближение готового изображения; не генеративная анимация персонажа.',
                         setup=('Анимация: «Камера», без облачного I2V.',))
    approval = _dependency('paid-approval', 'Смета и разрешение платных операций', provider='policy',
                           state='unknown', price=_price(unit='не тариф'),
                           note='Каталог не даёт согласие на расходы. Подтвердите актуальную смету и лимиты в конкретном запуске.',
                           setup=('Проверьте смету, бюджет проекта и лимиты AutoTube/канала перед запуском.',))
    text = cloud('cloud-text', 'Сценарий и план блоков · GPT-4.1 mini через fal', 'openai/gpt-4.1-mini')
    images = cloud('cloud-images', 'Изображения · FLUX.1 Schnell', 'fal-ai/flux/schnell')
    packs = []

    def pack(ident, name, tier, modes, summary, dependencies, *, text_input='any', limitations=(), setup=()):
        missing = [dep['name'] for dep in dependencies if dep['required'] and dep['readiness'] == 'missing']
        unchecked = [dep['name'] for dep in dependencies if dep['required'] and dep['readiness'] == 'unknown']
        packs.append(dict(id=ident, name=name, cost_tier=tier, modes=modes, summary=summary,
                          text_input=text_input, dependencies=dependencies, setup=list(setup),
                          limitations=list(limitations), total_price=None,
                          readiness=dict(status='missing' if missing else 'needs_verification', missing=missing, unchecked=unchecked)))

    pack('native-edit', 'Монтаж своих материалов · без API', 'local', ['general', 'edits'],
         'Ручной монтаж, переходы, звук и экспорт. Для автоматического понимания сюжета выберите смысловой набор.',
         [assets, renderer], limitations=('Автоматическая нарезка по сценам и громкости не гарантирует смысловую завершённость.',))
    pack('semantic-local', 'Edits / AutoCut · локальный смысловой анализ', 'local', SEMANTIC,
         'Исходный фильм + расшифровка + локальная модель отбора фрагментов + экспорт.',
         [assets, transcript, semantic_local, renderer], limitations=('VLM для понимания кадров подключается отдельно; без неё анализ опирается на текст и структурные признаки.',))
    pack('semantic-api', 'Edits / AutoCut · смысловой анализ через API', 'economy', SEMANTIC,
         'OpenAI планирует отбор по расшифровке; локальное ASR и монтаж не оплачиваются как облачная генерация.',
         [assets, transcript, semantic_cloud, renderer, approval], limitations=('Передаются выбранные текстовые свидетельства. Анализ кадров требует отдельной vision-модели.',))
    pack('autocut-visual', 'AutoCut · визуальная нарезка без API', 'local', ['autocut'],
         'Нарезка по сменам сцен и визуальным признакам, в том числе видео без речи. ASR и языковая модель не обязательны.',
         [assets, renderer], limitations=('Не выбирает сюжет, персонажа или событие по смыслу. Для такого задания нужен смысловой набор.',),
         setup=('AutoCut: выберите визуальный отбор без смыслового запроса и задайте диапазон длины клипа.',))
    pack('story-own', 'Story · свой сценарий и изображения', 'local', STORY,
         'Готовый текст → свои изображения → камера → локальный голос → видео. Генеративные API не нужны.',
         [manual_text, own_images, camera, voice, renderer], text_input='manual')
    pack('story-local', 'Story · локальная генерация', 'local', STORY,
         'Локальная LLM пишет сценарий, SD 1.5 рисует блоки, камера и локальный голос собирают видео.',
         [local_llm, offline_images, camera, voice, renderer], text_input='generated',
         limitations=('Веса и отдельные среды моделей не входят в обычную установку; скорость зависит от оборудования.',))
    pack('story-economy-manual', 'Story · недорогие изображения, свой текст', 'economy', STORY,
         'Оплачиваются изображения FLUX; готовый сценарий, движение камеры и локальный голос обходятся без их API.',
         [manual_text, images, camera, voice, renderer, approval], text_input='manual',
         limitations=('FLUX Schnell не принимает референсы персонажа. Цена округляется вверх для каждого мегапикселя изображения.',))
    pack('story-economy-generated', 'Story · недорогой сценарий и изображения', 'economy', STORY,
         'Один ключ fal: GPT-4.1 mini для текста, FLUX для изображений; камера и озвучка локальные.',
         [text, images, camera, voice, renderer, approval], text_input='generated',
         limitations=('Тариф текста требует отдельной сверки: указан резерв, а не подтверждённая стоимость токенов.', 'FLUX Schnell не поддерживает референсы персонажа.'))
    pack('story-cloud-motion', 'Story · референсы, анимация и облачный голос', 'quality', STORY,
         'GPT-4.1 mini + Nano Banana Pro + LongCat 720p + Inworld TTS через fal; полный набор генеративных этапов.',
         [text, cloud('reference-images', 'Изображения с референсами · Nano Banana Pro', 'fal-ai/nano-banana-pro'),
          cloud('cloud-motion', 'Анимация · LongCat 720p', 'fal-ai/longcat-video/distilled/image-to-video/720p'),
          cloud('cloud-voice', 'Облачная озвучка · Inworld', 'fal-ai/inworld-tts'), renderer, approval], text_input='generated',
         limitations=('720p относится к исходной анимации; экспорт 4K не превращает её в нативную 4K-генерацию.',
                      'Для собственного текста выберите local_rules без адаптации: тогда текстовый API не нужен.',
                      'Nano Banana: указанный тариф за 1K/2K; для 4K сверьте отдельную цену в каталоге моделей.'))

    addons = []
    live = channel is not None or config.mode == 'live'
    generated_roles = bool(live and production.format in STORY and production.mode != 'sources'
                           and (not story.script_text or story.input_mode == 'idea') and effective_llm_config(config, 'writer').model)
    required_roles = set()
    if generated_roles:
        required_roles.update(('editor', 'writer', 'director'))
    if (live and production.format not in SEMANTIC and (production.format not in STORY or production.mode == 'sources')
            and effective_llm_config(config, 'director').model):
        required_roles.add('director')
    if channel and channel.niche.proposal_method == 'api':
        required_roles.add('editor')
    if live and (config.editorial_review.enabled or not production.fiction):
        required_roles.update(('researcher', 'quality'))
    role_names = {'editor': 'Выбор ниши и редактор', 'researcher': 'Фактическое исследование',
                  'writer': 'Автор сценария', 'director': 'Режиссёр', 'quality': 'Проверка качества',
                  'publisher': 'Текст публикации', 'analyst': 'Аналитик канала'}
    for role, name in role_names.items():
        effective = effective_llm_config(config, role)
        local = effective.provider == 'local_model'
        provider = 'local' if local else 'fal' if effective.provider == 'fal' else 'gemini' if effective.provider == 'gemini' else 'autotube_llm'
        key_provider = next((ident for ident, names in PROVIDERS.items() if effective.api_key_env in names), 'autotube_llm')
        present = (True if local else credential('fal') if provider == 'fal' else bool(gemini_key(effective.gemini))
                   if provider == 'gemini' else credential(key_provider, effective.api_key_env))
        price = _local_price() if local else _price(amount=effective.reservation_usd_per_call, unit='reserved_call', status='reservation',
                                                   note='Это настроенный резерв роли, не проверенная цена токенов или обещание итоговой стоимости.')
        if provider == 'gemini':
            price = _gemini_price(effective.gemini)
        elif provider == 'fal' and effective.model:
            from .providers import UnsupportedModel
            try:
                price = model_price(directory, effective.model)
                price['unknown_reason'] = (price.get('unknown_reason') or '') + f' Настроенный резерв роли: {effective.reservation_usd_per_call:g} USD/запрос; исполнитель использует больший из него и резерва тарифа.'
            except UnsupportedModel:
                pass
        addons.append(_dependency('role-' + role, 'AutoTube · ' + name, provider=provider, model=effective.model or None,
                                  required=role in required_roles or bool(live and effective.model and
                                      (role == 'publisher' or role == 'analyst' and production.format != 'story')),
                                  when='Для текущих этапов канала; отдельно от генераторов Story',
                                  state='configured' if effective.model and present else 'missing', price=price,
                                  note='Показана эффективная модель этой роли с наследованием настроек канала. Ключ/ID не подтверждают работоспособность; Story настраивает свои генераторы отдельно.',
                                  setup=('Канал → API и бюджет → соответствующая роль; выберите точную модель и разрешения.',)))
    addons.extend([
        _dependency('youtube-research', 'Наблюдения YouTube для выбора ниши', provider='youtube',
                    required=bool(channel and channel.niche.proposal_method == 'api' and channel.niche.research_mode == 'youtube'),
                    when='Для выбора ниши на основе реальных наблюдений, вместе с моделью редактора',
                    price=_price(unit='YouTube quota units', source=_SERVICE_LINKS['youtube']['pricing'], note='Квота запросов, не подтверждённая цена за ролик.'),
                    note='Нужны Google OAuth, привязка канала и явный сбор свежего отчёта нужного региона/языка. Наличие OAuth не проверялось.',
                    setup=('Подключите YouTube; «Ниша и контент» → получите наблюдения → выберите предложение через модель редактора.',)),
        _dependency('youtube-publish', 'Публикация на YouTube', provider='youtube', required=bool(live and config.publishing.enabled),
                    when='Только для загрузки готового видео; не нужна для локального экспорта',
                    price=_price(unit='YouTube quota units', source=_SERVICE_LINKS['youtube']['pricing'], note='Ограничения и квоты аккаунта проверяются отдельно.'),
                    note='Нужны OAuth с правами загрузки, подтверждённый канал и разрешение публикации. Запланированное время не заменяет авторизацию.',
                    setup=('Подключите канал и проверьте разрешения в публикации; включайте автоматическую отправку отдельно.',)),
        _dependency('fact-sources', 'Проверка фактов · свои источники или Tavily', provider='tavily',
                    required=bool(live and (not production.fiction or config.editorial_review.enabled)),
                    when='Для фактических материалов при включённом исследовании',
                    state=('configured' if production.factual.sources else 'missing') if production.factual.source_mode == 'provided'
                    else 'configured' if credential('autotube_tavily') else 'missing',
                    price=_price(unit='search credits', source='https://www.tavily.com/pricing', note='Текущий тариф Tavily не подтверждён; свои проверенные источники не требуют поиска API.'),
                    note='Tavily ищет источники, модель researcher/quality обрабатывает их отдельно; языковая модель сама по себе не подтверждает факты.'),
        cloud('optional-whisper', 'Облачная расшифровка · OpenAI Whisper', 'openai/whisper-1', required=False,
              when='Альтернатива локальному ASR в редакторе; не обязательна для Story с известным текстом'),
        cloud('optional-elevenlabs', 'Голос · ElevenLabs Multilingual v2', 'elevenlabs/eleven_multilingual_v2', required=False,
              when='Альтернатива локальному голосу в Story; точный voice ID и тариф аккаунта задаются отдельно'),
        cloud('optional-openai-voice', 'Голос · OpenAI TTS', 'openai/tts-1', required=False,
              when='Альтернатива локальному голосу в Story'),
        _dependency('visual-analysis', 'Смысловой анализ кадров · VLM', required=False,
                    when='Когда нужно понимать видимое действие, а не только расшифровку',
                    note='Поддерживается локальная VLM либо OpenAI vision. Нужны точная совместимая модель и разрешение на отправку кадров для API.',
                    setup=('Edits/AutoCut → Анализ кадров: выберите local_model или API OpenAI, модель и бюджет.',)),
        _dependency('gemini-text', 'Текст · Gemini с политикой проекта', provider='gemini', required=False,
                    when='Альтернатива текста Story или редакционной роли',
                    state='configured' if story.gemini.model and gemini_key(story.gemini) else 'missing',
                    model=story.gemini.model or None,
                    price=_gemini_price(story.gemini),
                    note='Нужны точная модель, проект, подтверждённый billing tier, политика бесплатных/платных запросов и согласие на обработку данных.'),
        cloud('optional-veo', 'Анимация · Veo 3.1', 'fal-ai/veo3.1/image-to-video', required=False,
              when='Альтернатива LongCat; отдельные модели/тарифы для нативных 720p, 1080p и 4K'),
        _dependency('openai-images', 'Изображения · GPT Image 2.5', provider='openai', model=story.openai_image.model,
                    required=False, when='Альтернатива FLUX / Nano Banana в Story',
                    state='configured' if credential('openai', story.openai_image.key_env) else 'missing',
                    price=_price(amount=story.openai_image.request_cost_usd, unit='complete_image_request',
                                 source=story.openai_image.price_source, observed=story.openai_image.price_verified_at or None,
                                 status='reservation', note='Пользовательский резерв полного запроса, не цена изображения. Должен покрывать текст, референсы и результат выбранного качества.'),
                    note='Нужны ключ, точная модель и подтверждённый полный резерв под размер, качество и фактические референсы.'),
        _dependency('local-motion', 'Локальная анимация · LTX', required=False,
                    when='Альтернатива камере и облачному I2V',
                    note='Нужны совместимые веса LTX и отдельная Python-среда; установщик не скачивает их. CPU экспериментален, доступность/скорость проверяются пробой.'),
    ])
    if live and production.format not in STORY and production.subtitles:
        addons.append({**transcript, 'id': 'channel-subtitles', 'name': 'Субтитры исходного видео · SRT или ASR',
                       'required': True, 'when': 'В текущем канале включены субтитры; для видео без речи их можно отключить.'})
    if live:
        addons.append({**approval, 'id': 'channel-approval', 'required': True,
                       'when': 'Проверьте разрешения и лимиты выбранного канала; локальные операции не требуют оплаты.'})
    for pack in packs:
        if 'faceless' in pack['modes']:
            pack['setup'].insert(0, 'Во вкладке Faceless сначала выберите «Создавать из темы · без исходников» для перехода к генерации через Story; затем настройте перечисленные этапы.')
        if live:
            pack['limitations'].append('Рецепт не меняет настройки канала. Для AutoTube также нужны отмеченные обязательными роли, источники, разрешения и OAuth ниже; локальный набор медиа не делает эти этапы бесплатными.')
        for dep in addons:
            if dep['required'] and dep['readiness'] in ('missing', 'unknown'):
                pack['readiness']['missing' if dep['readiness'] == 'missing' else 'unchecked'].append(dep['name'])
        if pack['readiness']['missing']:
            pack['readiness']['status'] = 'missing'
    return dict(version=1, mode=mode, channel_id=channel_id, read_only=True, external_requests=0,
                scope='effective_channel' if channel else 'autotube_defaults_and_project_recipes', channel_warning=warning,
                pricing_note='Стоимость API-использования, не ключа. Общая сумма зависит от числа блоков, пикселей, секунд, символов и токенов; резерв не равен счёту. Подписки на чат и API-баланс различаются.',
                packs=[pack for pack in packs if mode == 'all' or mode in pack['modes']], addons=addons)


def create_router(directory: Path, service):
    router = APIRouter(prefix='/api')

    @router.get('/provider-packs')
    def provider_packs(mode: Mode = 'all', channel_id: str | None = None):
        return catalogue(directory, service, mode, channel_id)

    return router
