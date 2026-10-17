"""Explicit role dispatch. Disabled profiles inherit the shared configuration."""
from __future__ import annotations
import json
import os
from pathlib import Path
from .config import ROLES, AutoTubeConfig, effective_llm_config

SECRET_NAMES=('llm','tavily','elevenlabs','pexels','fal',*ROLES)


def secret_present(name):
    from studio.providers import get_key,PROVIDERS
    provider='fal' if name=='fal' else 'autotube_'+name
    if provider in PROVIDERS: return bool(get_key(provider))
    return bool(os.environ.get(f'FELINEMA_AUTOTUBE_{name.upper()}_KEY') or _read_secret(name))


def _read_secret(name):
    from studio.providers import _secure_keyring
    backend=_secure_keyring()
    if not backend: return None
    return backend.get_password('felinema/autotube_'+name,'key')


def save_secrets(values):
    from studio.providers import _secure_keyring,set_key,PROVIDERS
    if set(values)-set(SECRET_NAMES): raise ValueError('Unknown AutoTube secret name')
    backend=_secure_keyring()
    for name,value in values.items():
        if not isinstance(value,str) or len(value)>16384 or '\x00' in value: raise ValueError('Invalid secret')
        if not value.strip(): continue
        if not backend: raise ValueError('Secure OS keyring is unavailable. Use the named environment variables; secrets were not saved in files.')
        provider='fal' if name=='fal' else 'autotube_'+name
        if provider in PROVIDERS: set_key(provider,value)
        else: backend.set_password('felinema/autotube_'+name,'key',value.strip())


def role_reservation(config,role,data_dir,*,prompt=None):
    effective=effective_llm_config(config,role)
    if effective.provider=='local_model':return 0.0
    amount=effective.reservation_usd_per_call
    if effective.provider=='gemini':
        from .gemini import gemini_estimate
        quote=gemini_estimate(effective.gemini,calls=1,input_characters=len(prompt) if prompt is not None else 120000,
                              paid_approved=config.budget.paid_operations_approved)
        if quote['estimated_usd'] is None:
            raise ValueError('Gemini '+role+': '+' '.join(quote['errors']))
        return quote['estimated_usd']
    if effective.provider=='fal' and effective.model:
        from studio.cloud import pricing_model,UnverifiedPricing
        model=pricing_model(data_dir,effective.model)
        if not model['pricing_verified']: raise UnverifiedPricing('Review the current tariff before a paid '+role+' role call')
        amount=max(amount,float(model['price']['usd'])*1.15)
    return amount


class RoleRunner:
    def __init__(self,data_dir:Path,config:AutoTubeConfig,job_id:str,*,budget_usd=None,channel_id=None,ctx=None):
        self.channel=next((c for c in config.channels if c.id==channel_id),None)
        self.data_dir=Path(data_dir); self.config=config; self.job_id=job_id; self.budget_usd=budget_usd if budget_usd is not None else config.budget.monthly_limit_usd
        self.ctx=ctx

    def run(self,role:str,prompt:str,*,stage=None):
        if role in {'researcher','quality'} and not self.config.editorial_review.enabled:
            raise ValueError('Editorial review is disabled; no research or quality call may be made')
        stage=stage or 'autotube_'+role
        effective=effective_llm_config(self.config,role)
        if not effective.model: raise ValueError('Choose an exact model ID for '+role)
        if effective.provider=='local_model':
            from studio.cloud import semantic_json
            from studio.runtime import JobContext
            # No provider credential or paid approval is consulted. The shared
            # semantic adapter checks its exact cache before opening loopback.
            context=self.ctx or JobContext(self.data_dir,self.job_id,lambda _:None,lambda:False,lambda *_:None)
            return semantic_json(prompt,executor='local_model',model=effective.model,local_endpoint=effective.base_url,
                                 ctx=context,stage=stage,timeout_seconds=effective.timeout_seconds,
                                 max_output_tokens=effective.max_output_tokens)
        if effective.provider=='gemini':
            from types import SimpleNamespace
            from .gemini import GeminiTextClient
            context=SimpleNamespace(data_dir=self.data_dir,job_id=self.job_id,check_cancel=lambda:None,
                                    execution_context={'workspace_monthly_limit_usd':self.config.budget.monthly_limit_usd})
            if self.channel:
                context.channel_id=self.channel.id
                context.channel_daily_limit_usd=self.channel.budget.daily_limit_usd
                context.channel_monthly_limit_usd=self.channel.budget.monthly_limit_usd
                context.channel_timezone=self.channel.timezone
            client=GeminiTextClient(effective.gemini,context,budget_usd=self.budget_usd,
                                    paid_approved=self.config.budget.paid_operations_approved)
            try:
                text=client.generate_text(prompt,stage=stage,max_output_tokens=effective.max_output_tokens,json_mode=effective.json_mode)
                return json.loads(text) if effective.json_mode else text
            finally:client.close()
        from studio.cloud import ProviderClient
        limits={} if not self.channel else {'channel_id':self.channel.id,'channel_daily_limit_usd':self.channel.budget.daily_limit_usd,'channel_monthly_limit_usd':self.channel.budget.monthly_limit_usd,'channel_timezone':self.channel.timezone}
        client=ProviderClient(self.data_dir,self.job_id,self.budget_usd,approved=self.config.budget.paid_operations_approved,monthly_limit_usd=self.config.budget.monthly_limit_usd,**limits)
        try:
            if effective.provider=='fal':
                text=client.generate_text(prompt,effective.model,stage=stage,max_output_tokens=effective.max_output_tokens,json_mode=effective.json_mode)
            else:
                text=client.generate_compatible_text(prompt,effective.model,base_url=effective.base_url,api_key_env=effective.api_key_env,reservation_usd_per_call=effective.reservation_usd_per_call,stage=stage,max_output_tokens=effective.max_output_tokens,timeout_seconds=effective.timeout_seconds,json_mode=effective.json_mode)
            return json.loads(text) if effective.json_mode else text
        finally: client.close()
