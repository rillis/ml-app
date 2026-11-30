"""Cópia do Mercado Livre no banco ml_vendas: pedidos, anúncios no Full e anúncios que não existem mais.

Não tem tela: a Projeção e o Full leem as tabelas, e o botão Atualizar das duas chama atualizar().
O agendador do worker roda atualizar() todo dia às 23:55, para a foto do estoque Full fechar o dia.

    python -m app.vendas            o mesmo que o botão Atualizar
    python -m app.vendas --carga    refaz os pedidos desde VENDAS_INICIO (sem apagar nada)
    python -m app.vendas --extintos só os anúncios que não existem mais (forçando)
"""
import logging

from app import db
from app.ml import MLClient
from app.vendas import extintos, full, pedidos

log = logging.getLogger('vendas')
EmAndamento = pedidos.EmAndamento


def atualizar(carga=False, forcar_extintos=False):
    """Pedidos, estoque Full e anúncios extintos. Falha no Full ou nos extintos não desfaz a cópia dos pedidos."""
    ml = MLClient()
    with db.conectar('ml_vendas', autocommit=True) as con:
        resultado = pedidos.sincronizar(ml, con, carga)
        vendedor = str(ml.uid)
        try:
            resultado['full'] = full.sincronizar(ml, con, vendedor)
        except Exception as e:
            log.exception('Falha no estoque Full')
            resultado['full'] = {'erro': str(e)}
        try:
            resultado['extintos'] = extintos.sincronizar(ml, con, vendedor, forcar_extintos)
        except Exception as e:
            log.exception('Falha nos anúncios extintos')
            resultado['extintos'] = {'erro': str(e)}
    return resultado


def conferir_extintos():
    """Só os anúncios que não existem mais, na hora."""
    ml = MLClient()
    with db.conectar('ml_vendas', autocommit=True) as con:
        return extintos.sincronizar(ml, con, str(ml.uid), forcar=True)
