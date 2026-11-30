'use strict';
// Página Clonar: anúncios sem a outra opção de venda (Clássico/Premium), criação em lote, GTIN duplicado e formato de venda.
// Usa a base de ferramentas.js.

let clonar = null;           // anúncios sem par + histórico (json)
let margem = null;           // última planilha de margem: mostra a margem do original
const marcadosClonar = new Set();  // códigos marcados para criar em lote
const MAX_CLONAR = 20;

async function carregarClonar() {
    try {
        clonar = await api('clonar');
    } catch (e) {
        ML.toast(e.message, 'erro');
        return;
    }
    renderClonar();
}

async function carregarMargem() {
    try {
        margem = await buscarMargem();
    } catch (e) {
        return; // sem a planilha, a coluna Margem fica com —
    }
    renderClonar();
}

const NOME_SITUACAO_CLONE = {
    ok: ['cravado', 'bg-emerald-900/40 text-emerald-200 border-emerald-500/30'],
    fora: ['sem cravar', 'bg-amber-900/50 text-amber-200 border-amber-500/40'],
    ajustando: ['ajustando', 'border-blue-500/50 text-blue-200'],
    criando: ['criando', 'border-blue-500/50 text-blue-200'],
    parado: ['parado', 'bg-amber-900/50 text-amber-200 border-amber-500/40'],
    erro: ['erro', 'bg-red-900/60 text-red-200 border-red-500/40'],
};

function renderClonar() {
    if (!clonar) return;
    const p = clonar.pares;
    $('#infoClonar').innerHTML = p
        ? `Busca de ${quando(p.gerado)} · ${p.analisados.toLocaleString('pt-BR')} anúncios ativos e pausados` + (p.teste ? ' · <span class="text-amber-300">teste com alguns anúncios</span>' : '')
            + (p.sem_produto ? ` · ${p.sem_produto} sem user product (modelo antigo) ficaram de fora` : '')
            + (p.so_gratis ? ` · ${p.so_gratis} só com itens grátis ficaram de fora` : '')
            + (p.gtin_duplicado ? ` · <span class="text-red-300">${p.gtin_duplicado} com GTIN duplicado</span>` : '')
        : 'Ainda não buscou: use Buscar anúncios sem par.';
    // margem do original na última planilha, quando ele estiver lá
    const daMargem = new Map((margem?.linhas || []).map(l => [l.codigo, l]));
    const busca = $('#buscaClonar').value.trim().toUpperCase();
    const falta = $('#faltaClonar').value, status = $('#statusClonar').value;
    const todas = p ? p.linhas : [];
    // última tentativa de criar de cada anúncio (o histórico vem do mais novo para o mais antigo)
    const ultimaTentativa = new Map();
    for (const h of clonar.historico || []) if (!ultimaTentativa.has(h.original)) ultimaTentativa.set(h.original, h);
    const erroDe = l => { const h = ultimaTentativa.get(l.codigo); return h && h.status === 'erro' ? h : null; };
    const lista = todas.filter(l => (!busca || `${l.codigo} ${l.sku} ${l.titulo}`.toUpperCase().includes(busca))
        && (!falta || l.falta === falta)
        && (!status || (status === 'erro' ? erroDe(l) : l.status === status)));
    $('#contagemClonar').textContent = p ? (lista.length === todas.length ? `(${todas.length})` : `(${lista.length} de ${todas.length})`) : '';
    $('#tabelaClonar').innerHTML = lista.length ? lista.map(l => {
        const m = daMargem.get(l.codigo);
        const margemCel = !m ? '<span class="text-gray-500">—</span>'
            : m.situacao === 'sem' ? '<span class="text-red-300 text-xs">sem custo</span>'
            : pilula(m.situacao === 'gratis' ? 'grátis' : pct(m.margem, 2), COR_MARGEM[m.situacao]);
        const pausado = l.status !== 'active' ? pilula(STATUS[l.status] || l.status, 'border-gray-600 text-gray-400') : '';
        const gtinRuim = l.gtin && !l.gtin.corrigido;
        const erro = erroDe(l);
        const erroPilula = erro ? `<span data-dica="${esc(`Último erro (${quando(erro.inicio)}):\n${(erro.erro || '').replace(/^O ML recusou a criação: /, '')}`)}" tabindex="0" class="cursor-help">${pilula('Erro ao criar', 'bg-red-900/60 text-red-200 border-red-500/40')}</span>` : '';
        const gtinTitulo = l.gtin ? `GTIN ${l.gtin.codigo} também em: ` + l.gtin.outros.map(o => `${o.sku} (${o.codigo})`).join(', ') : '';
        const gtinPilula = !l.gtin ? '' : gtinRuim
            ? `<span data-dica="${esc(gtinTitulo)}" tabindex="0" class="cursor-help">${pilula('GTIN duplicado', 'bg-red-900/60 text-red-200 border-red-500/40')}</span>`
            : `<span data-dica="${esc(gtinTitulo)}" tabindex="0" class="cursor-help">${pilula('GTIN corrigido', 'border-emerald-500/40 text-emerald-300')}</span>`;
        const acao = gtinRuim
            ? `<button type="button" data-gtin="${esc(l.codigo)}" class="${CLASSE_BOTAO} text-sm job whitespace-nowrap" ${jobRodando ? 'disabled' : ''} title="${esc(gtinTitulo)}">🔧 Corrigir GTIN</button>`
            : `<button type="button" data-clonar="${esc(l.codigo)}" class="${CLASSE_BOTAO} text-sm job whitespace-nowrap" ${jobRodando ? 'disabled' : ''}>➕ ${esc(l.falta)}</button>`;
        return `<tr class="border-t border-gray-700/60 align-top">
            <td class="py-2 pr-2">${gtinRuim ? '' : `<input type="checkbox" data-marcar="${esc(l.codigo)}" ${marcadosClonar.has(l.codigo) ? 'checked' : ''} class="w-4 h-4 mt-1 accent-blue-500 cursor-pointer" aria-label="Marcar ${esc(l.sku || l.codigo)}">`}</td>
            <td class="py-2 pr-3 max-w-[13rem] sm:max-w-md">
                <div class="flex flex-wrap items-center gap-2"><span class="font-semibold text-gray-100 break-all sm:break-normal">${l.sku ? esc(l.sku) : '<span class="text-gray-500">(sem SKU)</span>'}</span>${etiquetas(l)}${pausado}${l.catalogo ? pilula('catálogo', 'border-gray-600 text-gray-400') : ''}${gtinPilula}${erroPilula}</div>
                <div class="text-xs truncate">${codigoAnuncio(l.codigo)}<span class="text-gray-500" title="${esc(l.titulo)}"> · ${esc(l.titulo)}</span></div>
            </td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums whitespace-nowrap">${brl(l.preco)}</td>
            <td class="py-2 px-2 sm:px-3 text-right">${margemCel}</td>
            <td class="py-2 pl-2 sm:pl-3 text-right"><div class="flex flex-wrap justify-end gap-2">${erro && erroFormato(erro.erro) ? `<button type="button" data-formato="${esc(l.codigo)}" data-sku="${esc(l.sku)}" class="${CLASSE_BOTAO} text-sm job whitespace-nowrap" ${jobRodando ? 'disabled' : ''} title="Corrigir formato de venda e quantidade e tentar de novo">✏️ Formato</button>` : ''}${acao}</div></td>
        </tr>`;
    }).join('') : `<tr><td colspan="5" class="py-6 text-center text-gray-500">${p ? 'Nenhum anúncio sem par com esses filtros.' : 'Use Buscar anúncios sem par.'}</td></tr>`;
    // marcados que saíram da lista (já clonados) deixam de contar
    const existentes = new Set(todas.map(l => l.codigo));
    for (const c of [...marcadosClonar]) if (!existentes.has(c)) marcadosClonar.delete(c);
    const marcaveis = lista.filter(l => !(l.gtin && !l.gtin.corrigido));
    $('#marcarClonar').checked = marcaveis.length > 0 && marcaveis.slice(0, MAX_CLONAR).every(l => marcadosClonar.has(l.codigo));
    atualizarMarcados();

    const hist = clonar.historico || [];
    $('#historicoClonar').innerHTML = hist.length ? hist.map(h => {
        const [nome, cor] = NOME_SITUACAO_CLONE[h.status] || [h.status, 'border-gray-600 text-gray-400'];
        const avisos = h.avisos || [];
        return `<tr class="border-t border-gray-700/60 align-top">
            <td class="py-2 pr-3">
                <div class="flex flex-wrap items-center gap-2"><span class="font-semibold text-gray-100">${esc(h.sku || '')}</span>
                ${h.tipo_original ? pilula(h.tipo_original, COR_TIPO[h.tipo_original] || '') : ''}<span class="text-gray-500">→</span>${h.tipo_novo ? pilula(h.tipo_novo, COR_TIPO[h.tipo_novo] || '') : ''}</div>
                <div class="text-xs">${codigoAnuncio(h.original)}${h.novo ? ` <span class="text-gray-500">→</span> ${codigoAnuncio(h.novo)}` : ''} <span class="text-gray-500">· ${quando(h.inicio)}</span></div>
                ${avisos.length ? `<ul class="text-xs text-amber-300 mt-1 list-disc pl-4">${avisos.map(a => `<li>${esc(a)}</li>`).join('')}</ul>` : ''}
                ${h.erro ? `<p class="text-xs text-red-300 mt-1">${esc(h.erro)}</p>` : ''}
            </td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums whitespace-nowrap">${h.preco_final != null ? brl(h.preco_final) : brl(h.preco_inicial)}${h.preco_inicial != null && h.preco_final != null && Math.abs(h.preco_final - h.preco_inicial) >= 0.005 ? `<div class="text-[11px] text-gray-500">criado a ${brl(h.preco_inicial)}</div>` : ''}</td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums">${h.margem_final != null ? pct(h.margem_final, 2) : '—'}</td>
            <td class="py-2 pl-2 sm:pl-3 text-right">${pilula(nome, cor)}</td>
        </tr>`;
    }).join('') : '<tr><td colspan="4" class="py-6 text-center text-gray-500">Nenhuma opção de venda criada ainda.</td></tr>';
}

function atualizarMarcados() {
    const n = marcadosClonar.size;
    $('#btnClonarMarcados').textContent = n ? `➕ Criar marcados (${n})` : '➕ Criar marcados';
    $('#btnClonarMarcados').disabled = !n || jobRodando;
}

async function criarMarcados() {
    const linhas = (clonar?.pares?.linhas || []).filter(l => marcadosClonar.has(l.codigo));
    if (!linhas.length) return;
    const faltas = ['Premium', 'Clássico'].map(t => [t, linhas.filter(l => l.falta === t).length]).filter(([, n]) => n)
        .map(([t, n]) => `${n} ${t}`).join(' e ');
    const ok = await ML.confirmar(`Criar ${faltas} no ML (${linhas.length} anúncio${linhas.length > 1 ? 's' : ''})? Cria todos pelo preço da margem alvo e depois confere todos a cada 10 s até cravar a margem.`,
        { titulo: 'Criar marcados', textoConfirmar: 'Criar' });
    if (!ok) return;
    const itens = linhas.map(l => l.codigo);
    marcadosClonar.clear();
    iniciarJob({ tipo: 'clonar', itens });
}

async function criarOpcao(codigo) {
    const l = clonar?.pares?.linhas.find(x => x.codigo === codigo);
    if (!l) return;
    const ok = await ML.confirmar(`Criar o ${l.falta} de ${l.sku || codigo} (${codigo}) no ML? O anúncio novo entra ativo, no envio normal, pelo preço da margem alvo; depois o preço é conferido por alguns minutos até cravar a margem.`,
        { titulo: `Criar ${l.falta}`, textoConfirmar: 'Criar' });
    if (ok) iniciarJob({ tipo: 'clonar', item: codigo });
}

// ----- modal de andamento da criação (um anúncio por linha: fila, girando, ✓ ou ✕)

const ETAPA_CLONE = { fila: 'na fila', criando: 'criando', conferindo: 'conferindo', ok: 'cravado', fora: 'sem cravar', erro: 'erro', parado: 'parado' };

function iconeClone(etapa) {
    const base = 'w-5 h-5 rounded-full inline-flex items-center justify-center text-xs font-bold shrink-0';
    if (etapa === 'ok') return `<span class="${base} bg-emerald-500 text-white" aria-hidden="true">✓</span>`;
    if (etapa === 'erro' || etapa === 'parado') return `<span class="${base} bg-red-500 text-white" aria-hidden="true">✕</span>`;
    if (etapa === 'fora') return `<span class="${base} bg-amber-500 text-gray-900" aria-hidden="true">!</span>`;
    if (etapa === 'fila') return `<span class="${base} border-2 border-dashed border-gray-600" aria-hidden="true"></span>`;
    return `<span class="${base} border-[3px] border-blue-900 border-t-blue-400 animate-spin" aria-hidden="true"></span>`;
}

async function mostrarModalClonar(job) {
    if (!job || !['clonar', 'formato'].includes(job.tipo)) return;
    let andamento = null;
    try { andamento = (await api('clonar/andamento')).andamento; } catch (e) { /* tenta no próximo ciclo */ }
    const codigos = (job.opcoes?.itens || job.opcoes?.item || '').split(',').filter(Boolean);
    // andamento de uma criação anterior: mostra os desta ainda na fila
    if (!andamento || (andamento.inicio || '') < (job.inicio || '')) andamento = null;
    const daLista = new Map((clonar?.pares?.linhas || []).map(l => [l.codigo, l]));
    const itens = andamento ? andamento.itens : codigos.map(c => ({ original: c, etapa: 'fila' }));
    const rodando = job.estado === 'rodando';
    const passoCriar = job.tipo === 'formato' ? 2 : 1;  // no "formato", antes de criar vem a correção
    if (!rodando) itens.forEach(i => { if (['fila', 'criando', 'conferindo'].includes(i.etapa)) i.etapa = 'parado'; });

    const total = itens.length;
    const conta = e => itens.filter(i => i.etapa === e).length;
    const prontos = itens.filter(i => ['ok', 'fora', 'erro', 'parado'].includes(i.etapa)).length;
    const leitura = Math.max(0, ...itens.filter(i => i.etapa === 'conferindo').map(i => i.rodada || 0));
    let titulo;
    if (!rodando) titulo = job.estado === 'ok' ? `Pronto: ${conta('ok')} de ${total} cravado${conta('ok') !== 1 ? 's' : ''}` : (job.estado === 'parado' ? 'Parado' : 'Terminou com erro');
    else if (job.passo < passoCriar) titulo = 'Corrigindo o formato de venda…';
    else if (job.passo > passoCriar) titulo = 'Atualizando a planilha de margem…';
    else if (conta('fila') || conta('criando')) titulo = `Criando ${total - conta('fila')}/${total}…`;
    else titulo = `Conferindo a margem${leitura ? ` · leitura ${leitura} de ${andamento?.rodadas || 10}` : ''}…`;
    $('#clonarTitulo').textContent = titulo;
    const min = Math.floor((Date.now() - new Date(job.inicio)) / 60000);
    $('#clonarSub').textContent = `${prontos} de ${total} terminado${total !== 1 ? 's' : ''} · iniciado às ${new Date(job.inicio).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })}` + (min ? ` · ${min} min` : '');

    $('#clonarLista').innerHTML = itens.map(i => {
        const l = daLista.get(i.original) || {};
        const sku = i.sku || l.sku || i.original;
        const tipo = i.tipo_novo || l.falta || '';
        const valores = i.preco != null && i.etapa !== 'erro'
            ? ` · ${brl(i.preco)}${i.margem != null ? ` · ${pct(i.margem, 2)}` : ''}` : '';
        const rodada = i.etapa === 'conferindo' && i.rodada ? ` (leitura ${i.rodada})` : '';
        const cor = { ok: 'text-emerald-300', fora: 'text-amber-300', erro: 'text-red-300', parado: 'text-red-300' }[i.etapa] || 'text-gray-400';
        return `<li class="border border-gray-700 rounded-lg px-3 py-2">
            <div class="flex items-center gap-3">
                ${iconeClone(i.etapa)}
                <div class="flex-1 min-w-0">
                    <div class="flex flex-wrap items-center gap-2"><span class="font-semibold text-gray-100">${esc(sku)}</span>${tipo ? pilula(tipo, COR_TIPO[tipo] || '') : ''}</div>
                    <div class="text-xs text-gray-400">${esc(i.original)}${i.novo ? ` → ${codigoAnuncio(i.novo)}` : ''}</div>
                </div>
                <span class="text-sm ${cor} text-right whitespace-nowrap">${esc(ETAPA_CLONE[i.etapa] || i.etapa)}${rodada}<span class="tabular-nums">${valores}</span></span>
            </div>
            ${i.erro ? `<div class="text-sm text-red-400 mt-1 ml-8">${esc(i.erro)}</div>` : ''}
            ${!rodando && i.etapa === 'erro' && erroFormato(i.erro) ? `<div class="mt-2 ml-8"><button type="button" data-formato="${esc(i.original)}" data-sku="${esc(sku)}" class="${CLASSE_BOTAO} text-sm">✏️ Corrigir e tentar de novo</button></div>` : ''}
            ${(i.avisos || []).map(a => `<div class="text-xs text-amber-300 mt-1 ml-8">${esc(a)}</div>`).join('')}
        </li>`;
    }).join('');
    $('#clonarRodape').textContent = rodando ? 'Pode fechar esta aba do navegador: a criação continua no servidor.' : (job.estado === 'ok' ? '' : (job.mensagem || ''));
    $('#btnClonarFechar').classList.toggle('hidden', rodando);
    abrirModal('#modalClonar');
}

async function fecharModalClonar() {
    fecharModal('#modalClonar');
    await postJson('job/visto').catch(() => null);
    $('#painelJob').classList.add('hidden');
}

// ----- GTIN duplicado: plano (quem fica e quem perde o GTIN) e correção

let gtinItem = null;

async function abrirPlanoGtin(codigo) {
    let plano;
    try {
        ML.toast('Montando o plano…', 'info');
        plano = (await api('clonar/gtin&item=' + encodeURIComponent(codigo))).plano;
    } catch (e) {
        ML.toast(e.message, 'erro');
        return;
    }
    gtinItem = codigo;
    $('#gtinTitulo').textContent = `Corrigir GTIN ${plano.gtin}`;
    $('#gtinTexto').textContent = plano.texto;
    $('#gtinLista').innerHTML = plano.grupos.map(g => {
        const fica = g.fica, perde = plano.decidido && !g.fica;
        const icone = fica ? '<span class="w-5 h-5 rounded-full inline-flex items-center justify-center text-xs font-bold bg-emerald-500 text-white shrink-0">✓</span>'
            : perde ? '<span class="w-5 h-5 rounded-full inline-flex items-center justify-center text-xs font-bold bg-red-500 text-white shrink-0">✕</span>'
            : '<span class="w-5 h-5 rounded-full inline-flex items-center justify-center text-xs font-bold border-2 border-dashed border-gray-600 shrink-0"></span>';
        const anuncios = g.anuncios.map(a => `${codigoAnuncio(a.codigo)}${a.catalogo ? ' <span class="text-gray-500">(catálogo)</span>' : ''}`).join(' · ');
        return `<li class="border border-gray-700 rounded-lg px-3 py-2">
            <div class="flex items-center gap-3">${icone}
                <div class="flex-1 min-w-0">
                    <div class="flex flex-wrap items-center gap-2"><span class="font-semibold text-gray-100">${esc(g.sku || '(sem SKU)')}</span>${g.kit ? pilula('kit', 'border-gray-600 text-gray-400') : ''}${g.alvo ? pilula('o que você quer clonar', 'border-blue-500/50 text-blue-200') : ''}</div>
                    <div class="text-xs text-gray-400">${anuncios}</div>
                    <div class="text-xs text-gray-500">${esc(g.dominio || '')} · categoria ${esc(g.categoria || '')}</div>
                </div>
                <span class="text-sm text-right ${fica ? 'text-emerald-300' : perde ? 'text-red-300' : 'text-gray-400'}">${fica ? 'fica com o GTIN' : perde ? `perde o GTIN<div class="text-xs text-gray-400">${esc(g.motivo)}</div>` : ''}</span>
            </div>
        </li>`;
    }).join('');
    $('#btnGtinCorrigir').classList.toggle('hidden', !plano.decidido);
    $('#btnGtinCorrigir').disabled = jobRodando;
    abrirModal('#modalGtin');
}

// ----- formato de venda e quantidade (erro UNITS_PER_PACK, com "Kit" ou com "Unidade")

const erroFormato = texto => /UNITS_PER_PACK|Quantidade de embalagens/i.test(texto || '');
let formatoItem = null;

function abrirFormato(codigo, sku) {
    formatoItem = codigo;
    // sugestão pelo SKU: kit soma as peças ("A+2xB" = 3); peça única = Unidade 1
    const partes = String(sku || '').split('+').map(p => p.trim()).filter(Boolean);
    const qtd = partes.reduce((s, p) => s + (parseInt((p.match(/^(\d+)\s*[xX]/) || [])[1], 10) || 1), 0) || 1;
    const kit = partes.length > 1 || qtd > 1;
    $('#formatoTitulo').textContent = `Formato de venda · ${sku || codigo}`;
    $('#formatoSub').textContent = codigo;
    $('#formatoTipo').value = kit ? 'pack' : 'unidade';
    $('#formatoQtd').value = kit ? qtd : 1;
    abrirModal('#modalFormato');
    $('#formatoQtd').focus();
}

async function salvarFormato(e) {
    e.preventDefault();
    const qtd = parseInt($('#formatoQtd').value, 10);
    if (!(qtd >= 1 && qtd <= 100)) { ML.toast('Quantidade de 1 a 100.', 'aviso'); return; }
    fecharModal('#modalFormato');
    if ($('#modalClonar').classList.contains('flex')) await fecharModalClonar();
    iniciarJob({ tipo: 'formato', item: formatoItem, formato: $('#formatoTipo').value, qtd });
}

// ===================================================================== eventos

function ligarEventos() {
    $('#btnPares').addEventListener('click', () => iniciarJob({ tipo: 'pares' }));
    ['#buscaClonar', '#faltaClonar', '#statusClonar'].forEach(s => $(s).addEventListener('input', renderClonar));
    $('#tabelaClonar').addEventListener('click', e => {
        const b = e.target.closest('[data-clonar]');
        if (b && !b.disabled) criarOpcao(b.dataset.clonar);
        const g = e.target.closest('[data-gtin]');
        if (g && !g.disabled) abrirPlanoGtin(g.dataset.gtin);
    });
    $('#tabelaClonar').addEventListener('change', e => {
        const c = e.target.closest('[data-marcar]');
        if (!c) return;
        if (c.checked && marcadosClonar.size >= MAX_CLONAR) {
            c.checked = false;
            ML.toast(`Até ${MAX_CLONAR} anúncios por vez.`, 'aviso');
            return;
        }
        if (c.checked) marcadosClonar.add(c.dataset.marcar);
        else marcadosClonar.delete(c.dataset.marcar);
        atualizarMarcados();
    });
    $('#marcarClonar').addEventListener('change', e => {
        const visiveis = $$('#tabelaClonar [data-marcar]').map(c => c.dataset.marcar);
        if (e.target.checked) {
            for (const c of visiveis) {
                if (marcadosClonar.size >= MAX_CLONAR) { ML.toast(`Marquei ${MAX_CLONAR}: é o máximo por vez.`, 'aviso'); break; }
                marcadosClonar.add(c);
            }
        } else {
            for (const c of visiveis) marcadosClonar.delete(c);
        }
        renderClonar();
    });
    $('#btnClonarMarcados').addEventListener('click', criarMarcados);
    $('#btnClonarFechar').addEventListener('click', fecharModalClonar);
    $('#btnGtinCancelar').addEventListener('click', () => fecharModal('#modalGtin'));
    $('#btnFormatoCancelar').addEventListener('click', () => fecharModal('#modalFormato'));
    $('#formFormato').addEventListener('submit', salvarFormato);
    // o botão aparece na lista e no modal de andamento (conteúdo redesenhado): um ouvinte só
    document.addEventListener('click', e => {
        const b = e.target.closest('[data-formato]');
        if (b && !b.disabled) abrirFormato(b.dataset.formato, b.dataset.sku);
    });
    $('#btnGtinCorrigir').addEventListener('click', () => {
        fecharModal('#modalGtin');
        if (gtinItem) iniciarJob({ tipo: 'gtin', item: gtinItem });
    });
}

FERRAMENTAS.aoMudarJob = () => { if (clonar) atualizarMarcados(); };  // "Criar marcados" só com algo marcado
FERRAMENTAS.aoAcompanhar = mostrarModalClonar;
FERRAMENTAS.aoTerminar = async tipo => {
    if (tipo === 'clonar' || tipo === 'formato') await Promise.all([carregarClonar(), carregarMargem()]);
    else if (tipo === 'pares' || tipo === 'gtin') await carregarClonar();
    else if (!['mudanca_baixar', 'teste'].includes(tipo)) await carregarMargem();
};

(async () => {
    ligarEventos();
    if (!await iniciarFerramentas()) return;
    await Promise.all([carregarClonar(), carregarMargem()]);
})();
