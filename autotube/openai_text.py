"""Explicit direct OpenAI text selection for Story, independent of media APIs."""
from pydantic import BaseModel, ConfigDict, Field


class OpenAITextConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_assignment=True)
    model: str = Field("", max_length=150, pattern=r"^[A-Za-z0-9_.:/-]*$")
    key_env: str = Field("OPENAI_API_KEY", pattern=r"^[A-Z][A-Z0-9_]{1,100}$")
    reservation_usd_per_call: float = Field(.20, gt=0, le=100)
    max_output_tokens: int = Field(8192, ge=128, le=32768)


class OpenAITextClient:
    def __init__(self, config, ctx, *, budget_usd, paid_approved, provider_client=None):
        from studio.providers import ProviderClient
        self.config = config
        self.owned = provider_client is None
        self.client = provider_client or ProviderClient(ctx.data_dir, ctx.job_id, budget_usd, approved=paid_approved, ctx=ctx)

    def generate_text(self, prompt, model=None, *, stage="script", scene_id=None, json_mode=True, max_output_tokens=None):
        return self.client.generate_compatible_text(prompt, self.config.model,
                base_url="https://api.openai.com/v1", api_key_env=self.config.key_env,
                reservation_usd_per_call=self.config.reservation_usd_per_call, stage=stage,
                max_output_tokens=min(max_output_tokens or self.config.max_output_tokens, self.config.max_output_tokens),
                json_mode=json_mode, credential_provider="openai")

    def close(self):
        if self.owned:
            self.client.close()
