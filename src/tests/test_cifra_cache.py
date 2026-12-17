"""Cache + rate-limit do scraper (issue #27), sem rede nem relógio real."""

import io
import json
import urllib.error
from email.message import Message

import pytest

from app.services.cifra_scraper import (
    CACHE_TTL_SECONDS,
    DAILY_FETCH_LIMIT,
    CifraDailyLimitError,
    CifraForbiddenError,
    CifraRateLimitError,
    CifraRobotsDisallowedError,
    CifraScraperError,
    fetch_cifra,
    normalize_cifra_url,
)

URL = "https://www.cifraclub.com.br/artista/musica/?utm=x#topo"
HTML = (
    "<html><body><h1>Musica</h1><h2>Artista</h2><p>Tom: G</p>"
    "<pre>[Intro] <b>G</b>  <b>C</b>\nletra de teste</pre></body></html>"
)
ROBOTS_OK = "User-agent: *\nDisallow: /api/\n"


class FakeClock:
    def __init__(self, start=1_700_000_000.0):
        self.now = start
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeRng:
    def uniform(self, a, b):
        return 0.0


class FakeResponse:
    def __init__(self, body, headers=None):
        self._body = body.encode("utf-8")
        self.headers = Message()
        self.headers["Content-Type"] = "text/html; charset=utf-8"
        for key, value in (headers or {}).items():
            self.headers[key] = value

    def read(self, size=-1):
        return self._body if size is None or size < 0 else self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Responde por URL; cada resposta pode ser corpo, (corpo, headers) ou exceção."""

    def __init__(self, robots=ROBOTS_OK, pages=None):
        self.robots = robots
        self.pages = list(pages or [(HTML, {"ETag": '"v1"'})])
        self.requests = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.requests.append((url, dict(request.header_items())))
        if url.endswith("/robots.txt"):
            if isinstance(self.robots, Exception):
                raise self.robots
            return FakeResponse(self.robots)
        item = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        if isinstance(item, Exception):
            raise item
        body, headers = item if isinstance(item, tuple) else (item, {})
        return FakeResponse(body, headers)

    @property
    def page_requests(self):
        return [r for r in self.requests if not r[0].endswith("/robots.txt")]


def http_error(code, headers=None):
    msg = Message()
    for key, value in (headers or {}).items():
        msg[key] = value
    return urllib.error.HTTPError(URL, code, "erro", msg, io.BytesIO(b""))


@pytest.fixture()
def env(tmp_path):
    clock = FakeClock()
    return {
        "cache_dir": tmp_path / "cifra-cache",
        "_clock": clock.time,
        "_sleep": clock.sleep,
        "_rng": FakeRng(),
    }, clock


def test_normaliza_url_para_cache():
    assert normalize_cifra_url(URL) == "https://cifraclub.com.br/artista/musica/"


def test_primeiro_fetch_baixa_e_segundo_usa_cache(env):
    kwargs, clock = env
    opener = FakeOpener()
    cifra = fetch_cifra(URL, _opener=opener, **kwargs)
    assert cifra.title == "Musica" and cifra.key == "G"
    assert len(opener.page_requests) == 1

    clock.now += 3600
    fetch_cifra(URL, _opener=opener, **kwargs)
    assert len(opener.page_requests) == 1  # cache fresco: zero rede


def test_intervalo_minimo_entre_fetches(env):
    kwargs, clock = env
    opener = FakeOpener()
    fetch_cifra(URL, _opener=opener, **kwargs)
    outra = "https://www.cifraclub.com.br/artista/outra/"
    fetch_cifra(outra, _opener=opener, **kwargs)
    # robots + página + página: esperas de ~2 s entre requisições seguidas
    assert clock.sleeps and all(1.5 <= s <= 2.5 for s in clock.sleeps)


def test_revalidacao_condicional_apos_ttl(env):
    kwargs, clock = env
    opener = FakeOpener(pages=[(HTML, {"ETag": '"v1"'}), http_error(304)])
    fetch_cifra(URL, _opener=opener, **kwargs)
    clock.now += CACHE_TTL_SECONDS + 1
    cifra = fetch_cifra(URL, _opener=opener, **kwargs)
    assert cifra.title == "Musica"
    headers = {k.lower(): v for k, v in opener.page_requests[-1][1].items()}
    assert headers.get("if-none-match") == '"v1"'
    # TTL renovado pelo 304: próximo fetch não vai à rede
    fetch_cifra(URL, _opener=opener, **kwargs)
    assert len(opener.page_requests) == 2


def test_force_refresh_rebusca_com_condicional(env):
    kwargs, clock = env
    opener = FakeOpener(pages=[(HTML, {"ETag": '"v1"'}), http_error(304)])
    fetch_cifra(URL, _opener=opener, **kwargs)
    fetch_cifra(URL, force_refresh=True, _opener=opener, **kwargs)
    assert len(opener.page_requests) == 2


def test_403_e_final_sem_retry(env):
    kwargs, _ = env
    opener = FakeOpener(pages=[http_error(403)])
    with pytest.raises(CifraForbiddenError):
        fetch_cifra(URL, _opener=opener, **kwargs)
    assert len(opener.page_requests) == 1


def test_429_respeita_retry_after_e_tenta_de_novo(env):
    kwargs, clock = env
    opener = FakeOpener(pages=[http_error(429, {"Retry-After": "30"}), HTML])
    cifra = fetch_cifra(URL, _opener=opener, **kwargs)
    assert cifra.title == "Musica"
    assert 30 in clock.sleeps
    assert len(opener.page_requests) == 2


def test_429_persistente_para_em_duas_tentativas(env):
    kwargs, _ = env
    opener = FakeOpener(pages=[http_error(429, {"Retry-After": "10"})])
    with pytest.raises(CifraRateLimitError):
        fetch_cifra(URL, _opener=opener, **kwargs)
    assert len(opener.page_requests) == 2


def test_429_espera_longa_demais_falha_sem_dormir(env):
    kwargs, clock = env
    opener = FakeOpener(pages=[http_error(429, {"Retry-After": "3600"})])
    with pytest.raises(CifraRateLimitError):
        fetch_cifra(URL, _opener=opener, **kwargs)
    assert 3600 not in clock.sleeps
    assert len(opener.page_requests) == 1


def test_robots_disallow_nao_busca(env):
    kwargs, _ = env
    opener = FakeOpener(robots="User-agent: *\nDisallow: /artista/\n")
    with pytest.raises(CifraRobotsDisallowedError):
        fetch_cifra(URL, _opener=opener, **kwargs)
    assert opener.page_requests == []


def test_robots_cacheado_por_24h(env):
    kwargs, clock = env
    opener = FakeOpener()
    fetch_cifra(URL, _opener=opener, **kwargs)
    fetch_cifra("https://www.cifraclub.com.br/artista/outra/", _opener=opener, **kwargs)
    robots_requests = [r for r in opener.requests if r[0].endswith("/robots.txt")]
    assert len(robots_requests) == 1


def test_sem_robots_e_sem_cache_falha_fechado(env):
    kwargs, _ = env
    opener = FakeOpener(robots=urllib.error.URLError("sem rede"))
    with pytest.raises(CifraScraperError):
        fetch_cifra(URL, _opener=opener, **kwargs)
    assert opener.page_requests == []


def test_teto_diario(env):
    kwargs, clock = env
    cache_dir = kwargs["cache_dir"]
    cache_dir.mkdir(parents=True)
    today = "2023-11-14"  # data UTC do relógio falso
    (cache_dir / ".rate-state.json").write_text(
        json.dumps({"day": today, "count": DAILY_FETCH_LIMIT, "last_request_at": 0})
    )
    opener = FakeOpener()
    with pytest.raises(CifraDailyLimitError):
        fetch_cifra(URL, _opener=opener, **kwargs)
    assert opener.page_requests == []
