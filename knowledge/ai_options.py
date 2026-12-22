"""Walidacja parametrów lokalnej Ollama i zewnętrznych API.
Nie pozwala na nadpisanie modelu, wiadomości, autoryzacji lub URL przez pola dodatkowe.
"""
import math
from django.core.exceptions import ValidationError
from .radeon import ollama_defaults

OLLAMA_ADVANCED = {'num_thread': int, 'num_batch': int, 'num_gpu': int, 'main_gpu': int,
                   'num_keep': int, 'use_mmap': bool, 'use_mlock': bool, 'low_vram': bool,
                   'vocab_only': bool, 'tfs_z': (int, float), 'typical_p': (int, float)}
OPENAI_ALLOWED = {'temperature': (int,float), 'top_p': (int,float), 'reasoning': dict,
                  'text': dict, 'metadata': dict, 'frequency_penalty': (int,float),
                  'presence_penalty': (int,float)}
COMPAT_ALLOWED = {'temperature': (int,float), 'top_p': (int,float), 'frequency_penalty': (int,float),
                  'presence_penalty': (int,float), 'stop': list, 'seed': int,
                  'response_format': dict, 'logit_bias': dict}
EMBED_ALLOWED = {'dimensions': int, 'encoding_format': str}

def validate_extra(value, allowed, label):
    if not isinstance(value, dict):
        raise ValidationError(f'{label}: wymagany obiekt JSON, np. {{"num_thread": 4}}.')
    if len(value) > 20:
        raise ValidationError(f'{label}: za dużo parametrów (maksymalnie 20).')
    for key, item in value.items():
        if key not in allowed:
            raise ValidationError(f'{label}: parametr {key} jest niedozwolony lub nieobsługiwany.')
        typ = allowed[key]
        if isinstance(item, bool) and typ != bool:
            raise ValidationError(f'{label}: nieprawidłowy typ {key}.')
        if not isinstance(item, typ):
            raise ValidationError(f'{label}: nieprawidłowy typ {key}.')
        if isinstance(item, (int, float)) and not math.isfinite(item):
            raise ValidationError(f'{label}: nieprawidłowa liczba {key}.')
        if isinstance(item, (int, float)) and key in ('num_thread','num_batch','num_keep','num_gpu','main_gpu','dimensions') and item < 0:
            raise ValidationError(f'{label}: {key} nie może być ujemny.')
    return value

def validate_runtime(cfg):
    ranges = {'ollama_temperature':(0,2),'ollama_top_p':(0,1),'ollama_min_p':(0,1),
              'ollama_repeat_penalty':(0.5,2),'ollama_mirostat_eta':(0,1),
              'ollama_mirostat_tau':(0,20)}
    for field,(lo,hi) in ranges.items():
        val=getattr(cfg,field)
        if not math.isfinite(val) or not lo <= val <= hi:
            raise ValidationError({field:f'Wartość musi być między {lo} a {hi}.'})
    if cfg.ollama_mirostat not in (0,1,2):
        raise ValidationError({'ollama_mirostat':'Wybierz 0, 1 lub 2.'})
    if cfg.ollama_num_ctx < 256 or cfg.ollama_num_ctx > 131072:
        raise ValidationError({'ollama_num_ctx':'Kontekst: od 256 do 131072 tokenów (ograniczenia sprzętu mogą być niższe).'})
    if cfg.ollama_num_predict < -1 or cfg.ollama_num_predict > 32768:
        raise ValidationError({'ollama_num_predict':'Ustaw -1 albo zakres 0..32768.'})
    if cfg.ollama_top_k > 10000 or cfg.ollama_repeat_last_n > 131072:
        raise ValidationError('Nieprawidłowe limity generowania Ollama.')
    if not (1 <= cfg.cloud_max_output_tokens <= 32768):
        raise ValidationError({'cloud_max_output_tokens':'Ustaw 1..32768 tokenów.'})
    if len(cfg.ollama_stop) > 2000 or len([x for x in cfg.ollama_stop.splitlines() if x.strip()]) > 12:
        raise ValidationError({'ollama_stop':'Maksymalnie 12 sekwencji zatrzymania.'})
    validate_extra(cfg.ollama_chat_extra, OLLAMA_ADVANCED, 'Ollama — czat')
    validate_extra(cfg.ollama_embed_extra, OLLAMA_ADVANCED, 'Ollama — embeddingi')
    validate_extra(cfg.openai_extra, OPENAI_ALLOWED, 'OpenAI Responses')
    validate_extra(cfg.compatible_extra, COMPAT_ALLOWED, 'API kompatybilne')
    validate_extra(cfg.embedding_api_extra, EMBED_ALLOWED, 'API embeddingów')
    return cfg

def ollama_chat_options(cfg):
    options={'temperature': cfg.ollama_temperature, 'top_p': cfg.ollama_top_p,
       'top_k': cfg.ollama_top_k, 'min_p': cfg.ollama_min_p,
       'repeat_penalty': cfg.ollama_repeat_penalty,
       'repeat_last_n': cfg.ollama_repeat_last_n,
       'num_ctx': cfg.ollama_num_ctx, 'num_predict': cfg.ollama_num_predict,
       'mirostat': cfg.ollama_mirostat, 'mirostat_eta': cfg.ollama_mirostat_eta,
       'mirostat_tau': cfg.ollama_mirostat_tau}
    if cfg.ollama_seed is not None: options['seed']=cfg.ollama_seed
    if cfg.ollama_stop.strip(): options['stop']=[x.strip() for x in cfg.ollama_stop.splitlines() if x.strip()]
    return {**ollama_defaults(), **options, **cfg.ollama_chat_extra}


def ollama_embedding_options(cfg):
    overrides = getattr(cfg, 'ollama_embed_extra', None) or {}
    return {**ollama_defaults(embedding=True), **overrides}
