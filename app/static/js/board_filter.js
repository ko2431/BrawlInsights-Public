// /app/static/js/board_filter.js
// 掲示板のフィルター（B-119 段階4）。標準のセレクトの代わりに、バーの「フィルター」ボタンを押すと、
// すりガラスのポップアップ（js/glass_pop.js）に全項目を出す（なんでも・チーム・フレンド・クラブ・通知）。
// ボタンの見た目は css/pages/board_shell.css の .board-filter-btn、ポップアップは css/components/glass_pop.css。
(function () {
    'use strict';
    if (window.BIBoardFilter) return;

    const G = () => window.BIGlassPop;

    function open(anchor, build, opts) {
        const g = G();
        if (!g) return null;
        return g.open(anchor, build, Object.assign({ className: 'board-filter-pop' }, opts));
    }
    function close() { const g = G(); if (g) g.close(); }
    function section(pop, title) { return G().section(pop, title); }
    function option(parent, spec) { return G().option(parent, spec); }
    function switchRow(parent, spec) { return G().switchRow(parent, spec); }
    function head(parent, title, linkLabel, onLink) { return G().head(parent, title, linkLabel, onLink); }
    function reset(pop, label, onClick) { return G().reset(pop, label, onClick); }

    // ---------------------------------------------------------------- バーのボタン
    // button: .board-filter-btn（テンプレートに置く）。spec: { label() → 文字, state() → '' | 'on' | 'warn', build(pop, rebuild) }
    function attach(button, spec) {
        if (!button) return null;
        const valueEl = button.querySelector('.board-filter-btn__v');
        const dotEl = button.querySelector('.board-filter-btn__dot');
        let curRebuild = null;
        function refresh() {
            const state = spec.state ? spec.state() : '';
            if (valueEl) valueEl.textContent = spec.label();
            if (dotEl) dotEl.hidden = !state;
            button.classList.toggle('is-filtered', Boolean(state));
            button.classList.toggle('is-warn', state === 'warn');
            const g = G();
            if (curRebuild && g && g.isOpenFor(button)) curRebuild();
        }
        button.addEventListener('click', () => open(button, (pop, rebuild) => {
            curRebuild = rebuild;
            spec.build(pop, rebuild);
        }, {
            onClose: () => { curRebuild = null; },
        }));
        refresh();
        return { refresh, close };
    }

    window.BIBoardFilter = { attach, open, close, section, option, switchRow, head, reset };
})();
