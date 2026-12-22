'use strict';
// Página Mudança: mudança em massa por planilha (baixar, editar, comparar e aplicar no ML).
// Usa a base de ferramentas.js.

let mudanca = null;          // último download, plano e resultado da mudança em massa

const CAMPO_MUDANCA = { preco: 'Preço', status: 'Status', sku: 'SKU', estoque_local: 'Estoque local', prazo: 'Prazo' };
const STATUS_PT = { active: 'Ativo', paused: 'Pausado', under_review: 'Em revisão', inactive: 'Inativo', closed: 'Encerrado' };
const RESULTADO_MUDANCA = {
    ok: ['gravado', 'bg-emerald-900/40 text-emerald-200 border-emerald-500/30'],
    pulado: ['pulado', 'bg-amber-900/50 text-amber-200 border-amber-500/40'],
    conferir: ['conferir', 'bg-amber-900/50 text-amber-200 border-amber-500/40'],
    erro: ['erro', 'bg-red-900/60 text-red-200 border-red-500/40'],
    enviado: ['enviado', 'border-blue-500/50 text-blue-200'],
    pendente: ['não enviado', 'border-gray-600 text-gray-400'],
};

function valorMudanca(campo, v) {
    if (campo === 'preco') return brl(v);
    if (campo === 'status') return STATUS_PT[v] || v;
    if (campo === 'prazo') return v ? `${v} dia${v > 1 ? 's' : ''}` : 'sem prazo';
    return v == null || v === '' ? '—' : esc(String(v));
}

// Variação de preço: em R$ e em % sobre o preço de antes
const deltaPreco = m => ({ rs: m.depois - m.antes, pct: m.antes ? (m.depois - m.antes) / m.antes * 100 : 0 });
const sinal = n => (n > 0 ? '+' : n < 0 ? '−' : '');
const pctTexto = n => `${sinal(n)}${Math.abs(n).toLocaleString('pt-BR', { maximumFractionDigits: 1 })}%`;
const rsTexto = n => `${sinal(n)}${brl(Math.abs(n))}`;
const corDelta = n => (n > 0 ? 'text-emerald-300' : n < 0 ? 'text-red-300' : 'text-gray-400');

function resumoPrecos(muds) {
    const d = muds.filter(m => m.campo === 'preco').map(deltaPreco);
    if (!d.length) return '';
    const faixa = (lista, fmt) => {
        const min = Math.min(...lista), max = Math.max(...lista);
        return min === max ? `<span class="${corDelta(min)}">${fmt(min)}</span>`
            : `de <span class="${corDelta(min)}">${fmt(min)}</span> a <span class="${corDelta(max)}">${fmt(max)}</span>`;
    };
    const sobem = d.filter(x => x.rs > 0).length, descem = d.filter(x => x.rs < 0).length;
    return `Preço: variação ${faixa(d.map(x => x.pct), pctTexto)} · ${faixa(d.map(x => x.rs), rsTexto)} · ${sobem} sobe${sobem === 1 ? '' : 'm'}, ${descem} desce${descem === 1 ? '' : 'm'}`;
}

async function carregarMudanca() {
    try {
        mudanca = await api('mudanca');
    } catch (e) {
        ML.toast(e.message, 'erro');
        return;
    }
    renderContas();
    renderMudanca();
    await carregarHistorico();
}

// Conta do download, do plano ou do resultado (os antigos, sem conta, eram da conta padrão)
const nomeConta = d => d.conta_rotulo || (mudanca.contas || []).find(c => c.conta === (d.conta || mudanca.conta_padrao))?.rotulo || d.conta || mudanca.conta_padrao || '';

function renderContas() {
    const sel = $('#contaMudanca');
    const atual = sel.value || mudanca.download?.conta || mudanca.conta_padrao;
    const lista = mudanca.contas || [];
    sel.innerHTML = lista.length
        ? lista.map(c => `<option value="${esc(c.conta)}" ${c.invalido ? 'disabled' : ''}>${esc(c.rotulo)}${c.rotulo !== c.conta ? ` (${esc(c.conta)})` : ''}${c.invalido ? ' · reautorizar' : ''}</option>`).join('')
        : '<option value="">nenhuma conta no ml-tokens</option>';
    if (lista.some(c => c.conta === atual && !c.invalido)) sel.value = atual;
    if (mudanca.aviso_contas) ML.toast(mudanca.aviso_contas, 'aviso');
}

function renderMudanca() {
    if (!mudanca) return;
    const d = mudanca.download;
    $('#infoMudancaDownload').innerHTML = d
        ? `Última: ${quando(d.gerado)} · conta <strong class="text-gray-200">${esc(nomeConta(d))}</strong> · ${d.anuncios} anúncios, ${d.produtos} produtos · ${esc(d.filtros)} · <a class="text-blue-400 hover:text-blue-300" href="${urlPlanilha('mudanca', d.planilha)}">⬇️ ${esc(d.planilha)}</a>`
        : 'Nenhuma planilha baixada ainda.';

    const p = mudanca.plano;
    $('#secaoPlanoMudanca').classList.toggle('hidden', !p);
    if (!p) return;
    // o resultado só vale se for deste plano
    const r = mudanca.resultado && mudanca.resultado.id === p.id && (mudanca.resultado.aplicado || '') >= p.criado ? mudanca.resultado : null;
    const muds = r ? r.mudancas : p.mudancas;
    const cont = Object.entries(p.contagem).filter(([, n]) => n).map(([c, n]) => `${n} ${CAMPO_MUDANCA[c].toLowerCase()}`).join(' · ');
    $('#infoPlanoMudanca').innerHTML = `Conta <strong class="text-gray-200">${esc(nomeConta(p))}</strong> · planilha de ${quando(p.download)} enviada ${quando(p.criado)} · `
        + (p.mudancas.length ? `<strong class="text-gray-200">${p.mudancas.length} mudança${p.mudancas.length > 1 ? 's' : ''}</strong> (${cont})` : 'nenhuma mudança')
        + (r ? ` · aplicado ${quando(r.aplicado)}: ${r.contagem.ok} gravadas, ${r.contagem.pulado} puladas, ${r.contagem.erro} com erro${r.contagem.conferir ? `, ${r.contagem.conferir} para conferir` : ''}` : '');
    $('#deltaPrecoMudanca').innerHTML = resumoPrecos(p.mudancas);
    const aplicar = $('#btnMudancaAplicar');
    aplicar.classList.toggle('hidden', !!r || !p.mudancas.length);
    aplicar.textContent = `✅ Aplicar ${p.mudancas.length} mudança${p.mudancas.length > 1 ? 's' : ''}`;
    aplicar.disabled = jobRodando;

    $('#errosMudanca').innerHTML = [
        ...p.erros.map(e => `<p class="text-sm text-red-300">✕ ${esc(e.aba)}, linha ${e.linha} (${esc(e.id)}): ${esc(e.erro)} — não entra</p>`),
        ...p.avisos.map(a => `<p class="text-xs text-amber-300">${esc(a)}</p>`),
    ].join('');
    $('#tabelaMudanca').innerHTML = muds.length ? muds.map(m => {
        const [nome, cor] = r ? (RESULTADO_MUDANCA[m.resultado] || [m.resultado, 'border-gray-600 text-gray-400']) : ['a aplicar', 'border-gray-600 text-gray-400'];
        const alvo = m.nivel === 'anuncio'
            ? codigoAnuncio(m.id)
            : `<span class="text-gray-300">${esc(m.id)}</span> <span class="text-gray-500">(${m.anuncios.length} anúncio${m.anuncios.length > 1 ? 's' : ''})</span>`;
        return `<tr class="border-t border-gray-700/60 align-top">
            <td class="py-2 pr-3"><div class="font-semibold text-gray-100">${esc(m.sku || '')}</div><div class="text-xs">${alvo}</div></td>
            <td class="py-2 px-2 sm:px-3">${CAMPO_MUDANCA[m.campo]}</td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums text-gray-400">${valorMudanca(m.campo, m.antes)}</td>
            <td class="py-2 px-2 sm:px-3 text-right tabular-nums text-gray-100">${valorMudanca(m.campo, m.depois)}${m.campo === 'preco' ? (d => `<div class="text-xs ${corDelta(d.rs)}">${pctTexto(d.pct)} · ${rsTexto(d.rs)}</div>`)(deltaPreco(m)) : ''}</td>
            <td class="py-2 pl-2 sm:pl-3 text-right">${pilula(nome, cor)}${m.motivo ? `<div class="text-xs text-amber-300 mt-1">${esc(m.motivo)}</div>` : ''}</td>
        </tr>`;
    }).join('') : '<tr><td colspan="5" class="py-6 text-center text-gray-500">Nenhuma diferença nas colunas editáveis.</td></tr>';
}

function baixarMudanca() {
    const marcados = nome => $$(`input[name="${nome}"]:checked`).map(c => c.value);
    const dados = { tipo: 'mudanca_baixar', conta: $('#contaMudanca').value, status: marcados('status'), tipos: marcados('tipos'), envios: marcados('envios'), colunas: marcados('colunas') };
    if (!dados.conta) {
        ML.toast('Escolha a conta.', 'aviso');
        return;
    }
    if (!dados.status.length || !dados.tipos.length || !dados.envios.length) {
        ML.toast('Marque ao menos uma opção em Status, Tipo e Envio.', 'aviso');
        return;
    }
    if (!dados.colunas.some(c => ['status', 'preco', 'sku', 'estoque_local', 'prazo'].includes(c))) {
        ML.toast('Marque ao menos uma coluna alterável.', 'aviso');
        return;
    }
    iniciarJob(dados);
}

async function enviarMudanca(e) {
    e.preventDefault();
    const arquivo = $('#arquivoMudanca').files[0];
    if (!arquivo) { ML.toast('Escolha a planilha editada.', 'aviso'); return; }
    const dados = new FormData();
    dados.append('arquivo', arquivo);
    try {
        const r = await api('mudanca/planilha', { method: 'POST', body: dados });
        mudanca = { ...(mudanca || {}), plano: r.plano };
        renderMudanca();
        const n = r.plano.mudancas.length;
        ML.toast(n ? `${n} mudança${n > 1 ? 's' : ''} encontrada${n > 1 ? 's' : ''}: confira antes de aplicar.` : 'Nenhuma diferença.', n ? 'info' : 'aviso');
        $('#secaoPlanoMudanca').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (erro) {
        ML.toast(erro.message, 'erro');
    }
}

async function aplicarMudanca() {
    const p = mudanca?.plano;
    if (!p) return;
    const ok = await ML.confirmar(`Gravar ${p.mudancas.length} mudança${p.mudancas.length > 1 ? 's' : ''} na conta ${nomeConta(p)}? Antes de cada uma, confere se o valor ainda é o do download.`,
        { titulo: 'Aplicar mudanças', textoConfirmar: 'Aplicar' });
    if (ok) iniciarJob({ tipo: 'mudanca_aplicar', plano: p.id });
}

// ===================================================================== histórico

// Coluna da tabela -> resultados que entram nela
const GRUPO_HISTORICO = {
    gravadas: { nome: 'gravada', resultados: ['ok'], cor: 'text-emerald-300' },
    puladas: { nome: 'pulada', resultados: ['pulado', 'conferir', 'enviado', 'pendente'], cor: 'text-amber-300' },
    erro: { nome: 'com erro', resultados: ['erro'], cor: 'text-red-300' },
};
const detalhe = { rodadas: new Map(), alvo: null, fixo: false, abrir: null, fechar: null };  // mudanças já buscadas e o número aberto (fixo = clicado)

async function carregarHistorico() {
    const corpo = $('#tabelaHistorico');
    const aviso = texto => { corpo.innerHTML = `<tr><td colspan="6" class="py-6 text-center text-gray-500">${esc(texto)}</td></tr>`; };
    fecharDetalhe();
    detalhe.rodadas.clear();
    let rodadas;
    try {
        rodadas = (await api('mudanca/historico')).rodadas;
    } catch (e) {
        aviso(`Não consegui carregar o histórico: ${e.message}`);
        return;
    }
    if (!rodadas.length) { aviso('Nada aplicado ainda.'); return; }
    const numero = (r, grupo) => {
        const g = GRUPO_HISTORICO[grupo];
        const n = g.resultados.reduce((t, x) => t + (r.contagem[x] || 0), 0);
        return n ? `<button type="button" data-rodada="${esc(r.chave)}" data-grupo="${grupo}" aria-haspopup="dialog" class="tabular-nums font-semibold cursor-help ${g.cor}">${n.toLocaleString('pt-BR')} <span class="font-normal text-gray-400" aria-hidden="true">ⓘ</span></button>`
            : '<span class="text-gray-600">0</span>';
    };
    const baixar = (url, texto, titulo) => url
        ? `<a href="${url}" title="${titulo}" class="${CLASSE_BOTAO_HISTORICO}">⬇️ ${texto}</a>`
        : `<span title="O arquivo não está mais no servidor" class="${CLASSE_BOTAO_HISTORICO} opacity-40 cursor-not-allowed">⬇️ ${texto}</span>`;
    corpo.innerHTML = rodadas.map(r => `<tr class="border-t border-gray-700/60">
        <td class="py-2 pr-3 whitespace-nowrap tabular-nums text-gray-100">${quando(r.aplicado)}</td>
        <td class="py-2 px-2 sm:px-3">${esc(nomeConta(r))}</td>
        ${Object.keys(GRUPO_HISTORICO).map(g => `<td class="py-2 px-2 sm:px-3 text-right whitespace-nowrap">${numero(r, g)}</td>`).join('')}
        <td class="py-2 pl-2 sm:pl-3"><div class="flex justify-end gap-2">
            ${baixar(r.antes && urlPlanilha('mudanca', r.antes), 'Antes', 'Planilha original, como o site gerou')}
            ${baixar(r.depois && `/ferramentas/arquivos/mudanca/depois/${encodeURIComponent(r.chave)}`, 'Depois', 'Planilha editada que você enviou')}
        </div></td>
    </tr>`).join('');
}

const CLASSE_BOTAO_HISTORICO = 'inline-block bg-gray-900 border border-gray-700 text-gray-200 font-semibold py-1 px-3 rounded-lg text-xs whitespace-nowrap hover:border-blue-500';

function fecharDetalhe() {
    clearTimeout(detalhe.abrir);
    clearTimeout(detalhe.fechar);
    detalhe.alvo = null;
    detalhe.fixo = false;
    $('#detalheHistorico').classList.add('hidden');
}

// Ao lado do número, do lado que tiver mais espaço, sem sair da tela
function posicionarDetalhe() {
    const caixa = $('#detalheHistorico');
    const r = detalhe.alvo.getBoundingClientRect();
    const abaixo = innerHeight - r.bottom - 14, acima = r.top - 14;
    const embaixo = abaixo >= Math.min(320, acima);
    caixa.style.width = `${Math.min(520, innerWidth - 16)}px`;
    caixa.style.maxHeight = `${Math.min(420, embaixo ? abaixo : acima)}px`;
    caixa.style.left = `${Math.max(8, Math.min(r.right - caixa.offsetWidth, innerWidth - caixa.offsetWidth - 8))}px`;
    // presa pela borda perto do número: se a caixa crescer, não cobre ele
    caixa.style.top = embaixo ? `${r.bottom + 6}px` : 'auto';
    caixa.style.bottom = embaixo ? 'auto' : `${innerHeight - r.top + 6}px`;
}

async function abrirDetalhe(botao) {
    clearTimeout(detalhe.fechar);
    if (detalhe.alvo === botao) return;
    detalhe.alvo = botao;
    detalhe.fixo = false;
    const { rodada, grupo } = botao.dataset;
    const caixa = $('#detalheHistorico');
    const mostrar = html => {
        caixa.innerHTML = html;
        caixa.classList.remove('hidden');
        caixa.scrollTop = 0;
        posicionarDetalhe();
    };
    if (!detalhe.rodadas.has(rodada)) {
        mostrar('<p class="text-gray-400">Carregando...</p>');
        try {
            detalhe.rodadas.set(rodada, (await api(`mudanca/historico/${encodeURIComponent(rodada)}`)).mudancas);
        } catch (e) {
            if (detalhe.alvo === botao) mostrar(`<p class="text-red-300">${esc(e.message)}</p>`);
            return;
        }
        if (detalhe.alvo !== botao) return;  // o mouse já saiu ou foi para outro número
    }
    const g = GRUPO_HISTORICO[grupo];
    const muds = detalhe.rodadas.get(rodada).filter(m => g.resultados.includes(m.resultado));
    const campos = Object.entries(CAMPO_MUDANCA).map(([c, nome]) => [muds.filter(m => m.campo === c).length, nome.toLowerCase()]).filter(([n]) => n);
    const titulo = grupo === 'erro' ? g.nome : g.nome + (muds.length > 1 ? 's' : '');
    mostrar(`<p class="font-semibold text-gray-100">${muds.length.toLocaleString('pt-BR')} ${titulo} <span class="font-normal text-gray-400">(${campos.map(([n, nome]) => `${n} ${nome}`).join(' · ')})</span></p>
        <p class="text-xs text-gray-400 mb-2 empty:hidden">${resumoPrecos(muds)}</p>
        ${muds.map(m => `<div class="border-t border-gray-700/60 py-1.5">
            <div class="flex justify-between gap-3">
                <div class="min-w-0"><div class="font-semibold text-gray-100 break-words">${esc(m.sku || '(sem SKU)')}</div><div class="text-xs">${m.nivel === 'anuncio' ? codigoAnuncio(m.id) : `<span class="text-gray-400">${esc(m.id)}</span>`}</div></div>
                <div class="text-right tabular-nums shrink-0"><span class="text-gray-500 text-xs">${CAMPO_MUDANCA[m.campo]}</span> <span class="text-gray-400">${valorMudanca(m.campo, m.antes)}</span> → <span class="text-gray-100">${valorMudanca(m.campo, m.depois)}</span>${m.campo === 'preco' ? (d => `<div class="text-xs ${corDelta(d.rs)}">${pctTexto(d.pct)} · ${rsTexto(d.rs)}</div>`)(deltaPreco(m)) : ''}</div>
            </div>
            ${m.motivo ? `<div class="text-xs text-amber-300 mt-0.5 break-words">${esc(m.motivo)}</div>` : ''}
        </div>`).join('')}`);
}

function iniciarHistorico() {
    const caixa = $('#detalheHistorico');
    const numero = e => e.target.closest?.('[data-rodada]');
    const sair = () => { clearTimeout(detalhe.abrir); clearTimeout(detalhe.fechar); if (!detalhe.fixo) detalhe.fechar = setTimeout(fecharDetalhe, 250); };  // tempo de levar o mouse até a caixa
    const tabela = $('#tabelaHistorico');
    tabela.addEventListener('mouseover', e => {
        const b = numero(e);
        if (!b) return;
        clearTimeout(detalhe.fechar);
        clearTimeout(detalhe.abrir);
        detalhe.abrir = setTimeout(() => abrirDetalhe(b), 120);
    });
    tabela.addEventListener('mouseout', e => { if (numero(e)) sair(); });
    tabela.addEventListener('focusin', e => { if (numero(e)) abrirDetalhe(numero(e)); });
    tabela.addEventListener('click', e => {  // clique ou toque: fica aberta até clicar fora ou Esc
        if (!numero(e)) return;
        abrirDetalhe(numero(e));
        detalhe.fixo = true;
    });
    caixa.addEventListener('mouseenter', () => clearTimeout(detalhe.fechar));
    caixa.addEventListener('mouseleave', sair);
    document.addEventListener('click', e => { if (detalhe.alvo && !numero(e) && !caixa.contains(e.target)) fecharDetalhe(); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape') fecharDetalhe(); });
    addEventListener('scroll', e => {  // rolou a página: a caixa acompanha o número e fecha quando ele sai da tela
        if (!detalhe.alvo || caixa.contains(e.target)) return;
        const r = detalhe.alvo.getBoundingClientRect();
        if (r.bottom < 0 || r.top > innerHeight) fecharDetalhe();
        else posicionarDetalhe();
    }, true);
    addEventListener('resize', fecharDetalhe);
}

// Anotações sobre os SKUs: salvam sozinhas pouco depois de parar de digitar (e ao sair do campo ou da página)
const anotacoes = { salvo: '', timer: null, salvando: null };

function statusAnotacoes(texto, cor = 'text-gray-500') {
    const s = $('#statusAnotacoes');
    s.className = `text-xs ${cor}`;
    s.textContent = texto;
}

async function carregarAnotacoes() {
    const campo = $('#anotacoesMudanca');
    try {
        const r = await api('mudanca/anotacoes');
        campo.value = anotacoes.salvo = r.texto || '';
        campo.disabled = false;
        statusAnotacoes(r.salvo ? `Salvo ${quando(r.salvo)}` : '');
    } catch (e) {
        statusAnotacoes(`Não consegui carregar: ${e.message}`, 'text-red-300');
    }
}

async function salvarAnotacoes() {
    clearTimeout(anotacoes.timer);
    const texto = $('#anotacoesMudanca').value;
    if (texto === anotacoes.salvo) return;
    if (anotacoes.salvando) await anotacoes.salvando;  // uma gravação por vez, na ordem
    if (texto === anotacoes.salvo) return;
    statusAnotacoes('Salvando...');
    anotacoes.salvando = api('mudanca/anotacoes', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ texto }) })
        .then(r => {
            anotacoes.salvo = texto;
            if ($('#anotacoesMudanca').value === texto) statusAnotacoes(`Salvo ${quando(r.salvo)}`, 'text-emerald-400');
        })
        .catch(e => statusAnotacoes(`Não salvou: ${e.message}`, 'text-red-300'))
        .finally(() => { anotacoes.salvando = null; });
    await anotacoes.salvando;
}

function iniciarAnotacoes() {
    const campo = $('#anotacoesMudanca');
    campo.addEventListener('input', () => {
        statusAnotacoes('Não salvo ainda...');
        clearTimeout(anotacoes.timer);
        anotacoes.timer = setTimeout(salvarAnotacoes, 800);
    });
    campo.addEventListener('blur', salvarAnotacoes);
    window.addEventListener('pagehide', () => {  // saiu com texto pendente: manda mesmo assim
        if (campo.value !== anotacoes.salvo) {
            fetch('/ferramentas/api/mudanca/anotacoes', { method: 'PUT', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ texto: campo.value }) });
        }
    });
    return carregarAnotacoes();
}

FERRAMENTAS.aoTerminar =async tipo => {
    if (tipo === 'mudanca_baixar' || tipo === 'mudanca_aplicar') await carregarMudanca();
};

(async () => {
    $('#btnMudancaBaixar').addEventListener('click', baixarMudanca);
    $('#formMudanca').addEventListener('submit', enviarMudanca);
    $('#btnMudancaAplicar').addEventListener('click', aplicarMudanca);
    iniciarHistorico();
    iniciarAnotacoes();  // não depende do token do ML
    if (!await iniciarFerramentas()) return;
    await carregarMudanca();
})();
