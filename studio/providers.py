"""Provider credentials and a conservative, source-linked model registry.

Keys never belong in a project, journal or saved JSON. Environment bindings take
precedence over an operating-system credential store; no file-store fallback.
"""
from __future__ import annotations

import copy
import os
import re
from typing import Any


class ProviderError(RuntimeError):
    pass


class MissingKey(ProviderError):
    pass


class UnsupportedModel(ProviderError):
    pass


PROVIDERS = {
    'fal': ('FELINEMA_AUTOTUBE_FAL_KEY', 'FAL_KEY'),
    'openai': ('OPENAI_API_KEY',), 'elevenlabs': ('ELEVENLABS_API_KEY',),
    'anthropic': ('ANTHROPIC_API_KEY',), 'gemini': ('GEMINI_API_KEY',),
    'deepgram': ('DEEPGRAM_API_KEY',), 'assemblyai': ('ASSEMBLYAI_API_KEY',),
    'stability': ('STABILITY_API_KEY',), 'youtube_client_id': ('YOUTUBE_CLIENT_ID',),
    'youtube_client_secret': ('YOUTUBE_CLIENT_SECRET',),
    'autotube_llm': ('FELINEMA_AUTOTUBE_LLM_KEY',),
    **{'autotube_'+role: ('FELINEMA_AUTOTUBE_'+role.upper()+'_KEY',)
       for role in ('editor','researcher','writer','director','quality','publisher','analyst','tavily','elevenlabs','pexels')},
}


def _secure_keyring():
    try:
        import keyring
        backend = keyring.get_keyring()
        # The keyring package supports plaintext third-party backends. Permit
        # only its OS credential stores, including secure chained children.
        def secure(candidate):
            name = type(candidate).__module__
            if name == 'keyring.backends.chainer':
                return [x for x in candidate.backends if secure(x)]
            return name.startswith(('keyring.backends.Windows', 'keyring.backends.macOS',
                                    'keyring.backends.SecretService', 'keyring.backends.kwallet'))
        eligible = secure(backend)
        if isinstance(eligible, list):
            return eligible[0] if eligible else None
        return backend if eligible else None
    except Exception:
        return None


def _check_provider(provider: str):
    if provider not in PROVIDERS:
        raise ProviderError('Неизвестный провайдер.')


def get_key(provider: str, *, env_name: str | None = None) -> str | None:
    _check_provider(provider)
    names = PROVIDERS[provider]
    if env_name:
        if not re.fullmatch(r'[A-Z][A-Z0-9_]{1,100}', env_name):
            raise ProviderError('Недопустимое имя переменной ключа.')
        names = (env_name,)
    for name in names:
        value = os.environ.get(name, '').strip()
        if value:
            return value
    backend = _secure_keyring()
    if backend:
        try:
            value = backend.get_password('Felinema', provider)
            if value:
                return value
            legacy = backend.get_password('vidforge', provider)
            if legacy:
                backend.set_password('Felinema', provider, legacy)
                return legacy
        except Exception:
            pass
    return None


def connections() -> list[dict]:
    secure = _secure_keyring() is not None
    result = []
    for provider, names in PROVIDERS.items():
        env_present = any(bool(os.environ.get(x, '').strip()) for x in names)
        result.append({'provider': provider, 'configured': bool(get_key(provider)),
                       'source': 'environment' if env_present else ('keyring' if get_key(provider) else None),
                       'environment_variables': list(names), 'keyring_available': secure})
    return result


def set_key(provider: str, key: str) -> dict:
    _check_provider(provider)
    if not isinstance(key, str) or len(key) > 16384 or '\x00' in key:
        raise ProviderError('Недопустимый ключ.')
    if not key.strip():
        return next(x for x in connections() if x['provider'] == provider)
    backend = _secure_keyring()
    if backend is None:
        raise ProviderError('Системное защищённое хранилище недоступно. Задайте ' + PROVIDERS[provider][0] + ' в окружении; ключ не сохранён.')
    try:
        backend.set_password('Felinema', provider, key.strip())
    except Exception:
        raise ProviderError('Системное хранилище отклонило запись ключа. Используйте переменную окружения.') from None
    return next(x for x in connections() if x['provider'] == provider)


def delete_key(provider: str) -> dict:
    _check_provider(provider)
    backend = _secure_keyring()
    if backend:
        for service in ('Felinema', 'vidforge'):
            try:
                if backend.get_password(service, provider):
                    backend.delete_password(service, provider)
            except Exception:
                raise ProviderError('Не удалось удалить ключ из системного хранилища.') from None
    result = next(x for x in connections() if x['provider'] == provider)
    result['environment_still_configured'] = result['source'] == 'environment'
    return result


def redact(value: Any, *, secrets: tuple[str, ...] = ()) -> Any:
    """Sanitize diagnostics defensively; HTTP error bodies are never logged."""
    if isinstance(value, dict):
        return {k: ('[REDACTED]' if re.search(r'key|token|authorization|secret|password', k, re.I) else redact(v, secrets=secrets)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(x, secrets=secrets) for x in value]
    if isinstance(value, str):
        for key in secrets:
            if key:
                value = value.replace(key, '[REDACTED]')
        for names in PROVIDERS.values():
            for name in names:
                key = os.environ.get(name, '')
                if key:
                    value = value.replace(key, '[REDACTED]')
        value = re.sub(r'(?i)(authorization\s*[:=]\s*)([^\n]+)', r'\1[REDACTED]', value)
        return value
    return value


def _model(ident, name, role, price, unit, **extra):
    return {'id': ident, 'model_id': ident, 'name': name, 'provider': 'fal', 'role': role,
            'price': {'usd': price, 'unit': unit}, 'pricing_status': 'unverified',
            'pricing_verified': False, 'availability_verified': False,
            'schema_verified': True, 'schema_checked_at': '2026-10-14',
            'schema_source': 'https://github.com/fal-ai/fal-js/blob/main/libs/client/src/types/endpoints.ts',
            'source': 'https://fal.ai/models/' + ident,
            'pricing_checked_at': None, 'documentation_attempted_at': '2026-10-14',
            'verification_note': 'Официальный сайт недоступен из среды (proxy HTTP 403); архивный тариф не является текущей котировкой.',
            **extra}


_MODELS = [
    _model('fal-ai/flux/schnell', 'FLUX.1 Schnell · экономный', 'image', .003, 'megapixel_rounded_up',
           supports_references=False, parameters=['width', 'height', 'seed'], max_pixels=2097152),
    _model('fal-ai/nano-banana-pro', 'Nano Banana Pro · требуется проверка тарифа', 'image', .15, 'image_1k_2k',
           supports_references=True, reference_endpoint='fal-ai/nano-banana-pro/edit', parameters=['aspect_ratio', 'resolution', 'seed'],
           resolutions=['1K', '2K', '4K'], price_4k_usd=.30,
           verification_note='Endpoint и параметры подтверждены официальным fal-ai/fal-js; текущий тариф не подтверждён. Платный запуск в строгом режиме заблокирован.'),
    _model('fal-ai/longcat-video/distilled/image-to-video/480p', 'LongCat I2V 480p', 'animation', .005, 'second', fps=15),
    _model('fal-ai/longcat-video/distilled/image-to-video/720p', 'LongCat I2V 720p', 'animation', .01, 'second', fps=30),
    _model('fal-ai/inworld-tts', 'Inworld TTS', 'tts', .01, '1000_characters',
           voices=['Dmitry (ru)', 'Elena (ru)', 'Svetlana (ru)', 'Nikolai (ru)', 'Craig (en)', 'Loretta (en)', 'Luna (en)', 'Hana (en)']),
    _model('openai/gpt-4.1-mini', 'GPT-4.1 mini через fal', 'text', .06, 'reserved_call', endpoint='openrouter/router', source='https://fal.ai/models/openrouter/router'),
]


_nano_edit = copy.deepcopy(_MODELS[1])
_nano_edit.update(id='fal-ai/nano-banana-pro/edit', model_id='fal-ai/nano-banana-pro/edit', name='Nano Banana Pro · по референсам', source='https://fal.ai/models/fal-ai/nano-banana-pro/edit')
_MODELS.append(_nano_edit)
_MODELS.append(_model('openai/whisper-1','OpenAI Whisper-1','asr',.006,'minute',provider='openai',source='https://platform.openai.com/docs/pricing',schema_verified=False,schema_source='https://platform.openai.com/docs/api-reference/audio/createTranscription'))


def model_catalog() -> list[dict]:
    return copy.deepcopy(_MODELS)


def get_model(ident: str) -> dict:
    for model in _MODELS:
        if model['id'] == ident:
            return copy.deepcopy(model)
    raise UnsupportedModel('Модель не входит в реестр поддерживаемых адаптеров: ' + str(ident)[:150])


# Kept as a lazy export to avoid circular imports for public API consumers.
def __getattr__(name):
    if name in {'ProviderClient', 'BudgetExceeded', 'UnknownOutcome', 'budget_summary', 'set_budget'}:
        from . import cloud
        return getattr(cloud, name)
    raise AttributeError(name)
