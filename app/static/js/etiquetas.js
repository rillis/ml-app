'use strict';
// Aba Etiquetas: a lista, o processamento e os PDFs vêm da API em /etiquetas/ (app/etiquetas).

const $ = (sel) => document.querySelector(sel);
const brl = (n) => n.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
const dataCurta = (iso) => iso ? new Date(iso).toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' }) : '';
const horaCurta = (iso) => iso ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
const urlFiscal = (v) => `https://myaccount.mercadolivre.com.br/fiscal-information/order/${(v.pedidos || [])[0] || v.venda}`;
const urlArquivo = (pasta, nome) => `/etiquetas/arquivos/${encodeURIComponent(pasta)}/${encodeURIComponent(nome)}`;

const ETAPAS = {
    fila: 'na fila',
    conferindo: 'conferindo',
    emitindo: 'emitindo NF',
    autorizando: 'aguardando SEFAZ',
    aguardando_etiqueta: 'aguardando etiqueta',
    pronta: 'pronta',
    erro: 'erro',
};

const TAG = 'text-xs font-semibold px-2 py-0.5 rounded-md';
const COR = {
    nf: 'bg-amber-900/40 text-amber-300',
    gerando: 'bg-sky-900/40 text-sky-300',
    etiqueta: 'bg-violet-900/40 text-violet-300',
    liberar: 'bg-teal-900/40 text-teal-300',
    pronta: 'bg-emerald-900/40 text-emerald-300',
    b2b: 'bg-blue-900/40 text-blue-300',
    proc: 'bg-gray-700 text-gray-300',
    erro: 'bg-red-900/40 text-red-300 border border-red-800',
    aviso: 'bg-amber-900/30 text-amber-200 border border-amber-800',
};

// situação da venda na lista: [texto da tag, cor]
const SITUACAO = {
    nf_pendente: ['Aguardando NF', COR.nf],
    gerando_nf: ['Gerando NF…', COR.gerando],
    aguardando_etiqueta: ['Aguardando etiqueta', COR.etiqueta],
    pronta: ['Pronta para imprimir', COR.pronta],
    a_liberar: ['Etiqueta a liberar', COR.liberar],
};
const textoSituacao = (v) => {
    const [texto] = SITUACAO[v.situacao] || SITUACAO.pronta;
    if (v.situacao !== 'a_liberar') return texto;
    if (v.libera_em) return `${texto} · libera ${v.libera_em.slice(8, 10)}/${v.libera_em.slice(5, 7)}`;
    return texto;
};

let vendas = [];
const bloqueada = (v) => v.em_processamento || v.sem_dados_fiscais;
const marcadas = new Set();
let jaCarregou = false;
let pollJob = null;
let cancelando = null; // id do lote com cancelamento pedido
const retentando = new Set(); // vendas com pedido de nova tentativa ainda não atendido pelo worker

function el(tag, attrs = {}, ...filhos) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
        if (k === 'class') e.className = v;
        else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
        else if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? '' : v);
    }
    for (const f of filhos.flat()) {
        if (f === null || f === undefined || f === false) continue;
        e.append(f instanceof Node ? f : document.createTextNode(String(f)));
    }
    return e;
}

const alerta = (tipo, texto) => el('div', { class: `rounded-lg px-3 py-2 my-2 text-sm ${COR[tipo]}` }, texto);

// rota[&parâmetros]: 'vendas&atualizar=1' vira GET /etiquetas/api/vendas?atualizar=1
const ROTAS = { copiar: 'api/copiar', contas: 'api/contas', vendas: 'api/vendas', processar: 'api/processar', job: 'api/job', visto: 'api/job/visto', emitir: 'api/emitir', cancelar: 'api/job/cancelar', personalizado: 'api/personalizado', retentar: 'api/job/retentar', baixa: 'api/baixa', historico: 'api/historico' };
// Conta escolhida no topo (token do ml-tokens). Vazia até carregar as contas: o servidor usa a padrão.
let conta = '';
let contas = [];

async function api(rota, opcoes = {}) {
    const [nome, ...extra] = rota.split('&');
    if (conta) extra.push('conta=' + encodeURIComponent(conta));
    let body = opcoes.body;
    if (conta && body) {
        const obj = JSON.parse(body);
        if (obj && typeof obj === 'object' && !Array.isArray(obj)) body = JSON.stringify({ conta, ...obj });
    }
    const r = await fetch('/etiquetas/' + ROTAS[nome] + (extra.length ? '?' + extra.join('&') : ''), {
        ...opcoes,
        body,
        headers: { 'Content-Type': 'application/json', ...(opcoes.headers || {}) },
    });
    const corpo = await r.json().catch(() => null);
    if (!r.ok) throw new Error((corpo && corpo.erro) || `Erro ${r.status}`);
    return corpo;
}

function abrir(id) { const m = $(id); m.classList.remove('hidden'); m.classList.add('flex'); }
function fechar(id) { const m = $(id); m.classList.add('hidden'); m.classList.remove('flex'); }
document.querySelectorAll('[data-fechar]').forEach((b) => b.addEventListener('click', () => fechar('#' + b.closest('[id^="modal"]').id)));

// ------------------------------------------------------------------ lista

async function carregarVendas(forcar = false) {
    $('#atualizado').textContent = 'Atualizando…';
    $('#btnAtualizar').disabled = true;
    try {
        const pedida = conta;
        const r = await api('vendas' + (forcar ? '&atualizar=1' : ''));
        if (pedida !== conta) return; // trocou de conta no meio
        const anteriores = new Set(vendas.map((v) => String(v.venda)));
        vendas = r.vendas;
        for (const v of vendas) {
            const id = String(v.venda);
            if (bloqueada(v)) marcadas.delete(id);
            else if ((!jaCarregou || !anteriores.has(id)) && v.situacao !== 'a_liberar') marcadas.add(id); // novas vêm marcadas
        }
        for (const id of [...marcadas]) if (!vendas.some((v) => String(v.venda) === id)) marcadas.delete(id);
        jaCarregou = true;
        $('#atualizado').textContent = 'Atualizado às ' + new Date(r.atualizado_em * 1000).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
    } catch (err) {
        $('#atualizado').textContent = 'Falha ao atualizar: ' + err.message;
    } finally {
        $('#btnAtualizar').disabled = false;
    }
    desenharLista();
}

// Filtro pelos chips do resumo: cada chip liga ou desliga só a sua categoria.
// Começa com todas ligadas, menos as etiquetas a liberar.
const OCULTOS_INICIAIS = ['a_liberar'];
const ocultos = new Set(OCULTOS_INICIAIS);
const categoria = (v) => (v.sem_dados_fiscais ? 'sem_fiscal' : v.situacao);
const visiveis = () => vendas.filter((v) => !ocultos.has(categoria(v)));

function desenharLista() {
    const quantas = (c) => vendas.filter((v) => categoria(v) === c).length;
    const chips = [
        ['sem_fiscal', COR.erro, (n) => `${n} sem dados fiscais`],
        ['nf_pendente', COR.nf, (n) => `${n} aguardando NF`],
        ['gerando_nf', COR.gerando, (n) => `${n} gerando NF…`],
        ['aguardando_etiqueta', COR.etiqueta, (n) => `${n} aguardando etiqueta`],
        ['pronta', COR.pronta, (n) => (n === 1 ? '1 pronta para imprimir' : `${n} prontas para imprimir`)],
        ['a_liberar', COR.liberar, (n) => (n === 1 ? '1 etiqueta a liberar' : `${n} etiquetas a liberar`)],
    ];
    $('#resumo').replaceChildren(...chips.map(([c, cor, texto]) => {
        const n = quantas(c);
        if (c === 'sem_fiscal' && !n) return null;
        const ativo = !ocultos.has(c);
        return el('button', {
            type: 'button', disabled: !n, 'aria-pressed': ativo ? 'true' : 'false',
            title: ativo ? 'Esconder estas' : 'Mostrar estas',
            class: `px-3 py-1.5 rounded-full text-sm font-semibold transition ${cor} `
                + (ativo ? 'ring-1 ring-current hover:brightness-125' : 'opacity-40 hover:opacity-80')
                + ' disabled:cursor-default disabled:hover:brightness-100',
            onclick: () => { ativo ? ocultos.add(c) : ocultos.delete(c); desenharLista(); },
        }, texto(n));
    }).filter(Boolean));

    $('#lista').replaceChildren(...visiveis().map((v) => {
        const id = String(v.venda);
        const travada = bloqueada(v);
        const check = el('input', { type: 'checkbox', class: 'w-5 h-5 mt-0.5 accent-blue-500', disabled: travada });
        check.checked = marcadas.has(id) && !travada;
        check.addEventListener('change', () => { check.checked ? marcadas.add(id) : marcadas.delete(id); atualizarBarra(); });
        const card = el('div', { class: 'bg-gray-800 border rounded-xl p-4 flex gap-3 ' + (v.em_processamento ? 'border-gray-700 opacity-50' : travada ? 'border-red-900' : 'border-gray-700 cursor-pointer hover:border-gray-500 transition-colors') },
            check,
            el('div', { class: 'flex-1 min-w-0' },
                el('div', { class: 'flex flex-wrap justify-between gap-x-4 gap-y-1' },
                    el('div', { class: 'min-w-0' },
                        el('div', { class: 'font-semibold' }, v.comprador),
                        el('div', { class: 'text-sm text-gray-400' }, `${v.apelido || ''} · venda ${id}`)),
                    el('div', { class: 'sm:text-right whitespace-nowrap' },
                        el('div', { class: 'tabular-nums' }, brl(v.total)),
                        el('div', { class: 'text-sm text-gray-400' }, v.entrega ? 'entrega ' + dataCurta(v.entrega) : ''))),
                el('div', { class: 'text-sm mt-2 space-y-0.5' }, v.itens.map((it) => el('div', { class: 'break-words' },
                    `${it.qtd}x `, el('strong', {}, it.sku || '(sem SKU)'), el('span', { class: 'text-gray-400' }, ` — ${it.titulo}`)))),
                el('div', { class: 'flex flex-wrap items-center gap-2 mt-2' },
                    v.sem_dados_fiscais
                        ? [el('span', { class: `${TAG} ${COR.erro}` }, 'Anúncio sem dados fiscais'),
                            el('a', { class: 'text-xs font-semibold text-red-300 hover:text-red-200 underline', href: urlFiscal(v), target: '_blank', rel: 'noopener' }, 'Corrigir ↗')]
                        : el('span', { class: `${TAG} ${(SITUACAO[v.situacao] || SITUACAO.pronta)[1]}` }, textoSituacao(v)),
                    v.b2b ? el('span', { class: `${TAG} ${COR.b2b}` }, 'B2B') : null,
                    v.em_processamento ? el('span', { class: `${TAG} ${COR.proc}` }, 'Em processamento') : null,
                    el('span', { class: 'text-xs text-gray-500' }, 'vendida ' + horaCurta(v.data)))),
        );
        card.addEventListener('click', (e) => {
            if (travada || e.target === check) return;
            check.checked = !check.checked;
            check.dispatchEvent(new Event('change'));
        });
        return card;
    }));
    $('#vazio').classList.toggle('hidden', vendas.length > 0);
    atualizarBarra();
}

const selecionaveis = () => visiveis().filter((v) => !bloqueada(v));
const paraEmitir = () => selecionadas().filter((v) => v.situacao === 'nf_pendente');
const selecionadas = () => selecionaveis().filter((v) => marcadas.has(String(v.venda)));

function atualizarBarra() {
    const sel = selecionadas();
    const todas = selecionaveis();
    $('#checkTodas').checked = todas.length > 0 && sel.length === todas.length;
    $('#checkTodas').indeterminate = sel.length > 0 && sel.length < todas.length;
    $('#selecionadas').textContent = sel.length ? `${sel.length} selecionada(s)` : '';
    $('#btnProcessar').textContent = sel.length ? `Processar ${sel.length}` : 'Processar';
    // Etiqueta a liberar ainda não dá para emitir nem imprimir: com alguma selecionada, só Copiar.
    const futuras = sel.filter((v) => v.situacao === 'a_liberar').length;
    const aviso = futuras ? `Tire da seleção as ${futuras} etiqueta(s) a liberar: o ML ainda não as liberou` : '';
    $('#btnProcessar').disabled = sel.length === 0 || pollJob !== null || futuras > 0;
    $('#btnProcessar').title = aviso;
    const emitir = paraEmitir().length;
    $('#btnEmitir').textContent = emitir ? `Emitir ${emitir}` : 'Emitir';
    $('#btnEmitir').disabled = emitir === 0 || futuras > 0;
    $('#btnEmitir').title = aviso || 'Só pede a NF das selecionadas que estão aguardando NF, sem processar';
    if (!copiando) {
        $('#btnCopiar').textContent = sel.length ? `Copiar ${sel.length}` : 'Copiar';
        $('#btnCopiar').disabled = sel.length === 0;
    }
}

$('#checkTodas').addEventListener('change', (e) => {
    for (const v of selecionaveis()) e.target.checked ? marcadas.add(String(v.venda)) : marcadas.delete(String(v.venda));
    desenharLista();
});
$('#btnAtualizar').addEventListener('click', () => { carregarVendas(true); carregarHistorico(); });

// ------------------------------------------------------------------ processar

let modoConfirmar = 'processar';

function abrirConfirmar(modo, titulo, texto, botao) {
    modoConfirmar = modo;
    $('#confirmarTitulo').textContent = titulo;
    $('#confirmarTexto').textContent = texto;
    $('#btnConfirmar').textContent = botao;
    $('#btnConfirmar').classList.remove('hidden');
    abrir('#modalConfirmar');
}

$('#btnProcessar').addEventListener('click', () => {
    const sel = selecionadas();
    const nf = sel.filter((v) => v.situacao === 'nf_pendente').length;
    abrirConfirmar('processar', 'Processar vendas?',
        `${sel.length} venda(s): ${nf} NF-e serão emitidas (não dá para desfazer) e ` +
        `${sel.length} etiqueta(s) serão baixadas, marcando como impressas no Mercado Livre.`, 'Processar');
});

let copiando = false;
$('#btnCopiar').addEventListener('click', async () => {
    const b = $('#btnCopiar');
    copiando = true;
    b.disabled = true;
    b.textContent = 'Copiando…';
    let fim = 'Copiado!';
    try {
        const r = await api('copiar', { method: 'POST', body: JSON.stringify({ vendas: selecionadas().map((v) => String(v.venda)) }) });
        await copiarTexto(r.texto);
    } catch (err) {
        fim = 'Falhou';
        b.title = err.message;
    }
    b.textContent = fim;
    setTimeout(() => { copiando = false; b.title = 'Copia a mensagem das selecionadas, sem a saudação'; atualizarBarra(); }, 1500);
});

// O site pode abrir sem HTTPS na rede local, onde navigator.clipboard não existe.
async function copiarTexto(texto) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(texto);
    const area = el('textarea', { class: 'fixed -left-[9999px]' });
    area.value = texto;
    document.body.append(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    if (!ok) throw new Error('O navegador não deixou copiar.');
}

$('#btnEmitir').addEventListener('click', () => {
    const n = paraEmitir().length;
    abrirConfirmar('emitir', 'Emitir NF-e?',
        `${n} NF-e serão pedidas ao Mercado Livre (não dá para desfazer). Só a nota: nenhuma etiqueta é baixada ` +
        'e nada fica marcado como impresso. As vendas passam para "Gerando NF…" e, autorizadas, para ' +
        '"Aguardando etiqueta" ou "Prontas para imprimir".', 'Emitir');
});

async function confirmarEmitir() {
    const ids = paraEmitir().map((v) => String(v.venda));
    const r = await api('emitir', { method: 'POST', body: JSON.stringify({ vendas: ids }) });
    const erros = r.resultado.filter((x) => !x.ok);
    carregarVendas(true);
    if (!erros.length) { fechar('#modalConfirmar'); return; }
    const ok = r.resultado.length - erros.length;
    $('#btnConfirmar').classList.add('hidden');
    $('#confirmarTexto').replaceChildren(
        el('p', {}, ok ? `${ok} NF-e pedida(s). Estas deram erro:` : 'Nenhuma NF-e foi pedida:'),
        ...erros.map((x) => alerta('erro', `${x.comprador} (venda ${x.venda}): ${x.erro}`)));
}

$('#btnConfirmar').addEventListener('click', async () => {
    if (modoConfirmar === 'emitir') {
        $('#btnConfirmar').disabled = true;
        try { await confirmarEmitir(); }
        catch (err) { $('#confirmarTexto').replaceChildren(alerta('erro', err.message)); }
        finally { $('#btnConfirmar').disabled = false; }
        return;
    }
    const ids = selecionadas().map((v) => String(v.venda));
    $('#btnConfirmar').disabled = true;
    try {
        const job = await api('processar', { method: 'POST', body: JSON.stringify({ vendas: ids }) });
        fechar('#modalConfirmar');
        mostrarJob(job);
        iniciarPoll();
    } catch (err) {
        $('#confirmarTexto').replaceChildren(alerta('erro', err.message));
    } finally {
        $('#btnConfirmar').disabled = false;
    }
});

// ------------------------------------------------------------------ lote personalizado

const SITUACAO_PERS = {
    nf_pendente: ['emite a NF', COR.nf],
    gerando_nf: ['NF em autorização · imprime', COR.gerando],
    aguardando_etiqueta: ['NF autorizada · imprime', COR.etiqueta],
    pronta: ['NF emitida · imprime', COR.pronta],
    impressa: ['já impressa · reimprime', COR.b2b],
};
let persVendas = [];

$('#btnPersonalizado').addEventListener('click', () => {
    $('#persResultado').replaceChildren();
    persVendas = [];
    atualizarPers();
    abrir('#modalPersonalizado');
    $('#persTexto').focus();
});
$('#persTexto').addEventListener('input', () => { persVendas = []; $('#persResultado').replaceChildren(); atualizarPers(); });

function atualizarPers() {
    const n = persVendas.length;
    $('#btnPersProcessar').textContent = n ? `Processar ${n}` : 'Processar';
    $('#btnPersProcessar').disabled = !n || pollJob !== null;
}

$('#btnPersConferir').addEventListener('click', async () => {
    const b = $('#btnPersConferir');
    b.disabled = true;
    b.textContent = 'Conferindo…';
    persVendas = [];
    atualizarPers();
    try {
        const r = await api('personalizado', { method: 'POST', body: JSON.stringify({ texto: $('#persTexto').value }) });
        const fora = [];
        for (const v of r.vendas) {
            if (v.sem_dados_fiscais) fora.push({ v, erro: 'Anúncio sem dados fiscais: corrija no ML antes de emitir a NF.' });
            else if (v.em_processamento) fora.push({ v, erro: 'Já está no processamento em andamento.' });
            else persVendas.push(v);
        }
        const nf = persVendas.filter((v) => v.situacao === 'nf_pendente').length;
        const linha = (v, direita, erro) => el('li', { class: 'border rounded-lg px-3 py-2 ' + (erro ? 'border-red-900' : 'border-gray-700') },
            el('div', { class: 'flex flex-wrap justify-between items-center gap-2' },
                el('div', { class: 'min-w-0' },
                    el('div', {}, v.comprador || `Código ${v.codigo}`),
                    el('div', { class: 'text-sm text-gray-400' }, v.venda ? `venda ${v.venda} · ` + v.itens.map((it) => `${it.qtd}x ${it.sku || '(sem SKU)'}`).join(', ') : '')),
                direita),
            erro ? el('div', { class: 'text-sm text-red-400 mt-1' }, erro) : null);
        $('#persResultado').replaceChildren(
            persVendas.length || fora.length || r.problemas.length ? el('ul', { class: 'space-y-2' },
                persVendas.map((v) => linha(v, el('span', { class: `${TAG} ${SITUACAO_PERS[v.situacao][1]}` }, SITUACAO_PERS[v.situacao][0]))),
                fora.map(({ v, erro }) => linha(v, el('span', { class: `${TAG} ${COR.erro}` }, 'fica de fora'), erro)),
                r.problemas.map((p) => linha(p, el('span', { class: `${TAG} ${COR.erro}` }, 'fica de fora'), p.erro))) : null,
            persVendas.length ? el('p', { class: 'text-sm text-gray-300 mt-3' },
                (nf ? `${nf} NF-e serão emitidas (não dá para desfazer) e ` : '') +
                `${persVendas.length} etiqueta(s) saem juntas num PDF só.`) : alerta('aviso', 'Nenhuma venda para processar.'),
        );
    } catch (err) {
        $('#persResultado').replaceChildren(alerta('erro', err.message));
    } finally {
        b.disabled = false;
        b.textContent = 'Conferir';
        atualizarPers();
    }
});

$('#btnPersProcessar').addEventListener('click', async () => {
    const b = $('#btnPersProcessar');
    b.disabled = true;
    try {
        const job = await api('processar', { method: 'POST', body: JSON.stringify({ vendas: persVendas.map((v) => String(v.venda)), personalizado: true }) });
        fechar('#modalPersonalizado');
        $('#persTexto').value = '';
        persVendas = [];
        mostrarJob(job);
        iniciarPoll();
        carregarVendas(true);
    } catch (err) {
        $('#persResultado').append(alerta('erro', err.message));
        b.disabled = false;
    }
});

function icone(etapa) {
    const base = 'w-5 h-5 rounded-full inline-flex items-center justify-center text-xs font-bold shrink-0';
    if (etapa === 'pronta') return el('span', { class: `${base} bg-emerald-500 text-white` }, '✓');
    if (etapa === 'erro') return el('span', { class: `${base} bg-red-500 text-white` }, '✕');
    if (etapa === 'fila') return el('span', { class: `${base} border-2 border-dashed border-gray-600` });
    return el('span', { class: `${base} border-[3px] border-blue-900 border-t-blue-400 girando` });
}

function botaoRetentar(job, v) {
    const id = String(v.venda);
    if (job.status === 'gerando') return null;
    const pedido = retentando.has(id);
    const erro = el('span', { class: 'text-xs text-red-400' });
    const b = el('button', { type: 'button', class: CLASSE_BOTAO.replace('py-2 px-4', 'py-1 px-3 text-sm'), disabled: pedido }, pedido ? 'Pedido…' : '↻ Tentar de novo');
    b.addEventListener('click', async () => {
        b.disabled = true;
        b.textContent = 'Pedido…';
        try {
            await api('retentar', { method: 'POST', body: JSON.stringify({ venda: id }) });
            retentando.add(id);
        } catch (err) {
            b.disabled = false;
            b.textContent = '↻ Tentar de novo';
            erro.textContent = err.message;
        }
    });
    return el('div', { class: 'flex items-center gap-2 mt-2 ml-8' }, b, erro);
}

function mostrarJob(job) {
    for (const v of job.vendas) if (v.etapa !== 'erro') retentando.delete(String(v.venda));
    const total = job.vendas.length;
    const feitas = job.vendas.filter((v) => v.etapa === 'pronta' || v.etapa === 'erro').length;
    $('#procTitulo').textContent = job.status === 'gerando' ? 'Gerando os PDFs…' : `Processando ${feitas}/${total}…`;
    const inicio = job.iniciado_em || job.criado_em;
    const min = Math.floor((Date.now() - new Date(inicio)) / 60000);
    $('#procSub').textContent = (job.conta_rotulo ? `${job.conta_rotulo} · ` : '') + `Iniciado às ${new Date(inicio).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}` + (min ? ` · ${min} min` : '');
    $('#procLista').replaceChildren(...job.vendas.map((v) => el('li', { class: 'border border-gray-700 rounded-lg px-3 py-2' },
        el('div', { class: 'flex items-center gap-3' },
            icone(v.etapa),
            el('div', { class: 'flex-1 min-w-0' },
                el('div', {}, v.comprador),
                el('div', { class: 'text-sm text-gray-400' }, `venda ${v.venda}` + (v.nf ? ` · NF ${v.nf}` : ''))),
            el('span', { class: 'text-sm text-gray-400 text-right' }, ETAPAS[v.etapa] || v.etapa)),
        v.erro ? el('div', { class: 'text-sm text-red-400 mt-1 ml-8' }, v.erro) : null,
        v.etapa === 'erro' ? botaoRetentar(job, v) : null,
    )));
    const btn = $('#btnCancelarLote');
    btn.classList.toggle('hidden', job.status === 'gerando');
    btn.disabled = cancelando === job.id;
    btn.textContent = cancelando === job.id ? 'Cancelando…' : 'Cancelar processamento';
    abrir('#modalProcessando');
}

$('#btnCancelarLote').addEventListener('click', () => {
    $('#cancelarErro').replaceChildren();
    abrir('#modalCancelar');
});

$('#btnConfirmarCancelar').addEventListener('click', async () => {
    const b = $('#btnConfirmarCancelar');
    b.disabled = true;
    try {
        await api('cancelar', { method: 'POST', body: '{}' });
        const job = await api('job').catch(() => null);
        cancelando = job ? job.id : null;
        fechar('#modalCancelar');
        if (job) mostrarJob(job);
    } catch (err) {
        $('#cancelarErro').replaceChildren(alerta('erro', err.message));
    } finally {
        b.disabled = false;
    }
});

function iniciarPoll() {
    if (pollJob) return;
    pollJob = setInterval(verificarJob, 3000);
    atualizarBarra();
}

function pararPoll() {
    clearInterval(pollJob);
    pollJob = null;
    atualizarBarra();
}

async function verificarJob() {
    let job;
    try { job = await api('job'); } catch { return; }
    if (!job) { pararPoll(); fechar('#modalProcessando'); return; }
    if (['fila', 'processando', 'gerando'].includes(job.status)) {
        mostrarJob(job);
        iniciarPoll();
        return;
    }
    const acompanhava = pollJob !== null;
    pararPoll();
    fechar('#modalProcessando');
    fechar('#modalCancelar');
    if (job.status === 'cancelado' && acompanhava) {
        cancelando = null;
        carregarVendas(true);
        carregarHistorico();
    }
    if (job.status === 'concluido' && !job.visto) {
        mostrarResultado(job.resultado || {}, job);
        carregarVendas(true);
        carregarHistorico();
    }
}

// ------------------------------------------------------------------ resultado

let jobDoResultado = null;

// Item do estoque de devoluções com o "certo" que dá baixa da quantidade no módulo Estoque.
function itemEstoque(res, m) {
    const chave = `${m.nome}|${m.vendido}|${m.no_estoque}`;
    const texto = el('span', {}, `${m.levando}x ${m.vendido} (${m.nome}) → tem ${m.total}x ${m.no_estoque}`);
    const nota = el('span', { class: 'text-xs text-emerald-400' });
    const botao = el('button', { type: 'button', title: `Dar baixa de ${m.levando}x ${m.no_estoque} no estoque` });
    const marcar = (feito) => {
        botao.className = 'w-6 h-6 shrink-0 rounded-md border inline-flex items-center justify-center text-sm font-bold transition-colors '
            + (feito ? 'bg-emerald-600 border-emerald-600 text-white cursor-default' : 'border-gray-500 text-gray-500 hover:border-emerald-500 hover:text-emerald-400');
        botao.textContent = '✓';
        botao.disabled = feito;
        if (feito) botao.title = 'Baixa já feita no estoque';
    };
    marcar((res.baixas || []).includes(chave));
    botao.addEventListener('click', async () => {
        botao.disabled = true;
        try {
            const r = await fetch('/estoque/api/remover', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ sku: m.no_estoque, qtd: m.levando }),
            });
            const corpo = await r.json().catch(() => null);
            if (!r.ok || !corpo || corpo.error) throw new Error((corpo && corpo.error) || `Erro ${r.status}`);
            const saiu = corpo.removido ?? m.levando;
            texto.textContent = `${m.levando}x ${m.vendido} (${m.nome}) → tinha ${m.total}x ${m.no_estoque}`;
            nota.textContent = `baixa de ${saiu}x`;
            marcar(true);
            res.baixas = [...(res.baixas || []), chave];
            api('baixa', { method: 'POST', body: JSON.stringify({ pasta: res.pasta, chave, feito: true }) }).catch(() => {});
        } catch (err) {
            botao.disabled = false;
            nota.className = 'text-xs text-red-400';
            nota.textContent = err.message;
        }
    });
    return el('li', { class: 'flex items-start gap-2' }, botao, el('div', { class: 'pt-0.5' }, texto, ' ', nota));
}

function mostrarResultado(res, job = null) {
    jobDoResultado = job;
    const erros = res.erros || [];
    $('#resTitulo').textContent = res.pasta ? (erros.length ? 'Pronto, com erros' : 'Pronto') : 'Nenhuma etiqueta gerada';

    const downloads = [];
    if (res.danfe) downloads.push(el('a', { class: CLASSE_PRIMARIO, href: urlArquivo(res.pasta, res.danfe) }, '⬇ DANFEs'));
    if (res.etiquetas) {
        downloads.push(el('a', { class: CLASSE_PRIMARIO, href: urlArquivo(res.pasta, res.etiquetas) }, '⬇ Etiquetas + resumo'));
        downloads.push(el('a', { class: CLASSE_BOTAO, href: urlArquivo(res.pasta, res.etiquetas) + '?so_etiquetas=1' }, '⬇ Etiquetas'));
    }
    $('#resDownloads').replaceChildren(...downloads);

    $('#resErros').replaceChildren(...erros.map((e) => alerta('erro', (e.comprador ? `${e.comprador} (venda ${e.venda}): ` : '') + e.erro)));
    const falhas = job ? erros.filter((e) => e.venda).map((e) => String(e.venda)) : [];
    $('#btnRetentarResultado').textContent = falhas.length === 1 ? '↻ Tentar de novo' : `↻ Tentar de novo (${falhas.length})`;
    $('#btnRetentarResultado').classList.toggle('hidden', !falhas.length);
    $('#btnRetentarResultado').dataset.vendas = falhas.join(',');
    $('#resMensagem').value = res.mensagem || '';
    for (const id of ['#resMensagemTitulo', '#resMensagem', '#btnCopiar']) $(id).classList.toggle('hidden', !res.mensagem);

    const est = res.estoque;
    const blocos = [];
    if (est) {
        blocos.push(el('h3', { class: 'font-semibold text-gray-200 mt-4 mb-2' }, 'Estoque de devoluções'));
        if (est.erro) blocos.push(alerta('aviso', 'Não consegui consultar o estoque: ' + est.erro));
        else if (!est.exatos.length && !est.parecidos.length) blocos.push(el('p', { class: 'text-sm text-gray-400' }, 'Nenhum item das vendas está no estoque de devoluções.'));
        for (const [rotulo, lista] of [['Mesmo SKU', est.exatos], ['Parecido', est.parecidos]]) {
            if (!lista || !lista.length) continue;
            blocos.push(el('div', { class: 'mb-2' },
                el('div', { class: 'text-sm font-semibold text-gray-300' }, rotulo),
                el('ul', { class: 'text-sm space-y-1 mt-1' }, lista.map((m) => itemEstoque(res, m)))));
        }
    }
    $('#resEstoque').replaceChildren(...blocos);
    $('#resAvisos').replaceChildren(...(res.avisos || []).map((a) => alerta('aviso', a)));
    abrir('#modalResultado');
}

$('#btnFecharResultado').addEventListener('click', async () => {
    fechar('#modalResultado');
    if (jobDoResultado) {
        jobDoResultado = null;
        try { await api('visto', { method: 'POST', body: '{}' }); } catch { /* sem problema */ }
    }
});

// Erros do lote que terminou: as vendas vão para um lote novo (o servidor confere se ainda estão pendentes).
$('#btnRetentarResultado').addEventListener('click', async () => {
    const b = $('#btnRetentarResultado');
    const ids = b.dataset.vendas.split(',').filter(Boolean);
    b.disabled = true;
    try {
        if (jobDoResultado) { jobDoResultado = null; await api('visto', { method: 'POST', body: '{}' }).catch(() => {}); }
        const job = await api('processar', { method: 'POST', body: JSON.stringify({ vendas: ids }) });
        fechar('#modalResultado');
        mostrarJob(job);
        iniciarPoll();
        carregarVendas(true);
    } catch (err) {
        $('#resErros').append(alerta('erro', err.message));
    } finally {
        b.disabled = false;
    }
});

$('#btnCopiar').addEventListener('click', async () => {
    const t = $('#resMensagem');
    try { await navigator.clipboard.writeText(t.value); }
    catch { t.select(); document.execCommand('copy'); }
    $('#btnCopiar').textContent = 'Copiada ✓';
    setTimeout(() => { $('#btnCopiar').textContent = 'Copiar mensagem'; }, 1500);
});

// ------------------------------------------------------------------ histórico

let historico = [];

async function carregarHistorico() {
    try { historico = await api('historico'); } catch { /* mantém o que já tinha */ }
    desenharHistorico();
}

const semAcento = (t) => String(t ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

// Vendas do lote que batem com a busca: código da venda ou do pedido, NF ou nome do comprador.
function vendasDaBusca(h, termo) {
    const digitos = termo.replace(/\D/g, '');
    const soNumero = digitos && /^[\d\s.#-]+$/.test(termo);
    return h.vendas.filter((v) => soNumero
        ? [v.venda, ...(v.pedidos || [])].some((c) => String(c).includes(digitos)) || String(v.nf ?? '') === digitos
        : semAcento(v.comprador).includes(semAcento(termo)));
}

function desenharHistorico() {
    const box = $('#historico');
    if (!historico.length) { box.replaceChildren(el('p', { class: 'text-sm text-gray-400' }, 'Nenhum processamento ainda.')); return; }
    const termo = $('#buscaHistorico').value.trim();
    const lotes = historico.map((h) => ({ h, achadas: termo ? vendasDaBusca(h, termo) : [] }))
        .filter(({ achadas }) => !termo || achadas.length);
    if (!lotes.length) { box.replaceChildren(el('p', { class: 'text-sm text-gray-400' }, `Nenhuma venda encontrada para "${termo}" nos últimos 30 dias.`)); return; }
    const botao = CLASSE_BOTAO.replace('py-2 px-4', 'py-1.5 px-3 text-sm');
    box.replaceChildren(...lotes.map(({ h, achadas }) => {
        const linha = `${h.vendas.length} venda(s)` + (h.vendas.some((v) => v.nf) ? ' · NF ' + faixasNf(h.vendas.map((v) => v.nf)) : '');
        return el('div', { class: 'bg-gray-800 border rounded-xl px-4 py-3 ' + (achadas.length ? 'border-blue-500' : 'border-gray-700') + (h.cancelado ? ' opacity-70' : '') },
            el('div', { class: 'flex flex-wrap sm:flex-nowrap justify-between items-center gap-2' },
                el('div', { class: 'min-w-0' },
                    el('div', { class: 'flex items-center gap-2' }, horaCurta(h.criado_em),
                        h.cancelado ? el('span', { class: `${TAG} ${COR.erro}` }, 'Cancelado') : null),
                    el('div', { class: 'text-sm text-gray-400 truncate', title: linha }, linha)),
                el('div', { class: 'flex flex-wrap sm:flex-nowrap gap-2 sm:shrink-0' },
                    h.danfe ? el('a', { class: botao, href: urlArquivo(h.pasta, h.danfe) }, '⬇ DANFEs') : null,
                    h.etiquetas ? el('a', { class: botao, href: urlArquivo(h.pasta, h.etiquetas) }, '⬇ Etiquetas') : null,
                    h.cancelado ? null : el('button', { type: 'button', class: botao, onclick: () => mostrarResultado(h) }, 'Ver mensagem'))),
            achadas.length ? el('ul', { class: 'mt-2 pt-2 border-t border-gray-700 text-sm space-y-0.5' }, achadas.map((v) => el('li', {},
                el('span', { class: 'text-blue-300 font-semibold' }, `→ ${v.comprador}`),
                el('span', { class: 'text-gray-400' }, ` · venda ${v.venda}` + (v.nf ? ` · NF ${v.nf}` : ''))))) : null,
        );
    }));
}

$('#buscaHistorico').addEventListener('input', desenharHistorico);

// [5214, 5212, 5213, 5220] -> "5212 a 5214, 5220"
function faixasNf(nfs) {
    const nums = [...new Set(nfs.filter(Boolean).map(Number))].sort((a, b) => a - b);
    const faixas = [];
    for (const n of nums) {
        const ultima = faixas[faixas.length - 1];
        if (ultima && n === ultima[1] + 1) ultima[1] = n;
        else faixas.push([n, n]);
    }
    return faixas.map(([a, b]) => (a === b ? `${a}` : b === a + 1 ? `${a}, ${b}` : `${a} a ${b}`)).join(', ');
}

// ------------------------------------------------------------------ início

// ------------------------------------------------------------------ contas

function desenharContas() {
    const nav = $('#contas');
    nav.classList.toggle('hidden', contas.length < 2);
    nav.replaceChildren(...contas.map((c) => {
        const sel = c.conta === conta;
        return el('button', {
            type: 'button', 'aria-current': sel ? 'true' : null,
            class: 'flex items-center gap-2 rounded-lg px-3 py-2 text-sm border transition-colors '
                + (sel ? 'border-blue-500 bg-blue-600/20 text-white' : 'border-gray-700 bg-gray-900 text-gray-300 hover:border-blue-500 hover:text-blue-300'),
            onclick: () => trocarConta(c.conta),
        }, el('span', { class: 'font-semibold' }, c.rotulo),
        c.invalido ? el('span', { class: 'text-[11px] text-red-300', title: 'O ML recusou o token: reautorize no ml-tokens' }, '⚠ token') : null);
    }));
}

function trocarConta(nova) {
    if (nova === conta) return;
    conta = nova;
    vendas = [];
    marcadas.clear();
    ocultos.clear();
    OCULTOS_INICIAIS.forEach((c) => ocultos.add(c));
    jaCarregou = false;
    $('#buscaHistorico').value = '';
    historico = [];
    desenharContas();
    desenharLista();
    desenharHistorico();
    carregarVendas();
    carregarHistorico();
}

async function carregarContas() {
    try {
        const r = await api('contas');
        contas = r.contas || [];
        conta = r.padrao || (contas[0] || {}).conta || ''; // sempre começa na conta padrão (JRF)
    } catch { contas = []; }
    desenharContas();
}

(async () => {
    await carregarContas();
    carregarVendas();
    carregarHistorico();
    verificarJob();
})();
setInterval(() => { if (!pollJob && document.visibilityState === 'visible') carregarVendas(); }, 60000);
