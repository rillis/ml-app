"""Worker do ml-app (processo separado do site, no mesmo container).

- Etiquetas: roda os lotes de NF/etiquetas (numa thread), o alerta de pendências no Discord e a limpeza do histórico.
- Agendador: o aviso dos boletos no Discord às 08:00 e o lembrete às 14:00, a cópia das vendas às 23:55
  e a rodada das Férias de hora em hora, no minuto 5 (ela só trabalha quando o prazo do dia ainda não foi gravado).
- Grava um heartbeat a cada volta: o /saude avisa se o worker parar.
"""
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app import config, ferias, vendas
from app.boletos import alerta as boletos
from app.etiquetas import alerta, processamento
from app.etiquetas import config as config_etiquetas
from app.etiquetas.ml import MLClient

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('worker')

POLL = 2
FUSO = ZoneInfo('America/Sao_Paulo')
AGENDA_ESTADO = config.DADOS / 'agendador.json'
# (nome, hora, função). Se o container estava fora na hora, roda ao voltar, até TOLERANCIA depois.
AGENDA = [
    ('boletos', '08:00', lambda: boletos.processar()),
    ('boletos_lembrete', '14:00', lambda: boletos.processar(lembrete=True)),
    # Cópia do ML (pedidos, estoque Full e extintos): a foto do estoque Full fecha o dia
    ('vendas', '23:55', lambda: log.info('Cópia das vendas: %s', vendas.atualizar())),
]
TOLERANCIA = timedelta(hours=2)


def _thread_lote(ml):
    try:
        processamento.rodar(ml)
    except Exception:
        log.exception('Falha no processamento; tenta retomar na próxima volta')
        time.sleep(30)


def _ler_agenda():
    try:
        return json.loads(AGENDA_ESTADO.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return {}


def _gravar_agenda(estado):
    AGENDA_ESTADO.parent.mkdir(parents=True, exist_ok=True)
    tmp = AGENDA_ESTADO.with_suffix('.tmp')
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, AGENDA_ESTADO)


def pendentes(agora, estado, agenda=AGENDA, tolerancia=TOLERANCIA):
    """Tarefas da agenda que já passaram da hora hoje, ainda não rodaram hoje e estão dentro da tolerância."""
    hoje = agora.date().isoformat()
    saida = []
    for nome, hora, funcao in agenda:
        h, m = map(int, hora.split(':'))
        marcada = agora.replace(hour=h, minute=m, second=0, microsecond=0)
        if marcada <= agora <= marcada + tolerancia and estado.get(nome) != hoje:
            saida.append((nome, funcao))
    return saida


def rodar_agenda():
    agora = datetime.now(FUSO)
    estado = _ler_agenda()
    for nome, funcao in pendentes(agora, estado):
        estado[nome] = agora.date().isoformat()  # marca antes: uma falha não vira repetição a cada 2 s
        _gravar_agenda(estado)
        log.info('Agenda: %s', nome)
        try:
            funcao()
        except Exception:
            log.exception('Falha na tarefa agendada %s', nome)


def _ferias(conta):
    try:
        r = ferias.rodar(conta)
    except Exception:
        log.exception('Falha na rodada das Férias (%s)', conta)
        return
    log.info('Férias (%s): %s', conta, r)


def _ferias_todas():
    """Uma thread por conta com férias em andamento: as contas rodam em paralelo, cada uma com o seu token."""
    try:
        lista = ferias.contas_em_andamento()
    except Exception:
        log.exception('Falha ao ler as contas com férias')
        return
    for conta in lista:
        threading.Thread(target=_ferias, args=(conta,), daemon=True, name=f'ferias-{conta}').start()


def rodar_ferias_da_hora(agora=None):
    """Uma rodada por hora, a partir do minuto 5, numa thread (a rodada pode levar minutos)."""
    agora = agora or datetime.now(FUSO)
    if agora.minute < 5:
        return False
    estado = _ler_agenda()
    hora = agora.strftime('%Y-%m-%d %H')
    if estado.get('ferias') == hora:
        return False
    estado['ferias'] = hora
    _gravar_agenda(estado)
    threading.Thread(target=_ferias_todas, daemon=True, name='ferias').start()
    return True


def main():
    ml = MLClient()
    lote = None
    prox_alerta = 0.0
    prox_limpeza = 0.0
    log.info('Worker iniciado (agendador %s)', 'ligado' if config.AGENDADOR_ATIVO else 'desligado')
    while True:
        Path(config.HEARTBEAT).touch()
        agora = time.time()

        if (lote is None or not lote.is_alive()) and processamento.em_andamento():
            lote = threading.Thread(target=_thread_lote, args=(ml,), daemon=True, name='lote')
            lote.start()

        if agora >= prox_alerta:
            prox_alerta = agora + config_etiquetas.ALERTA_INTERVALO_MIN * 60
            try:
                alerta.verificar(ml)
            except Exception:
                log.exception('Falha no alerta das etiquetas')

        if agora >= prox_limpeza:
            prox_limpeza = agora + 3600
            processamento.limpar_historico()

        if config.AGENDADOR_ATIVO:
            rodar_agenda()
            rodar_ferias_da_hora()

        time.sleep(POLL)


if __name__ == '__main__':
    main()
