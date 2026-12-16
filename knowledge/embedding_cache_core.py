"""Pure cache logic; no Django or network dependencies."""
import hashlib
import json
import math


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def cache_key(scope, signature, text):
    return fingerprint([scope, signature, text])


def valid_vector(vector):
    try:
        return (isinstance(vector, list) and 0 < len(vector) <= 32768
                and all(type(x) in (int, float) and math.isfinite(x) for x in vector)
                and any(x != 0 for x in vector))
    except (OverflowError, ValueError):
        return False


def validate(vectors, count):
    if (len(vectors) != count or any(not valid_vector(v) for v in vectors)
            or len({len(v) for v in vectors}) > 1):
        raise ValueError('Niepoprawne lub niezgodne wymiarowo embeddingi.')
    return vectors


def resolve(texts, scope, signature, read, write, generate, batch_size=8):
    """Deduplicate exact input; preserve order. Never mix incompatible dimensions."""
    if not texts:
        return [], {'hits': 0, 'generated': 0, 'unique': 0}
    keys = [cache_key(scope, signature, t) for t in texts]
    unique = dict(zip(keys, texts))
    found = {k: v for k, v in read(list(unique)).items() if k in unique and valid_vector(v)}
    missing = [k for k in unique if k not in found]
    fresh = {}
    generated_count = len(missing)
    for i in range(0, len(missing), batch_size):
        batch = missing[i:i+batch_size]
        fresh.update(zip(batch, validate(generate([unique[k] for k in batch]), len(batch))))
    combined = {**found, **fresh}
    # Corrupted/stale dimensions: regenerate this entire set once; never silently mix.
    if len({len(v) for v in combined.values()}) > 1:
        fresh = {}
        all_keys = list(unique)
        generated_count += len(all_keys)
        for i in range(0, len(all_keys), batch_size):
            batch = all_keys[i:i+batch_size]
            fresh.update(zip(batch, validate(generate([unique[k] for k in batch]), len(batch))))
        combined = fresh
        found = {}
    vectors = validate([combined[k] for k in keys], len(texts))
    if fresh:
        write(fresh)
    return vectors, {'hits': len(found), 'generated': generated_count, 'unique': len(unique)}
