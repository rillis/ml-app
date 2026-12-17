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
    iniciarAnotacoes();  // não depende do token do ML
    if (!await iniciarFerramentas()) return;
    await carregarMudanca();
})();
