"""Cliente da API do Mercado Livre.

O token vem do ml-tokens. Num 401, pede o ping do ml-tokens e busca o token de novo;
este serviço nunca renova o token.
"""
import logging
import threading
import time

import requests

from app.etiquetas import config

log = logging.getLogger('ml')


class MLError(Exception):
    def __init__(self, status, url, corpo=''):
        super().__init__(f'ML {status} em {url}: {str(corpo)[:300]}')
        self.status = status


class MLClient:
    TENTATIVAS = 3

    def __init__(self):
        self.session = requests.Session()
        self._uid = None
        self._lock = threading.Lock()
        self._tok = None
        self._tok_lock = threading.Lock()

    def _tokens_url(self, caminho):
        if not config.ML_TOKENS_URL or not config.ML_TOKEN_NOME:
            raise MLError(401, 'token', 'ML_TOKENS_URL e ML_TOKEN_NOME não configurados')
        return f'{config.ML_TOKENS_URL}/token/{config.ML_TOKEN_NOME}{caminho}'

    def _token(self, novo=False):
        """Token em memória; busca de novo no ml-tokens quando pedido ou perto de vencer."""
        with self._tok_lock:
            t = self._tok
            if novo or not t or t.get('expira_em', 0) - 60 < time.time():
                url = self._tokens_url('')
                try:
                    r = self.session.get(url, timeout=30)
                except requests.RequestException as err:
                    raise MLError('rede', url, err) from err
                if r.status_code == 503:
                    raise MLError(401, 'token', 'token recusado pelo ML: reautorize no ml-tokens')
                if r.status_code != 200:
                    raise MLError(r.status_code, url, r.text)
                t = self._tok = r.json()
            return t['token']

    def _ping(self):
        url = self._tokens_url('/ping')
        try:
            r = self.session.post(url, timeout=30)
        except requests.RequestException as err:
            raise MLError('rede', url, err) from err
        if r.status_code == 503:
            raise MLError(401, 'token', 'token recusado pelo ML: reautorize no ml-tokens')
        if r.status_code != 200:
            raise MLError(r.status_code, url, r.text)
        self._token(novo=True)

    def _request(self, metodo, path, repetir=True, **kw):
        url = path if path.startswith('http') else config.ML_API_URL + path
        pingou = False
        tentativa = 0
        while True:
            tentativa += 1
            headers = {'Authorization': 'Bearer ' + self._token(), **kw.pop('headers', {})}
            try:
                r = self.session.request(metodo, url, headers=headers, timeout=60, **kw)
            except requests.RequestException as err:
                if not repetir or tentativa >= self.TENTATIVAS:
                    raise MLError('rede', url, err) from err
                time.sleep(tentativa * 2)
                continue
            if r.status_code == 401 and not pingou:
                self._ping()
                pingou = True
                tentativa -= 1
                continue
            if repetir and (r.status_code == 429 or r.status_code >= 500) and tentativa < self.TENTATIVAS:
                time.sleep(tentativa * 2)
                continue
            return r

    def get(self, path, params=None, headers=None):
        r = self._request('GET', path, params=params, headers=headers or {})
        if r.status_code >= 400:
            raise MLError(r.status_code, path, r.text)
        return r.json()

    def get_or_none(self, path, params=None, headers=None):
        try:
            return self.get(path, params=params, headers=headers)
        except MLError as err:
            if err.status == 404:
                return None
            raise

    def get_pdf(self, path, params=None):
        """GET que devolve PDF. Retorna (bytes, nome sugerido pelo ML ou None)."""
        r = self._request('GET', path, params=params, headers={})
        if r.status_code != 200 or not r.content.startswith(b'%PDF'):
            raise MLError(r.status_code, path, r.text)
        disp = r.headers.get('content-disposition', '')
        nome = disp.split('filename=')[-1].strip('"; ') if 'filename=' in disp else None
        return r.content, nome

    def post_uma_vez(self, path, corpo):
        """POST sem nova tentativa (emitir NF duas vezes seria pior que falhar).

        Devolve (status, json ou texto).
        """
        r = self._request('POST', path, repetir=False, json=corpo, headers={})
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.text

    def envio(self, envio_id):
        return self.get(f'/shipments/{envio_id}', headers={'x-format-new': 'true'})

    @property
    def uid(self):
        with self._lock:
            if self._uid is None:
                self._uid = self.get('/users/me')['id']
            return self._uid
