"""Contas do Férias: cada token do ml-tokens é uma conta, com férias independentes (coluna ferias.conta).

O mesmo vendedor com dois tokens (ex.: um app com webhook e outro para o resto) aparece uma vez só, pelo token
padrão do ml-app (ML_TOKEN_NOME) ou, sem ele, pelo que não é do app "main".
"""
import logging
import threading
import time

from app import ml

CACHE_S = 30
log = logging.getLogger('ferias')
_cache = {'ate': 0.0, 'lista': None, 'aviso': None}
_trava = threading.Lock()


def _do_ml_tokens():
    """([{'conta', 'rotulo', 'invalido'}], aviso). Sem o ml-tokens, só a conta padrão e o aviso."""
    padrao = ml.token_padrao()
    try:
        tokens = ml.listar_tokens()
    except RuntimeError as e:
        log.warning('Lista de contas do ml-tokens: %s', e)
        return ([{'conta': padrao, 'rotulo': padrao, 'invalido': False}] if padrao else []), f'Contas do ml-tokens: {e}'
    tokens = sorted(tokens, key=lambda t: (t.get('nome') != padrao, t.get('app') == 'main', str(t.get('nome'))))
    lista, vendedores = [], set()
    for t in tokens:
        vendedor = t.get('user_id') or t.get('nome')
        if not t.get('nome') or vendedor in vendedores:
            continue
        vendedores.add(vendedor)
        invalido = bool(t.get('invalido')) and (t.get('vence_em_s') or 0) <= 0
        lista.append({'conta': t['nome'], 'rotulo': t.get('nickname') or t['nome'], 'invalido': invalido})
    return lista, None


def listar():
    """([{'conta', 'rotulo', 'invalido'}], aviso ou None), com cache curto (a tela consulta a cada poucos segundos)."""
    with _trava:
        if _cache['lista'] is None or time.monotonic() > _cache['ate']:
            _cache['lista'], _cache['aviso'] = _do_ml_tokens()
            _cache['ate'] = time.monotonic() + CACHE_S
        return [dict(c) for c in _cache['lista']], _cache['aviso']


def rotulo(conta):
    """Nome da conta para a tela e o Discord (apelido no ML; sem ele, o nome do token)."""
    return next((c['rotulo'] for c in listar()[0] if c['conta'] == conta), conta)
