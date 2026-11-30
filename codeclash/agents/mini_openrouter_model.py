"""OpenRouter transport validation and recovery of provider-reported billing.

Keep mini-SWE-agent's retry policy, action parser, step limit and strict cost limit.
Billing lookup retries GET requests for the same completion; it never regenerates it.
"""
import json
import logging
import math
from pathlib import Path

import requests
from minisweagent.models.openrouter_model import (
    OpenRouterModel, OpenRouterAPIError, OpenRouterAuthenticationError, OpenRouterRateLimitError,
)
from minisweagent.models.utils.retry import retry

logger = logging.getLogger('codeclash.openrouter')

def positive_cost(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0

def validate_response(response):
    if not isinstance(response, dict):
        raise OpenRouterAPIError('OpenRouter returned a non-object completion')
    error = response.get('error')
    choices = response.get('choices')
    if not error and isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                error = {'message':'Invalid completion choice'};break
            if choice.get('error') or choice.get('finish_reason') == 'error':
                error = choice.get('error') or {'message':'Provider ended generation with an error'};break
    if not error and (not isinstance(choices, list) or not choices or not isinstance(choices[0].get('message'), dict)):
        error = {'message':'Response has no completion message'}
    if error:
        if not isinstance(error, dict): error={'message':str(error)}
        code=str(error.get('code',''))
        cls = OpenRouterAuthenticationError if code=='401' else OpenRouterRateLimitError if code=='429' else OpenRouterAPIError
        raise cls(f"OpenRouter response error {code}: {str(error.get('message',''))[:2000]}")
    return response

class ReliableOpenRouterModel(OpenRouterModel):
    provider_events_path: Path | None = None

    def _event(self, event, **details):
        if self.provider_events_path is None:return
        self.provider_events_path.parent.mkdir(parents=True,exist_ok=True)
        with self.provider_events_path.open('a') as stream:
            stream.write(json.dumps({'event':event,**details})+'\n')

    def _query(self, messages, **kwargs):
        response=super()._query(messages,**kwargs)
        try:
            return validate_response(response)
        except OpenRouterAPIError as exc:
            self._event('retryable_response_error',generation_id=response.get('id') if isinstance(response,dict) else None,error=str(exc))
            raise

    def _generation_cost(self, generation_id):
        url=self._api_url.removesuffix('/chat/completions')+'/generation'
        result=requests.get(url,params={'id':generation_id},headers={'Authorization':'Bearer '+self._api_key},timeout=60)
        if result.status_code==401:
            raise OpenRouterAuthenticationError('OpenRouter generation lookup authentication failed')
        result.raise_for_status()
        body=result.json();data=body.get('data',{}) if isinstance(body,dict) else {}
        if not isinstance(data,dict) or data.get('id') != generation_id or not positive_cost(data.get('total_cost')):
            raise OpenRouterAPIError('Generation billing is not available yet for '+generation_id)
        return float(data['total_cost'])

    def _calculate_cost(self, response):
        usage=response.get('usage') or {}
        value=usage.get('cost') if isinstance(usage,dict) else None
        if positive_cost(value) or self.config.cost_tracking=='ignore_errors':
            return super()._calculate_cost(response)
        generation_id=response.get('id')
        if not isinstance(generation_id,str) or not generation_id:
            self._event('unrecoverable_billing',reason='missing generation ID')
            raise OpenRouterAPIError('Completion has no usable cost or generation ID; refusing to invent a cost')
        # Save the already-generated response before any billing request can fail.
        if self.provider_events_path is not None:
            pending=self.provider_events_path.with_suffix('.unbilled-response.json')
            pending.write_text(json.dumps(response)+'\n')
        self._event('billing_lookup_started',generation_id=generation_id)
        for attempt in retry(logger=logger,abort_exceptions=self.abort_exceptions):
            with attempt:cost=self._generation_cost(generation_id)
        response['usage']={**(usage if isinstance(usage,dict) else {}),'cost':cost}
        response['billing_recovery']={'source':'OpenRouter /generation total_cost','generation_id':generation_id}
        self._event('billing_lookup_recovered',generation_id=generation_id,cost=cost)
        return super()._calculate_cost(response)

def protect_openrouter(model):
    """Wrap only the standard native OpenRouter class; leave other/custom models alone."""
    if type(model) is OpenRouterModel:
        return ReliableOpenRouterModel(**model.config.model_dump())
    return model
