"""Extensible BCP-47 language and actual installed voice capabilities.

A model's declared language support is distinct from audio verified in Felinema.
Local voices are discovered from the installed engine; this module downloads none.
"""
from __future__ import annotations
import os,re,shutil,subprocess
from pathlib import Path
from .providers import ProviderError
from .processes import run as run_process

_NAMES={
 'ru':('Русский','Russian','Русский'),'be':('Белорусский','Belarusian','Беларуская'),'uk':('Украинский','Ukrainian','Українська'),
 'en':('Английский','English','English'),'en-US':('Английский США','English US','English (United States)'),
 'en-GB':('Английский Великобритания','English UK','English (United Kingdom)'),
 'es':('Испанский','Spanish','Español'),'es-MX':('Испанский Мексика','Spanish Mexico','Español (México)'),
 'pt':('Португальский','Portuguese','Português'),'pt-BR':('Португальский Бразилия','Brazilian Portuguese','Português (Brasil)'),
 'pt-PT':('Португальский Португалия','Portuguese Portugal','Português (Portugal)'),
 'fr':('Французский','French','Français'),'de':('Немецкий','German','Deutsch'),'it':('Итальянский','Italian','Italiano'),
 'pl':('Польский','Polish','Polski'),'tr':('Турецкий','Turkish','Türkçe'),'ar':('Арабский','Arabic','العربية'),
 'he':('Иврит','Hebrew','עברית'),'hi':('Хинди','Hindi','हिन्दी'),'id':('Индонезийский','Indonesian','Bahasa Indonesia'),
 'vi':('Вьетнамский','Vietnamese','Tiếng Việt'),'zh':('Китайский','Chinese','中文'),'zh-CN':('Китайский упрощённый','Chinese Simplified','简体中文'),
 'zh-TW':('Китайский традиционный','Chinese Traditional','繁體中文'),'ja':('Японский','Japanese','日本語'),'ko':('Корейский','Korean','한국어'),
 'nl':('Нидерландский','Dutch','Nederlands'),'sv':('Шведский','Swedish','Svenska'),'da':('Датский','Danish','Dansk'),
 'fi':('Финский','Finnish','Suomi'),'no':('Норвежский','Norwegian','Norsk'),'nb':('Норвежский букмол','Norwegian Bokmål','Bokmål'),
 'cs':('Чешский','Czech','Čeština'),'sk':('Словацкий','Slovak','Slovenčina'),'ro':('Румынский','Romanian','Română'),
 'hu':('Венгерский','Hungarian','Magyar'),'bg':('Болгарский','Bulgarian','Български'),'el':('Греческий','Greek','Ελληνικά'),
 'hr':('Хорватский','Croatian','Hrvatski'),'sr':('Сербский','Serbian','Српски'),'sl':('Словенский','Slovenian','Slovenščina'),
 'et':('Эстонский','Estonian','Eesti'),'lv':('Латышский','Latvian','Latviešu'),'lt':('Литовский','Lithuanian','Lietuvių'),
 'fa':('Персидский','Persian','فارسی'),'ur':('Урду','Urdu','اردو'),'bn':('Бенгальский','Bengali','বাংলা'),
 'ta':('Тамильский','Tamil','தமிழ்'),'te':('Телугу','Telugu','తెలుగు'),'mr':('Маратхи','Marathi','मराठी'),
 'gu':('Гуджарати','Gujarati','ગુજરાતી'),'kn':('Каннада','Kannada','ಕನ್ನಡ'),'ml':('Малаялам','Malayalam','മലയാളം'),
 'th':('Тайский','Thai','ไทย'),'ms':('Малайский','Malay','Bahasa Melayu'),'fil':('Филиппинский','Filipino','Filipino'),
 'sw':('Суахили','Swahili','Kiswahili'),'af':('Африкаанс','Afrikaans','Afrikaans'),'is':('Исландский','Icelandic','Íslenska'),
 'ga':('Ирландский','Irish','Gaeilge'),'cy':('Валлийский','Welsh','Cymraeg'),'ca':('Каталанский','Catalan','Català'),
 'eu':('Баскский','Basque','Euskara'),'gl':('Галисийский','Galician','Galego'),'sq':('Албанский','Albanian','Shqip'),
 'hy':('Армянский','Armenian','Հայերեն'),'ka':('Грузинский','Georgian','ქართული'),'az':('Азербайджанский','Azerbaijani','Azərbaycanca'),
 'kk':('Казахский','Kazakh','Қазақша'),'uz':('Узбекский','Uzbek','Oʻzbekcha'),'ne':('Непальский','Nepali','नेपाली'),
}
_ELEVEN_V2={'en','ja','zh','de','hi','fr','ko','pt','it','es','id','nl','tr','fil','pl','sv','bg','ro','ar','cs','el','fi','hr','ms','sk','da','ta','uk','ru'}
_ELEVEN_FLASH=_ELEVEN_V2|{'hu','no','vi'}
_INWORLD={'ru':['Dmitry (ru)','Elena (ru)','Svetlana (ru)','Nikolai (ru)'],
 'en':['Craig (en)','Loretta (en)','Luna (en)','Hana (en)'],'zh':['Yichen (zh)','Xiaoyin (zh)','Xinyi (zh)','Jing (zh)'],
 'nl':['Erik (nl)','Katrien (nl)','Lennart (nl)','Lore (nl)'],'fr':['Alain (fr)','Hélène (fr)','Mathieu (fr)','Étienne (fr)'],
 'de':['Johanna (de)','Josef (de)'],'it':['Gianni (it)','Orietta (it)'],'ja':['Asuka (ja)','Satoshi (ja)'],
 'ko':['Hyunwoo (ko)','Minji (ko)','Seojun (ko)','Yoona (ko)'],'pl':['Szymon (pl)','Wojciech (pl)'],
 'pt':['Heitor (pt)','Maitê (pt)'],'es':['Diego (es)','Lupita (es)','Miguel (es)','Rafael (es)'],
 'hi':['Riya (hi)','Manoj (hi)'],'he':['Yael (he)','Oren (he)'],'ar':['Nour (ar)','Omar (ar)']}


def normalize_locale(value:str)->str:
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}',value):
        raise ValueError('Используйте код языка BCP 47, например ru, en-US, pt-BR, zh-CN.')
    parts=value.split('-')
    return '-'.join([parts[0].lower()]+[part.upper() if len(part)==2 else part.title() if len(part)==4 else part.lower() for part in parts[1:]])


def base_language(locale:str)->str:
    return normalize_locale(locale).split('-')[0]


def espeak_executable():
    configured=os.environ.get('FELINEMA_ESPEAK')
    from .paths import resource_root
    candidates=[configured,str(resource_root()/'desktop'/'bin'/'espeak-ng.exe'),
                shutil.which('espeak-ng'),shutil.which('espeak'),'/workspace/.system/bin/espeak-ng']
    return next((str(Path(path).resolve()) for path in candidates if path and Path(path).is_file()),None)


def espeak_invocation(executable):
    """Keep native eSpeak's narrow data paths relative to a Unicode-safe cwd."""
    executable=Path(executable).resolve()
    folder=executable.parent
    for data in (folder/'espeak-ng-data',folder/'share/espeak-ng-data',folder.parent/'share/espeak-ng-data'):
        if (data/'phondata').is_file():
            # Python sets cwd with the Windows wide API. eSpeak 1.52 uses
            # getenv/stat/FindFirstFileA internally: an absolute Unicode data
            # path can lose characters. --path must precede --voices, which
            # initializes the engine immediately while parsing its options.
            return [str(executable),'--path=.'],data.parent
    return [str(executable)],None


def local_voices():
    executable=espeak_executable()
    if not executable:
        return []
    try:
        # eSpeak's catalogue is UTF-8 even when Windows' preferred encoding is
        # cp1252. Explicit decoding prevents a reader-thread failure/None stdout.
        command,cwd=espeak_invocation(executable)
        result=run_process([*command,'--voices'],cwd=cwd,stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=10,check=True)
    except (OSError,subprocess.SubprocessError):
        return []
    voices=[]
    for line in (result.stdout or '').splitlines()[1:]:
        parts=line.split()
        if len(parts)<4:
            continue
        raw=parts[1]
        mapped={'cmn':'zh','yue':'zh-HK','en-us':'en-US','en-gb':'en-GB','pt-br':'pt-BR','pt-pt':'pt-PT'}.get(raw,raw)
        try:language=normalize_locale(mapped)
        except ValueError:continue
        voices.append({'id':raw,'name':parts[3].replace('_',' '),'language':language,'locale':language,
                       'provider':'local','local':True,'available':True,'verification':'installed_engine_catalog',
                       'quality_verified':False,'api_cost_usd':0,'timestamp_support':'measured_phrase_audio'})
    return voices


def validate_voice(provider,model,language,voice,*,require_installed=True):
    locale=normalize_locale(language);base=base_language(locale)
    if provider=='local':
        choices=local_voices()
        if not require_installed:
            return {'compatible':True,'verification':'runtime_check_required','locale':locale}
        matches=[v for v in choices if v['id']==voice and base_language(v['locale'])==base]
        # Let generic language IDs choose an installed matching regional voice,
        # but never change the primary language.
        if not matches and voice in (locale,base):
            matches=[v for v in choices if base_language(v['locale'])==base]
            preferred=[locale,{'en':'en-GB','pt':'pt-PT','zh':'zh'}.get(base,base)]
            matches.sort(key=lambda item:preferred.index(item['locale']) if item['locale'] in preferred else 100)
        if not matches:
            raise ProviderError('Локальный голос для '+locale+' не установлен. Выберите совместимый движок/голос; язык не меняется автоматически.')
        return {'compatible':True,'voice':matches[0]['id'],'locale':locale,'verification':'installed_engine_catalog'}
    if provider in ('fal','fal_inworld'):
        if model not in ('','fal-ai/inworld-tts'):
            raise ProviderError('Языковая матрица этого fal TTS-моделя не подтверждена.')
        if voice not in _INWORLD.get(base,[]):
            raise ProviderError('Inworld не имеет выбранного голоса для '+locale+'. Выберите совместимый голос или другого провайдера.')
        return {'compatible':True,'voice':voice,'locale':locale,'verification':'official_fal_sdk_schema','timestamps':'measured_phrase_audio'}
    if provider=='elevenlabs':
        supported=_ELEVEN_FLASH if model in ('eleven_flash_v2_5','eleven_turbo_v2_5') else _ELEVEN_V2 if model=='eleven_multilingual_v2' else set()
        if base not in supported or not re.fullmatch(r'[A-Za-z0-9_-]{3,100}',voice):
            raise ProviderError('Модель ElevenLabs/ID голоса не подтверждает поддержку '+locale+'. Проверьте модель и голос.')
        return {'compatible':True,'voice':voice,'locale':locale,'verification':'provider_declared_languages','quality_verified':False,'timestamps':'provider_characters'}
    if provider=='openai':
        supported=_ELEVEN_V2|{'af','hy','az','be','bs','ca','et','gl','he','is','kn','kk','lv','lt','mk','mr','mi','ne','fa','sr','sl','sw','tl','ur','vi','cy'}
        voices=('alloy','echo','fable','nova','onyx','shimmer') if model in ('tts-1','tts-1-hd') else ('alloy','ash','ballad','coral','echo','fable','nova','onyx','sage','shimmer')
        if base not in supported or voice not in voices or model not in ('tts-1','tts-1-hd','gpt-4o-mini-tts'):
            raise ProviderError('Выбранная OpenAI TTS-модель/голос не имеет подтверждённого пути для '+locale)
        return {'compatible':True,'voice':voice,'locale':locale,'verification':'provider_declared_languages','timestamps':'measured_phrase_audio'}
    raise ProviderError('Неизвестный TTS-провайдер.')


def language_catalog(query=''):
    local=local_voices()
    names=dict(_NAMES)
    for voice in local:
        names.setdefault(voice['locale'],(voice['name'],voice['name'],voice['name']))
    result=[]
    for locale,(ru,en,native) in names.items():
        if query and query.casefold() not in ' '.join((locale,ru,en,native)).casefold():continue
        base=base_language(locale)
        result.append({'id':locale,'code':locale,'name':ru,'english_name':en,'native_name':native,
                       'direction':'rtl' if base in ('ar','he','fa','ur') else 'ltr',
                       'local_voices':[v for v in local if base_language(v['locale'])==base],
                       'capabilities':{'local_tts':any(base_language(v['locale'])==base for v in local),
                           'fal_inworld_tts':base in _INWORLD,'elevenlabs_multilingual_v2':base in _ELEVEN_V2,
                           'elevenlabs_flash_v2_5':base in _ELEVEN_FLASH,'text_generation':'model_dependent',
                           'asr':'selected_model_dependent','fonts':'render_preflight_required'},
                       'voice_quality_verified':False})
    return result


def voice_catalog(provider,language=None):
    if provider=='local':voices=local_voices()
    elif provider in ('fal','fal_inworld'):
        voices=[{'id':voice,'name':voice,'provider':'fal','language':code,'locale':code,'local':False,
                 'available':None,'verification':'official_fal_sdk_schema','quality_verified':False,
                 'model':'fal-ai/inworld-tts','timestamp_support':'measured_phrase_audio'} for code,names in _INWORLD.items() for voice in names]
    else:voices=[] # Account-specific voices need an explicit authenticated catalogue call.
    return [v for v in voices if not language or base_language(v['language'])==base_language(language)]
