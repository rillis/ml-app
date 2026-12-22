'use strict';
// Página Margem: a planilha de margem (sub-aba Margem), o Simulador e a engrenagem (tabelas e requisições por segundo).
// Usa a base de ferramentas.js.

const LIMITE_LINHAS = 300;

let margem = null;           // última planilha de custo (json)
let divergentes = new Map(); // código -> frete/adc que o painel do ML cobra (data/frete-divergente.json)
let ordem = { campo: 'dmeta', dir: -1 };  // padrão: mais longe da meta primeiro
let mostrarTodosMargem = false;

// ===================================================================== sub-abas (Margem e Simulador)

// Endereços antigos da aba Margem (#clonar, #mudanca, #tabelas...) levam para o lugar novo
const HASH_ANTIGO = { clonar: '/clonar/', mudanca: '/mudanca/' };

function abrirAba(aba) {
    if (!$(`[data-secao="${aba}"]`)) aba = 'margem';
    $$('[data-secao]').forEach(s => s.classList.toggle('hidden', s.dataset.secao !== aba));
    $$('#abas [data-aba]').forEach(b => {
        const ativa = b.dataset.aba === aba;
        b.className = `shrink-0 whitespace-nowrap px-3 py-1.5 rounded-lg text-sm font-semibold transition-colors ${ativa ? 'bg-gray-700 text-white' : 'text-gray-400 hover:bg-gray-800 hover:text-white'}`;
        b.setAttribute('aria-current', ativa ? 'page' : 'false');
    });
    if (history.replaceState) history.replaceState(null, '', aba === 'margem' ? location.pathname : '#' + aba);
    if (aba === 'simulador') $('#simSku').focus();
}

// ===================================================================== estado (margem alvo e buscas)

function mostrarEstado() {
    const c = estado.coleta;
    const parada = c && !c.concluida;
    $('#btnAtualizar').textContent = parada ? `▶️ Continuar a atualização (${c.feitos}/${c.total})` : '🔄 Atualizar margens';
    $('#btnDoZero').classList.toggle('hidden', !parada);
    const p = estado.partes;
    $('#infoMetas').innerHTML = `Margem alvo <strong class="text-gray-200">${pctMeta(estado.meta)}</strong>`
        + ` <span class="text-gray-500">= lucro ${pctMeta(p.lucro)} + gordura ${pctMeta(p.gordura)} + imposto ${pctMeta(p.imposto)}</span>`;
    $('#campoColeta').innerHTML = estado.coletas.length
        ? estado.coletas.map((x, i) => `<option value="${esc(x.nome)}">${esc(x.nome)} (${quando(x.quando)})${i === 0 ? ' · mais recente' : ''}</option>`).join('')
        : '<option value="">Nenhuma busca ainda</option>';
    $('#campoRps').value = String(estado.rps).replace('.', ',');
}

async function recarregarEstado() {
    await carregarEstado();
    mostrarEstado();
}

async function salvarConfig(dados, sucesso) {
    try {
        await postJson('config', dados);
        await recarregarEstado();
        ML.toast(sucesso, 'sucesso');
        return true;
    } catch (e) {
        ML.toast(e.message, 'erro');
        return false;
    }
}

// ===================================================================== margem

async function carregarMargem() {
    try {
        const [m, d] = await Promise.all([buscarMargem(), api('frete-divergente').catch(() => null)]);
        margem = m;
        if (d) divergentes = new Map(d.anuncios.map(x => [x.codigo, x]));
    } catch (e) {
        ML.toast(e.message, 'erro');
        return;
    }
    renderMargem();
}

function renderMargem() {
    const sub = $('#subtitulo');
    if (!margem) {
        sub.textContent = 'Nenhuma planilha de margem ainda.';
        $('#infoColeta').textContent = 'Use Atualizar margens para buscar os anúncios no ML.';
        $('#resumoMargem').innerHTML = '';
        $('#tabelaMargem').innerHTML = '<tr><td colspan="8" class="py-6 text-center text-gray-500">Nenhuma planilha ainda.</td></tr>';
        $('#baixarMargem').classList.add('hidden');
        return;
    }
    // filtros de tipo e envio só aparecem quando a planilha tem a informação
    $('#tipoMargem').classList.toggle('hidden', !margem.linhas.some(l => l.tipo));
    $('#envioMargem').classList.toggle('hidden', !margem.linhas.some(l => l.envio));
    sub.textContent = `Planilha de ${quando(margem.gerado)} · busca no ML de ${quando(margem.coleta_data)}`;
    $('#infoColeta').innerHTML = `Busca no ML de <strong class="text-gray-200">${quando(margem.coleta_data)}</strong> · ${margem.linhas.length.toLocaleString('pt-BR')} anúncios`
        + (margem.meta !== estado?.meta || (margem.imposto || 0) !== (estado?.partes.imposto || 0) ? ' · <span class="text-amber-300">margem alvo mudou: recalcule</span>' : '');
    // cálculo de antes do sugerido por faixa: a caixa aparece desativada até o próximo Recalcular
    const novo = !!margem.planilha_simples;
    $('#sugestaoFaixa').disabled = !novo;
    $('#rotuloFaixa').classList.remove('hidden');
    $('#rotuloFaixa').classList.toggle('opacity-50', !novo);
    $('#rotuloFaixa').title = novo ? $('#rotuloFaixa').dataset.titulo : 'Este cálculo é de antes do sugerido por faixa e mostra o jeito antigo: use Recalcular para ter os dois.';
    if (margem.aviso_faixas) $('#infoColeta').innerHTML += ` · <span class="text-amber-300" title="${esc(margem.aviso_faixas)}">parte do sugerido ficou do jeito antigo (sem resposta do ML)</span>`;
    linkPlanilha();
    $('#baixarMargem').classList.remove('hidden');

    const conta = s => margem.linhas.filter(l => l.situacao === s).length;
    const tol = margem.tolerancia;
    $('#resumoMargem').innerHTML = [
        cartao('Anúncios', margem.linhas.length.toLocaleString('pt-BR'), `${conta('gratis')} só com itens grátis`),
        cartao('Abaixo da meta', conta('abaixo'), `margem &lt; ${pctMeta(margem.meta - tol)}`, conta('abaixo') ? 'border-red-500/60' : ''),
        cartao('Na meta', conta('na'), `${pctMeta(margem.meta - tol)} a ${pctMeta(margem.meta + tol)}`),
        cartao('Acima da meta', conta('acima'), `margem &gt; ${pctMeta(margem.meta + tol)}`, conta('acima') ? 'border-amber-500/60' : ''),
        cartao('Sem custo', conta('sem'), 'SKU sem preço na tabela', conta('sem') ? 'border-red-500/60' : ''),
    ].join('');
    renderTabelaMargem();
}

// Sugerido por faixa de preço (padrão) ou do jeito antigo, conforme a caixa ao lado do ⬇️ Planilha
const porFaixa = () => !margem?.planilha_simples || $('#sugestaoFaixa').checked;
const sugeridoDe = l => porFaixa() ? l.preco_sugerido : l.preco_sugerido_simples;
const diferencaDe = l => porFaixa() ? l.diferenca : l.diferenca_simples;

function linkPlanilha() {
    $('#baixarMargem').href = urlPlanilha('margem', porFaixa() ? margem.planilha : margem.planilha_simples);
}

function tituloSugerido(l) {
    if (l.preco_sugerido == null || l.preco_sugerido_simples == null || Math.abs(l.preco_sugerido - l.preco_sugerido_simples) < 0.005) return '';
    const faixa = `taxa ${pct(l.taxa_sug)} e envio ${brl(l.envio_sug)}` + (l.piso_sug ? `, no degrau de ${brl(l.piso_sug)}` : '');
    return porFaixa() ? `Pela faixa do sugerido: ${faixa}. Jeito antigo: ${brl(l.preco_sugerido_simples)}`
        : `Pela faixa de preço seria ${brl(l.preco_sugerido)} (${faixa})`;
}

function linhasFiltradas() {
    const busca = $('#buscaMargem').value.trim().toUpperCase();
    const marcadas = new Set($$('#opcoesMargem input:checked').map(c => c.value));
    const status = $('#statusMargem').value;
    const tipo = $('#tipoMargem').value;
    const envio = $('#envioMargem').value;
    const lista = margem.linhas.filter(l =>
        (!tipo || l.tipo === tipo) && (!envio || l.envio === envio) &&
        (!busca || `${l.codigo} ${l.sku} ${l.titulo}`.toUpperCase().includes(busca))
        && marcadas.has(l.situacao)
        && (!status || (status === 'outros' ? !['active', 'paused'].includes(l.status) : l.status === status)));
    const { campo, dir } = ordem;
    const valor = campo === 'diferenca' ? diferencaDe : l => l[campo];
    return lista.sort((a, b) => {
        const x = valor(a), y = valor(b);
        if (x == null && y == null) return 0;
        if (x == null) return 1; // vazios sempre no fim
        if (y == null) return -1;
        return (typeof x === 'string' ? x.localeCompare(y, 'pt-BR') : x - y) * dir;
    });
}

// Diferença para a meta em pontos percentuais: 0,35 pp
const pp = n => (n * 100).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' pp';
const COR_DMETA = { abaixo: 'text-red-300', na: 'text-gray-400', acima: 'text-amber-300' };

function diferenca(valor, base) {
    if (valor == null) return '';
    if (Math.abs(valor) < 0.005) return '<div class="text-[11px] text-gray-500">igual</div>';
    const cor = valor > 0 ? 'text-red-300' : 'text-sky-300';
    return `<div class="text-[11px] ${cor} tabular-nums">${valor > 0 ? '+' : '−'}${brl(Math.abs(valor)).replace('R$', '').trim()} (${pct(Math.abs(valor) / base)})</div>`;
}

function renderTabelaMargem() {
    if (!margem) return;
    const lista = linhasFiltradas();
    const visiveis = mostrarTodosMargem ? lista : lista.slice(0, LIMITE_LINHAS);
    $('#contagemMargem').textContent = lista.length === margem.linhas.length ? '' : `(${lista.length} de ${margem.linhas.length})`;
    const mais = $('#btnMaisMargem');
    mais.classList.toggle('hidden', visiveis.length >= lista.length);
    mais.textContent = `Mostrar todos (${lista.length.toLocaleString('pt-BR')})`;
    $$('th[data-ordem]').forEach(th => {
        th.querySelector('.seta')?.remove();
        if (th.dataset.ordem === ordem.campo) th.insertAdjacentHTML('beforeend', `<span class="seta text-blue-400"> ${ordem.dir > 0 ? '▲' : '▼'}</span>`);
    });
    $('#tabelaMargem').innerHTML = visiveis.length ? visiveis.map(l => {
        const status = l.status && l.status !== 'active' ? pilula(STATUS[l.status] || l.status, 'border-gray-600 text-gray-400') : '';
        const margemCel = l.situacao === 'sem'
            ? `<span class="text-red-300 text-xs" title="${esc(l.como)}">sem custo</span>`
            : pilula(l.situacao === 'gratis' ? 'grátis' : pct(l.margem, 2), COR_MARGEM[l.situacao]);
        return `<tr class="border-t border-gray-700/60 align-top">
            <td class="py-2 pr-2 sm:pr-3 max-w-[11rem] sm:max-w-sm">
                <div class="flex flex-wrap items-center gap-2">
                    <span class="font-semibold text-gray-100 break-all sm:break-normal">${l.sku ? esc(l.sku) : '<span class="text-gray-500">(sem SKU)</span>'}</span>${etiquetas(l)}${status}${iconeDivergente(l)}<button type="button" data-editar="${esc(l.codigo)}" class="job text-xs px-1 rounded text-gray-500 hover:text-blue-300 hover:bg-gray-700 disabled:opacity-40" ${jobRodando ? 'disabled' : ''} title="Editar preço, tarifa, frete e adc à mão" aria-label="Editar ${esc(l.sku || l.codigo)}">✏️</button>
                </div>
                <div class="text-xs truncate">${codigoAnuncio(l.codigo)}<span class="text-gray-500" title="${esc(l.titulo)}"> · ${esc(l.titulo)}</span></div>
                ${l.situacao === 'sem' ? `<div class="text-xs text-red-300">${esc(l.como)}</div>` : ''}
            </td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums whitespace-nowrap" title="Taxa ${pct(l.taxa)} · frete ${brl(l.frete)} · adicional ${brl(l.adc)}">${brl(l.preco)}</td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums whitespace-nowrap hidden sm:table-cell" title="${brl(l.preco)} − taxa ${brl(l.preco * l.taxa)} (${pct(l.taxa)}) − frete ${brl(l.frete)} − adicional ${brl(l.adc)}">${brl(l.recebe)}</td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums whitespace-nowrap hidden md:table-cell" title="Sem desconto: ${brl(l.custo)}">${brl(l.custo_desc)}</td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums whitespace-nowrap hidden sm:table-cell ${l.lucro < 0 ? 'text-red-300' : ''}" title="Você recebe ${brl(l.recebe)} − custo ${brl(l.custo_desc)} = ${brl(l.lucro)}. Depois do imposto (${brl(l.imposto || 0)}): ${brl(l.lucro_liquido ?? l.lucro)}">${brl(l.lucro)}</td>
            <td class="py-2 px-2 sm:px-3 text-right">${margemCel}</td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums whitespace-nowrap" title="${esc(tituloSugerido(l))}">${sugeridoDe(l) == null ? '—' : brl(sugeridoDe(l)) + (tituloSugerido(l) ? '<span class="text-sky-300" aria-hidden="true"> •</span>' : '')}${diferenca(diferencaDe(l), l.preco)}</td>
            <td class="py-2 pl-2 sm:pl-3 text-center tabular-nums whitespace-nowrap ${COR_DMETA[l.situacao] || 'text-gray-500'}" title="${l.dmeta == null ? '' : `Margem ${pct(l.margem, 2)} ${l.margem < margem.meta ? 'abaixo' : 'acima'} da meta ${pctMeta(margem.meta)}`}">${l.dmeta == null ? '—' : pp(l.dmeta)}</td>
        </tr>`;
    }).join('') : '<tr><td colspan="8" class="py-6 text-center text-gray-500">Nenhum anúncio com esses filtros.</td></tr>';
}

async function carregarTeste() {
    const area = $('#resultadoTeste');
    let r;
    try {
        r = (await api('margem/teste')).resultado;
    } catch (e) {
        return;
    }
    if (!r) { area.innerHTML = ''; return; }
    area.innerHTML = `<div class="bg-gray-900 border border-gray-700 rounded-lg p-3 text-sm">
        <div class="flex flex-wrap justify-between gap-2 mb-2"><span class="text-gray-400">Último teste: ${quando(r.gerado)}</span>
        <a class="text-blue-400 hover:text-blue-300" href="${urlPlanilha('margem', r.planilha)}">⬇️ ${esc(r.planilha)}</a></div>
        ${r.linhas.map(l => `<div class="flex flex-wrap justify-between gap-2 border-t border-gray-800 py-1">
            <span><span class="text-gray-200 font-semibold">${esc(l.sku || '(sem SKU)')}</span> <span class="text-gray-500">${esc(l.codigo)}</span></span>
            <span class="tabular-nums text-gray-300">${brl(l.preco)} · margem ${l.custo == null ? 'sem custo' : pct(l.margem, 2)} · sugerido ${brl(l.preco_sugerido)}</span>
        </div>`).join('')}</div>`;
}

async function carregarPlanilhas() {
    const ul = $('#planilhasMargem');
    try {
        const { planilhas } = await api('planilhas/margem');
        ul.innerHTML = planilhas.length ? planilhas.map(p => `<li class="flex justify-between gap-3">
            <a class="text-blue-400 hover:text-blue-300 break-all" href="${urlPlanilha('margem', p.nome)}">${esc(p.nome)}</a>
            <span class="text-gray-500 whitespace-nowrap">${quando(p.quando)}</span></li>`).join('') : '<li class="text-gray-500">Nenhuma planilha.</li>';
    } catch (e) {
        ul.innerHTML = `<li class="text-red-300">${esc(e.message)}</li>`;
    }
}

async function atualizarMargens() {
    const c = estado && estado.coleta;
    if (c && !c.concluida) {
        // mesmo status da busca parada: com outro status a coleta descartaria o progresso
        return iniciarJob({ tipo: 'atualizar', status: c.status });
    }
    const ok = await ML.confirmar('Busca todos os anúncios no ML e gera a planilha de margem. Leva alguns minutos.', { titulo: 'Atualizar margens', textoConfirmar: 'Atualizar' });
    if (ok) iniciarJob({ tipo: 'atualizar', status: 'todos' });
}

// ----- frete/adc divergente: o painel do ML usa medidas próprias que a API não mostra (só aviso visual)

function iconeDivergente(l) {
    const d = divergentes.get(l.codigo);
    if (!d) return '';
    const campo = d.campo === 'adc' ? 'adc' : 'frete';
    const nome = campo === 'adc' ? 'Adc' : 'Frete';
    const atual = l[campo];
    const corrigido = atual != null && Math.abs(atual - d.painel) < 0.005;
    const medida = d.medida_ml ? ` (${d.medida_ml})` : '';  // "medidas próprias (39x34x17 cm, 3,84 kg)"
    const texto = corrigido
        ? `${nome} corrigido à mão: ${brl(atual)}, o valor do painel do ML, que usa medidas próprias${medida}. A próxima busca desfaz e volta o valor da API.`
        : `${nome} pode estar errado: o painel do ML usa medidas próprias${medida} e cobra ${brl(d.painel)}; a API traz ${brl(atual ?? d.api)}. Corrija com ✏️.`;
    const extra = [d.obs, d.conferido ? `Conferido em ${d.conferido.split('-').reverse().join('/')}.` : ''].filter(Boolean).join(' ');
    const cor = corrigido ? 'border-gray-500 text-gray-400' : 'border-amber-400 text-amber-300 bg-amber-900/30';
    return `<span data-dica="${esc(texto + (extra ? '\n' + extra : ''))}" tabindex="0" aria-label="${esc(texto)}" class="inline-flex items-center justify-center w-4 h-4 rounded-full border text-[10px] font-bold italic font-serif cursor-help ${cor}">i</span>`;
}

// ----- edição à mão de um anúncio

let editando = null;
const numBR = v => String(+(+v).toFixed(4)).replace('.', ',');

function abrirEdicao(codigo) {
    const l = margem?.linhas.find(x => x.codigo === codigo);
    if (!l) return;
    editando = l;
    $('#editarTitulo').textContent = `Editar ${l.sku || codigo}`;
    $('#editarSub').innerHTML = `${esc(codigo)} · ${esc(l.titulo || '')}`;
    $('#editarPreco').value = numBR(l.preco);
    $('#editarTaxa').value = numBR(l.taxa * 100);
    $('#editarFrete').value = numBR(l.frete);
    $('#editarAdc').value = numBR(l.adc);
    previaEdicao();
    abrirModal('#modalEditar');
    $('#editarFrete').focus();
}

// margem com os valores digitados (mesma conta da planilha)
function previaEdicao() {
    const l = editando;
    const p = lerNum($('#editarPreco').value), t = lerNum($('#editarTaxa').value) / 100;
    const f = lerNum($('#editarFrete').value), a = lerNum($('#editarAdc').value);
    if ([p, t, f, a].some(Number.isNaN) || p <= 0) { $('#editarPrevia').textContent = 'Preencha os quatro valores com números.'; return; }
    const recebe = p * (1 - t) - f - a;
    if (l.custo_desc == null) { $('#editarPrevia').textContent = `Você recebe ${brl(recebe)} · sem custo na tabela`; return; }
    const lucro = recebe - l.custo_desc, m = lucro / p;
    const cor = m < margem.meta - margem.tolerancia ? 'text-red-300' : m > margem.meta + margem.tolerancia ? 'text-amber-300' : 'text-emerald-300';
    $('#editarPrevia').innerHTML = `Você recebe ${brl(recebe)} · lucro ${brl(lucro)} · margem <strong class="${cor}">${pct(m, 2)}</strong> <span class="text-gray-500">(antes ${pct(l.margem, 2)})</span>`;
}

async function salvarEdicao(e) {
    e.preventDefault();
    const l = editando;
    const novos = { preco: lerNum($('#editarPreco').value), taxa: lerNum($('#editarTaxa').value), frete: lerNum($('#editarFrete').value), adc: lerNum($('#editarAdc').value) };
    if (Object.values(novos).some(Number.isNaN)) { ML.toast('Preencha os quatro valores com números.', 'aviso'); return; }
    // manda só o que mudou
    const atuais = { preco: l.preco, taxa: l.taxa * 100, frete: l.frete, adc: l.adc };
    const dados = { tipo: 'editar', item: l.codigo };
    for (const k of Object.keys(novos)) if (Math.abs(novos[k] - atuais[k]) > 0.00001) dados[k] = novos[k];
    if (Object.keys(dados).length === 2) { ML.toast('Nada mudou.', 'info'); return; }
    fecharModal('#modalEditar');
    iniciarJob(dados);
}

// ----- importação do CSV da extensão: mostra as diferenças e, confirmando, grava como edição à mão

let importacao = null;

async function enviarCsv(input) {
    const arquivo = input.files[0];
    input.value = '';  // escolher o mesmo arquivo de novo também dispara
    if (!arquivo) return;
    const dados = new FormData();
    dados.append('arquivo', arquivo);
    $('#btnImportar').disabled = true;
    try {
        importacao = await api('margem/importar', { method: 'POST', body: dados });
    } catch (e) {
        ML.toast(e.message, 'erro');
        return;
    } finally {
        $('#btnImportar').disabled = jobRodando;
    }
    mostrarImportacao(arquivo.name);
}

function mostrarImportacao(nome) {
    const r = importacao, n = r.mudancas.length;
    $('#importarSub').textContent = `${nome} · ${r.total} anúncios no CSV · ` + (n ? `${n} com diferença` : 'nenhuma diferença');
    const porCodigo = new Map((margem?.linhas || []).map(l => [l.codigo, l]));
    const margemCom = (v, l) => l?.custo_desc == null || l.so_gratis ? null : (v.preco * (1 - v.taxa / 100) - v.frete - v.adc - l.custo_desc) / v.preco;
    const celula = (m, k, formato) => Math.abs(m.antes[k] - m.depois[k]) < 0.00001
        ? `<td class="py-2 px-2 text-right text-gray-500">${formato(m.depois[k])}</td>`
        : `<td class="py-2 px-2 text-right"><span class="text-gray-500 line-through">${formato(m.antes[k])}</span><br><strong class="text-amber-200">${formato(m.depois[k])}</strong></td>`;
    const taxa = v => numBR(v) + '%';
    const linhas = r.mudancas.map(m => {
        const l = porCodigo.get(m.item);
        return `<tr class="border-t border-gray-700 align-top">
            <td class="py-2 pr-2"><strong class="text-gray-100">${esc(m.sku || '(sem SKU)')}</strong><br><span class="text-xs">${codigoAnuncio(m.item)}</span></td>
            ${celula(m, 'preco', brl)}${celula(m, 'taxa', taxa)}${celula(m, 'frete', brl)}${celula(m, 'adc', brl)}
            <td class="py-2 pl-2 text-right whitespace-nowrap"><span class="text-gray-500">${pct(margemCom(m.antes, l), 2)}</span><br>${pct(margemCom(m.depois, l), 2)}</td></tr>`;
    }).join('');
    const aviso = (titulo, itens) => itens.length ? `<details class="mt-3 text-sm text-amber-300"><summary class="cursor-pointer">${titulo}</summary><p class="mt-1 text-xs text-gray-400 break-words">${itens.map(esc).join('<br>')}</p></details>` : '';
    $('#importarCorpo').innerHTML = (n ? `<table class="w-full min-w-[36rem] text-sm tabular-nums"><thead class="text-xs uppercase text-gray-400"><tr>
            <th class="text-left pb-2">Anúncio</th><th class="text-right pb-2 px-2">Preço</th><th class="text-right pb-2 px-2">Tarifa</th><th class="text-right pb-2 px-2">Frete</th><th class="text-right pb-2 px-2">Adc</th><th class="text-right pb-2 pl-2">Margem</th></tr></thead><tbody>${linhas}</tbody></table>`
        : '<p class="text-sm text-emerald-300">A última busca já está igual ao CSV.</p>')
        + aviso(`${r.fora.length} do CSV fora da última busca (não importados: use Só alguns com eles antes)`, r.fora)
        + aviso(`${r.problemas.length} com valor faltando ou inválido (esse valor fica como está)`, r.problemas.map(p => `${p.codigo}: ${p.motivo}`))
        + (r.sem_csv ? `<p class="mt-3 text-sm text-gray-400">${r.sem_csv} da última busca não estão no CSV e ficam como estão.</p>` : '');
    const b = $('#btnImportarAplicar');
    b.textContent = `Aplicar ${n} e recalcular`;
    b.classList.toggle('hidden', !n);
    $('#btnImportarCancelar').textContent = n ? 'Cancelar' : 'Fechar';
    abrirModal('#modalImportar');
    (n ? b : $('#btnImportarCancelar')).focus();
}

// ===================================================================== engrenagem: tabelas e requisições por segundo

async function carregarTabelas() {
    try {
        const t = await api('tabelas');
        Object.entries(t).forEach(([nome, info]) => {
            const el = $(`[data-tabela="${nome}"] .info`);
            if (!info.existe) el.innerHTML = '<span class="text-red-300">Arquivo não encontrado.</span>';
            else if (info.erro) el.innerHTML = `<span class="text-red-300">Não consegui ler: ${esc(info.erro)}</span>`;
            else el.textContent = `${info.linhas.toLocaleString('pt-BR')} ${nome === 'precos' ? 'SKUs com preço' : 'apelidos'} · alterada em ${quando(info.quando)}`;
        });
    } catch (e) {
        ML.toast(e.message, 'erro');
    }
}

function abrirAjustes() {
    abrirModal('#modalAjustes');
    carregarTabelas();
}

async function trocarTabela(nome, input) {
    const arquivo = input.files[0];
    input.value = '';
    if (!arquivo) return;
    const ok = await ML.confirmar(`Trocar o ${nome}.xlsx pelo arquivo "${arquivo.name}"? A versão atual fica guardada no servidor.`, { titulo: 'Trocar tabela', textoConfirmar: 'Trocar' });
    if (!ok) return;
    const dados = new FormData();
    dados.append('arquivo', arquivo);
    try {
        await api(`tabelas/${nome}`, { method: 'POST', body: dados });
        await carregarTabelas();
        ML.toast(`${nome}.xlsx trocada.`, 'sucesso');
        if (margem && !jobRodando && await ML.confirmar('Recalcular a margem agora com a tabela nova? Não busca no ML.', { titulo: 'Recalcular', textoConfirmar: 'Recalcular' })) {
            fecharModal('#modalAjustes');
            iniciarJob({ tipo: 'recalcular' });
        }
    } catch (e) {
        ML.toast(e.message, 'erro');
    }
}

// ===================================================================== simulador

// Preço sugerido de um SKU com taxa, frete e adc digitados; mostra o custo de cada parte do SKU
async function simular() {
    const caixa = $('#resultadoSimular');
    let r;
    try {
        r = await postJson('simular', { sku: $('#simSku').value, taxa: $('#simTaxa').value, frete: $('#simFrete').value, adc: $('#simAdc').value });
    } catch (erro) {
        caixa.innerHTML = `<p class="text-sm text-red-300">${esc(erro.message)}</p>`;
        return;
    }
    const pecasDe = p => {
        // mostra as peças da tabela só quando não são a própria parte (apelido, barra, pontuação)
        const iguais = p.pecas.length === 1 && p.pecas[0].sku.toUpperCase() === p.parte.toUpperCase() && p.pecas[0].qtd === 1;
        if (!p.pecas.length || iguais) return '';
        return '<div class="text-xs text-gray-500 mt-0.5">' + p.pecas.map(x =>
            `${x.qtd > 1 ? x.qtd + '× ' : ''}<span class="font-mono">${esc(x.sku)}</span> ${x.gratis ? 'grátis' : brl(x.preco)}`).join(' + ') + '</div>';
    };
    const linhas = r.partes.map(p => `<tr class="border-t border-gray-700/60">
        <td class="py-1.5 pr-3"><span class="font-mono">${esc(p.parte)}</span>${pecasDe(p)}</td>
        <td class="py-1.5 px-3 text-right tabular-nums">${p.qtd}</td>
        <td class="py-1.5 px-3 text-right tabular-nums">${p.unitario == null ? '<span class="text-red-300">sem preço</span>' : brl(p.unitario)}</td>
        <td class="py-1.5 px-3 text-right tabular-nums">${brl(p.subtotal)}</td>
        <td class="py-1.5 pl-3 text-gray-400">${esc(p.como)}</td></tr>`).join('');
    const tabela = `<div class="overflow-x-auto"><table class="w-full text-sm">
        <thead class="text-gray-400 text-left"><tr><th class="font-medium py-1 pr-3">Parte do SKU</th><th class="font-medium py-1 px-3 text-right">Qtd</th>
        <th class="font-medium py-1 px-3 text-right">Custo un.</th><th class="font-medium py-1 px-3 text-right">Subtotal</th><th class="font-medium py-1 pl-3">Como achou</th></tr></thead>
        <tbody>${linhas}</tbody>
        <tfoot class="border-t border-gray-600"><tr><td class="py-1.5 pr-3 font-semibold" colspan="3">Custo da tabela</td>
        <td class="py-1.5 px-3 text-right tabular-nums font-semibold">${brl(r.custo)}</td><td class="py-1.5 pl-3 text-gray-400">${esc(r.custo == null ? '' : r.como)}</td></tr>
        ${r.custo == null ? '' : `<tr><td class="py-1 pr-3 text-gray-400" colspan="3">Com ${pct(r.desconto, 0)} de desconto do fornecedor</td>
        <td class="py-1 px-3 text-right tabular-nums">${brl(r.custo_desc)}</td><td></td></tr>`}</tfoot></table></div>`;

    let topo;
    if (r.custo == null) {
        topo = `<p class="text-sm text-red-300 mb-3">Sem custo: ${esc(r.falta.join(', ') || r.como)} não está na tabela de preços nem nos apelidos.</p>`;
    } else {
        const aviso = r.so_gratis ? '<p class="text-sm text-amber-300 mb-3">Este SKU só tem itens grátis: na planilha ele fica com o preço atual.</p>' : '';
        topo = aviso + `<div class="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-4">
            ${cartao('Preço sugerido', brl(r.preco_sugerido), `margem alvo ${pctMeta(r.meta)}`, 'border-blue-500/60')}
            ${cartao('Você recebe', brl(r.recebe), `taxa ${brl(r.valor_taxa)} · frete ${brl(r.frete)} · adc ${brl(r.adc)}`)}
            ${cartao('Lucro', brl(r.lucro), `margem ${pct(r.margem, 2)} (antes do imposto)`)}
            ${cartao('Depois do imposto', brl(r.lucro_liquido), `imposto ${brl(r.imposto)}`)}
        </div>`;
    }
    caixa.innerHTML = topo + tabela;
}

// Taxa em %: taxa em R$ ÷ valor total, no formato 16.50%
function calcularPct() {
    const total = lerNum($('#pctTotal').value), taxa = lerNum($('#pctTaxa').value);
    const ok = total > 0 && taxa >= 0;
    $('#pctResultado').textContent = ok ? (taxa / total * 100).toFixed(2) + '%' : '—';
    $('#pctResultado').classList.toggle('text-gray-500', !ok);
    $('#pctResultado').classList.toggle('text-blue-300', ok);
}

// ===================================================================== eventos

// Soma das três partes da margem alvo enquanto digita
function somarMeta() {
    const v = s => parseFloat(String($(s).value).replace(',', '.')) || 0;
    const total = v('#campoLucro') + v('#campoGordura') + v('#campoImposto');
    $('#totalMeta').textContent = total.toLocaleString('pt-BR', { maximumFractionDigits: 2 }) + '%';
}

// Dropdown de margens com várias opções marcadas: o rótulo resume o que está marcado
function ligarFiltroMargem() {
    const botao = $('#btnFiltroMargem');
    const painel = $('#opcoesMargem');
    const caixas = $$('#opcoesMargem input');
    const abrir = aberto => {
        painel.classList.toggle('hidden', !aberto);
        botao.setAttribute('aria-expanded', String(aberto));
    };
    const atualizarRotulo = () => {
        const marcadas = caixas.filter(c => c.checked);
        const nomes = marcadas.map(c => c.parentElement.textContent.trim());
        $('#rotuloFiltroMargem').textContent = marcadas.length === caixas.length ? 'Todas as margens'
            : marcadas.length === 0 ? 'Nenhuma margem'
            : marcadas.length <= 2 ? nomes.join(', ') : `${marcadas.length} margens`;
    };
    botao.addEventListener('click', () => abrir(painel.classList.contains('hidden')));
    caixas.forEach(c => c.addEventListener('change', atualizarRotulo));
    document.addEventListener('click', e => { if (!$('#filtroMargem').contains(e.target)) abrir(false); });
    $('#filtroMargem').addEventListener('keydown', e => {
        if (e.key === 'Escape') { abrir(false); botao.focus(); }
    });
    atualizarRotulo();
}

function ligarEventos() {
    $$('#abas [data-aba]').forEach(b => b.addEventListener('click', () => abrirAba(b.dataset.aba)));
    $$('[data-ajustes]').forEach(b => b.addEventListener('click', abrirAjustes));
    $$('#modalAjustes [data-fechar]').forEach(b => b.addEventListener('click', () => fecharModal('#modalAjustes')));
    $('#modalAjustes').addEventListener('mousedown', e => { if (e.target.id === 'modalAjustes') fecharModal('#modalAjustes'); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape') { fecharModal('#modalAjustes'); fecharModal('#modalEditar'); fecharModal('#modalImportar'); } });

    $('#btnAtualizar').addEventListener('click', atualizarMargens);
    $('#btnRecalcular').addEventListener('click', () => iniciarJob({ tipo: 'recalcular' }));
    $('#btnMetas').addEventListener('click', () => {
        const pct2 = v => String(+(v * 100).toFixed(2)).replace('.', ',');
        $('#campoLucro').value = pct2(estado.partes.lucro);
        $('#campoGordura').value = pct2(estado.partes.gordura);
        $('#campoImposto').value = pct2(estado.partes.imposto);
        somarMeta();
        $('#formMetas').classList.toggle('hidden');
    });
    $('#btnMetasCancelar').addEventListener('click', () => $('#formMetas').classList.add('hidden'));
    $('#formSimular').addEventListener('submit', e => { e.preventDefault(); simular(); });
    $('#btnImportar').addEventListener('click', () => $('#arquivoImportar').click());
    $('#arquivoImportar').addEventListener('change', e => enviarCsv(e.target));
    $('#btnImportarCancelar').addEventListener('click', () => fecharModal('#modalImportar'));
    $('#btnImportarAplicar').addEventListener('click', () => { fecharModal('#modalImportar'); iniciarJob({ tipo: 'importar', id: importacao.id }); });
    $('#btnEditarCancelar').addEventListener('click', () => fecharModal('#modalEditar'));
    $('#formEditar').addEventListener('submit', salvarEdicao);
    ['#editarPreco', '#editarTaxa', '#editarFrete', '#editarAdc'].forEach(s => $(s).addEventListener('input', previaEdicao));
    $('#tabelaMargem').addEventListener('click', e => {
        const b = e.target.closest('[data-editar]');
        if (b && !b.disabled) abrirEdicao(b.dataset.editar);
    });
    ['#pctTotal', '#pctTaxa'].forEach(c => $(c).addEventListener('input', calcularPct));
    $('#pctResultado').addEventListener('click', async () => {
        const v = $('#pctResultado').textContent;
        if (v === '—') return;
        try { await navigator.clipboard.writeText(v); ML.toast(`Copiado: ${v}`, 'sucesso'); }
        catch (erro) { ML.toast('Não foi possível copiar.', 'erro'); }
    });
    ['#campoLucro', '#campoGordura', '#campoImposto'].forEach(s => $(s).addEventListener('input', somarMeta));

    // Atualizar só alguns anúncios: os códigos MLB colados viram a lista, sem repetir
    // com ou sem MLB: "MLB123", "MLB-123" e "123" viram MLB123
    const codigosParcial = () => [...new Set([...$('#campoParcial').value.toUpperCase().matchAll(/(?:MLB-?)?(\d{6,})/g)].map(m => 'MLB' + m[1]))];
    $('#btnParcial').addEventListener('click', () => {
        $('#formParcial').classList.toggle('hidden');
        if (!$('#formParcial').classList.contains('hidden')) $('#campoParcial').focus();
    });
    $('#btnParcialCancelar').addEventListener('click', () => $('#formParcial').classList.add('hidden'));
    $('#campoParcial').addEventListener('input', () => {
        const n = codigosParcial().length;
        $('#contagemParcial').textContent = n ? `${n} anúncio${n > 1 ? 's' : ''}` : '';
    });
    $('#formParcial').addEventListener('submit', async e => {
        e.preventDefault();
        const ids = codigosParcial();
        if (!ids.length) { ML.toast('Cole os códigos dos anúncios (MLB…).', 'aviso'); return; }
        await iniciarJob({ tipo: 'parcial', ids: ids.join(',') });
    });
    $('#formMetas').addEventListener('submit', async e => {
        e.preventDefault();
        const salvo = await salvarConfig({ lucro: $('#campoLucro').value, gordura: $('#campoGordura').value, imposto: $('#campoImposto').value }, 'Margem alvo salva.');
        if (!salvo) return;
        $('#formMetas').classList.add('hidden');
        renderMargem();
        if (margem && !jobRodando && await ML.confirmar('Recalcular a planilha agora com a margem alvo nova? Não busca no ML.', { titulo: 'Recalcular', textoConfirmar: 'Recalcular' })) {
            iniciarJob({ tipo: 'recalcular' });
        }
    });

    ['#buscaMargem', '#filtroMargem', '#statusMargem', '#tipoMargem', '#envioMargem'].forEach(s => $(s).addEventListener('input', () => { mostrarTodosMargem = false; renderTabelaMargem(); }));
    $('#sugestaoFaixa').addEventListener('change', () => { linkPlanilha(); renderTabelaMargem(); });
    ligarFiltroMargem();
    $('#btnMaisMargem').addEventListener('click', () => { mostrarTodosMargem = true; renderTabelaMargem(); });
    $$('th[data-ordem]').forEach(th => th.addEventListener('click', () => {
        const campo = th.dataset.ordem;
        ordem = ordem.campo === campo ? { campo, dir: -ordem.dir } : { campo, dir: 1 };
        renderTabelaMargem();
    }));

    $$('[data-status]').forEach(b => b.addEventListener('click', async () => {
        const nome = b.dataset.status === 'active' ? 'só os anúncios ativos' : 'só os anúncios pausados';
        if (await ML.confirmar(`Buscar ${nome} no ML e gerar a planilha? A busca completa parada, se houver, é descartada.`, { titulo: 'Buscar no ML', textoConfirmar: 'Buscar' })) {
            iniciarJob({ tipo: 'atualizar', status: b.dataset.status });
        }
    }));
    $('#btnDoZero').addEventListener('click', async () => {
        if (await ML.confirmar('Descartar a busca parada e começar do zero?', { titulo: 'Começar do zero', textoConfirmar: 'Começar do zero', perigo: true })) {
            iniciarJob({ tipo: 'atualizar', status: 'todos', novo: true });
        }
    });
    $('#formTeste').addEventListener('submit', e => {
        e.preventDefault();
        iniciarJob({ tipo: 'teste', ids: $('#campoIds').value });
    });
    $('#formAntiga').addEventListener('submit', e => {
        e.preventDefault();
        if ($('#campoColeta').value) iniciarJob({ tipo: 'recalcular', coleta: $('#campoColeta').value });
    });
    $('#avancado').addEventListener('toggle', () => { if ($('#avancado').open) { carregarPlanilhas(); carregarTeste(); } });

    $$('[data-tabela]').forEach(s => s.querySelector('input[type=file]').addEventListener('change', e => trocarTabela(s.dataset.tabela, e.target)));
    $('#formRps').addEventListener('submit', e => {
        e.preventDefault();
        salvarConfig({ rps: $('#campoRps').value }, 'Limite salvo. Vale a partir da próxima busca.');
    });
}

FERRAMENTAS.aoTerminar = async tipo => {
    mostrarEstado();
    if (tipo === 'teste') await carregarTeste();
    else if (!['pares', 'gtin', 'mudanca_baixar'].includes(tipo)) await carregarMargem();
    if ($('#avancado').open) carregarPlanilhas();
};

(async () => {
    const hash = location.hash.slice(1);
    if (HASH_ANTIGO[hash]) { location.replace(HASH_ANTIGO[hash]); return; }
    ligarEventos();
    abrirAba(hash);
    addEventListener('hashchange', () => {
        const h = location.hash.slice(1);
        if (HASH_ANTIGO[h]) location.replace(HASH_ANTIGO[h]);
        else abrirAba(h);
    });
    if (hash === 'tabelas' || hash === 'acesso') abrirAjustes();
    if (!await iniciarFerramentas()) { $('#subtitulo').textContent = 'Não consegui carregar a Margem.'; return; }
    mostrarEstado();
    await carregarMargem();
})();
