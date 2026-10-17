"""Bounded text-only Gemini token pricing; attestations are not invoices."""
from decimal import Decimal

# Pinned official cookbook ec8ec410e29a5c4cd79237fad1df6f5dd6b6f8a4,
# quickstarts/Get_started_thinking.ipynb. No extrapolation to other model IDs.
THINKING_BOUNDS = {'gemini-2.5-flash': (0, 24576), 'gemini-2.5-pro': (128, 32768)}
PRICING_SOURCE = 'https://ai.google.dev/gemini-api/docs/pricing'


def token_policy_errors(config):
    from .gemini import _recent
    errors = []
    bounds = THINKING_BOUNDS.get(config.model)
    if not bounds or config.thinking_budget is None or not bounds[0] <= config.thinking_budget <= bounds[1]:
        errors.append('Gemini: нужен документированный thinking_budget поддержанной модели (2.5 Flash 0..24576, Pro 128..32768); неизвестный предел не равен нулю.')
    if config.input_token_limit is None:
        errors.append('Gemini: укажите предел входных токенов, до которого проверены обе ставки; большой контекст может иметь другой тариф.')
    if config.count_tokens_reservation_usd is None or not _recent(config.count_tokens_price_confirmed_at) or config.count_tokens_price_source != PRICING_SOURCE:
        errors.append('Gemini: подтвердите текущую цену/консервативный резерв CountTokens отдельно; его бесплатность не предполагается.')
    return errors


def components(config, *, calls=1, input_tokens=None, output_tokens=None):
    """The forecast ceiling and actual counted input use exactly the same rates."""
    output = (output_tokens or config.max_output_tokens) + config.thinking_budget
    values = [('input_token', config.input_token_limit if input_tokens is None else input_tokens, config.input_usd_per_million),
              ('output_token', output, config.output_usd_per_million)]
    result = []
    for unit, quantity, rate in values:
        amount = Decimal(str(quantity)) * Decimal(str(rate)) * calls / Decimal(1000000)
        result.append({'model': config.model, 'unit': unit, 'units': quantity*calls,
                       'estimated_usd': float(amount), 'unit_price_usd': str(Decimal(str(rate))/1000000)})
    result.append({'model': config.model+':countTokens', 'unit': 'reserved_call', 'units': calls,
                   'estimated_usd': float(Decimal(str(config.count_tokens_reservation_usd))*calls),
                   'unit_price_usd': str(config.count_tokens_reservation_usd)})
    return result


def pricing_basis(config, *, input_tokens, output_tokens, request_sha256, count_operation):
    parts = components(config, input_tokens=input_tokens, output_tokens=output_tokens)[:2]
    return {'id': config.model, 'basis': 'gemini_token_components', 'pricing_verified': True,
            'source': config.price_source, 'checked_at': config.price_confirmed_at,
            'input_token_limit': config.input_token_limit, 'thinking_budget': config.thinking_budget,
            'candidate_token_limit': output_tokens, 'request_sha256': request_sha256,
            'count_operation': count_operation,
            'components': [{'unit': p['unit'], 'quantity': p['units'], 'usd_per_unit': p['unit_price_usd']} for p in parts]}
