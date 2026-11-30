"""Férias: prazo de disponibilidade (MANUFACTURING_TIME) com contagem regressiva nos anúncios ativos.

No dia de início o prazo é `dias`; a cada dia cai 1; no dia inicio + dias (a volta) o prazo sai e as férias terminam.
O prazo vale para o user product: um PUT por produto muda todos os anúncios ligados a ele.
Full e Flex não aceitam prazo: nesses produtos o estoque local (depósito do vendedor) vai a 0 e só o Full vende.
Na volta, depois de tirar o prazo, todos os produtos recebem o estoque da volta da conta (ferias_contas) no estoque
local. Anúncios pausados ficam de fora (só entram os que as férias já tinham mexido).
Cada conta do ML (token do ml-tokens, coluna ferias.conta) tem as suas férias e a sua rodada, com trava própria
no MySQL (ml_ferias:<conta>). Roda de hora em hora pelo agendador do worker (só trabalha quando o prazo do dia
ainda não foi gravado) e pelos botões da aba, em segundo plano.
"""
import json
import logging
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app import config, db, discord
from app.ferias import contas
from app.ml import MLError

FUSO = ZoneInfo('America/Sao_Paulo')
MAX_DIAS = 60            # máximo do ML
TENTATIVAS_DIA = 4       # rodadas automáticas por dia (a 1ª e até 3 novas tentativas se houver falha)
CAMPOS = 'id,title,status,shipping,user_product_id,sale_terms'
log = logging.getLogger('ferias')


class Interrompida(Exception):
    """Férias alteradas ou encerradas pela tela no meio de uma rodada: ela para e a próxima recomeça."""


def agora():
    return datetime.now(FUSO).replace(tzinfo=None, microsecond=0)


def hoje():
    return datetime.now(FUSO).date()


def atual(con, conta):
    """Férias em andamento da conta (agendada, ativa ou encerrando); só existe uma por vez em cada conta."""
    return db.um(con, "SELECT * FROM ferias WHERE conta = %s AND status IN ('agendada', 'ativa', 'encerrando') "
                      'ORDER BY id DESC LIMIT 1', [conta])


def contas_em_andamento(con):
    """Contas com férias agendadas, ativas ou encerrando (as que a rodada da hora precisa olhar)."""
    return [l['conta'] for l in db.consultar(
        con, "SELECT DISTINCT conta FROM ferias WHERE status IN ('agendada', 'ativa', 'encerrando') ORDER BY conta")]


def alvo(f, dia):
    """Prazo do dia: None = ainda não começou; 0 = tirar o prazo."""
    if f['status'] == 'encerrando':
        return 0
    if dia < f['inicio']:
        return None
    return max(0, int(f['dias']) - (dia - f['inicio']).days)


def prazo_item(item):
    for s in item.get('sale_terms') or []:
        if s.get('id') == 'MANUFACTURING_TIME':
            n = (s.get('value_struct') or {}).get('number')
            if n is None:
                m = re.search(r'\d+', str(s.get('value_name') or ''))
                n = m.group(0) if m else None
            return None if n is None else int(n)
    return None


def gravar_prazo(ml, anuncio, prazo):
    """Grava o prazo no anúncio (None = tirar). Devolve None se deu certo, ou a mensagem de erro.
    Token recusado de vez (o ping do ml-tokens falha) levanta MLError e para a rodada inteira."""
    termo = ({'id': 'MANUFACTURING_TIME', 'value_id': None, 'value_name': None} if prazo is None
             else {'id': 'MANUFACTURING_TIME', 'value_name': f'{prazo} dias'})  # no MLB a unidade é "dias", sem acento
    try:
        r = ml.requisitar('PUT', f'/items/{anuncio}', corpo={'sale_terms': [termo]})
    except MLError as e:
        if e.status == 'rede':
            return f'Sem resposta do ML: {e.body}'
        raise
    if r.status_code == 200:
        # Confere no próprio retorno do PUT se o prazo ficou como pedido
        try:
            ficou = prazo_item(r.json() or {})
        except ValueError:
            ficou = None
        return None if ficou == prazo else 'O ML aceitou, mas o prazo ficou ' + ('vazio' if ficou is None else f'{ficou} dias')
    return erro_http(r)


def erro_http(r):
    try:
        js = r.json() or {}
    except ValueError:
        js = {}
    causas = '; '.join(c['message'] for c in js.get('cause') or [] if isinstance(c, dict) and c.get('message'))
    return (f'HTTP {r.status_code}: ' + (js.get('message') or r.text[:200]) + (f' ({causas})' if causas else ''))[:500]


def gravar_estoque(ml, up, quantidade):
    """Põe `quantidade` no estoque local (depósito do vendedor) do user product, sem mexer no Full.
    Devolve (estoque local de antes, None) se deu certo, ou (antes, mensagem de erro).
    Token recusado de vez levanta MLError e para a rodada inteira."""
    if up.startswith('MLB'):
        return None, 'Anúncio sem user product (modelo antigo): ajuste o estoque no painel'
    antes = None
    for _ in range(2):  # 409 = o estoque mudou entre a leitura e a gravação (venda): lê de novo e tenta mais uma vez
        try:
            js, cab = ml.get_com_headers(f'/user-products/{up}/stock')
        except MLError as e:
            if e.url == 'ml-tokens':
                raise
            return antes, f'Estoque: {e}'[:500]
        versao = next((v for k, v in cab.items() if k.lower() == 'x-version'), None)
        dep = [l for l in js.get('locations') or [] if l.get('type') == 'seller_warehouse']
        if len(dep) != 1:
            return antes, f'O produto tem {len(dep)} depósitos locais: ajuste o estoque no painel'
        antes = int(dep[0].get('quantity') or 0)
        if antes == quantidade:
            return antes, None
        local = {'store_id': dep[0].get('store_id'), 'network_node_id': dep[0].get('network_node_id'), 'quantity': quantidade}
        try:
            r = ml.requisitar('PUT', f'/user-products/{up}/stock/type/seller_warehouse', corpo={'locations': [local]},
                              headers={'x-version': str(versao)} if versao is not None else None)
        except MLError as e:
            if e.status == 'rede':
                return antes, f'Sem resposta do ML: {e.body}'
            raise
        if r.status_code < 300:
            return antes, None
        if r.status_code != 409:
            return antes, erro_http(r)
    return antes, 'O estoque mudou durante a gravação (venda?): tento de novo na próxima rodada'


def produtos_ml(ml, vendedor, so=None):
    """Anúncios ativos, agrupados por user product. zerar = tem anúncio Full ou Flex (não aceita prazo)."""
    if so:
        ids = list(so)
    else:
        ids = []
        params = {'search_type': 'scan', 'limit': 100, 'status': 'active'}  # pausados não vendem: ficam de fora
        while True:
            r = ml.get(f'/users/{vendedor}/items/search', params)
            ids += r.get('results') or []
            params['scroll_id'] = r.get('scroll_id')
            if not r.get('results') or not params['scroll_id']:
                break
        if not ids:
            raise RuntimeError('A busca de anúncios do ML voltou vazia')
    ids = list(dict.fromkeys(ids))
    itens = ml.get_varios({i: f'/items/{i}?attributes={CAMPOS}' for i in ids})
    produtos = {}
    for it in itens.values():
        if not it or not it.get('id'):
            continue
        p = produtos.setdefault(it.get('user_product_id') or it['id'], {'anuncios': [], 'titulo': None, 'prazo': None,
                                                                        'zerar': False})
        p['anuncios'].append(it['id'])
        if p['titulo'] is None:
            p['titulo'] = str(it.get('title') or '')[:255]
        if p['prazo'] is None:
            p['prazo'] = prazo_item(it)
        # Full e Flex não aceitam prazo: o produto inteiro fica sem prazo e com o estoque local em 0
        envio = it.get('shipping') or {}
        p['zerar'] = p['zerar'] or envio.get('logistic_type') == 'fulfillment' or 'self_service_in' in (envio.get('tags') or [])
    return produtos


def avisar(f, dia, alvo_, r, erro):
    webhook = config.FERIAS_DISCORD_WEBHOOK
    if not webhook:
        return
    mencao = config.FERIAS_DISCORD_MENCAO
    nome = f"🏖️ Férias · {contas.rotulo(f['conta'])}"
    agir = erro is not None or r.get('falhas', 0) > 0
    volta = f['inicio'] + timedelta(days=int(f['dias']))
    curta = lambda d: d.strftime('%d/%m')  # noqa: E731
    if erro is not None:
        titulo, texto = f'{nome}: a rodada falhou', erro
    elif alvo_ == 0:
        titulo = f'{nome}: a volta ficou incompleta' if r['falhas'] else f'{nome}: férias encerradas'
        texto = (f"Prazo tirado de {r['atualizados']} produto(s) · estoque local {r.get('estoque_volta')} em "
                 f"{r['repostos']} produto(s) · falhas: {r['falhas']}")
        texto += (f'\nTento de novo na próxima hora (até {TENTATIVAS_DIA} rodadas por dia).' if r['falhas']
                  else '\nOs anúncios voltaram ao normal.')
    else:
        titulo = f"{nome}: prazo de hoje {alvo_} {'dia' if alvo_ == 1 else 'dias'}"
        texto = (f'Volta em {curta(volta)} (o prazo sai nesse dia).\n'
                 f"Atualizados: {r['atualizados']} · já estavam certos: {r['iguais']} · Full/Flex com estoque local 0: "
                 f"{r['zerados']} · falhas: {r['falhas']}")
        if r['falhas']:
            texto += f'\nTento de novo na próxima hora (até {TENTATIVAS_DIA} rodadas por dia).'
    embed = {'title': titulo, 'description': texto, 'color': 0xEF4444 if agir else (0x10B981 if alvo_ == 0 else 0x3B82F6),
             'footer': {'text': f'Dia {curta(dia)}'}}
    if config.PAINEL_URL:
        embed['url'] = config.PAINEL_URL + '/ferias/?conta=' + f['conta']
    discord.enviar(webhook, {'content': f'<@&{mencao}>' if agir and mencao else '',
                             'allowed_mentions': {'roles': [mencao] if agir and mencao else []}, 'embeds': [embed]})


def rodar(ml, con, conta, so=None, dia=None, forcar=False, sem_discord=False):
    """Uma rodada da conta (ml com o token dela). so = só estes anúncios (teste: não grava rodada nem status e não
    avisa). con em autocommit."""
    teste = so is not None
    dia = dia or hoje()
    com_discord = not teste and not sem_discord
    trava = f'ml_ferias:{conta}'
    # Pelos botões (forcar) espera a rodada em andamento terminar ou ser interrompida
    if not db.um(con, 'SELECT GET_LOCK(%s, %s) AS ok', [trava, 1200 if forcar else 0])['ok']:
        return {'pulado': 'Já existe uma rodada em andamento'}
    try:
        return _rodar(ml, con, conta, so, dia, forcar, teste, com_discord)
    finally:
        db.um(con, 'SELECT RELEASE_LOCK(%s) AS ok', [trava])


def _rodar(ml, con, conta, so, dia, forcar, teste, com_discord):
    f = atual(con, conta)
    if not f:
        return {'pulado': 'Sem férias em andamento'}
    alvo_ = alvo(f, dia)
    if alvo_ is None:
        return {'pulado': f"Férias agendadas para {f['inicio']:%Y-%m-%d}"}

    if not teste and not forcar:
        h = db.um(con, 'SELECT COUNT(*) AS rodadas, SUM(fim IS NOT NULL AND falhas = 0 AND erro IS NULL) AS ok '
                       'FROM ferias_rodadas WHERE ferias_id = %s AND dia = %s AND prazo = %s', [f['id'], dia, alvo_])
        if int(h['ok'] or 0) > 0:
            return {'pulado': 'Rodada de hoje já feita'}
        if int(h['rodadas'] or 0) >= TENTATIVAS_DIA:
            return {'pulado': 'Limite de tentativas de hoje atingido'}

    cur = con.cursor()
    if not teste and f['status'] == 'agendada':
        cur.execute("UPDATE ferias SET status = 'ativa' WHERE id = %s", [f['id']])
        f['status'] = 'ativa'
    rodada = None
    if not teste:
        cur.execute('INSERT INTO ferias_rodadas (ferias_id, dia, prazo, inicio) VALUES (%s, %s, %s, %s)',
                    [f['id'], dia, alvo_, agora()])
        rodada = cur.lastrowid
    r = {'total': 0, 'feitos': 0, 'atualizados': 0, 'iguais': 0, 'zerados': 0, 'repostos': 0, 'falhas': 0}

    def progresso(final=False):
        if rodada and (final or r['feitos'] % 10 == 0):
            cur.execute('UPDATE ferias_rodadas SET total = %s, feitos = %s, atualizados = %s, iguais = %s, zerados = %s, '
                        'repostos = %s, falhas = %s WHERE id = %s',
                        [r['total'], r['feitos'], r['atualizados'], r['iguais'], r['zerados'], r['repostos'], r['falhas'],
                         rodada])

    def grava(up, anuncios_json, titulo, original, atual_, erro):
        cur.execute('INSERT INTO ferias_produtos (ferias_id, user_product, anuncios, titulo, original, atual, atualizado_em, erro) '
                    'VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE anuncios = VALUES(anuncios), '
                    'titulo = VALUES(titulo), atual = VALUES(atual), atualizado_em = VALUES(atualizado_em), erro = VALUES(erro)',
                    [f['id'], up, anuncios_json, titulo, original, atual_, agora(), erro])

    def grava_estoque(up, tipo, anuncios_json, titulo, antes, atual_, erro, reposto=False):
        """O estoque de antes das férias fica guardado na 1ª vez; reposto marca quem já recebeu o estoque da volta."""
        cur.execute('INSERT INTO ferias_produtos (ferias_id, user_product, tipo, anuncios, titulo, estoque_original, '
                    'estoque_atual, reposto_em, atualizado_em, erro) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) '
                    'ON DUPLICATE KEY UPDATE anuncios = VALUES(anuncios), titulo = VALUES(titulo), '
                    'estoque_original = COALESCE(estoque_original, VALUES(estoque_original)), '
                    'estoque_atual = VALUES(estoque_atual), reposto_em = COALESCE(VALUES(reposto_em), reposto_em), '
                    'atualizado_em = VALUES(atualizado_em), erro = VALUES(erro)',
                    [f['id'], up, tipo, anuncios_json, titulo, antes, atual_, agora() if reposto else None, agora(), erro])

    try:
        if alvo_ == 0:
            # Volta: primeiro cada produto volta ao prazo que tinha antes (ou sem prazo)...
            volta = db.um(con, 'SELECT estoque_volta FROM ferias_contas WHERE conta = %s', [conta])
            if not volta:
                raise RuntimeError('Defina o estoque da volta desta conta na aba Férias')
            r['estoque_volta'] = estoque = int(volta['estoque_volta'])
            registrados = db.consultar(con, 'SELECT * FROM ferias_produtos WHERE ferias_id = %s', [f['id']])
            if teste:
                registrados = [p for p in registrados if set(json.loads(p['anuncios'])) & set(so)]
            prazos = [p for p in registrados if p['tipo'] == 'prazo' and p['atual'] != p['original']]
            # ...depois todos os produtos recebem o estoque da volta: os ativos agora e os que as férias mexeram
            # (um Flex zerado fica pausado por falta de estoque e volta a vender com o estoque novo)
            repor = {up: {'anuncios': p['anuncios'], 'titulo': p['titulo'], 'novo': True}
                     for up, p in produtos_ml(ml, str(ml.uid), so).items()}
            for p in registrados:
                repor[p['user_product']] = {'anuncios': p['anuncios'], 'titulo': p['titulo'], 'novo': False,
                                            'reposto': p['reposto_em'] is not None}
            for up, p in repor.items():
                if isinstance(p['anuncios'], list):
                    p['anuncios'] = json.dumps(p['anuncios'])
            repor = {up: p for up, p in repor.items() if not p.get('reposto')}
            r['total'] = len(prazos) + len(repor)
            progresso(True)
            erro_prazo = {}  # o erro do prazo não some quando o estoque do mesmo produto dá certo
            for p in prazos:
                anuncios = json.loads(p['anuncios'])
                original = None if p['original'] is None else int(p['original'])
                erro = gravar_prazo(ml, anuncios[0], original)
                if erro is None:
                    grava(p['user_product'], p['anuncios'], p['titulo'], p['original'], original, None)
                    r['atualizados'] += 1
                else:
                    cur.execute('UPDATE ferias_produtos SET erro = %s WHERE ferias_id = %s AND user_product = %s',
                                [erro, f['id'], p['user_product']])
                    erro_prazo[p['user_product']] = erro
                    r['falhas'] += 1
                r['feitos'] += 1
                progresso()
            for up, p in repor.items():
                antes, erro = gravar_estoque(ml, up, estoque)
                grava_estoque(up, 'repor', p['anuncios'], p['titulo'], None if not p['novo'] else antes,
                              estoque if erro is None else antes, erro or erro_prazo.get(up), reposto=erro is None)
                r['repostos' if erro is None else 'falhas'] += 1
                r['feitos'] += 1
                progresso()
        else:
            produtos = produtos_ml(ml, str(ml.uid), so)
            originais = {l['user_product']: l['original'] for l in
                         db.consultar(con, 'SELECT user_product, original FROM ferias_produtos WHERE ferias_id = %s', [f['id']])}
            r['total'] = len(produtos)
            progresso(True)
            for up, p in produtos.items():
                if not teste and r['feitos'] % 10 == 0:
                    agora_ = db.um(con, 'SELECT status, dias FROM ferias WHERE id = %s', [f['id']])
                    if agora_['status'] != f['status'] or int(agora_['dias']) != int(f['dias']):
                        raise Interrompida('Interrompida: as férias foram alteradas pela tela')
                r['feitos'] += 1
                anuncios_json = json.dumps(p['anuncios'])
                if p['zerar']:
                    # Full e Flex: sem prazo; o estoque local vai a 0 e só o Full vende
                    antes, erro = gravar_estoque(ml, up, 0)
                    grava_estoque(up, 'zerar', anuncios_json, p['titulo'], antes, 0 if erro is None else antes, erro)
                    r['zerados' if erro is None else 'falhas'] += 1
                    progresso()
                    continue
                # O prazo que o produto já tinha antes das férias é guardado na 1ª vez que ele aparece
                original = p['prazo'] if up not in originais else (None if originais[up] is None else int(originais[up]))
                desejado = max(alvo_, original or 0)  # nunca baixa um prazo maior que já existia
                if p['prazo'] == desejado:
                    grava(up, anuncios_json, p['titulo'], original, desejado, None)
                    r['iguais'] += 1
                else:
                    erro = gravar_prazo(ml, p['anuncios'][0], desejado)
                    if erro is None:
                        grava(up, anuncios_json, p['titulo'], original, desejado, None)
                        r['atualizados'] += 1
                    else:
                        # `atual` fica como está no ML, para o fim das férias saber se precisa voltar
                        grava(up, anuncios_json, p['titulo'], original, p['prazo'], erro)
                        r['falhas'] += 1
                progresso()
    except Exception as e:
        if rodada:
            progresso(True)
            cur.execute('UPDATE ferias_rodadas SET fim = %s, erro = %s WHERE id = %s', [agora(), str(e)[:500], rodada])
        if isinstance(e, Interrompida):
            return {'interrompida': True, **r}
        if com_discord:
            avisar(f, dia, alvo_, r, str(e))
        raise

    if rodada:
        progresso(True)
        cur.execute('UPDATE ferias_rodadas SET fim = %s WHERE id = %s', [agora(), rodada])
        if alvo_ == 0 and r['falhas'] == 0:
            cur.execute("UPDATE ferias SET status = 'encerrada', encerrada_em = %s WHERE id = %s", [agora(), f['id']])
    if com_discord:
        avisar(f, dia, alvo_, r, None)
    r.pop('feitos')
    return {'ferias': int(f['id']), 'conta': conta, 'dia': dia.isoformat(), 'prazo': alvo_, 'teste': teste, **r}


def para_data(texto):
    return date.fromisoformat(texto)
