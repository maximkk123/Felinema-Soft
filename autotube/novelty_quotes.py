"""Finite semantic-review counts and original provider component quotes."""
from decimal import Decimal
from studio.story_world_budget import ceil_money


def request_plan(data_dir,episode_id=None):
    if data_dir is None:return {'required_calls':2,'coverage_status':'catalog_not_available_estimate_only','errors':['Owned catalog unavailable; full-history request count is unverified.']}
    from .novelty_catalog import plan,NoveltyIncomplete
    try:
        value=plan(data_dir,episode_id or '')
        return {key:value[key] for key in ('required_calls','comparison_calls','canonicalization_calls','total_records','group_id','catalog_version','catalog_sha256','coverage_status','limits')}|{'errors':[]}
    except NoveltyIncomplete as exc:return {'required_calls':0,'coverage_status':'incomplete','errors':[str(exc)]}


def editor_covers_final_story(settings):
    """Only unchanged writer words can reuse the editor's owned decision."""
    from studio.language_profiles import resolve_languages,needs_translation
    languages=resolve_languages(settings.language_profile,settings.language)
    return not settings.audio.commentary and not settings.translations.narration.segments and not needs_translation(languages['script_language'],languages['voice_locale'])


def gemini_quote(config):
    from .gemini import gemini_estimate
    value=gemini_estimate(config,calls=1,input_characters=1200000)
    if value['estimated_usd'] is not None and value.get('components'):
        generation=sum((Decimal(p['unit_price_usd'])*Decimal(str(p['units'])) for p in value['components'] if p['unit'] in {'input_token','output_token'}),Decimal(0))
        count=ceil_money(config.count_tokens_reservation_usd)
        value.update(reservation_usd=ceil_money(generation)+count,count_reservation_usd=count)
    return value


def story_quote(config,data_dir):
    provider=config.resolved_text_provider()
    if provider=='gemini':return gemini_quote(config.gemini)
    if provider=='local_model':return {'estimated_usd':0.,'reservation_usd':0.,'errors':[],'provider':'local','price_status':'local_no_external_api_charge'}
    if provider=='openai':return {'estimated_usd':config.openai_text.reservation_usd_per_call,'errors':[],'provider':'openai','price_status':'conservative_user_reservation'}
    if provider=='fal':
        from studio.cloud import pricing_model
        from studio.providers import get_model
        info=pricing_model(data_dir,config.text_model) if data_dir is not None else get_model(config.text_model)
        if not info.get('pricing_verified'):return {'estimated_usd':None,'errors':['Current semantic model tariff is unverified.']}
        amount=max(config.llm_reserve_usd,float(info['price']['usd'])*1.15)
        return {'estimated_usd':amount,'errors':[],'provider':'fal','price_status':info['pricing_status']}
    return {'estimated_usd':None,'errors':['No semantic text model is configured.']}


def role_quote(config,role,data_dir):
    from .config import effective_llm_config
    from .agents import role_reservation
    profile=effective_llm_config(config,role)
    if profile.provider=='gemini':return gemini_quote(profile.gemini)
    try:amount=role_reservation(config,role,data_dir)
    except ValueError as exc:return {'estimated_usd':None,'errors':[str(exc)]}
    return {'estimated_usd':amount,'errors':[],'provider':profile.provider,'price_status':'local_no_external_api_charge' if profile.provider=='local_model' else 'conservative_role_reservation'}


def story_profile(config):
    from studio.story_world_budget import request_profile
    # Reuse only semantic settings; the World extraction output limit is not a
    # novelty setting and must not invalidate paid novelty cache on unrelated UI edits.
    value=request_profile(config);value.pop('output_tokens',None)
    return value


def role_profile(config,role):
    from .config import effective_llm_config
    chosen=effective_llm_config(config,role)
    value=chosen.model_dump(include={'provider','model','base_url','api_key_env','max_output_tokens','json_mode'})
    if chosen.provider=='gemini':value['gemini']=chosen.gemini.model_dump(include={'model','max_output_tokens','project_id','profile_id','key_env','thinking_budget','billing_tier'})
    return value
