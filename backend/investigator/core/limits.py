"""Provider budget for the Groq free tier (tokens per minute are per model): a sliding-window bucket plus a single LLM slot.

Agents run one at a time (the slot), and each model call first waits until the estimated tokens fit in the minute window, so we
wait deliberately instead of hitting 429s and retrying blindly. Real usage from responses (and from 429 messages) corrects the estimate.
"""
from __future__ import annotations
import os, re, threading, time
from collections import deque
from langchain_core.callbacks import BaseCallbackHandler


class TokenBudget:
    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.events: deque[tuple[float, int]] = deque()
        self.lock = threading.Lock()

    def used(self, now: float | None = None) -> int:
        now = now or time.monotonic()
        while self.events and now - self.events[0][0] > 60:
            self.events.popleft()
        return sum(n for _, n in self.events)

    def wait_needed(self, tokens: int) -> float:
        """Seconds to wait until `tokens` fit in the window (0 if they fit now)."""
        with self.lock:
            now = time.monotonic()
            used = self.used(now)
            if used + tokens <= self.per_minute:
                return 0.0
            need, freed = used + tokens - self.per_minute, 0
            for t, n in self.events:
                freed += n
                if freed >= need:
                    return max(0.0, 60 - (now - t)) + 0.3
            return 60.0

    def reserve(self, tokens: int) -> None:
        with self.lock:
            self.events.append((time.monotonic(), tokens))

    def correct(self, estimated: int, actual: int) -> None:
        with self.lock:
            if self.events:
                t, n = self.events[-1]
                self.events[-1] = (t, max(0, n - estimated + actual))

    def note_external(self, tokens: int) -> None:
        """A 429 told us the window is fuller than we thought."""
        with self.lock:
            self.events.append((time.monotonic(), tokens))


_BUDGETS: dict[str, TokenBudget] = {}
_blk = threading.Lock()
SAFETY = 0.95                                   # Groq counts real usage; our estimates are corrected after each call


def budget_for(model: str) -> TokenBudget:
    with _blk:
        if model not in _BUDGETS:
            default = int(os.environ.get("GROQ_TPM", "8000"))
            _BUDGETS[model] = TokenBudget(int(default * SAFETY))
        return _BUDGETS[model]


LLM_SLOT = threading.Semaphore(1)               # one model agent at a time per process
MAX_SLEEP_S = 25.0


def est_tokens(messages) -> int:
    chars = 0
    for m in messages:
        c = getattr(m, "content", m if isinstance(m, str) else "")
        chars += len(c) if isinstance(c, str) else len(str(c))
    return int(chars / 3.5) + 250                # + tool schemas / overhead


class BudgetCallback(BaseCallbackHandler):
    """Blocks before each chat-model call until the estimate fits; records real usage afterwards."""
    raise_error = True

    def __init__(self, model: str, deadline: float | None, out_reserve: int = 350):
        self.model, self.deadline, self.out_reserve = model, deadline, out_reserve
        self.b = budget_for(model)
        self._est: dict = {}
        self.spent = 0

    def on_chat_model_start(self, serialized, messages, *, run_id, **kw):
        est = sum(est_tokens(m) for m in messages) + self.out_reserve
        wait = self.b.wait_needed(est)
        if wait > 0:
            if wait > MAX_SLEEP_S or (self.deadline is not None and time.monotonic() + wait + 6 > self.deadline):
                from investigator.agents.factory import ProviderLimit
                raise ProviderLimit(f"token budget: would need to wait {wait:.0f}s", wait)
            time.sleep(wait)
        self.b.reserve(est)
        self._est[run_id] = est

    def on_llm_error(self, error, *, run_id, **kw):
        est = self._est.pop(run_id, 0)
        self.b.correct(est, 0)

    def on_llm_end(self, response, *, run_id, **kw):
        est = self._est.pop(run_id, 0)
        total = 0
        try:
            total = response.llm_output["token_usage"]["total_tokens"]
        except Exception:
            for gen in response.generations:
                for g in gen:
                    um = getattr(getattr(g, "message", None), "usage_metadata", None)
                    if um:
                        total += um.get("total_tokens", 0)
        if total:
            self.b.correct(est, total); self.spent += total


_RL = re.compile(r"Limit (\d+), Used (\d+), Requested (\d+)")


def note_429(model: str, message: str) -> None:
    m = _RL.search(message)
    if m:
        limit, used, _ = map(int, m.groups())
        b = budget_for(model)
        with b.lock:
            b.events.append((time.monotonic(), max(0, used - b.used())))


# ---- daily request quota (Groq free tier also caps requests per day per model) ----
_EXHAUSTED: dict[str, float] = {}
_DAILY = re.compile(r"requests per day|\(RPD\)", re.I)
_RETRY_IN = re.compile(r"try again in (?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", re.I)


def is_daily_limit(message: str) -> bool:
    return bool(_DAILY.search(message))


def mark_exhausted(model: str, message: str) -> float:
    m = _RETRY_IN.search(message)
    secs = 3600.0
    if m and any(m.groups()):
        h, mi, s = m.groups()
        secs = int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0)
    _EXHAUSTED[model] = time.monotonic() + secs
    return secs


def is_exhausted(model: str) -> bool:
    return _EXHAUSTED.get(model, 0) > time.monotonic()
