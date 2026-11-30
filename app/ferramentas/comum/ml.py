"""Cliente da API do Mercado Livre das ferramentas (margem, clonar e mudança).

- O token vem do ml-tokens (ML_TOKENS_URL + ML_TOKEN_NOME no .env): este projeto nunca renova token.
  Num 401, pede o ping do ml-tokens e busca o token de novo.
- Faz no máximo ML_MAX_RPS requisições por segundo e espera quando o ML responde 429.
"""
import fcntl
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Pasta de dados das ferramentas: data/, margem/, mudanca/saidas/, tabelas/ e config.json
BASE = Path(os.environ.get('FERRAMENTAS_DADOS') or Path(__file__).resolve().parents[3] / 'data' / 'ferramentas')
API = 'https://api.mercadolibre.com'
CONFIG = BASE / 'config.json'  # ajustes feitos pelo site: margem alvo e requisições por segundo


def load_env():
    """Variáveis do ambiente (.env do ml-app) com os ajustes do site por cima."""
    env = dict(os.environ)
    try:
        env.update({k: str(v) for k, v in json.loads(CONFIG.read_text(encoding='utf-8')).items()})
    except (FileNotFoundError, ValueError):
        pass
    return env


ENV = load_env()
MAX_RPS = float(ENV.get('ML_MAX_RPS', '2'))
TOKENS_URL = ENV.get('ML_TOKENS_URL', '').rstrip('/')
TOKEN_NOME = ENV.get('ML_TOKEN_NOME', '')
REAUTORIZAR = f'docker exec -it ml-tokens python -m scripts.autorizar {TOKEN_NOME or "<nome>"}'

log = logging.getLogger('margem.ml')  # filho do log da coleta: os avisos vão para o margem.log


class MLError(Exception):
    def __init__(self, status, url, body=''):
        super().__init__(f'ML {status} em {url}: {str(body)[:300]}')
        self.status = status
        self.url = url
        self.body = body


def _tokens_api(metodo, caminho):
    """(status, json) do ml-tokens. Status 0 = sem resposta."""
    if not TOKENS_URL or not TOKEN_NOME:
        raise RuntimeError('Preencha ML_TOKENS_URL e ML_TOKEN_NOME no .env do ml-app')
    req = urllib.request.Request(TOKENS_URL + caminho, method=metodo, data=b'' if metodo == 'POST' else None)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode('utf-8', 'replace'))
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, OSError) as e:
        return 0, {'erro': str(e)}


def read_tokens():
    """{'token', 'user_id', 'expira_em'} do ml-tokens."""
    st, js = _tokens_api('GET', f'/token/{TOKEN_NOME}')
    if st == 200:
        return js
    if st == 503:
        raise MLError(401, 'ml-tokens', f'token {TOKEN_NOME} recusado pelo ML: reautorize com  {REAUTORIZAR}')
    raise MLError(st or 'rede', 'ml-tokens', js.get('erro') or js.get('status') or 'sem resposta do ml-tokens')


def ping_token():
    """Depois de um 401: o ml-tokens confere o token e renova se precisar."""
    st, js = _tokens_api('POST', f'/token/{TOKEN_NOME}/ping')
    if st == 200:
        return js
    if st == 503:
        raise MLError(401, 'ml-tokens', f'token {TOKEN_NOME} recusado pelo ML: reautorize com  {REAUTORIZAR}')
    raise MLError(st or 'rede', 'ml-tokens', js.get('erro') or js.get('status') or 'sem resposta do ml-tokens')


def estado_token():
    """(ok, descrição) do token, para o site."""
    try:
        st, js = _tokens_api('GET', '/status')
    except RuntimeError as e:
        return False, str(e)
    if st != 200:
        return False, f'o ml-tokens não respondeu ({js.get("erro") or st})'
    t = next((x for x in js.get('tokens', []) if x.get('nome') == TOKEN_NOME), None)
    if not t:
        return False, f'o token {TOKEN_NOME} não existe no ml-tokens'
    if t.get('invalido') and t.get('vence_em_s', 0) <= 0:
        return False, f'o ML recusou o token {TOKEN_NOME}: reautorize com  {REAUTORIZAR}'
    conta = t.get('nickname') or t.get('user_id')
    return True, f'ok, token {TOKEN_NOME} (conta {conta}) gerenciado pelo ml-tokens'


def travar_busca():
    """Garante uma busca no ML por vez (site ou linha de comando): todas usam o mesmo token
    e o mesmo limite de requisições. Fica travado até o processo terminar."""
    arq = BASE / 'data' / 'busca.lock'
    arq.parent.mkdir(parents=True, exist_ok=True)
    f = open(arq, 'w')
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit('Já tem uma busca no ML rodando (pelo site ou pela linha de comando). Espere ela terminar.')
    return f  # manter a referência: fechar o arquivo solta a trava


LOTE = 20  # máximo de anúncios por chamada do /items?ids=


def sku_de(body):
    """SKU do anúncio: atributo SELLER_SKU ou, nos anúncios antigos, o seller_custom_field."""
    for a in body.get('attributes') or []:
        if a.get('id') == 'SELLER_SKU' and a.get('value_name'):
            return a['value_name']
    return body.get('seller_custom_field') or ''


def titulo_de(body):
    """Nome sem a variação (family_name); se o anúncio não tiver, o título completo."""
    return (body.get('family_name') or body.get('title') or '').strip()


class MLClient:
    MAX_ATTEMPTS = 4

    def __init__(self, max_rps=MAX_RPS):
        self._interval = 1.0 / max_rps if max_rps > 0 else 0
        self._last = 0.0
        self._lock = threading.Lock()
        self.contagem = {'requisicoes': 0, '429': 0, 'tentativas': 0}
        self._tok = None

    def _throttle(self):
        with self._lock:
            wait = self._last + self._interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def _token(self, novo=False):
        """Token em memória; busca de novo no ml-tokens quando pedido ou perto de vencer."""
        with self._lock:
            t = self._tok
            if novo or not t or t.get('expira_em', 0) - 60 < time.time():
                t = self._tok = read_tokens()
            return t['token']

    def get(self, path, params=None, repetir_403=True):
        """repetir_403=False: o 403 "deprecated" volta na hora (quem chama tem outro caminho, como ler um por um)."""
        return self._req('GET', path, params, repetir_403=repetir_403)

    def post(self, path, corpo, params=None):
        return self._req('POST', path, params, corpo)

    def put(self, path, corpo, params=None, headers=None):
        return self._req('PUT', path, params, corpo, headers)

    def get_com_headers(self, path, params=None):
        """(json, headers da resposta): o estoque do produto devolve a versão no header x-version."""
        return self._req('GET', path, params, com_headers=True)

    def _req(self, metodo, path, params=None, corpo=None, headers=None, com_headers=False, repetir_403=True):
        url = path if path.startswith('http') else API + path
        if params:
            url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
        dados = json.dumps(corpo).encode('utf-8') if corpo is not None else None
        token = self._token()
        refreshed = False
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            self._throttle()
            self.contagem['requisicoes'] += 1
            cab = {'Authorization': 'Bearer ' + token, **(headers or {})}
            if dados is not None:
                cab['Content-Type'] = 'application/json'
            req = urllib.request.Request(url, data=dados, headers=cab, method=metodo)
            curta = url.replace(API, '').split('?')[0]
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    texto = r.read().decode('utf-8', 'replace')
                    js = json.loads(texto) if texto.strip() else {}
                    return (js, dict(r.headers)) if com_headers else js
            except urllib.error.HTTPError as e:
                body = e.read().decode('utf-8', 'replace')
                if e.code == 401 and not refreshed:
                    log.warning(f'401 em {curta}: pedindo ao ml-tokens para conferir o token')
                    ping_token()
                    token, refreshed = self._token(novo=True), True
                    continue
                if e.code == 429:
                    self.contagem['429'] += 1
                # o ML às vezes responde 403 ResourceDeprecated numa chamada que funciona logo depois
                passageiro = repetir_403 and e.code == 403 and 'ResourceDeprecated' in body
                # POST que deu 5xx pode ter criado o anúncio: não repete, quem chamou confere
                repete = e.code == 429 or passageiro or (e.code >= 500 and metodo != 'POST')
                if repete and attempt < self.MAX_ATTEMPTS:
                    espera = 5 * attempt  # 429: o ML pede para tentar de novo em alguns segundos
                    self.contagem['tentativas'] += 1
                    log.warning(f'{e.code} em {curta}: esperando {espera}s (tentativa {attempt}/{self.MAX_ATTEMPTS})')
                    time.sleep(espera)
                    continue
                raise MLError(e.code, url, body) from None
            except urllib.error.URLError as e:
                if attempt < self.MAX_ATTEMPTS and metodo != 'POST':
                    self.contagem['tentativas'] += 1
                    log.warning(f'Erro de rede em {curta} ({e.reason}): tentando de novo em {2 * attempt}s')
                    time.sleep(2 * attempt)
                    continue
                raise MLError('rede', url, e) from None
        raise MLError('tentativas esgotadas', url)
