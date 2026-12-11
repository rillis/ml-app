"""Alerta no Discord quando há etiquetas demais esperando.

Conta só o que depende de alguém agir: sem dados fiscais, aguardando NF e prontas para
imprimir (fora as que estão num processamento em andamento). Gerando NF e aguardando
etiqueta dependem do ML e não entram. Só age em dia útil (sem fim de semana e feriado nacional),
dentro da janela ALERTA_INICIO-ALERTA_FIM.

Anti-flood: pinga quando a fila passa de ALERTA_LIMITE; depois só pinga de novo se entrar
venda nova na fila ou após ALERTA_LEMBRETE_MIN sem resolver. Zera quando a fila volta ao limite.
"""
import logging
from datetime import datetime

import holidays

from app.etiquetas import config, discord, estado, processamento, vendas

log = logging.getLogger('alerta')
_FERIADOS = holidays.Brazil()


def na_janela(momento=None):
    momento = momento or estado.agora()
    return (momento.weekday() < 5 and momento.date() not in _FERIADOS
            and config.ALERTA_INICIO <= momento.time() < config.ALERTA_FIM)


def decidir(ids, anterior, momento):
    """Regra do ping. Devolve (pingar?, novo estado). ids: vendas pendentes agora."""
    hoje = momento.date().isoformat()
    if anterior.get('dia') != hoje:
        anterior = {}
    if len(ids) <= config.ALERTA_LIMITE:
        return False, {'dia': hoje, 'ativo': False, 'ids': [], 'ultimo_ping': None}
    if not anterior.get('ativo'):
        motivo = True
    else:
        novos = set(ids) - set(anterior.get('ids') or [])
        ultimo = datetime.fromisoformat(anterior['ultimo_ping'])
        motivo = bool(novos) or (momento - ultimo).total_seconds() >= config.ALERTA_LEMBRETE_MIN * 60
    if motivo:
        return True, {'dia': hoje, 'ativo': True, 'ids': sorted(ids), 'ultimo_ping': momento.isoformat()}
    return False, {**anterior, 'dia': hoje, 'ids': sorted(set(anterior.get('ids') or []) | set(ids))}


def pendentes_do_alerta(lista, em_lote=()):
    """Sem dados fiscais (aguardando NF com anúncio sem dados), aguardando NF e prontas."""
    return [v for v in lista if v['venda'] not in em_lote
            and v['situacao'] in (vendas.NF_PENDENTE, vendas.PRONTA)]


def verificar(ml):
    momento = estado.agora()
    if not config.ALERTA_ATIVO or not na_janela(momento):
        return
    job = processamento.em_andamento()
    em_lote = {v['venda'] for v in job['vendas']} if job else set()
    pendentes = pendentes_do_alerta(vendas.listar(ml), em_lote)
    ids = [str(v['venda']) for v in pendentes]
    pingar, novo = decidir(ids, estado.ler('alerta', {}), momento)
    estado.gravar('alerta', novo)
    log.info('Alerta: %d pendente(s), pingar=%s', len(ids), pingar)
    if pingar:
        sem_fiscal = sum(1 for v in pendentes if v.get('sem_dados_fiscais'))
        prontas = sum(1 for v in pendentes if v['situacao'] == vendas.PRONTA)
        nf = len(pendentes) - sem_fiscal - prontas
        partes = [f'{nf} aguardando NF', f'{prontas} prontas para imprimir']
        if sem_fiscal:
            partes.insert(0, f'{sem_fiscal} sem dados fiscais')
        link = f'\n{config.SITE_URL}' if config.SITE_URL else ''
        discord.enviar(f'**{len(pendentes)} etiquetas pendentes:** {", ".join(partes)}{link}', pingar=True)
