"""Zero-dependency property-based testing harness with deterministic shrinking.

Provides Hypothesis-style composable generators (`integers`, `floats`, `booleans`,
`text`, `sampled_from`, `one_of`, `lists`, `dictionaries`, `tuples`, `builds`,
`just`) and a `@forall(...)` decorator that runs N randomized examples from a
reproducible seed (defaulting to a stable per-function hash or ``PLINY_PROP_SEED``)
and shrinks any failing input to a minimal counterexample.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import math
import os
import random
import string
from typing import Any, Callable, Iterable, Sequence


DEFAULT_EXAMPLES = int(os.environ.get("PLINY_PROP_EXAMPLES", "60"))


class Strategy:
    """Base composable generator with shrinking."""

    def draw(self, rng: random.Random) -> Any:
        raise NotImplementedError

    def shrink(self, value: Any) -> Iterable[Any]:
        return ()

    def map(self, fn: Callable[[Any], Any]) -> Strategy:
        return _MappedStrategy(self, fn)

    def filter(self, predicate: Callable[[Any], bool], *, max_tries: int = 100) -> Strategy:
        return _FilteredStrategy(self, predicate, max_tries=max_tries)


class _JustStrategy(Strategy):
    def __init__(self, value: Any) -> None:
        self._value = value

    def draw(self, rng: random.Random) -> Any:
        return self._value


class _BooleansStrategy(Strategy):
    def draw(self, rng: random.Random) -> bool:
        return bool(rng.getrandbits(1))

    def shrink(self, value: Any) -> Iterable[bool]:
        if value is True:
            yield False


class _IntegersStrategy(Strategy):
    def __init__(self, min_value: int = -100, max_value: int = 100) -> None:
        self.min_value = min_value
        self.max_value = max_value

    def draw(self, rng: random.Random) -> int:
        # Bias slightly toward boundary values (min, 0, max)
        roll = rng.random()
        if roll < 0.08:
            return self.min_value
        if roll < 0.16:
            return self.max_value
        if roll < 0.24 and self.min_value <= 0 <= self.max_value:
            return 0
        return rng.randint(self.min_value, self.max_value)

    def shrink(self, value: Any) -> Iterable[int]:
        target = 0 if self.min_value <= 0 <= self.max_value else self.min_value
        if value == target:
            return
        yield target
        cur = value
        while abs(cur - target) > 1:
            mid = target + (cur - target) // 2
            if mid == cur:
                break
            if self.min_value <= mid <= self.max_value:
                yield mid
            cur = mid


class _FloatsStrategy(Strategy):
    def __init__(
        self,
        min_value: float = -100.0,
        max_value: float = 100.0,
        allow_nan: bool = False,
        allow_infinity: bool = False,
    ) -> None:
        self.min_value = min_value
        self.max_value = max_value
        self.allow_nan = allow_nan
        self.allow_infinity = allow_infinity

    def draw(self, rng: random.Random) -> float:
        roll = rng.random()
        if self.allow_nan and roll < 0.08:
            return float("nan")
        if self.allow_infinity and roll < 0.16:
            return float("inf") if rng.getrandbits(1) else float("-inf")
        return rng.uniform(self.min_value, self.max_value)

    def shrink(self, value: Any) -> Iterable[float]:
        if not isinstance(value, float) or math.isnan(value) or math.isinf(value):
            return
        if self.min_value <= 0.0 <= self.max_value and value != 0.0:
            yield 0.0
        rounded = round(value, 2)
        if rounded != value and self.min_value <= rounded <= self.max_value:
            yield rounded


class _SampledFromStrategy(Strategy):
    def __init__(self, elements: Sequence[Any]) -> None:
        self._elements = tuple(elements)
        if not self._elements:
            raise ValueError("sampled_from requires at least one element")

    def draw(self, rng: random.Random) -> Any:
        return rng.choice(self._elements)

    def shrink(self, value: Any) -> Iterable[Any]:
        try:
            idx = self._elements.index(value)
        except ValueError:
            return
        for earlier in self._elements[:idx]:
            yield earlier


class _OneOfStrategy(Strategy):
    def __init__(self, strategies: Sequence[Strategy]) -> None:
        self._strategies = tuple(strategies)
        if not self._strategies:
            raise ValueError("one_of requires at least one strategy")

    def draw(self, rng: random.Random) -> Any:
        return rng.choice(self._strategies).draw(rng)

    def shrink(self, value: Any) -> Iterable[Any]:
        for strat in self._strategies:
            try:
                yield from strat.shrink(value)
            except Exception:
                continue


class _TextStrategy(Strategy):
    def __init__(self, alphabet: str, min_size: int = 0, max_size: int = 24) -> None:
        self.alphabet = alphabet
        self.min_size = min_size
        self.max_size = max_size

    def draw(self, rng: random.Random) -> str:
        n = rng.randint(self.min_size, self.max_size)
        return "".join(rng.choice(self.alphabet) for _ in range(n))

    def shrink(self, value: Any) -> Iterable[str]:
        if not isinstance(value, str) or len(value) <= self.min_size:
            return
        if self.min_size == 0 and value:
            yield ""
        n = len(value)
        if n > self.min_size + 1:
            half = max(self.min_size, n // 2)
            yield value[:half]
            yield value[n - half:]
        for i in range(n):
            cand = value[:i] + value[i + 1:]
            if len(cand) >= self.min_size:
                yield cand


class _ListsStrategy(Strategy):
    def __init__(self, elements: Strategy, min_size: int = 0, max_size: int = 8) -> None:
        self.elements = elements
        self.min_size = min_size
        self.max_size = max_size

    def draw(self, rng: random.Random) -> list[Any]:
        n = rng.randint(self.min_size, self.max_size)
        return [self.elements.draw(rng) for _ in range(n)]

    def shrink(self, value: Any) -> Iterable[list[Any]]:
        if not isinstance(value, list):
            return
        n = len(value)
        if n > self.min_size:
            if self.min_size == 0:
                yield []
            if n > self.min_size + 1:
                half = max(self.min_size, n // 2)
                yield value[:half]
                yield value[n - half:]
            for i in range(n):
                cand = value[:i] + value[i + 1:]
                if len(cand) >= self.min_size:
                    yield cand
        for i, item in enumerate(value):
            for shrunk in self.elements.shrink(item):
                cand = list(value)
                cand[i] = shrunk
                yield cand


class _DictionariesStrategy(Strategy):
    def __init__(
        self,
        keys: Strategy,
        values: Strategy,
        min_size: int = 0,
        max_size: int = 6,
    ) -> None:
        self.keys = keys
        self.values = values
        self.min_size = min_size
        self.max_size = max_size

    def draw(self, rng: random.Random) -> dict[Any, Any]:
        target = rng.randint(self.min_size, self.max_size)
        out: dict[Any, Any] = {}
        tries = 0
        while len(out) < target and tries < target * 6 + 10:
            tries += 1
            k = self.keys.draw(rng)
            if k not in out:
                out[k] = self.values.draw(rng)
        return out

    def shrink(self, value: Any) -> Iterable[dict[Any, Any]]:
        if not isinstance(value, dict):
            return
        keys = list(value.keys())
        if len(keys) > self.min_size:
            if self.min_size == 0:
                yield {}
            for k in keys:
                cand = dict(value)
                del cand[k]
                if len(cand) >= self.min_size:
                    yield cand
        for k in keys:
            for sv in self.values.shrink(value[k]):
                cand = dict(value)
                cand[k] = sv
                yield cand


class _TuplesStrategy(Strategy):
    def __init__(self, strategies: Sequence[Strategy]) -> None:
        self._strategies = tuple(strategies)

    def draw(self, rng: random.Random) -> tuple[Any, ...]:
        return tuple(s.draw(rng) for s in self._strategies)

    def shrink(self, value: Any) -> Iterable[tuple[Any, ...]]:
        if not isinstance(value, tuple) or len(value) != len(self._strategies):
            return
        for i, (strat, item) in enumerate(zip(self._strategies, value)):
            for shrunk in strat.shrink(item):
                lst = list(value)
                lst[i] = shrunk
                yield tuple(lst)


class _MappedStrategy(Strategy):
    def __init__(self, base: Strategy, fn: Callable[[Any], Any]) -> None:
        self._base = base
        self._fn = fn

    def draw(self, rng: random.Random) -> Any:
        return self._fn(self._base.draw(rng))


class _FilteredStrategy(Strategy):
    def __init__(self, base: Strategy, predicate: Callable[[Any], bool], max_tries: int = 100) -> None:
        self._base = base
        self._predicate = predicate
        self._max_tries = max_tries

    def draw(self, rng: random.Random) -> Any:
        for _ in range(self._max_tries):
            val = self._base.draw(rng)
            if self._predicate(val):
                return val
        raise RuntimeError("Filtered strategy could not produce a matching sample")

    def shrink(self, value: Any) -> Iterable[Any]:
        for cand in self._base.shrink(value):
            if self._predicate(cand):
                yield cand


class _BuildsStrategy(Strategy):
    def __init__(self, fn: Callable[..., Any], *args: Strategy, **kwargs: Strategy) -> None:
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def draw(self, rng: random.Random) -> Any:
        return self._fn(
            *(a.draw(rng) for a in self._args),
            **{k: v.draw(rng) for k, v in self._kwargs.items()},
        )


ASCII_PRINTABLE = string.ascii_letters + string.digits + " _-./:@!?"
ASCII_ID_CHARS = string.ascii_letters + string.digits + "_-"
UNICODE_MIX = (
    string.ascii_letters
    + string.digits
    + " _-./\\:?"
    + "İıŞşĞğÜüÖöÇç"
    + "аеорсухΑΒΕ"
    + "日本語🚀🔥"
    + "\u200b\u200c\u200d\u202e\ufeff\u00ad\uff0e"
)


def just(value: Any) -> Strategy:
    return _JustStrategy(value)


def booleans() -> Strategy:
    return _BooleansStrategy()


def integers(min_value: int = -100, max_value: int = 100) -> Strategy:
    return _IntegersStrategy(min_value, max_value)


def floats(
    min_value: float = -100.0,
    max_value: float = 100.0,
    *,
    allow_nan: bool = False,
    allow_infinity: bool = False,
) -> Strategy:
    return _FloatsStrategy(min_value, max_value, allow_nan=allow_nan, allow_infinity=allow_infinity)


def sampled_from(elements: Sequence[Any]) -> Strategy:
    return _SampledFromStrategy(elements)


def one_of(*strategies: Strategy) -> Strategy:
    return _OneOfStrategy(strategies)


def text(alphabet: str = ASCII_PRINTABLE, min_size: int = 0, max_size: int = 24) -> Strategy:
    return _TextStrategy(alphabet, min_size=min_size, max_size=max_size)


def unicode_text(min_size: int = 0, max_size: int = 28) -> Strategy:
    return _TextStrategy(UNICODE_MIX, min_size=min_size, max_size=max_size)


def ascii_ids(min_size: int = 1, max_size: int = 16) -> Strategy:
    return _TextStrategy(ASCII_ID_CHARS, min_size=min_size, max_size=max_size)


def lists(elements: Strategy, min_size: int = 0, max_size: int = 8) -> Strategy:
    return _ListsStrategy(elements, min_size=min_size, max_size=max_size)


def dictionaries(keys: Strategy, values: Strategy, min_size: int = 0, max_size: int = 6) -> Strategy:
    return _DictionariesStrategy(keys, values, min_size=min_size, max_size=max_size)


def tuples(*strategies: Strategy) -> Strategy:
    return _TuplesStrategy(strategies)


def builds(fn: Callable[..., Any], *args: Strategy, **kwargs: Strategy) -> Strategy:
    return _BuildsStrategy(fn, *args, **kwargs)


def _derive_seed(fn: Callable[..., Any], explicit_seed: int | None) -> int:
    if explicit_seed is not None:
        return explicit_seed
    env_seed = os.environ.get("PLINY_PROP_SEED", "").strip()
    if env_seed:
        try:
            return int(env_seed)
        except ValueError:
            pass
    digest = hashlib.sha256(f"{fn.__module__}.{fn.__qualname__}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _shrink_kwargs(
    strategies: dict[str, Strategy],
    failing_kwargs: dict[str, Any],
    check: Callable[[dict[str, Any]], Exception | None],
    max_steps: int = 40,
) -> tuple[dict[str, Any], Exception]:
    best_kwargs = dict(failing_kwargs)
    best_exc = check(best_kwargs)
    assert best_exc is not None
    steps = 0
    improved = True
    while improved and steps < max_steps:
        improved = False
        for name, strat in strategies.items():
            for cand in strat.shrink(best_kwargs[name]):
                steps += 1
                trial = dict(best_kwargs)
                trial[name] = cand
                exc = check(trial)
                if exc is not None:
                    best_kwargs = trial
                    best_exc = exc
                    improved = True
                    break
                if steps >= max_steps:
                    break
            if improved or steps >= max_steps:
                break
    return best_kwargs, best_exc


def forall(
    *,
    examples: int | None = None,
    seed: int | None = None,
    **strategies: Strategy,
) -> Callable[[Callable[..., Any]], Callable[..., None]]:
    """Run a test function across randomized inputs drawn from ``strategies``."""
    count = DEFAULT_EXAMPLES if examples is None else examples

    def decorator(fn: Callable[..., Any]) -> Callable[..., None]:
        @functools.wraps(fn)
        def wrapper(*bound_args: Any, **bound_kwargs: Any) -> None:
            actual_seed = _derive_seed(fn, seed)
            rng = random.Random(actual_seed)

            def _run_once(drawn: dict[str, Any]) -> Exception | None:
                try:
                    fn(*bound_args, **bound_kwargs, **drawn)
                    return None
                except Exception as exc:
                    return exc

            for trial in range(count):
                drawn = {name: strat.draw(rng) for name, strat in strategies.items()}
                exc = _run_once(drawn)
                if exc is not None:
                    shrunk, shrunk_exc = _shrink_kwargs(strategies, drawn, _run_once)
                    raise AssertionError(
                        f"Property {fn.__qualname__} failed on trial {trial + 1}/{count} "
                        f"(seed={actual_seed})\n"
                        f"Minimal counterexample: {shrunk!r}\n"
                        f"Original failure ({type(shrunk_exc).__name__}): {shrunk_exc}"
                    ) from shrunk_exc

        sig = inspect.signature(fn)
        remaining = [p for p in sig.parameters.values() if p.name not in strategies]
        wrapper.__signature__ = sig.replace(parameters=remaining)
        return wrapper

    return decorator
