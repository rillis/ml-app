"""Acesso ao ML das ferramentas (margem, clonar e mudança): o cliente único do ml-app (app/ml.py)
com o limite de requisições do ML_MAX_RPS, mais as funções comuns às ferramentas.

- O token vem do ml-tokens (ML_TOKENS_URL + ML_TOKEN_NOME no .env): este projeto nunca renova token.
  Num 401, pede o ping do ml-tokens e busca o token de novo.
- Faz no máximo ML_MAX_RPS requisições por segundo e espera quando o ML responde 429.
"""
import fcntl
import json
import logging
import os
from pathlib import Path

from app import ml as _ml
from app.ml import MLError  # noqa: F401 (as ferramentas usam ml.MLError)

# Pasta de dados das ferramentas: data/, margem/, mudanca/saidas/, tabelas/ e config.json
BASE = Path(os.environ.get('FERRAMENTAS_DADOS') or Path(__file__).resolve().parents[3] / 'data' / 'ferramentas')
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
MAX_RPS = float(ENV.get('ML_MAX_RPS') or '2')

log = logging.getLogger('margem.ml')  # filho do log da coleta: os avisos vão para o margem.log


def read_tokens(nome=None):
    """{'token', 'user_id', 'expira_em'} do ml-tokens. nome=None: o token padrão (ML_TOKEN_NOME)."""
    return _ml.ler_token(nome)


ping_token = _ml.ping_token
estado_token = _ml.estado_token
token_padrao = _ml.token_padrao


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


def multiget(c, ids, campos):
    """/items?ids= em um lote (até LOTE anúncios), no formato [{'code', 'body'}] do multiget.
    O ML responde 403 "deprecated" nessa chamada de vez em quando (às vezes várias seguidas):
    aí lê um por um no /items/{id}, que não tem esse problema. Um 404 vira {'code': 404}."""
    try:
        return c.get('/items', {'ids': ','.join(ids), 'attributes': campos}, repetir_403=False)
    except MLError as e:
        if e.status != 403:
            raise
    log.info(f'Lote de {len(ids)} anúncios recusado pelo ML (403): lendo um por um')
    out = []
    for i in ids:
        try:
            out.append({'code': 200, 'body': c.get(f'/items/{i}', {'attributes': campos})})
        except MLError as e:
            if e.status != 404:
                raise
            out.append({'code': 404, 'body': {'id': i}})
    return out


def sku_de(body):
    """SKU do anúncio: atributo SELLER_SKU ou, nos anúncios antigos, o seller_custom_field."""
    for a in body.get('attributes') or []:
        if a.get('id') == 'SELLER_SKU' and a.get('value_name'):
            return a['value_name']
    return body.get('seller_custom_field') or ''


def excluido(body):
    """Anúncio excluído pelo vendedor: o ML ainda devolve na busca e no /items, como inativo com sub_status deleted."""
    return 'deleted' in (body.get('sub_status') or [])


def titulo_de(body):
    """Nome sem a variação (family_name); se o anúncio não tiver, o título completo."""
    return (body.get('family_name') or body.get('title') or '').strip()


class MLClient(_ml.MLClient):
    """Cliente único do ml-app (app/ml.py) com o limite de requisições por segundo das ferramentas (ML_MAX_RPS)."""

    def __init__(self, max_rps=MAX_RPS, token=None):
        """token: nome do token no ml-tokens (None = o padrão; a Mudança usa o da conta escolhida)."""
        super().__init__(rps=max_rps, log_=log, token=token)
