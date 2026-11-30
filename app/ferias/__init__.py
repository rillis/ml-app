"""Férias sem pausar anúncios: prazo de disponibilidade com contagem regressiva (aba /ferias/ e rodada de hora em hora).

    python -m app.ferias [--forcar] [--so=MLB1,MLB2] [--hoje=AAAA-MM-DD] [--sem-discord]

--so      limita aos anúncios informados (teste): não grava rodada, não muda o status das férias e não avisa no Discord
--hoje    finge outra data (teste da contagem)
--forcar  roda mesmo que a rodada do dia já tenha dado certo ou passado do limite de tentativas
"""
from app import db
from app.ferias import rodada
from app.ml import MLClient


def rodar(**opcoes):
    with db.conectar('ml_vendas', autocommit=True) as con:
        return rodada.rodar(MLClient(), con, **opcoes)
