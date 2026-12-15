"""Férias: prazo de disponibilidade (MANUFACTURING_TIME) com contagem regressiva nos anúncios ativos.

No dia de início o prazo é `dias`; a cada dia cai 1; no dia inicio + dias (a volta) o prazo sai e as férias terminam.
O prazo vale para o user product: um PUT por produto muda todos os anúncios ligados a ele.
Full não aceita prazo: nesses produtos o estoque local (depósito do vendedor) vai a 0 e só o Full vende. O Flex não
muda nada: anúncio com Flex recebe prazo como qualquer outro (o ML desliga o Flex enquanto houver prazo).
Na volta, depois de tirar o prazo, todos os produtos recebem o estoque da volta da conta (ferias_contas) no estoque
local. Anúncios pausados ficam de fora (só entram os que as férias já tinham mexido).
Cada conta do ML (token do ml-tokens, coluna ferias.conta) tem as suas férias e a sua rodada, com trava própria
no MySQL (ml_ferias:<conta>). Roda de hora em hora pelo agendador do worker (só trabalha quando o prazo do dia
ainda não foi gravado) e pelos botões da aba, em segundo plano.
"""
import json
import logging
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app import config, db, discord
from app.ferias import contas
from app.ml import MLError

FUSO = ZoneInfo('America/Sao_Paulo')
MAX_DIAS = 60            # máximo do ML
ESPERA_CONFLITO = 3     # segundos antes de reler um anúncio que deu 409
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
    for tentativa in range(2):
        try:
            r = ml.requisitar('PUT', f'/items/{anuncio}', corpo={'sale_terms': [termo]})
        except MLError as e:
            if e.status == 'rede':
                return f'Sem resposta do ML: {e.body}'
            raise
        if r.status_code != 409 or tentativa:
            break
        # 409 = o ML estava mexendo no anúncio (ex.: copiando o prazo de um irmão do mesmo produto):
        # espera, relê e, se o prazo ainda não estiver certo, grava mais uma vez
        time.sleep(ESPERA_CONFLITO)
        try:
            if prazo_item(ml.get(f'/items/{anuncio}?attributes=sale_terms')) == prazo:
                return None
        except MLError as e:
            if e.url == 'ml-tokens':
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
    if not re.fullmatch(r'MLB\d+', up):
        return _estoque_up(ml, up, quantidade)
    # Sem user product no anúncio o agrupamento usa o código dele (user product é MLBU…). Em anúncio com
    # variações o user product fica em cada variação: cada uma recebe a quantidade.
    try:
        item = ml.get(f'/items/{up}?attributes=variations')
    except MLError as e:
        if e.url == 'ml-tokens':
            raise
        return None, f'Variações: {e}'[:500]
    ups = [v.get('user_product_id') for v in item.get('variations') or []]
    if not ups or not all(ups):
        return None, 'Anúncio sem user product (modelo antigo): ajuste o estoque no painel'
    antes, erros = [], []
    for u in dict.fromkeys(ups):
        a, erro = _estoque_up(ml, u, quantidade)
        antes.append(a)
        if erro:
            erros.append(f'{u}: {erro}')
    if None in antes:
        total = None
    elif all(a == quantidade for a in antes):
        total = quantidade  # todas já estavam certas
    else:
        total = sum(antes)
    return total, '; '.join(erros)[:500] or None


def _estoque_up(ml, up, quantidade):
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
    """Anúncios ativos, agrupados por user product. zerar = tem anúncio Full (não aceita prazo)."""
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
        p = produtos.setdefault(it.get('user_product_id') or it['id'], {'anuncios': [], 'titulo': None, 'prazos': {},
                                                                        'zerar': False})
        p['anuncios'].append(it['id'])
        if p['titulo'] is None:
            p['titulo'] = str(it.get('title') or '')[:255]
        p['prazos'][it['id']] = prazo_item(it)  # o prazo é de cada anúncio, não do produto
        # Full não aceita prazo: o produto inteiro fica sem prazo e com o estoque local em 0. Flex não conta: zerar o
        # estoque de um anúncio sem Full pausa o anúncio (e ele perde relevância)
        p['zerar'] = p['zerar'] or (it.get('shipping') or {}).get('logistic_type') == 'fulfillment'
    return produtos


def _fase(nome, partes, erros):
    """Uma fase do aviso: ✅/⚠️, os números e os erros mais comuns (com quantos produtos cada)."""
    falhas = sum(erros.values())
    linhas = [f"{'⚠️' if falhas else '✅'} **{nome}**", ' · '.join(partes + [f'falhas: {falhas}'])]
    for msg, n in erros.most_common(3):
        linhas.append(f'↳ {n}× {msg[:150]}')
    if len(erros) > 3:
        linhas.append(f'↳ e mais {len(erros) - 3} tipo(s) de erro (detalhes na aba Férias)')
    return '\n'.join(linhas)


def avisar(f, dia, alvo_, r, erro, fases=None):
    webhook = config.FERIAS_DISCORD_WEBHOOK
    if not webhook:
        return
    fases = fases or {'prazo': Counter(), 'estoque': Counter()}
    iguais_estoque = fases.get('estoque_iguais', 0)
    mencao = config.FERIAS_DISCORD_MENCAO
    nome = f"🏖️ Férias · {contas.rotulo(f['conta'])}"
    agir = erro is not None or r.get('falhas', 0) > 0
    volta = f['inicio'] + timedelta(days=int(f['dias']))
    curta = lambda d: d.strftime('%d/%m')  # noqa: E731
    if alvo_ == 0:
        titulo = (f'{nome}: a volta falhou' if erro is not None else
                  f'{nome}: a volta ficou incompleta' if r['falhas'] else f'{nome}: férias encerradas')
        blocos = [_fase('Prazo de volta ao de antes das férias', [f"voltaram: {r['atualizados']}"], fases['prazo']),
                  _fase(f"Estoque local em {r.get('estoque_volta', '?')}",
                        [f"repostos: {r['repostos'] - iguais_estoque}", f'já estavam certos: {iguais_estoque}'],
                        fases['estoque'])]
    else:
        titulo = f"{nome}: prazo de hoje {alvo_} {'dia' if alvo_ == 1 else 'dias'}"
        if erro is not None:
            titulo = f'{nome}: a rodada falhou (prazo de hoje {alvo_})'
        elif r['falhas']:
            titulo += ' · com falhas'
        blocos = [_fase(f'Prazo de {alvo_} dias (anúncios sem Full)',
                        [f"atualizados: {r['atualizados']}", f"já estavam certos: {r['iguais']}"], fases['prazo']),
                  _fase('Estoque local em 0 (Full)',
                        [f"zerados: {r['zerados'] - iguais_estoque}", f'já estavam em 0: {iguais_estoque}'],
                        fases['estoque'])]
    if erro is not None:
        blocos.insert(0, f'❌ **A rodada parou no meio** ({r.get("feitos", 0)} de {r.get("total", 0)} produtos)\n↳ {erro[:300]}')
    rodape = [f'Volta em {curta(volta)} (o prazo sai nesse dia).'] if alvo_ else []
    if agir:
        rodape.append(f'Tento de novo na próxima hora (até {TENTATIVAS_DIA} rodadas por dia).')
    elif alvo_ == 0:
        rodape.append('Os anúncios voltaram ao normal.')
    texto = '\n\n'.join(blocos + ['\n'.join(rodape)] if rodape else blocos)
    embed = {'title': titulo, 'description': texto[:4000],
             'color': 0xEF4444 if agir else (0x10B981 if alvo_ == 0 else 0x3B82F6),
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
    # mensagem de erro → quantos produtos; estoque_iguais = já estavam com o estoque certo (nada foi gravado)
    fases = {'prazo': Counter(), 'estoque': Counter(), 'estoque_iguais': 0}

    def falhou(fase, erro):
        r['falhas'] += 1
        fases[fase][erro] += 1

    def progresso(final=False):
        if rodada and (final or r['feitos'] % 10 == 0):
            cur.execute('UPDATE ferias_rodadas SET total = %s, feitos = %s, atualizados = %s, iguais = %s, zerados = %s, '
                        'repostos = %s, falhas = %s WHERE id = %s',
                        [r['total'], r['feitos'], r['atualizados'], r['iguais'], r['zerados'], r['repostos'], r['falhas'],
                         rodada])

    def grava(up, anuncios_json, titulo, prazos, erros):
        """prazos = {anúncio: [prazo de antes das férias, último prazo gravado]}; original/atual resumem o 1º anúncio."""
        primeiro = prazos[next(iter(prazos))] if prazos else [None, None]
        erro = '; '.join(erros)[:500] or None
        cur.execute('INSERT INTO ferias_produtos (ferias_id, user_product, anuncios, titulo, original, atual, prazos, '
                    'atualizado_em, erro) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE '
                    'anuncios = VALUES(anuncios), titulo = VALUES(titulo), atual = VALUES(atual), prazos = VALUES(prazos), '
                    'atualizado_em = VALUES(atualizado_em), erro = VALUES(erro), tipo = \'prazo\'',
                    [f['id'], up, anuncios_json, titulo, primeiro[0], primeiro[1], json.dumps(prazos), agora(), erro])

    def prazos_salvos(reg):
        """Prazos por anúncio já guardados. Rodadas antigas só guardavam (e gravavam) o 1º anúncio do produto."""
        if reg is None:
            return {}
        if reg.get('prazos'):
            js = reg['prazos']
            return {k: list(v) for k, v in (json.loads(js) if isinstance(js, str) else js).items()}
        anuncios = json.loads(reg['anuncios'])
        return {anuncios[0]: [None if reg['original'] is None else int(reg['original']),
                              None if reg['atual'] is None else int(reg['atual'])]} if anuncios else {}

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
            # cada anúncio cujo último prazo gravado não é o de antes das férias
            prazos = []
            for p in registrados:
                if p['tipo'] == 'prazo':
                    salvos = prazos_salvos(p)
                    if any(v[1] != v[0] for v in salvos.values()):
                        prazos.append((p, salvos))
            # ...depois todos os produtos recebem o estoque da volta: os ativos agora e os que as férias mexeram
            # (um anúncio zerado que ficou pausado por falta de estoque volta a vender com o estoque novo)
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
            for p, salvos in prazos:
                erros = []
                for anuncio, (original, atual_) in salvos.items():
                    if atual_ == original:
                        continue
                    erro = gravar_prazo(ml, anuncio, original)
                    if erro is None:
                        salvos[anuncio][1] = original
                    else:
                        erros.append(f'{anuncio}: {erro}')
                grava(p['user_product'], p['anuncios'], p['titulo'], salvos, erros)
                if erros:
                    erro_prazo[p['user_product']] = '; '.join(erros)[:500]
                    falhou('prazo', erros[0].split(': ', 1)[1])
                else:
                    r['atualizados'] += 1
                r['feitos'] += 1
                progresso()
            for up, p in repor.items():
                antes, erro = gravar_estoque(ml, up, estoque)
                grava_estoque(up, 'repor', p['anuncios'], p['titulo'], None if not p['novo'] else antes,
                              estoque if erro is None else antes, erro or erro_prazo.get(up), reposto=erro is None)
                if erro is None:
                    r['repostos'] += 1
                    fases['estoque_iguais'] += antes == estoque
                else:
                    falhou('estoque', erro)
                r['feitos'] += 1
                progresso()
        else:
            produtos = produtos_ml(ml, str(ml.uid), so)
            registrados = {l['user_product']: l for l in db.consultar(
                con, 'SELECT user_product, anuncios, original, atual, prazos FROM ferias_produtos WHERE ferias_id = %s',
                [f['id']])}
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
                    # Full: sem prazo; o estoque local vai a 0 e só o Full vende
                    antes, erro = gravar_estoque(ml, up, 0)
                    grava_estoque(up, 'zerar', anuncios_json, p['titulo'], antes, 0 if erro is None else antes, erro)
                    if erro is None:
                        r['zerados'] += 1
                        fases['estoque_iguais'] += antes == 0
                    else:
                        falhou('estoque', erro)
                    progresso()
                    continue
                # Cada anúncio do produto recebe o prazo; o que ele tinha antes das férias é guardado na 1ª vez
                salvos = prazos_salvos(registrados.get(up))
                # O ML copia o prazo entre os anúncios do mesmo produto: um anúncio que aparece depois herda o prazo de
                # antes das férias dos irmãos (o que ele tem agora já pode ser o das férias)
                herdado = next(iter(salvos.values()))[0] if salvos else None
                prazos, erros, gravou = {}, [], False
                for anuncio in p['anuncios']:
                    no_ml = p['prazos'][anuncio]
                    original = salvos[anuncio][0] if anuncio in salvos else (herdado if salvos else no_ml)
                    desejado = max(alvo_, original or 0)  # nunca baixa um prazo maior que já existia
                    if no_ml == desejado:
                        prazos[anuncio] = [original, desejado]
                        continue
                    erro = gravar_prazo(ml, anuncio, desejado)
                    if erro is None:
                        prazos[anuncio] = [original, desejado]
                        gravou = True
                    else:
                        # o último prazo fica como está no ML, para a volta saber se precisa mexer
                        prazos[anuncio] = [original, no_ml]
                        erros.append(f'{anuncio}: {erro}')
                for anuncio, v in salvos.items():  # anúncio que saiu da busca (pausado): a volta ainda devolve o prazo
                    prazos.setdefault(anuncio, v)
                grava(up, anuncios_json, p['titulo'], prazos, erros)
                if erros:
                    falhou('prazo', erros[0].split(': ', 1)[1])
                elif gravou:
                    r['atualizados'] += 1
                else:
                    r['iguais'] += 1
                progresso()
    except Exception as e:
        if rodada:
            progresso(True)
            cur.execute('UPDATE ferias_rodadas SET fim = %s, erro = %s WHERE id = %s', [agora(), str(e)[:500], rodada])
        if isinstance(e, Interrompida):
            return {'interrompida': True, **r}
        if com_discord:
            avisar(f, dia, alvo_, r, str(e), fases)
        raise

    if rodada:
        progresso(True)
        cur.execute('UPDATE ferias_rodadas SET fim = %s WHERE id = %s', [agora(), rodada])
        if alvo_ == 0 and r['falhas'] == 0:
            cur.execute("UPDATE ferias SET status = 'encerrada', encerrada_em = %s WHERE id = %s", [agora(), f['id']])
    if com_discord:
        avisar(f, dia, alvo_, r, None, fases)
    r.pop('feitos')
    return {'ferias': int(f['id']), 'conta': conta, 'dia': dia.isoformat(), 'prazo': alvo_, 'teste': teste, **r}


def para_data(texto):
    return date.fromisoformat(texto)
