"""Férias sem pausar anúncios: prazo de disponibilidade com contagem regressiva (aba /ferias/ e rodada de hora em hora).
Cada conta do ML (token do ml-tokens) tem as suas férias.

    python -m app.ferias [--conta=NOME] [--forcar] [--so=MLB1,MLB2] [--hoje=AAAA-MM-DD] [--sem-discord]

--conta   só esta conta (nome do token no ml-tokens); sem ela, todas as contas com férias em andamento
--so      limita aos anúncios informados (teste, pede --conta): não grava rodada, não muda o status das férias e não avisa no Discord
--hoje    finge outra data (teste da contagem)
--forcar  roda mesmo que a rodada do dia já tenha dado certo ou passado do limite de tentativas
"""
from app import db
from app.ferias import rodada
from app.ml import MLClient


def contas_em_andamento():
    with db.conectar('ml_vendas') as con:
        return rodada.contas_em_andamento(con)


def rodar(conta, **opcoes):
    """Rodada de uma conta, com o token dela."""
    with db.conectar('ml_vendas', autocommit=True) as con:
        return rodada.rodar(MLClient(token=conta), con, conta, **opcoes)
