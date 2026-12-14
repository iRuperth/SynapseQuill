"""
Shared helper for OpenAI-compatible chat APIs (Groq, Cerebras, ...).

Implements automatic API-key rotation on HTTP 429, mirroring the
key-rotation pattern from Synapse Core's core/cerebras.py.
"""

import os
import re
import time

import requests

# A rate limit that says how long it needs. Groq answers a request over its
# tokens-per-minute budget with "retry-after: 7" — seconds, not a day — and with
# a single key the rotation below has nowhere to go but straight down the
# fallback chain, whose other steps may be out of credit (DeepSeek's 402) or
# simply worse at the job: a 10-goal Rōnin match went through all three of its
# narration attempts in under a minute that way and got no video. Waiting out a
# short limit on the same model is cheaper than either. Anything longer than
# _SHORT_WAIT is a daily quota, which waiting here cannot fix.
_SHORT_WAIT = 30.0
_SHORT_WAITS = 3                  # per call, so a stuck limit still hands over


def _retry_after(resp) -> float | None:
    """Seconds the server asked for before the next request, when it said."""
    raw = (getattr(resp, "headers", None) or {}).get("retry-after")
    try:
        if raw is not None:
            return float(raw)
    except (TypeError, ValueError):
        pass
    said = re.search(r"try again in (\d+(?:\.\d+)?)s", getattr(resp, "text", "") or "")
    return float(said.group(1)) if said else None


def _load_keys(base_var: str) -> list[str]:
    """Collect BASE, BASE_2, BASE_3 ... from the environment."""
    keys = []
    main = os.getenv(base_var, "")
    if main:
        keys.append(main)
    for i in range(2, 20):
        k = os.getenv(f"{base_var}_{i}", "")
        if k:
            keys.append(k)
    return keys


# Per-provider rotating index, keyed by base env-var name.
_idx: dict[str, int] = {}


def chat_completion(*, url: str, key_var: str, model: str, messages: list,
                    max_tokens: int, timeout: int, label: str,
                    extra_body: dict | None = None) -> str:
    """Call an OpenAI-compatible /chat/completions endpoint with key rotation."""
    keys = _load_keys(key_var)
    if not keys:
        raise RuntimeError(f"No {key_var} found in environment / .env")

    _idx.setdefault(key_var, 0)
    resp = None
    attempts = len(keys) * 2
    # A provider that rejects one of our optional knobs (reasoning_effort and
    # friends differ per model family) should cost one retry, not the call.
    drop_extra = False
    # Keys that answered 401/402 on this call. A dead key is dead for the whole
    # call, so one lap of the keyring is the whole of what is worth trying.
    dead_keys: set = set()
    short_waits = 0
    attempt = -1
    while attempt + 1 < attempts:
        attempt += 1
        key = keys[_idx[key_var] % len(keys)]
        body = {"model": model, "max_tokens": max_tokens, "messages": messages}
        if extra_body and not drop_extra:
            body.update(extra_body)
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {key}", "content-type": "application/json"},
            json=body,
            timeout=timeout,
        )
        if resp.status_code == 429:
            _idx[key_var] += 1
            pause = _retry_after(resp)
            # Every key has had its turn (always true with one key) and the
            # server named a short wait: take it, on the same model.
            if (_idx[key_var] % len(keys) == 0 and pause is not None
                    and pause <= _SHORT_WAIT and short_waits < _SHORT_WAITS):
                short_waits += 1
                print(f"[{label}] {key_var} rate-limited for {pause:g}s — waiting it out")
                time.sleep(pause + 0.5)
                attempts += 1
                continue
            last_attempt = attempt == attempts - 1
            if _idx[key_var] % len(keys) == 0 and attempt > 0:
                # Only wait if another attempt will actually use the wait. On the
                # final pass the caller's fallback chain is the better move: the
                # next model has its own per-model quota and answers now, whereas
                # sleeping here just delays the same 429 by half a minute.
                if last_attempt:
                    print(f"[{label}] All {key_var} keys rate-limited — handing "
                          f"over to the fallback chain")
                    break
                wait = float(os.getenv("LLM_RATELIMIT_WAIT", "20"))
                print(f"[{label}] All {key_var} keys rate-limited, waiting {wait:g}s...")
                time.sleep(wait)
            else:
                print(f"[{label}] {key_var} rate-limited, rotating key "
                      f"{(_idx[key_var] % len(keys)) + 1}/{len(keys)}")
            continue
        # A DEAD key, not a busy one. 402 is "this account must pay" and 401 is
        # "this key is not valid" — both are facts about THIS key alone, and the
        # next one may be perfectly good, so they deserve the same rotation a
        # 429 gets. Without this the first dead key ended the call and every key
        # behind it was never tried: five Cerebras keys sat in .env while the
        # chain gave up on the first one. Deliberately no sleep and no second
        # pass, unlike the 429 path — waiting cannot add credit to an account or
        # make an invalid key valid, so one lap of the keyring is the whole of
        # what is worth trying. When the lap finds nothing, the error falls
        # through below and the caller's fallback chain takes over.
        if resp.status_code in (401, 402) and len(keys) > 1:
            dead_keys.add(key)
            if len(dead_keys) < len(keys):
                _idx[key_var] += 1
                print(f"[{label}] {key_var} returned {resp.status_code} "
                      f"(dead key), trying "
                      f"{(_idx[key_var] % len(keys)) + 1}/{len(keys)}")
                attempts += 1    # a fresh key deserves a real attempt
                continue
            print(f"[{label}] all {len(keys)} {key_var} keys returned "
                  f"{resp.status_code} — handing over to the fallback chain")
        # Some models reject an optional knob outright ("`reasoning_effort` is
        # not supported with this model"). Retry once plain before giving up, so
        # adding a model to the chain never needs a code change here.
        if (resp.status_code == 400 and extra_body and not drop_extra
                and any(k in resp.text for k in extra_body)):
            print(f"[{label}] '{model}' rejected {list(extra_body)} — retrying without it")
            drop_extra = True
            attempts += 1        # the reshaped body deserves a real attempt
            continue
        if not resp.ok:
            raise requests.HTTPError(
                f"{label} API {resp.status_code} for model '{model}': {resp.text}",
                response=resp,
            )
        choice = resp.json()["choices"][0]
        msg = choice.get("message", {})
        text = (msg.get("content") or msg.get("reasoning") or "").strip()
        if not text:
            raise RuntimeError(
                f"{label} returned empty content for '{model}' "
                f"(finish_reason={choice.get('finish_reason')}). Try a higher max_tokens."
            )
        # A response cut off at the ceiling is never publishable: every caller
        # here sizes its budget to finish, so "length" means the narration lost
        # its final score or the judge lost its closing brace. Treat it as a
        # failure so the fallback chain tries another model, rather than handing
        # half a script to the guardrail — which would spend a regeneration
        # attempt rejecting prose that was never complete to begin with.
        if choice.get("finish_reason") == "length":
            raise RuntimeError(
                f"{label} truncated at max_tokens for '{model}' "
                f"({len(text.split())} words). Not usable."
            )
        return text

    if resp is not None:
        resp.raise_for_status()
    raise RuntimeError(f"{label} failed after retries")
