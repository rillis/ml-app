"""Cliente da API do Mercado Livre, único para o ml-app (Etiquetas, ferramentas, cópia das vendas).

- O token vem do ml-tokens (ML_TOKENS_URL + ML_TOKEN_NOME): o ml-app nunca renova token.
  Num 401, pede o ping do ml-tokens uma vez e busca o token de novo.
- Tenta de novo em 429, 5xx e erro de rede (POST que deu 5xx ou erro de rede não repete: pode ter gravado).
- rps limita as requisições por segundo (as buscas longas da Margem usam; o resto não precisa).
"""
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

API = 'https://api.mercadolibre.com'
log = logging.getLogger('ml')


class MLError(Exception):
    def __init__(self, status, url, body=''):
        super().__init__(f'ML {status} em {url}: {str(body)[:300]}')
        self.status = status
        self.url = url
        self.body = body


# ------------------------------------------------------------------ ml-tokens

def _tokens(nome=None):
    """(url do ml-tokens, nome do token). nome=None: o token padrão do ml-app (ML_TOKEN_NOME)."""
    url = (os.environ.get('ML_TOKENS_URL') or '').rstrip('/')
    nome = nome or os.environ.get('ML_TOKEN_NOME') or ''
    if not url or not nome:
        raise RuntimeError('Preencha ML_TOKENS_URL e ML_TOKEN_NOME no .env do ml-app')
    return url, nome


def token_padrao():
    return os.environ.get('ML_TOKEN_NOME') or ''


def reautorizar(nome=None):
    nome = nome or os.environ.get('ML_TOKEN_NOME') or '<nome>'
    return f'docker exec -it ml-tokens python -m scripts.autorizar {nome}'


def _tokens_api(metodo, caminho):
    """(status, json) do ml-tokens. Status 0 = sem resposta."""
    url, _ = _tokens()
    try:
        r = requests.request(metodo, url + caminho, timeout=30)
    except requests.RequestException as e:
        return 0, {'erro': str(e)}
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def _resposta_token(nome, st, js):
    if st == 200:
        return js
    if st == 503:
        raise MLError(401, 'ml-tokens', f'token {nome} recusado pelo ML: reautorize com  {reautorizar(nome)}')
    raise MLError(st or 'rede', 'ml-tokens', js.get('erro') or js.get('status') or 'sem resposta do ml-tokens')


def ler_token(nome=None):
    """{'token', 'user_id', 'expira_em', ...} do ml-tokens. nome=None: o token padrão (ML_TOKEN_NOME)."""
    _, nome = _tokens(nome)
    return _resposta_token(nome, *_tokens_api('GET', f'/token/{nome}'))


def ping_token(nome=None):
    """Depois de um 401: o ml-tokens confere o token e renova se precisar."""
    _, nome = _tokens(nome)
    return _resposta_token(nome, *_tokens_api('POST', f'/token/{nome}/ping'))


def listar_tokens():
    """Tokens do ml-tokens, sem os valores ([{'nome', 'app', 'nickname', 'user_id', 'invalido', ...}]).
    Levanta RuntimeError se o ml-tokens não estiver configurado ou não responder."""
    st, js = _tokens_api('GET', '/status')
    if st != 200:
        raise RuntimeError(f'o ml-tokens não respondeu ({js.get("erro") or st})')
    return js.get('tokens') or []


def estado_token():
    """(ok, descrição) do token, para as telas."""
    try:
        _, nome = _tokens()
        st, js = _tokens_api('GET', '/status')
    except RuntimeError as e:
        return False, str(e)
    if st != 200:
        return False, f'o ml-tokens não respondeu ({js.get("erro") or st})'
    t = next((x for x in js.get('tokens', []) if x.get('nome') == nome), None)
    if not t:
        return False, f'o token {nome} não existe no ml-tokens'
    if t.get('invalido') and t.get('vence_em_s', 0) <= 0:
        return False, f'o ML recusou o token {nome}: reautorize com  {reautorizar()}'
    conta = t.get('nickname') or t.get('user_id')
    return True, f'ok, token {nome} (conta {conta}) gerenciado pelo ml-tokens'


# ------------------------------------------------------------------ cliente

class MLClient:
    TENTATIVAS = 4
    TIMEOUT = 60

    def __init__(self, rps=0, log_=None, token=None):
        """token: nome do token no ml-tokens (None = o padrão do ML_TOKEN_NOME; o Férias usa o de cada conta)."""
        self.log = log_ or log  # as ferramentas mandam o log da busca, que vai para o margem.log
        self.token_nome = token
        self.session = requests.Session()
        self._intervalo = 1.0 / rps if rps and rps > 0 else 0
        self._ultima = 0.0
        self._ritmo = threading.Lock()
        self._tok = None
        self._tok_lock = threading.Lock()
        self._uid = None
        self.contagem = {'requisicoes': 0, '429': 0, 'tentativas': 0}

    def _esperar_vez(self):
        if not self._intervalo:
            return
        with self._ritmo:
            espera = self._ultima + self._intervalo - time.monotonic()
            if espera > 0:
                time.sleep(espera)
            self._ultima = time.monotonic()

    def _token(self, novo=False):
        """Token em memória; busca de novo no ml-tokens quando pedido ou perto de vencer."""
        with self._tok_lock:
            t = self._tok
            if novo or not t or t.get('expira_em', 0) - 60 < time.time():
                t = self._tok = ler_token(self.token_nome)
            return t['token']

    def requisitar(self, metodo, caminho, params=None, corpo=None, headers=None, repetir=True, repetir_403=False):
        """Resposta crua (requests.Response), já com o ping em 401 e as novas tentativas. Não levanta erro por status."""
        url = caminho if caminho.startswith('http') else API + caminho
        curta = url.replace(API, '').split('?')[0]
        pingou = False
        tentativa = 0
        while True:
            tentativa += 1
            self._esperar_vez()
            self.contagem['requisicoes'] += 1
            cab = {'Authorization': 'Bearer ' + self._token(), **(headers or {})}
            try:
                r = self.session.request(metodo, url, params=params, json=corpo, headers=cab, timeout=self.TIMEOUT)
            except requests.RequestException as e:
                if repetir and metodo != 'POST' and tentativa < self.TENTATIVAS:
                    self.contagem['tentativas'] += 1
                    self.log.warning(f'Erro de rede em {curta} ({e}): tentando de novo em {2 * tentativa}s')
                    time.sleep(2 * tentativa)
                    continue
                raise MLError('rede', url, e) from None
            if r.status_code == 401 and not pingou:
                self.log.warning(f'401 em {curta}: pedindo ao ml-tokens para conferir o token')
                ping_token(self.token_nome)
                self._token(novo=True)
                pingou = True
                tentativa -= 1
                continue
            if r.status_code == 429:
                self.contagem['429'] += 1
            # o ML às vezes responde 403 ResourceDeprecated numa chamada que funciona logo depois
            passageiro = repetir_403 and r.status_code == 403 and 'ResourceDeprecated' in r.text
            repete = r.status_code == 429 or passageiro or (r.status_code >= 500 and metodo != 'POST')
            if repetir and repete and tentativa < self.TENTATIVAS:
                espera = 5 * tentativa if r.status_code == 429 else 2 * tentativa
                self.contagem['tentativas'] += 1
                self.log.warning(f'{r.status_code} em {curta}: esperando {espera}s (tentativa {tentativa}/{self.TENTATIVAS})')
                time.sleep(espera)
                continue
            return r

    def _json(self, metodo, caminho, params=None, corpo=None, headers=None, repetir_403=False, com_headers=False):
        r = self.requisitar(metodo, caminho, params, corpo, headers, repetir_403=repetir_403)
        if r.status_code >= 400:
            raise MLError(r.status_code, caminho, r.text)
        js = r.json() if r.text.strip() else {}
        return (js, dict(r.headers)) if com_headers else js

    def get(self, caminho, params=None, headers=None, repetir_403=True):
        """repetir_403=False: o 403 "deprecated" volta na hora (quem chama tem outro caminho, como ler um por um)."""
        return self._json('GET', caminho, params, headers=headers, repetir_403=repetir_403)

    def get_or_none(self, caminho, params=None, headers=None):
        try:
            return self.get(caminho, params, headers)
        except MLError as e:
            if e.status == 404:
                return None
            raise

    def get_com_headers(self, caminho, params=None):
        """(json, headers da resposta): o estoque do produto devolve a versão no header x-version."""
        return self._json('GET', caminho, params, com_headers=True)

    def post(self, caminho, corpo, params=None):
        return self._json('POST', caminho, params, corpo)

    def put(self, caminho, corpo, params=None, headers=None):
        return self._json('PUT', caminho, params, corpo, headers)

    def post_uma_vez(self, caminho, corpo):
        """POST sem nova tentativa (emitir NF duas vezes seria pior que falhar). Devolve (status, json ou texto)."""
        r = self.requisitar('POST', caminho, corpo=corpo, repetir=False)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.text

    def get_pdf(self, caminho, params=None):
        """GET que devolve PDF. Retorna (bytes, nome sugerido pelo ML ou None)."""
        r = self.requisitar('GET', caminho, params)
        if r.status_code != 200 or not r.content.startswith(b'%PDF'):
            raise MLError(r.status_code, caminho, r.text)
        disp = r.headers.get('content-disposition', '')
        nome = disp.split('filename=')[-1].strip('"; ') if 'filename=' in disp else None
        return r.content, nome

    def get_varios(self, caminhos, paralelo=8):
        """Vários GETs em paralelo: {chave: caminho} -> {chave: json}. 404 vira None; outro erro levanta MLError."""
        def um(item):
            chave, caminho = item
            return chave, self.get_or_none(caminho)
        with ThreadPoolExecutor(max_workers=paralelo) as ex:
            return dict(ex.map(um, caminhos.items()))

    def envio(self, envio_id):
        return self.get(f'/shipments/{envio_id}', headers={'x-format-new': 'true'})

    @property
    def uid(self):
        """Id do vendedor (dono do token)."""
        if self._uid is None:
            self._uid = self.get('/users/me')['id']
        return self._uid

