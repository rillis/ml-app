'use strict';
// Base das páginas Margem, Clonar e Mudança: formatação, API em /ferramentas/api e o painel da tarefa.
// As três dividem uma tarefa por vez no servidor: o painel mostra a que estiver rodando, venha de qual página vier.
// Cada página define os ganchos FERRAMENTAS.aoTerminar(tipo) e, se quiser, FERRAMENTAS.aoAcompanhar(job).

const $ = sel => document.querySelector(sel);
const $$ = sel => [...document.querySelectorAll(sel)];
const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[c]));
const brl = n => n == null ? '—' : n.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
const pct = (n, casas = 1) => n == null ? '—' : (n * 100).toLocaleString('pt-BR', { minimumFractionDigits: casas, maximumFractionDigits: casas }) + '%';
const pctMeta = n => (n * 100).toLocaleString('pt-BR', { maximumFractionDigits: 2 }) + '%';
const quando = iso => iso ? new Date(iso).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
const linkAnuncio = codigo => `https://produto.mercadolivre.com.br/${String(codigo).replace(/^MLB/, 'MLB-')}`;
// Código do anúncio: clicar no código copia; a seta abre o anúncio em nova guia (como na aba Full)
const codigoAnuncio = codigo => `<button type="button" data-copiar="${esc(codigo)}" title="Copiar código do anúncio" class="text-blue-400 hover:text-blue-300 tabular-nums cursor-copy">${esc(codigo)}</button><a href="${linkAnuncio(codigo)}" target="_blank" rel="noopener" title="Abrir anúncio em nova guia" aria-label="Abrir anúncio ${esc(codigo)} em nova guia" class="inline-block ml-1 px-0.5 text-gray-400 hover:text-blue-300">↗</a>`;
const urlPlanilha = (modulo, nome) => `/ferramentas/arquivos/${modulo}/${encodeURIComponent(nome)}`;

const NOME_TAREFA = { atualizar: 'Atualização das margens', recalcular: 'Recálculo da margem', teste: 'Teste da margem', parcial: 'Atualização de alguns anúncios', editar: 'Edição à mão', importar: 'Importação do CSV', mudanca_baixar: 'Planilha de mudança', mudanca_aplicar: 'Mudança em massa', pares: 'Busca de anúncios sem par', clonar: 'Criação da opção de venda', gtin: 'Correção do GTIN duplicado', formato: 'Formato de venda e nova tentativa' };
// Página de cada tarefa: o painel de outra página leva até ela
const PAGINA_TAREFA = { mudanca_baixar: '/mudanca/', mudanca_aplicar: '/mudanca/', pares: '/clonar/', clonar: '/clonar/', gtin: '/clonar/', formato: '/clonar/' };
const STATUS = { active: 'ativo', paused: 'pausado', closed: 'encerrado', under_review: 'em revisão', inactive: 'inativo' };

const FERRAMENTAS = { aoTerminar: async () => {}, aoAcompanhar: async () => {}, aoMudarJob: () => {} };
let estado = null;          // /ferramentas/api/estado
let pollJob = null;
let jobRodando = false;

// rota[&parâmetros]: 'planilhas/margem' ou 'clonar/gtin&item=MLB1' viram /ferramentas/api/...
async function api(rota, opcoes = {}) {
    const [caminho, ...extra] = rota.split('&');
    const r = await fetch('/ferramentas/api/' + caminho + (extra.length ? '?' + extra.join('&') : ''), opcoes);
    const corpo = await r.json().catch(() => null);
    if (!r.ok) throw new Error((corpo && corpo.erro) || `Erro ${r.status}`);
    return corpo;
}
const postJson = (rota, dados = {}) => api(rota, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(dados) });

function cartao(rotulo, valor, detalhe = '', destaque = '') {
    return `<div class="bg-gray-800 border ${destaque || 'border-gray-700'} rounded-xl p-4 min-w-0">
        <div class="text-xs uppercase tracking-wide text-gray-400">${rotulo}</div>
        <div class="text-xl sm:text-2xl font-bold tabular-nums mt-1">${valor}</div>
        <div class="text-xs text-gray-400 mt-1">${detalhe}</div></div>`;
}
const pilula = (texto, classe) => `<span class="text-[11px] px-1.5 py-0.5 rounded border ${classe} whitespace-nowrap">${esc(texto)}</span>`;

// Etiquetas do anúncio: tipo (Clássico/Premium) e envio (Full/Normal)
const COR_TIPO = { 'Premium': 'border-violet-500/50 text-violet-200 bg-violet-900/30', 'Clássico': 'border-sky-600/50 text-sky-200 bg-sky-900/20' };
const COR_ENVIO = { 'Full': 'border-emerald-500/50 text-emerald-200 bg-emerald-900/30', 'Normal': 'border-gray-600 text-gray-300' };
const etiquetas = l => (l.tipo ? pilula(l.tipo, COR_TIPO[l.tipo] || 'border-gray-600 text-gray-400') : '')
    + (l.envio ? pilula(l.envio === 'Full' ? '⚡ Full' : 'Normal', COR_ENVIO[l.envio] || 'border-gray-600 text-gray-400') : '');

const COR_MARGEM = {
    abaixo: 'bg-red-900/60 text-red-200 border-red-500/40',
    na: 'bg-emerald-900/40 text-emerald-200 border-emerald-500/30',
    acima: 'bg-amber-900/50 text-amber-200 border-amber-500/40',
    gratis: 'bg-gray-900 text-gray-300 border-gray-600',
};

// Situação da margem de uma linha da planilha: abaixo, na ou acima da meta, sem custo ou só com itens grátis
function situacao(l, margem) {
    if (l.custo == null) return 'sem';
    if (l.so_gratis) return 'gratis';
    if (l.margem == null) return 'sem';
    const { meta, tolerancia } = margem;
    return l.margem < meta - tolerancia ? 'abaixo' : l.margem > meta + tolerancia ? 'acima' : 'na';
}

// Última planilha de margem, com a situação de cada anúncio (a Margem e o Clonar usam)
async function buscarMargem() {
    const margem = (await api('margem')).resultado;
    if (margem) margem.linhas.forEach(l => {
        l.situacao = situacao(l, margem);
        // o "Você recebe" do ML: preço menos a taxa, o frete (frete grátis) e o adicional (sem frete grátis)
        l.recebe = Math.round((l.preco * (1 - l.taxa) - l.frete - l.adc) * 100) / 100;
        // distância da margem até a meta, em valor absoluto (vazio sem custo ou só com itens grátis)
        l.dmeta = l.margem == null || l.situacao === 'sem' || l.situacao === 'gratis' ? null : Math.abs(l.margem - margem.meta);
    });
    return margem;
}

function abrirModal(id) { const m = $(id); m.classList.remove('hidden'); m.classList.add('flex'); }
function fecharModal(id) { const m = $(id); m.classList.add('hidden'); m.classList.remove('flex'); }

// ===================================================================== estado e tarefa (job)

async function carregarEstado() {
    estado = await api('estado');
    mostrarJob(estado.job);
    return estado;
}

function mostrarJob(job) {
    const painel = $('#painelJob');
    jobRodando = !!job && job.estado === 'rodando';
    $$('.job').forEach(b => { b.disabled = jobRodando; });
    FERRAMENTAS.aoMudarJob(job);
    if (!job || (!jobRodando && job.visto)) {
        painel.classList.add('hidden');
        return;
    }
    painel.classList.remove('hidden');
    const nome = NOME_TAREFA[job.tipo] || 'Tarefa';
    const outraPagina = PAGINA_TAREFA[job.tipo] && PAGINA_TAREFA[job.tipo] !== location.pathname ? PAGINA_TAREFA[job.tipo]
        : !PAGINA_TAREFA[job.tipo] && location.pathname !== '/margem/' ? '/margem/' : null;
    const irPara = outraPagina ? `<a class="${CLASSE_BOTAO} text-sm" href="${outraPagina}">Abrir</a>` : '';
    const log = (job.log || []).length
        ? `<pre class="mt-3 bg-gray-900 border border-gray-700 rounded-lg p-3 text-xs text-gray-400 overflow-x-auto max-h-48 whitespace-pre-wrap break-words">${esc(job.log.join('\n'))}</pre>` : '';
    if (jobRodando) {
        const p = job.progresso;
        const porc = p && p.total ? Math.min(100, Math.round(100 * p.feitos / p.total)) : null;
        painel.className = 'bg-gray-800 border border-blue-500/40 rounded-xl p-4 sm:p-5 mb-6';
        painel.innerHTML = `
            <div class="flex flex-wrap justify-between items-start gap-3">
                <div class="min-w-0">
                    <h2 class="font-semibold text-gray-100"><span class="inline-block animate-spin" aria-hidden="true">⏳</span> ${esc(nome)}</h2>
                    <p class="text-sm text-gray-400">${esc(job.descricao)}${job.passos > 1 ? ` · passo ${job.passo} de ${job.passos}` : ''} · desde ${quando(job.inicio)}</p>
                </div>
                <div class="flex flex-wrap gap-2">${irPara}<button type="button" id="btnParar" class="${CLASSE_BOTAO} text-sm">⏹️ Parar</button></div>
            </div>
            ${porc !== null ? `
            <div class="mt-3">
                <div class="flex justify-between text-xs text-gray-400 mb-1"><span>${esc(p.rotulo)}</span><span class="tabular-nums">${p.feitos.toLocaleString('pt-BR')} / ${p.total.toLocaleString('pt-BR')} (${porc}%)</span></div>
                <div class="h-2 bg-gray-900 rounded-full overflow-hidden"><div class="h-full bg-blue-500 transition-all" style="width:${porc}%"></div></div>
            </div>` : ''}
            ${log}
            <p class="text-xs text-gray-500 mt-3">Pode fechar esta aba: a tarefa continua no servidor.</p>`;
        $('#btnParar').addEventListener('click', pararJob);
        return;
    }
    const cores = { ok: 'border-emerald-500/50', erro: 'border-red-500/50', parado: 'border-amber-500/50' };
    const icone = { ok: '✅', erro: '❌', parado: '⏸️' }[job.estado] || '';
    const modulo = job.tipo === 'mudanca_baixar' ? 'mudanca' : 'margem';
    // criação da opção de venda: o resumo do loop fica no histórico do Clonar; o log mostra o que aconteceu
    painel.className = `bg-gray-800 border ${cores[job.estado] || 'border-gray-700'} rounded-xl p-4 sm:p-5 mb-6`;
    painel.innerHTML = `
        <div class="flex flex-wrap justify-between items-start gap-3">
            <div class="min-w-0">
                <h2 class="font-semibold text-gray-100">${icone} ${esc(nome)}</h2>
                <p class="text-sm text-gray-300 break-words">${esc(job.mensagem)}</p>
                <p class="text-xs text-gray-500">${quando(job.inicio)} → ${quando(job.fim)}</p>
            </div>
            <div class="flex flex-wrap gap-2">
                ${job.arquivo ? `<a class="${CLASSE_PRIMARIO} text-sm" href="${urlPlanilha(modulo, job.arquivo)}">⬇️ ${esc(job.arquivo)}</a>` : ''}
                ${irPara}
                <button type="button" id="btnVisto" class="${CLASSE_BOTAO} text-sm">Ok</button>
            </div>
        </div>
        ${job.estado !== 'ok' || ['clonar', 'gtin', 'formato', 'mudanca_aplicar'].includes(job.tipo) ? log : ''}`;
    $('#btnVisto').addEventListener('click', async () => {
        await postJson('job/visto').catch(() => null);
        painel.classList.add('hidden');
    });
}

function acompanharJob() {
    if (pollJob) return;
    pollJob = setInterval(async () => {
        let job;
        try {
            job = (await api('job')).job;
        } catch (e) {
            return; // falha passageira: tenta de novo no próximo ciclo
        }
        mostrarJob(job);
        await FERRAMENTAS.aoAcompanhar(job);
        if (!job || job.estado !== 'rodando') {
            clearInterval(pollJob);
            pollJob = null;
            if (job) {
                const tipo = { ok: 'sucesso', erro: 'erro', parado: 'aviso' }[job.estado] || 'info';
                ML.toast(`${NOME_TAREFA[job.tipo] || 'Tarefa'}: ${job.mensagem}`, tipo);
            }
            await carregarEstado().catch(e => ML.toast(e.message, 'erro'));
            await FERRAMENTAS.aoTerminar(job && job.tipo);
        }
    }, 2000);
}

async function iniciarJob(dados) {
    try {
        const { job } = await postJson('job', dados);
        mostrarJob(job);
        await FERRAMENTAS.aoAcompanhar(job);
        acompanharJob();
        window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (e) {
        ML.toast(e.message, 'erro');
    }
}

async function pararJob() {
    const ok = await ML.confirmar('Parar a tarefa? O que já foi buscado fica salvo e dá para continuar depois.', { titulo: 'Parar', textoConfirmar: 'Parar', perigo: true });
    if (!ok) return;
    await postJson('job/parar').catch(e => ML.toast(e.message, 'erro'));
}

// ===================================================================== comum às páginas

// Número digitado no formato brasileiro ("1.234,56", "R$ 10"): NaN se vazio ou inválido
const lerNum = s => { let t = String(s).replace(/R\$|\s/g, ''); if (t.includes(',')) t = t.replace(/\./g, '').replace(',', '.'); return t === '' ? NaN : Number(t); };

// Dica flutuante: aparece logo ao passar o mouse (ou focar) em qualquer elemento com data-dica
function ligarDicas() {
    const dica = $('#dica');
    if (!dica) return;
    const mostrar = el => {
        dica.textContent = el.dataset.dica;
        dica.classList.remove('hidden');
        const r = el.getBoundingClientRect(), d = dica.getBoundingClientRect();
        const x = Math.max(8, Math.min(r.left, innerWidth - d.width - 8));
        const y = r.bottom + 6 + d.height > innerHeight ? r.top - d.height - 6 : r.bottom + 6;
        dica.style.left = x + 'px';
        dica.style.top = y + 'px';
    };
    const esconder = () => dica.classList.add('hidden');
    document.addEventListener('mouseover', e => { const el = e.target.closest('[data-dica]'); if (el) mostrar(el); });
    document.addEventListener('mouseout', e => { if (e.target.closest('[data-dica]')) esconder(); });
    document.addEventListener('focusin', e => { const el = e.target.closest('[data-dica]'); if (el) mostrar(el); });
    document.addEventListener('focusout', esconder);
    addEventListener('scroll', esconder, true);
}

// Clicar num código de anúncio copia o código
document.addEventListener('click', async e => {
    const botao = e.target.closest('[data-copiar]');
    if (!botao) return;
    try {
        await navigator.clipboard.writeText(botao.dataset.copiar);
        ML.toast(`${botao.dataset.copiar} copiado.`, 'sucesso');
    } catch (erro) {
        ML.toast('Não foi possível copiar.', 'erro');
    }
});

// Carrega o estado e, se houver tarefa rodando, acompanha. Devolve false se não deu para falar com o servidor.
async function iniciarFerramentas() {
    ligarDicas();
    try {
        await carregarEstado();
    } catch (e) {
        ML.toast(e.message, 'erro');
        return false;
    }
    if (jobRodando) acompanharJob();
    return true;
}
