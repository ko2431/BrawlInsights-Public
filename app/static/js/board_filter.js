// /app/static/js/board_filter.js
// 掲示板のフィルター（B-119 段階4）。標準のセレクトの代わりに、バーの「フィルター」ボタンを押すと、
// メニューと同じすりガラスのポップアップに全項目を出す（なんでも・チーム・フレンド・クラブ・通知）。
// 見た目は css/pages/board_shell.css の .board-filter-*。各掲示板の JS が BIBoardFilter.attach で中身を決める。
// - ボタンをもう一度押す・外を押す・スクロールで閉じる。下のタブバー（スマホ）に重ならない高さに収める
// - 条件が「すべて」でないときは、ボタンの値の前に青い点（何も選んでいないときは赤）
(function () {
    'use strict';
    if (window.BIBoardFilter) return;

    const CHECK = '<svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 9.5l3.5 3.5 7.5-8"/></svg>';
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

    // ---------------------------------------------------------------- ポップアップ
    let cur = null; // { pop, anchor, rebuild }
    function close() {
        if (!cur) return;
        const { pop, anchor } = cur;
        cur = null;
        anchor.setAttribute('aria-expanded', 'false');
        pop.classList.add('is-closing');
        setTimeout(() => pop.remove(), 200);
    }
    function place(pop, anchor) {
        const r = anchor.getBoundingClientRect();
        const vw = document.documentElement.clientWidth;
        const vh = window.innerHeight;
        // スマホの下のタブバー（.footer-mobile-nav。PC では隠れている）に重ならないように。
        // モーダルの中の選ぶ欄（sheet.js）から開いたときは、タブバーはモーダルの裏なので気にしない
        const nav = document.body.classList.contains('modal-open') ? null : document.querySelector('.footer-mobile-nav');
        const navTop = nav && nav.getBoundingClientRect().height ? nav.getBoundingClientRect().top : vh;
        const bottomLimit = Math.min(vh, navTop) - 10;
        const w = pop.offsetWidth;
        const left = Math.max(10, Math.min(r.left, vw - w - 10));
        const below = bottomLimit - (r.bottom + 6);
        const above = r.top - 6 - 10;
        const h = pop.scrollHeight;
        let top;
        let origin;
        if (h <= below || below >= above) {
            top = r.bottom + 6;
            origin = 'top';
            pop.style.maxHeight = `${Math.max(160, below)}px`;
        } else {
            pop.style.maxHeight = `${Math.max(160, above)}px`;
            top = r.top - 6 - Math.min(h, above);
            origin = 'bottom';
        }
        pop.style.left = `${left}px`;
        pop.style.top = `${Math.max(10, top)}px`;
        pop.style.transformOrigin = `${origin} ${r.left + r.width / 2 - left < w / 2 ? 'left' : 'right'}`;
    }
    function open(anchor, build) {
        if (cur && cur.anchor === anchor) { close(); return; }
        close();
        const pop = document.createElement('div');
        pop.className = 'board-filter-pop';
        pop.setAttribute('role', 'dialog');
        document.body.appendChild(pop);
        const rebuild = () => {
            const scroll = pop.scrollTop;
            pop.textContent = '';
            build(pop, rebuild);
            pop.scrollTop = scroll;
        };
        rebuild();
        place(pop, anchor);
        anchor.setAttribute('aria-expanded', 'true');
        cur = { pop, anchor, rebuild };
    }
    document.addEventListener('pointerdown', (e) => {
        if (cur && !cur.pop.contains(e.target) && !cur.anchor.contains(e.target)) close();
    }, true);
    window.addEventListener('scroll', () => close(), { passive: true });
    window.addEventListener('resize', () => close());
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });

    // ---------------------------------------------------------------- 中身の部品
    function section(pop, title) {
        const sec = document.createElement('div');
        sec.className = 'board-filter-pop__sec';
        if (title) {
            const t = document.createElement('p');
            t.className = 'board-filter-pop__t';
            t.textContent = title;
            sec.appendChild(t);
        }
        pop.appendChild(sec);
        return sec;
    }
    // 1つを選ぶ行（選んだものに青いチェック）・いくつでも選ぶ行（四角のチェック）
    function option(parent, { label, sub, icon, iconClass, on, multi, onClick }) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `board-filter-opt${on ? ' is-on' : ''}`;
        b.setAttribute(multi ? 'aria-pressed' : 'aria-checked', on ? 'true' : 'false');
        if (!multi) b.setAttribute('role', 'menuitemradio');
        b.innerHTML = (icon ? `<img class="board-filter-opt__icon${iconClass ? ` ${iconClass}` : ''}" src="${esc(icon)}" alt="">` : '')
            + `<span class="board-filter-opt__label">${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span>`
            + (multi ? `<span class="board-filter-opt__box">${CHECK}</span>` : `<span class="board-filter-opt__check">${CHECK}</span>`);
        b.addEventListener('click', onClick);
        parent.appendChild(b);
        return b;
    }
    // スイッチの行（連投を排除して表示 など）
    function switchRow(parent, { label, sub, on, onClick }) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `board-filter-opt board-filter-opt--switch${on ? ' is-on' : ''}`;
        b.setAttribute('role', 'switch');
        b.setAttribute('aria-checked', on ? 'true' : 'false');
        b.innerHTML = `<span class="board-filter-opt__label">${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span>`
            + `<input type="checkbox" class="bi-switch bi-switch--sm" tabindex="-1" aria-hidden="true"${on ? ' checked' : ''}>`;
        b.addEventListener('click', onClick);
        parent.appendChild(b);
        return b;
    }
    // 見出しの行（右に「すべて外す」などのリンク）
    function head(parent, title, linkLabel, onLink) {
        const h = document.createElement('div');
        h.className = 'board-filter-pop__head';
        h.innerHTML = `<span>${esc(title)}</span>`;
        if (linkLabel) {
            const l = document.createElement('button');
            l.type = 'button';
            l.className = 'board-filter-pop__link';
            l.textContent = linkLabel;
            l.addEventListener('click', onLink);
            h.appendChild(l);
        }
        parent.appendChild(h);
        return h;
    }
    function reset(pop, label, onClick) {
        const foot = document.createElement('div');
        foot.className = 'board-filter-pop__foot';
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'board-filter-pop__link';
        b.textContent = label;
        b.addEventListener('click', onClick);
        foot.appendChild(b);
        pop.appendChild(foot);
    }

    // ---------------------------------------------------------------- バーのボタン
    // button: .board-filter-btn（テンプレートに置く）。spec: { label() → 文字, state() → '' | 'on' | 'warn', build(pop, rebuild) }
    function attach(button, spec) {
        if (!button) return null;
        const valueEl = button.querySelector('.board-filter-btn__v');
        const dotEl = button.querySelector('.board-filter-btn__dot');
        function refresh() {
            const state = spec.state ? spec.state() : '';
            if (valueEl) valueEl.textContent = spec.label();
            if (dotEl) dotEl.hidden = !state;
            button.classList.toggle('is-filtered', Boolean(state));
            button.classList.toggle('is-warn', state === 'warn');
            if (cur && cur.anchor === button) cur.rebuild();
        }
        button.addEventListener('click', () => open(button, (pop, rebuild) => spec.build(pop, rebuild)));
        refresh();
        return { refresh, close };
    }

    window.BIBoardFilter = { attach, open, close, section, option, switchRow, head, reset };
})();
