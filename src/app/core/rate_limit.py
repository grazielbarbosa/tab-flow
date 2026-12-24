"""Rate limiting por IP dos endpoints mutáveis (issue #65, OWASP).

Janela deslizante em memória, por processo: a API roda num processo só
(uvicorn sem workers no Compose), então não há estado compartilhado para
coordenar. Se um dia houver réplicas/workers, o limite passa a ser por
processo — trocar por Redis antes de escalar (registrado na Spec).

Dois tiers, ambos só para métodos mutáveis sob ``/api``:

- **caro**: enfileira trabalho pesado (criar música, reprocessar,
  regenerar Doc via edição de seções, gerar Doc de setlist) — teto menor;
- **mutável geral**: demais POST/PUT/PATCH/DELETE — teto maior.

O IP é o do socket (``scope["client"]``). ``X-Forwarded-For`` é ignorado
de propósito: sem proxy confiável configurado (#64/#25), o header é
falsificável e viraria bypass do limite. Atrás do Caddy/Cloudflare do
deploy, rever isto junto com a autenticação da #64.

Resposta ao estourar: 429 JSON com ``Retry-After`` (segundos até a
requisição mais antiga sair da janela). O mapa de chaves tem teto para o
próprio limiter não virar vetor de memória: ao passar do teto, chaves
expiradas são purgadas e, persistindo o excesso, as mais antigas saem.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Callable

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Endpoints que enfileiram yt-dlp/Demucs/Basic Pitch ou chamadas Google.
_EXPENSIVE_PATTERNS = (
    re.compile(r"^/api/tracks$"),  # POST cria e enfileira o pipeline
    re.compile(r"^/api/tracks/\d+/reprocess$"),
    re.compile(r"^/api/tracks/\d+/sections$"),  # PUT regenera o Doc
    re.compile(r"^/api/setlists/\d+/document$"),
)

MAX_TRACKED_KEYS = 10_000


def is_expensive(method: str, path: str) -> bool:
    return method in MUTATING_METHODS and any(
        pattern.match(path) for pattern in _EXPENSIVE_PATTERNS
    )


class SlidingWindowLimiter:
    """Janela deslizante por chave; ``check`` devolve (permitido, retry_after)."""

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_TRACKED_KEYS,
    ) -> None:
        if limit < 1 or window_seconds <= 0:
            raise ValueError("limite e janela do rate limit devem ser positivos")
        self.limit = limit
        self.window_seconds = float(window_seconds)
        self._clock = clock
        self._max_keys = max_keys
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def check(self, key: str) -> tuple[bool, int]:
        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                hits = deque()
                self._hits[key] = hits
                self._evict_if_needed(cutoff)
            else:
                self._hits.move_to_end(key)
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, int(hits[0] + self.window_seconds - now) + 1)
                return False, retry_after
            hits.append(now)
            return True, 0

    def _evict_if_needed(self, cutoff: float) -> None:
        if len(self._hits) <= self._max_keys:
            return
        # Primeiro as chaves já expiradas; depois as menos recentes.
        expired = [
            key
            for key, hits in self._hits.items()
            if not hits or hits[-1] <= cutoff
        ]
        for key in expired:
            del self._hits[key]
        while len(self._hits) > self._max_keys:
            self._hits.popitem(last=False)


class RateLimitMiddleware:
    """ASGI puro: 429 + Retry-After antes de o request chegar ao router."""

    def __init__(
        self,
        app,
        *,
        mutating_limit: int,
        expensive_limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.app = app
        self._mutating = SlidingWindowLimiter(
            mutating_limit, window_seconds, clock=clock
        )
        self._expensive = SlidingWindowLimiter(
            expensive_limit, window_seconds, clock=clock
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method") or ""
        path = scope.get("path") or ""
        if method not in MUTATING_METHODS or not path.startswith("/api"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client") or ("desconhecido", 0)
        limiter = self._expensive if is_expensive(method, path) else self._mutating
        allowed, retry_after = limiter.check(str(client[0]))
        if allowed:
            await self.app(scope, receive, send)
            return
        body = json.dumps(
            {
                "detail": (
                    "Muitas requisições; aguarde antes de tentar de novo."
                )
            }
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                    (b"retry-after", str(retry_after).encode("latin-1")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
