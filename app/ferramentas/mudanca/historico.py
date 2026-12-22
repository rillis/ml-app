"""Histórico das mudanças aplicadas: uma rodada por resultado-<chave>.json, com as planilhas de antes e de depois.

- antes: a planilha como o site gerou (mudanca/saidas/mudanca-*.xlsx)
- depois: a planilha editada que foi enviada (data/mudanca/recebida-*.xlsx)
A chave é o id do download; se a mesma planilha foi aplicada mais de uma vez, as rodadas anteriores levam também
o horário em que foram aplicadas (ver guardar_anterior).
"""
import os
import re
from datetime import datetime, timedelta

from app.ferramentas.mudanca import DADOS, SAIDAS, conta_de, ler_json, retrato

RE_CHAVE = re.compile(r'\d+(-\d+)?')
RE_RECEBIDA = re.compile(r'recebida-\d{4}-\d{2}-\d{2}_\d{6}\.xlsx')


def guardar_anterior(id_):
    """Antes de aplicar de novo um plano do mesmo download: o resultado que já existe ganha um nome próprio."""
    arq = DADOS / f'resultado-{id_}.json'
    ant = ler_json(arq)
    if ant:
        os.replace(arq, DADOS / f'resultado-{id_}-{re.sub(r"[^0-9]", "", ant["aplicado"])}.json')


def _recebida_perto(criado):
    """Planilha enviada que gerou o plano, nas rodadas de antes de o plano guardar o nome dela (até 1 min antes)."""
    fim = datetime.fromisoformat(criado) + timedelta(seconds=1)
    achadas = []
    for a in DADOS.glob('recebida-*.xlsx'):
        if RE_RECEBIDA.fullmatch(a.name):
            quando = datetime.strptime(a.stem, 'recebida-%Y-%m-%d_%H%M%S')
            if fim - timedelta(seconds=61) <= quando <= fim:
                achadas.append((quando, a.name))
    return max(achadas)[1] if achadas else None


def planilhas(res):
    """(antes, depois): nomes das planilhas da rodada; None quando o arquivo não existe."""
    antes, depois = res.get('planilha'), res.get('recebida')
    if not antes:  # rodada antiga: o resultado não guardava as planilhas
        plano = ler_json(DADOS / f'plano-{res["id"]}.json') or {}
        antes = plano.get('planilha') or (retrato(res['id']) or {}).get('planilha')
        if plano.get('criado') and plano['criado'] <= res['aplicado']:  # senão o plano já é de outra rodada
            depois = plano.get('recebida') or _recebida_perto(plano['criado'])
    return (antes if antes and (SAIDAS / antes).exists() else None,
            depois if depois and (DADOS / depois).exists() else None)


def listar():
    """Rodadas aplicadas, da mais nova para a mais antiga, sem as mudanças (essas vêm em mudancas)."""
    rodadas = []
    for arq in DADOS.glob('resultado-*.json'):
        res = ler_json(arq)
        if not res:
            continue
        antes, depois = planilhas(res)
        rodadas.append({'chave': arq.stem.removeprefix('resultado-'), 'aplicado': res['aplicado'], 'conta': conta_de(res),
                        'conta_rotulo': res.get('conta_rotulo'), 'contagem': res['contagem'], 'antes': antes, 'depois': depois})
    return sorted(rodadas, key=lambda r: r['aplicado'], reverse=True)


def mudancas(chave):
    """Mudanças de uma rodada, com o antes, o depois e o resultado de cada uma; None se ela não existe."""
    res = ler_json(DADOS / f'resultado-{chave}.json') if RE_CHAVE.fullmatch(chave) else None
    return res and res['mudancas']
