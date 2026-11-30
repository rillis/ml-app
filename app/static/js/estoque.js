'use strict';
// Aba Estoque: lista por SKU, + e − em cada item, adicionar pelo formulário e as últimas alterações.
// API em /estoque/api (app/estoque/rotas.py). Os textos chegam puros e são escapados aqui.

let cache = [];

const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' }[c]));
const normalizar = txt => txt.toUpperCase().trim();

function carregar() {
  fetch('/estoque/api/listar')
    .then(r => r.json())
    .then(dados => {
      cache = dados;
      renderizar();
      carregarHistorico();
    });
}

function renderizar() {
  const termo = normalizar(document.getElementById('busca').value);
  document.getElementById('lista').innerHTML = cache
    .filter(item => item.qtd > 0)
    .filter(item => normalizar(item.sku).includes(termo))
    .sort((a, b) => a.sku.localeCompare(b.sku, 'pt-BR'))
    .map(item => `
        <div class="bg-gray-800 p-5 rounded-xl border border-gray-700 shadow-lg flex justify-between items-center transition-all duration-200 hover:-translate-y-1 hover:border-blue-500 hover:shadow-blue-500/20">
          <div>
            <span class="block text-lg font-bold text-gray-100">${esc(item.sku)}</span>
            <span class="text-sm text-gray-400">Qtd: <span class="text-emerald-400 font-semibold">${item.qtd}</span></span>
          </div>
          <div class="flex gap-2">
            <button type="button" data-remover="${esc(item.sku)}" aria-label="Remover ${esc(item.sku)}" class="bg-red-500/10 text-red-400 hover:bg-red-500 hover:text-white h-10 w-10 rounded-lg font-bold text-lg transition-colors flex items-center justify-center border border-red-500/20 hover:border-red-500">−</button>
            <button type="button" data-adicionar="${esc(item.sku)}" aria-label="Adicionar ${esc(item.sku)}" class="bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500 hover:text-white h-10 w-10 rounded-lg font-bold text-lg transition-colors flex items-center justify-center border border-emerald-500/20 hover:border-emerald-500">+</button>
          </div>
        </div>`).join('');
}

// Devolve true se a alteração foi gravada. Sempre recarrega a lista no final.
function movimentar(acao, sku, qtd) {
  return fetch('/estoque/api/' + acao, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sku, qtd })
  }).then(r => r.json()).then(res => {
    if (res.error) {
      ML.toast(res.error, 'erro');
      return false;
    }
    if (res.removido !== undefined && res.removido < res.pedido) {
      ML.toast(`Só havia ${res.removido} em estoque: ${res.removido} removido(s), não ${res.pedido}.`, 'aviso');
    }
    return true;
  }).catch(() => {
    ML.toast('Não foi possível salvar. Verifique a conexão e tente novamente.', 'erro');
    return false;
  }).finally(carregar);
}

async function remover(sku) {
  const item = cache.find(i => i.sku === sku);
  const qtd = await ML.perguntarQuantidade({
    titulo: `Remover ${sku}`,
    dica: item ? `Em estoque: ${item.qtd}` : '',
    textoConfirmar: 'Remover',
    perigo: true
  });
  if (qtd) movimentar('remover', sku.toUpperCase(), qtd);
}

async function adicionarSku(sku) {
  const item = cache.find(i => i.sku === sku);
  const qtd = await ML.perguntarQuantidade({
    titulo: `Adicionar ${sku}`,
    dica: item ? `Em estoque: ${item.qtd}` : '',
    textoConfirmar: 'Adicionar'
  });
  if (qtd) movimentar('adicionar', sku.toUpperCase(), qtd);
}

async function adicionar() {
  const sku = document.getElementById('sku').value.toUpperCase().trim();
  const qtd = document.getElementById('qtd').value;

  if (!sku || !qtd || qtd <= 0) return;

  if (await movimentar('adicionar', sku, qtd)) {
    document.getElementById('sku').value = '';
    document.getElementById('qtd').value = '';
  }
}

function copiarEstoque() {
  const itensEmEstoque = cache
    .filter(item => item.qtd > 0)
    .sort((a, b) => a.sku.localeCompare(b.sku, 'pt-BR'))
    .map(item => `${item.qtd}x ${item.sku}`)
    .join('\n');

  if (!itensEmEstoque) return;

  const btn = document.getElementById('btn-copy');
  const original = btn.innerHTML;
  const sucesso = () => {
    btn.innerHTML = '✅';
    setTimeout(() => { btn.innerHTML = original; }, 2000);
  };

  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(itensEmEstoque).then(sucesso);
    return;
  }
  // Pelo IP local (sem HTTPS) a API de área de transferência não existe: usa o método antigo
  const area = document.createElement('textarea');
  area.value = itensEmEstoque;
  Object.assign(area.style, { position: 'fixed', top: '0', left: '0', width: '2em', height: '2em', padding: '0', border: 'none', outline: 'none', boxShadow: 'none', background: 'transparent' });
  document.body.appendChild(area);
  area.focus();
  area.select();
  try {
    document.execCommand('copy');
    sucesso();
  } catch (err) {
    console.error('Falha ao copiar', err);
  }
  document.body.removeChild(area);
}

function carregarHistorico() {
  fetch('/estoque/api/historico')
    .then(r => r.json())
    .then(dados => {
      document.getElementById('hist').innerHTML = dados.map(item => `
          <div class="text-sm bg-gray-900/50 p-3 rounded-lg border border-gray-700/50 text-gray-300 flex flex-wrap gap-2 items-center">
            <span class="text-gray-500 min-w-[50px]">${esc(item.hora)}</span>
            <span class="text-blue-400">👤 ${esc(item.user)}</span>
            <span class="text-gray-600">|</span>
            <span class="font-medium text-gray-200">${esc(item.tipo)} ${item.qtd}</span>
            <span class="text-gray-500">(${esc(item.sku)})</span>
          </div>`).join('');
    });
}

document.getElementById('busca').addEventListener('input', renderizar);
document.getElementById('btn-copy').addEventListener('click', copiarEstoque);
document.getElementById('btn-adicionar').addEventListener('click', adicionar);
document.getElementById('lista').addEventListener('click', e => {
  const menos = e.target.closest('[data-remover]');
  if (menos) remover(menos.dataset.remover);
  const mais = e.target.closest('[data-adicionar]');
  if (mais) adicionarSku(mais.dataset.adicionar);
});

// Atualiza a cada 5 s, só com a aba visível
carregar();
setInterval(() => { if (!document.hidden) carregar(); }, 5000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) carregar(); });
