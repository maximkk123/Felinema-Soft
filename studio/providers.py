"""Provider credentials and a conservative, source-linked model registry.

Keys never belong in a project, journal or saved JSON. Environment bindings take
precedence over an operating-system credential store; no file-store fallback.
"""
from __future__ import annotations

import copy
import os
import re
from datetime import datetime,date,timezone
from typing import Any


class ProviderError(RuntimeError):
    pass


class ProviderDeferred(ProviderError):
    """A known pre-submit wait; retry the same durable stage at retry_at."""
    def __init__(self, message: str, retry_at: float):
        self.retry_at = retry_at
        super().__init__(message)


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
    _model('fal-ai/nano-banana-pro', 'Nano Banana Pro', 'image', .15, 'image_1k_2k',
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


_MODELS.extend([
 _model('elevenlabs/eleven_multilingual_v2','ElevenLabs Multilingual v2','tts',None,'1000_characters',provider='elevenlabs',source='https://elevenlabs.io/pricing/api',schema_verified=True,schema_source='https://github.com/elevenlabs/elevenlabs-python/blob/main/src/elevenlabs/text_to_speech/client.py',timestamps='provider_characters',subscription_dependent=True),
 _model('elevenlabs/eleven_flash_v2_5','ElevenLabs Flash v2.5','tts',None,'1000_characters',provider='elevenlabs',source='https://elevenlabs.io/pricing/api',schema_verified=True,schema_source='https://github.com/elevenlabs/elevenlabs-python/blob/main/src/elevenlabs/text_to_speech/client.py',timestamps='provider_characters',subscription_dependent=True),
 _model('openai/tts-1','OpenAI TTS-1','tts',.015,'1000_characters',provider='openai',source='https://openai.com/api/pricing/',schema_verified=False,timestamps='measured_phrase_audio'),
 _model('openai/tts-1-hd','OpenAI TTS-1 HD','tts',.030,'1000_characters',provider='openai',source='https://openai.com/api/pricing/',schema_verified=False,timestamps='measured_phrase_audio'),
])

from .veo import veo_models
_MODELS.extend(veo_models())

# Read-only HTTPS retrieval of the visible billing paragraph, 2026-10-14.
# Exact quotes and full HTML SHA256 are preserved in docs/PROVIDER_PRICE_EVIDENCE.json.
_PUBLIC_QUOTES={
 'fal-ai/flux/schnell':'bb93926cdb9b0fcaa823ea3c3ee3c37810402e010fa39ace3d0819333519dd93',
 'fal-ai/nano-banana-pro':'d748042d99c0968676b6dec47c190c22d5540bb931502d46d90bd3dbbe1f9e93',
 'fal-ai/longcat-video/distilled/image-to-video/480p':'1ce1dfe5114661b699adcfa129cc3e160a84c46c0ed19970ff5ef4a04a6df2bf',
 'fal-ai/longcat-video/distilled/image-to-video/720p':'592308da27ae971dff584b926a5259073a89d10fdce5ed5e6da3c674d93efa8e',
 'fal-ai/inworld-tts':'15a1269babec05063517d13a4120217e66cbafe457432bb4e8d76d6ed6e42409',
 'fal-ai/nano-banana-pro/edit':'13f3a53feae35357a2952d42dc9560fcc3c8d6e1e4b92a4ee83f36d314e83e62',
}
for _item in _MODELS:
    if _item['id'] in _PUBLIC_QUOTES:
        _item.update(pricing_status='verified_public_quote',pricing_verified=True,pricing_checked_at='2026-10-14',
                     verification_basis='official_visible_billing_paragraph',pricing_evidence_sha256=_PUBLIC_QUOTES[_item['id']],
                     pricing_max_age_days=30,verification_note='Публичный тариф прочитан на официальной странице по HTTPS 2026-10-14; account invoice/доступность не проверены. Налоги и индивидуальные условия аккаунта могут отличаться.')


def model_catalog() -> list[dict]:
    return [get_model(item['id']) for item in _MODELS]


def get_model(ident: str) -> dict:
    for model in _MODELS:
        if model['id'] == ident:
            value=copy.deepcopy(model)
            if value.get('verification_basis')=='official_visible_billing_paragraph':
                age=(datetime.now(timezone.utc).date()-date.fromisoformat(value['pricing_checked_at'])).days
                if not -1<=age<=value['pricing_max_age_days']:
                    value.update(pricing_verified=False,pricing_status='expired_public_quote')
            if ident=='fal-ai/inworld-tts':
                from .languages import _INWORLD
                value['voices']=[voice for names in _INWORLD.values() for voice in names]
            return value
    raise UnsupportedModel('Модель не входит в реестр поддерживаемых адаптеров: ' + str(ident)[:150])


# Kept as a lazy export to avoid circular imports for public API consumers.
def __getattr__(name):
    if name in {'ProviderClient', 'BudgetExceeded', 'UnknownOutcome', 'budget_summary', 'set_budget'}:
        from . import cloud
        return getattr(cloud, name)
    raise AttributeError(name)


_SERVICE_LINKS={
 'fal':{'name':'fal.ai','signup':'https://fal.ai','keys':'https://fal.ai/dashboard/keys','billing':'https://fal.ai/dashboard/billing','pricing':'https://fal.ai/pricing','docs':'https://docs.fal.ai'},
 'openai':{'name':'OpenAI API','signup':'https://platform.openai.com/signup','keys':'https://platform.openai.com/api-keys','billing':'https://platform.openai.com/settings/organization/billing/overview','pricing':'https://openai.com/api/pricing/','docs':'https://platform.openai.com/docs'},
 'elevenlabs':{'name':'ElevenLabs','signup':'https://elevenlabs.io','keys':'https://elevenlabs.io/app/settings/api-keys','billing':'https://elevenlabs.io/app/subscription','pricing':'https://elevenlabs.io/pricing/api','docs':'https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps'},
 'youtube':{'name':'YouTube OAuth','signup':'https://console.cloud.google.com/','keys':'https://console.cloud.google.com/apis/credentials','billing':None,'pricing':'https://developers.google.com/youtube/v3/determine_quota_cost','docs':'https://developers.google.com/youtube/v3/guides/auth/installed-apps'},
 'local':{'name':'Локальные модели','signup':None,'keys':None,'billing':None,'pricing':None,'docs':'https://github.com/ggml-org/llama.cpp'},
}


def service_catalog(data_dir=None):
    from .cloud import tariff_catalog
    models=tariff_catalog(data_dir) if data_dir is not None else model_catalog()
    configured={item['provider']:item['configured'] for item in connections()}
    evidence={}
    if data_dir is not None:
        from pathlib import Path
        import json
        file=Path(data_dir)/'provider-evidence'/'price-source-checks.json'
        try:evidence={row['provider']:row for row in json.loads(file.read_text(encoding='utf-8'))}
        except (OSError,ValueError,TypeError,KeyError):pass
    for model in models:
        model.update(currency='USD',minimum_billable_quantity=1 if model['price']['unit'] in ('megapixel_rounded_up','image_1k_2k','reserved_call') else 0,
                     rounding='ceil_each_image_megapixels' if model['price']['unit']=='megapixel_rounded_up' else 'provider_units_and_conservative_microdollar',
                     estimate_reserve_fraction=.15,price_applies_to='API usage; account plan, tax and subscription conditions may differ',
                     price_is_for_key=False)
    result=[]
    for provider,links in _SERVICE_LINKS.items():
        result.append({'provider':provider,**links,'configured':configured.get(provider,False) if provider not in ('youtube','local') else None,
                       'authentication':'oauth' if provider=='youtube' else 'none' if provider=='local' else 'api_key',
                       'models':[model for model in models if model['provider']==provider],
                       'pricing_explanation':'Оплачиваются услуги модели и объём использования; строка API-ключа не продаётся. Подписка на чат/веб-приложение не означает включённый API.',
                       'link_evidence':'official_provider_domains','link_live_status':'model_price_pages_verified' if provider=='fal' else 'not_all_links_verified',
                       'price_lookup_attempted_at':'2026-10-14','price_refresh_status':evidence.get(provider,{}).get('status','public_model_quotes_verified' if provider=='fal' else 'account_specific_or_unverified'),
                       'price_refresh_evidence':evidence.get(provider),
                       'subscription_quota':'account_specific_not_cloned_per_channel'})
    return result


def refresh_price_sources(data_dir,*,provider=None,transport=None):
    """Fetch official pages read-only; never scrape an ambiguous dollar into a rate.

    A successful page fetch updates source evidence, not a fictitious verified
    per-model price. API/account-specific amounts remain an explicit tariff edit.
    """
    import hashlib,json
    from datetime import datetime,timezone
    from pathlib import Path
    import httpx
    from .runtime import atomic_json
    selected={key:links for key,links in _SERVICE_LINKS.items() if key in ('fal','openai','elevenlabs') and (not provider or provider==key)}
    if not selected:raise ProviderError('Для выбранного провайдера нет обновляемого источника цен.')
    evidence=[]
    with httpx.Client(transport=transport,timeout=15,follow_redirects=False) as client:
        for key,links in selected.items():
            row={'provider':key,'source':links['pricing'],'checked_at':datetime.now(timezone.utc).isoformat(),'rates_changed':False}
            try:
                with client.stream('GET',links['pricing'],headers={'Accept':'text/html,application/json'}) as response:
                    if response.status_code!=200:
                        row.update(status='unavailable',http_status=response.status_code)
                    else:
                        content=bytearray()
                        for block in response.iter_bytes(65536):
                            content.extend(block)
                            if len(content)>2*1024*1024:raise ProviderError('Страница тарифа слишком велика.')
                        row.update(status='source_retrieved_manual_review_required',sha256=hashlib.sha256(content).hexdigest(),bytes=len(content))
            except (httpx.HTTPError,ProviderError):row.update(status='network_unavailable')
            row['message']='Проверьте ставку вашего API-плана и сохраните единицы/источник/дату в редакторе тарифа. Предыдущий тариф не перезаписан непроверенным числом.'
            evidence.append(row)
    directory=Path(data_dir)/'provider-evidence';directory.mkdir(parents=True,exist_ok=True)
    try:previous={row['provider']:row for row in json.loads((directory/'price-source-checks.json').read_text(encoding='utf-8'))}
    except (OSError,ValueError,TypeError,KeyError):previous={}
    previous.update({row['provider']:row for row in evidence})
    atomic_json(directory/'price-source-checks.json',list(previous.values()))
    return {'checks':evidence,'paid_calls':0,'rates_changed':False,'manual_tariff_edit_available':True}
