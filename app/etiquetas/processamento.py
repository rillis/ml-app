"""Processamento de um lote de vendas: emite as NF-e, espera liberar as etiquetas e gera os PDFs.

Um lote por vez. O estado fica em data/estado/job.json, atualizado a cada passo, para o
site mostrar o progresso e para o worker continuar de onde parou se o container reiniciar.

Etapas de cada venda: fila -> conferindo -> emitindo -> autorizando -> aguardando_etiqueta -> pronta
(ou erro). Etapas do lote: fila -> processando -> gerando -> concluido (ou cancelado, antes de gerar).
"""
import logging
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from app.etiquetas import config, discord, estado, mensagem, pdfs
from app import ml as ml_padrao
from app.etiquetas.ml import MLClient, MLError

log = logging.getLogger('processamento')

ATIVOS = ('fila', 'processando', 'gerando')
CANCELAVEIS = ('fila', 'processando')  # depois disso os PDFs já estão sendo gerados
LIBERADA = ('ready_to_print', 'printed')
ESPERANDO = ('emitindo', 'autorizando', 'aguardando_etiqueta')


class LoteEmAndamento(Exception):
    pass


def job_atual():
    return estado.ler('job')


def em_andamento():
    job = job_atual()
    return job if job and job.get('status') in ATIVOS else None


def criar(vendas, conta='', conta_rotulo=''):
    """Cria o lote (chamado pelo site). vendas: itens de vendas.listar(); conta: token do ml-tokens."""
    with estado.trava('job'):
        if em_andamento():
            raise LoteEmAndamento('Já existe um processamento em andamento.')
        job = {
            'id': estado.carimbo() + estado.agora().strftime('%S'),
            'conta': conta or ml_padrao.token_padrao(),
            'conta_rotulo': conta_rotulo or conta or ml_padrao.token_padrao(),
            'status': 'fila',
            'criado_em': estado.agora().isoformat(),
            'aviso_demora': False,
            'visto': False,
            'vendas': [
                {**{k: v[k] for k in ('venda', 'pedidos', 'envio_id', 'comprador', 'apelido', 'itens', 'total')},
                 'etapa': 'fila', 'invoice_id': None, 'nf': None, 'erro': None}
                for v in vendas
            ],
        }
        estado.gravar('job', job)
        return job


def marcar_visto():
    with estado.trava('job'):
        job = job_atual()
        if job and job.get('status') == 'concluido':
            job['visto'] = True
            estado.gravar('job', job)


def _salvar(job):
    with estado.trava('job'):
        estado.gravar('job', job)


def _nota_existente(ml, v):
    for oid in v['pedidos']:
        nota = ml.get_or_none(f'/users/{ml.uid}/invoices/orders/{oid}')
        if nota and nota.get('status') not in ('canceled', 'rejected', 'error', 'denied'):
            return nota
    return None


def _emitir(ml, v):
    status, resp = ml.post_uma_vez(f'/users/{ml.uid}/invoices/orders', {'orders': v['pedidos']})
    if status < 400 and isinstance(resp, dict) and resp.get('id'):
        return resp['id'], None
    msg = resp.get('message') if isinstance(resp, dict) else str(resp)[:200]
    codigo = resp.get('error_code') if isinstance(resp, dict) else None
    if codigo:
        det = ml.get_or_none(f'/users/invoices/errors/MLB/{codigo}') or {}
        msg = det.get('display_message') or msg
    return None, f'Falha ao emitir a NF ({status}): {msg}'


def emitir_avulso(ml, vendas):
    """Só pede a NF das vendas, sem lote nem etiqueta (botão Emitir). Uma de cada vez por trava,
    para duas abas não emitirem a mesma nota. Devolve o resultado de cada venda."""
    def uma(v):
        r = {'venda': v['venda'], 'comprador': v['comprador'], 'ok': True, 'erro': None}
        try:
            if not _nota_existente(ml, v):
                _, r['erro'] = _emitir(ml, v)
        except MLError as err:
            r['erro'] = str(err)
        r['ok'] = not r['erro']
        if r['ok']:
            log.info('Venda %s: NF pedida (sem lote)', v['venda'])
        return r

    with estado.trava('emitir'), ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(uma, vendas))


def _conferir(ml, job, v):
    """Primeira passada: decide se a venda já está pronta, se precisa emitir ou se tem problema."""
    v['etapa'] = 'conferindo'
    _salvar(job)
    e = ml.envio(v['envio_id'])
    sub = e.get('substatus')
    nota = _nota_existente(ml, v)
    if nota:
        v['invoice_id'] = nota['id']
        v['nf'] = nota.get('invoice_number') or None
    if e.get('status') == 'ready_to_ship' and sub in LIBERADA:
        v['etapa'] = 'pronta'
        return
    if e.get('status') == 'pending' and sub in ('buffered', 'manufacturing'):
        dia = ((e.get('lead_time') or {}).get('buffering') or {}).get('date')
        v['etapa'] = 'erro'
        v['erro'] = 'O ML ainda não liberou a etiqueta' + (
            f' (libera em {dia[8:10]}/{dia[5:7]}).' if dia else ' (produto em fabricação).')
        return
    if e.get('status') != 'ready_to_ship' or sub != 'invoice_pending':
        v['etapa'] = 'erro'
        v['erro'] = f"Envio em {e.get('status')}/{sub}: não dá para imprimir agora."
        return
    if not v['invoice_id']:
        v['etapa'] = 'emitindo'
        _salvar(job)
        inv_id, erro = _emitir(ml, v)
        if erro:
            v['etapa'] = 'erro'
            v['erro'] = erro
            return
        v['invoice_id'] = inv_id
    v['etapa'] = 'autorizando'


def _acompanhar(ml, v):
    nota = ml.get(f'/users/{ml.uid}/invoices/{v["invoice_id"]}')
    st = nota.get('status')
    if st == 'pending_authorization':
        v['etapa'] = 'autorizando'
        return
    if st != 'authorized':
        erros = '; '.join(x.get('description') or '' for x in nota.get('errors') or [] if x)
        v['etapa'] = 'erro'
        v['erro'] = f'NF {st}' + (f': {erros}' if erros else '') + '. Confira no painel do ML.'
        return
    v['nf'] = nota.get('invoice_number')
    e = ml.envio(v['envio_id'])
    v['etapa'] = 'pronta' if e.get('substatus') in LIBERADA else 'aguardando_etiqueta'


def _avisar_demora(job):
    faltam = [v for v in job['vendas'] if v['etapa'] in ESPERANDO]
    linhas = '\n'.join(f"- {v['comprador']} (venda {v['venda']}): {v['etapa'].replace('_', ' ')}" for v in faltam)
    discord.enviar(
        f'**Processamento esperando há mais de {config.AVISO_DEMORA_MIN} min** ({len(faltam)} venda(s))',
        titulo='Etiquetas ainda não liberadas', descricao=linhas, pingar=True)
    job['aviso_demora'] = True


def _nova_pasta():
    ts = estado.carimbo()
    pasta = config.OUTPUT_DIR / ts
    if pasta.exists():  # dois lotes no mesmo minuto
        ts = ts + estado.agora().strftime('%S')
        pasta = config.OUTPUT_DIR / ts
    pasta.mkdir(parents=True)
    return ts, pasta


def cancelar():
    """Pede ao worker para cancelar o lote (chamado pelo site). As NF já emitidas continuam valendo:
    só não saem os PDFs. O pedido fica num arquivo à parte porque o worker regrava o job.json."""
    with estado.trava('job'):
        job = job_atual()
        if not job or job.get('status') not in CANCELAVEIS:
            raise LoteEmAndamento('Não dá mais para cancelar: os PDFs já estão sendo gerados.')
        estado.gravar('cancelar', {'job': job['id']})


def _pediu_cancelar(job):
    return (estado.ler('cancelar') or {}).get('job') == job['id']


def _esperar(job):
    """Espera até a próxima consulta, saindo antes se pedirem para cancelar."""
    fim = time.monotonic() + config.INTERVALO_CONSULTA
    while time.monotonic() < fim and not _pediu_cancelar(job):
        time.sleep(min(1, max(0, fim - time.monotonic())))


def _encerrar_cancelado(job):
    """Fecha o lote como cancelado e deixa a marca no histórico (sem PDFs)."""
    ts, pasta = _nova_pasta()
    resultado = {'cancelado': True, 'pasta': ts, 'danfe': None, 'etiquetas': None, 'mensagem': None,
                 'avisos': [], 'estoque': None, 'erros': []}
    estado.gravar_json(pasta / 'resultado.json', {
        'id': ts, 'criado_em': estado.agora().isoformat(), 'conta': job.get('conta'), **resultado,
        'vendas': [{k: v.get(k) for k in ('venda', 'pedidos', 'comprador', 'nf', 'itens', 'total', 'etapa')}
                   for v in job['vendas']],
    })
    job['resultado'] = resultado
    job['status'] = 'cancelado'
    job['concluido_em'] = estado.agora().isoformat()
    _salvar(job)
    estado.apagar('cancelar')
    log.info('Lote %s cancelado', job['id'])


def _gerar_saida(ml, job):
    prontas = [v for v in job['vendas'] if v['etapa'] == 'pronta']
    resultado = {'cancelado': False, 'pasta': None, 'danfe': None, 'etiquetas': None, 'mensagem': None, 'avisos': [], 'estoque': None,
                 'erros': [{'venda': v['venda'], 'comprador': v['comprador'], 'erro': v['erro']}
                           for v in job['vendas'] if v['etapa'] == 'erro']}
    if not prontas:
        return resultado

    ts, pasta = _nova_pasta()

    for v in prontas:  # vendas que já vieram prontas: busca a nota para o DANFE
        if not v['invoice_id']:
            nota = _nota_existente(ml, v)
            if nota:
                v['invoice_id'], v['nf'] = nota['id'], nota.get('invoice_number')
            else:
                resultado['avisos'].append(f"{v['comprador']}: nota não encontrada, DANFE fora do PDF.")
    com_nota = [v['invoice_id'] for v in prontas if v['invoice_id']]
    if com_nota:
        resultado['danfe'] = f'{ts}_Danfe.pdf'
        pdfs.gerar_danfes(ml, com_nota, pasta / resultado['danfe'])
    resultado['etiquetas'], _ = pdfs.gerar_etiquetas(ml, [v['envio_id'] for v in prontas], pasta)

    texto, avisos, vendidos = mensagem.gerar(prontas)
    resultado.update(pasta=ts, mensagem=texto, estoque=mensagem.estoque_para(vendidos))
    resultado['avisos'] += avisos
    estado.gravar_json(pasta / 'resultado.json', {
        'id': ts, 'criado_em': estado.agora().isoformat(), 'conta': job.get('conta'), **resultado,
        'vendas': [{k: v[k] for k in ('venda', 'pedidos', 'comprador', 'nf', 'itens', 'total')} for v in prontas],
    })
    return resultado


def _conferir_seguro(ml, job, v):
    try:
        _conferir(ml, job, v)
    except MLError as err:
        v['etapa'] = 'erro'
        v['erro'] = str(err)
    _salvar(job)


def retentar(venda):
    """Pede ao worker para tentar de novo uma venda que deu erro no lote em andamento (chamado pelo site).
    O pedido fica num arquivo à parte porque o worker regrava o job.json a cada passo."""
    with estado.trava('job'):
        job = job_atual()
        if not job or job.get('status') not in ('fila', 'processando'):
            raise LoteEmAndamento('O processamento já terminou.')
        v = next((x for x in job['vendas'] if str(x['venda']) == str(venda)), None)
        if not v or v['etapa'] != 'erro':
            raise ValueError('Essa venda não está com erro neste processamento.')
        pedido = estado.ler('retentar') or {}
        vendas = set(pedido.get('vendas') or []) if pedido.get('job') == job['id'] else set()
        vendas.add(str(v['venda']))
        estado.gravar('retentar', {'job': job['id'], 'vendas': sorted(vendas)})


def _retentativas(job):
    """Aplica os pedidos de nova tentativa: as vendas voltam para a fila, sem a nota recusada."""
    with estado.trava('job'):
        pedido = estado.ler('retentar') or {}
        estado.apagar('retentar')
    if pedido.get('job') != job['id']:
        return []
    pedidas = set(pedido.get('vendas') or [])
    voltam = [v for v in job['vendas'] if str(v['venda']) in pedidas and v['etapa'] == 'erro']
    for v in voltam:
        log.info('Venda %s: nova tentativa', v['venda'])
        v.update(etapa='fila', erro=None, invoice_id=None, nf=None)
    if voltam:
        _salvar(job)
    return voltam


def _fechar(job):
    """Passa o lote para 'gerando', a menos que tenha chegado um pedido de nova tentativa."""
    with estado.trava('job'):
        pedido = estado.ler('retentar') or {}
        if (pedido.get('job') == job['id'] and pedido.get('vendas')) or _pediu_cancelar(job):
            return False
        job['status'] = 'gerando'
        estado.gravar('job', job)
        return True


def rodar(ml):
    """Executa (ou retoma) o lote atual até o fim. Chamado pelo worker numa thread."""
    job = em_andamento()
    if not job:
        return
    if job.get('conta') and job['conta'] != (ml.token_nome or ml_padrao.token_padrao()):
        ml = MLClient(token=job['conta'])  # lote de outra conta do ml-tokens
    log.info('Processando lote %s (%d venda(s), conta %s)', job['id'], len(job['vendas']), job.get('conta') or '-')
    job['status'] = 'processando'
    job.setdefault('iniciado_em', estado.agora().isoformat())
    _salvar(job)

    for v in job['vendas']:
        if _pediu_cancelar(job):
            return _encerrar_cancelado(job)
        if v['etapa'] in ('fila', 'conferindo', 'emitindo'):
            _conferir_seguro(ml, job, v)

    inicio = datetime.fromisoformat(job['iniciado_em'])
    while True:
        if _pediu_cancelar(job):
            return _encerrar_cancelado(job)
        for v in _retentativas(job):
            _conferir_seguro(ml, job, v)
        if not any(v['etapa'] in ESPERANDO for v in job['vendas']):
            if _fechar(job):
                break
            continue
        _esperar(job)
        if _pediu_cancelar(job):
            continue
        for v in job['vendas']:
            if v['etapa'] in ESPERANDO:
                try:
                    _acompanhar(ml, v)
                except MLError as err:  # falha passageira: tenta de novo na próxima volta
                    log.warning('Venda %s: %s', v['venda'], err)
        if not job['aviso_demora'] and (estado.agora() - inicio).total_seconds() > config.AVISO_DEMORA_MIN * 60:
            _avisar_demora(job)
        _salvar(job)

    try:
        job['resultado'] = _gerar_saida(ml, job)
    except Exception as err:
        log.exception('Falha ao gerar os PDFs')
        job['resultado'] = {'erros': [{'venda': None, 'comprador': None, 'erro': f'Falha ao gerar os PDFs: {err}'}]}
    job['status'] = 'concluido'
    job['concluido_em'] = estado.agora().isoformat()
    _salvar(job)
    log.info('Lote %s concluído', job['id'])


def marcar_baixa(pasta, chave, feito):
    """Anota no resultado do lote que um item do estoque de devoluções já foi baixado
    (a baixa em si é feita pelo módulo Estoque do ml-app). Devolve a lista atualizada."""
    caminho = config.OUTPUT_DIR / pasta / 'resultado.json'
    with estado.trava('baixas'):
        r = estado.ler_json(caminho)
        if r is None:
            return None
        baixas = [b for b in r.get('baixas') or [] if b != chave]
        if feito:
            baixas.append(chave)
        r['baixas'] = baixas
        estado.gravar_json(caminho, r)
    return baixas


def baixas_de(pasta):
    r = estado.ler_json(config.OUTPUT_DIR / pasta / 'resultado.json') or {}
    return r.get('baixas') or []


def historico(conta=None):
    """Lotes do histórico, do mais novo ao mais antigo. Com conta, só os dela (os antigos, sem conta,
    são da conta padrão)."""
    padrao = ml_padrao.token_padrao()
    itens = []
    if config.OUTPUT_DIR.exists():
        for pasta in sorted(config.OUTPUT_DIR.iterdir(), reverse=True):
            r = estado.ler_json(pasta / 'resultado.json')
            if r and (conta is None or (r.get('conta') or padrao) == conta):
                itens.append(r)
    return itens


def limpar_historico():
    limite = time.time() - config.HISTORICO_DIAS * 86400
    if not config.OUTPUT_DIR.exists():
        return
    for pasta in config.OUTPUT_DIR.iterdir():
        if pasta.is_dir() and pasta.stat().st_mtime < limite:
            shutil.rmtree(pasta, ignore_errors=True)
            log.info('Histórico apagado: %s', pasta.name)
