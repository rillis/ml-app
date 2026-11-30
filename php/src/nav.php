<?php
// Barra do topo. O menu vem do app/menu.json (montado em /var/www/html/menu.json), o mesmo que o Flask
// usa em app/templates/_nav.html: mudou a marcação aqui, mude lá também.
// No celular só o nome aparece, para o menu caber em uma linha.
$menu = json_decode((string) @file_get_contents(__DIR__ . '/../menu.json'), true) ?: [];
$scriptAtual = $_SERVER['SCRIPT_NAME'] ?? '';
$navAtivo = fn(string $caminho): bool => str_starts_with($scriptAtual, $caminho);
$navClasse = fn(bool $ativo): string => 'shrink-0 whitespace-nowrap px-2.5 sm:px-3 py-2 sm:py-1.5 rounded-lg text-sm font-semibold transition-colors '
    . ($ativo ? 'bg-blue-600 text-white' : 'text-gray-300 hover:bg-gray-700 hover:text-white');
$navE = fn(string $t): string => htmlspecialchars($t, ENT_QUOTES, 'UTF-8');
$links = array_filter($menu, fn($m) => isset($m['caminho']));
$grupos = array_filter($menu, fn($m) => isset($m['itens']));
?>
<!-- As margens negativas acompanham o p-4 / sm:p-8 do <body> de cada página -->
<nav class="sticky top-0 z-40 flex-shrink-0 -mx-4 -mt-4 px-3 sm:-mx-8 sm:-mt-8 sm:px-8 mb-6 py-2 sm:py-3 bg-gray-800 border-b border-gray-700 shadow-lg flex items-center justify-between gap-2 sm:gap-3">
    <div class="flex items-center gap-1 sm:gap-2 min-w-0">
        <div class="flex items-center gap-1 sm:gap-2 min-w-0 overflow-x-auto [scrollbar-width:none]">
            <?php foreach ($links as $m): $ativo = $navAtivo($m['caminho']); ?>
                <a href="<?= $navE($m['caminho']) ?>"<?= $ativo ? ' aria-current="page"' : '' ?> class="<?= $navClasse($ativo) ?>"><span class="hidden sm:inline"><?= $navE($m['icone']) ?> </span><?= $navE($m['nome']) ?></a>
            <?php endforeach; ?>
        </div>
        <?php foreach ($grupos as $g): $ativo = (bool) array_filter($g['itens'], fn($i) => $navAtivo($i['caminho'])); ?>
            <details class="relative shrink-0" data-menu>
                <summary class="<?= $navClasse($ativo) ?> list-none cursor-pointer select-none [&::-webkit-details-marker]:hidden"><span class="hidden sm:inline"><?= $navE($g['icone']) ?> </span><?= $navE($g['nome']) ?> <span class="text-xs opacity-70" aria-hidden="true">▾</span></summary>
                <div class="absolute left-0 mt-2 min-w-[11rem] bg-gray-800 border border-gray-700 rounded-lg shadow-2xl p-1 z-50">
                    <?php foreach ($g['itens'] as $i): $sub = $navAtivo($i['caminho']); ?>
                        <a href="<?= $navE($i['caminho']) ?>"<?= $sub ? ' aria-current="page"' : '' ?> class="flex items-center gap-2 px-3 py-2 rounded-md text-sm font-semibold whitespace-nowrap <?= $sub ? 'bg-blue-600 text-white' : 'text-gray-300 hover:bg-gray-700 hover:text-white' ?>"><span aria-hidden="true"><?= $navE($i['icone']) ?></span><?= $navE($i['nome']) ?></a>
                    <?php endforeach; ?>
                </div>
            </details>
        <?php endforeach; ?>
    </div>
    <div class="flex items-center gap-3 text-sm text-gray-400 shrink-0">
        <span class="hidden sm:inline">Usuário: <span class="text-blue-400"><?= htmlspecialchars($_SESSION['user'], ENT_QUOTES, 'UTF-8') ?></span></span>
    </div>
</nav>
<script>
    // Um menu aberto por vez; fecha ao clicar fora ou com Esc. No celular, a faixa rola até a aba atual.
    (() => {
        const ativo = document.querySelector('nav > div > div > a[aria-current="page"]');
        if (ativo) ativo.parentElement.scrollLeft = ativo.offsetLeft - ativo.parentElement.offsetLeft - 8;
        const menus = [...document.querySelectorAll('details[data-menu]')];
        menus.forEach(m => m.addEventListener('toggle', () => { if (m.open) menus.forEach(o => { if (o !== m) o.open = false; }); }));
        document.addEventListener('click', e => menus.forEach(m => { if (!m.contains(e.target)) m.open = false; }));
        document.addEventListener('keydown', e => { if (e.key === 'Escape') menus.forEach(m => { m.open = false; }); });
    })();
</script>
