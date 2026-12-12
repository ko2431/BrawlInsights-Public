// /app/static/js/sheet.js
// 投稿・通報などのモーダル（.post-modal-*）の動き（B-119 段階5）。見た目は css/components/sheet.css。
// ページを読み込んだときに、ページにあるモーダルへ次のものを付ける（開く・閉じるは今までどおり各ページの JS）。
// - 下へ引いて閉じる: 上の帯から（マウスでも指でも）。指のときは、中身が一番上までスクロールしていれば中身からも
// - 選ぶ欄: data-sheet-select="rows" は行で選ぶ（通報の理由・贈る量）、"native" は標準のまま。ほかは押すとフィルターと同じすりガラスの一覧
//   （js/board_filter.js があるページだけ。なければ標準のセレクトのまま）
// - 入力欄の下の判定（.form-field-status）: 絵文字をやめて線のアイコン、何もないときは畳む
// - 下書き: data-sheet-draft="キー" のモーダルは、入力中の内容を sessionStorage に残し、最初に開いたときに黙って戻す。
//   投稿できたら各ページが BISheet.clearDraft(モーダル) を呼ぶ
// - Esc で閉じる: data-sheet-esc を付けたモーダルは、一番手前に開いているときに Esc で閉じるボタンを押す
//   （掲示板の4種のうち3種・アカウント・大会などは各ページの処理で閉じるので付けない。付けるのは自前の処理がないページ）
// - 上の赤い文: BISheet.alert(モーダル, 文) で中身の一番上に出す（投稿・トークンの贈呈の失敗。閉じたら消える。文が空なら消す）
//   （検討メモ docs/plans/toast_expand_plan_2026-12-08.md の 8.1 の3。見た目は form_kit の .fk-alert と同じ）
(function () {
    'use strict';
    if (window.BISheet) return;

    const ja = (document.documentElement.lang || 'ja').startsWith('ja');
    const T = (j, e) => (ja ? j : e);
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const CHECK = '<svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 9.5l3.5 3.5 7.5-8"/></svg>';

    // ---------------------------------------------------------------- 下へ引いて閉じる
    // o: { content, head, body（null なら中身からは引かない）, close（閉じるボタン）, enabled() }
    function bindDrag(ov, o = {}) {
        if (!ov || ov._sheetDrag) return;
        const content = ov.querySelector(o.content || '.post-modal-content');
        const head = ov.querySelector(o.head || '.post-modal-header');
        const body = o.body === null ? null : ov.querySelector(o.body || '.post-modal-body');
        if (!content || !head) return;
        ov._sheetDrag = true;
        const isOpen = () => ov.classList.contains('active') && (!o.enabled || o.enabled());
        const DIM = 0.32;
        let active = false;
        let y0 = 0;
        let dy = 0;
        let lastY = 0;
        let lastT = 0;
        let vel = 0;
        function start(y) {
            active = true;
            y0 = y;
            dy = 0;
            lastY = y;
            lastT = performance.now();
            vel = 0;
            content.classList.add('is-dragging');
            ov.classList.add('is-dragging');
        }
        function move(y) {
            const raw = y - y0;
            dy = raw > 0 ? raw : raw * 0.15; // 上へは少しだけ（ゴムのように）
            content.style.transform = `translateY(${dy}px)`;
            const now = performance.now();
            vel = (y - lastY) / Math.max(1, now - lastT);
            lastY = y;
            lastT = now;
            const h = content.offsetHeight || 1;
            ov.style.backgroundColor = `rgba(0, 0, 0, ${(DIM * Math.max(0, 1 - Math.max(0, dy) / h)).toFixed(3)})`;
        }
        function end() {
            if (!active) return;
            active = false;
            content.classList.remove('is-dragging');
            ov.classList.remove('is-dragging');
            const h = content.offsetHeight;
            if (dy > Math.min(140, h * 0.3) || (vel > 0.6 && dy > 24)) {
                dismiss();
            } else {
                content.style.transform = '';
                ov.style.backgroundColor = '';
            }
        }
        function dismiss() {
            content.classList.add('is-dismissing');
            content.style.transform = `translateY(${window.innerHeight + 40}px)`;
            ov.style.backgroundColor = 'rgba(0, 0, 0, 0)';
            setTimeout(() => {
                // 閉じるのは各ページの処理に任せる（履歴・body.modal-open・Alpine の状態もそちらで戻る）
                const btn = ov.querySelector(o.close || '.post-modal-close-btn');
                if (btn) btn.click(); else ov.classList.remove('active');
                setTimeout(() => {
                    content.style.transform = '';
                    content.classList.remove('is-dismissing');
                    ov.style.backgroundColor = '';
                }, 480);
            }, 280);
        }
        head.addEventListener('pointerdown', (e) => {
            if (!isOpen() || e.button > 0 || e.target.closest('button, a, input, textarea, select')) return;
            try { head.setPointerCapture(e.pointerId); } catch (err) { /* 指がもう離れていれば取れない */ }
            start(e.clientY);
        });
        head.addEventListener('pointermove', (e) => { if (active) move(e.clientY); });
        head.addEventListener('pointerup', end);
        head.addEventListener('pointercancel', end);
        if (!body) return;
        let ty0 = null;
        let fromBody = false;
        body.addEventListener('touchstart', (e) => {
            ty0 = isOpen() && body.scrollTop <= 0 && e.touches.length === 1 ? e.touches[0].clientY : null;
            fromBody = false;
        }, { passive: true });
        body.addEventListener('touchmove', (e) => {
            if (ty0 == null) return;
            const y = e.touches[0].clientY;
            if (!fromBody) {
                // 入力欄の中のスクロール・選択は邪魔しない
                if (e.target.closest && e.target.closest('textarea, input, select')) { ty0 = null; return; }
                if (y - ty0 > 6 && body.scrollTop <= 0) { fromBody = true; start(ty0); } else if (y < ty0) { ty0 = null; return; } else return;
            }
            e.preventDefault();
            move(y);
        }, { passive: false });
        const touchEnd = () => { if (fromBody) end(); ty0 = null; fromBody = false; };
        body.addEventListener('touchend', touchEnd);
        body.addEventListener('touchcancel', touchEnd);
    }

    // ---------------------------------------------------------------- 選ぶ欄
    function setValue(sel, v) {
        sel.value = v;
        sel.dispatchEvent(new Event('input', { bubbles: true }));
        sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    // JS が value・selectedIndex を書き換えたとき（「直近の投稿内容を再利用する」など）も、見た目を合わせる
    function watchValue(sel, render) {
        const proto = HTMLSelectElement.prototype;
        ['value', 'selectedIndex'].forEach((key) => {
            const d = Object.getOwnPropertyDescriptor(proto, key);
            if (!d || !d.set) return;
            Object.defineProperty(sel, key, {
                configurable: true,
                get() { return d.get.call(this); },
                set(v) { d.set.call(this, v); render(); },
            });
        });
        sel.addEventListener('change', render);
        new MutationObserver(render).observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled'] });
    }
    const TIER_NAMES = {
        bronze: T('ブロンズ', 'Bronze'), silver: T('シルバー', 'Silver'), gold: T('ゴールド', 'Gold'),
        platinum: T('プラチナ', 'Platinum'), black: T('ブラック', 'Black'),
    };
    function buildRows(sel) {
        const cond = sel.closest('.post-modal-conditions') || sel.parentNode;
        const rows = document.createElement('div');
        rows.className = 'sheet-rows';
        rows.setAttribute('role', 'radiogroup');
        const label = sel.id && document.querySelector(`label[for="${CSS.escape(sel.id)}"]`);
        if (label) rows.setAttribute('aria-label', label.textContent.replace(/[:：]\s*$/, '').trim());
        cond.classList.add('sheet-native-hidden');
        cond.parentNode.insertBefore(rows, cond.nextSibling);
        const tiers = sel.hasAttribute('data-sheet-tiers');
        const render = () => {
            rows.textContent = '';
            [...sel.options].filter((o) => o.value !== '' && !o.disabled).forEach((o) => {
                const b = document.createElement('button');
                b.type = 'button';
                b.className = `sheet-row${sel.value === o.value ? ' is-on' : ''}`;
                b.setAttribute('role', 'radio');
                b.setAttribute('aria-checked', sel.value === o.value ? 'true' : 'false');
                const tier = o.dataset.tier || '';
                b.innerHTML = (tiers ? `<span class="sheet-tier sheet-tier--${esc(tier || 'none')}"${tier ? ` title="${esc(TIER_NAMES[tier] || tier)}"` : ''} aria-hidden="true"></span>` : '')
                    + `<span class="sheet-row__label">${esc(o.textContent.trim())}</span><span class="sheet-row__check">${CHECK}</span>`;
                b.addEventListener('click', () => setValue(sel, o.value));
                rows.appendChild(b);
            });
        };
        watchValue(sel, render);
        render();
        return render;
    }
    // 下向きの矢印（glass_pop.js の選ぶ欄と同じ。開くと回る）
    const DD_CHEV = '<svg viewBox="0 0 12 8" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.2 1.8l4.8 4.6 4.8-4.6"/></svg>';
    function buildDropdown(sel) {
        const F = window.BIGlassPop || window.BIBoardFilter;
        if (!F) return null;
        const dd = document.createElement('button');
        dd.type = 'button';
        // 条件設定の行は、アカウントタブのオプションと同じ囲いのある選ぶ欄（glass_pop.css の .bi-select--row）。
        // 単独の選ぶ欄（大会のリンク）は、入力欄と同じ灰色の箱
        const inRow = Boolean(sel.closest('.post-modal-conditions-filter-form'));
        dd.className = inRow ? 'bi-select bi-select--row' : 'sheet-dd sheet-dd--block';
        dd.setAttribute('aria-haspopup', 'listbox');
        dd.setAttribute('aria-expanded', 'false');
        const label = sel.id && document.querySelector(`label[for="${CSS.escape(sel.id)}"]`);
        if (label) dd.setAttribute('aria-label', label.textContent.replace(/[:：]\s*$/, '').trim());
        sel.classList.add('sheet-native-hidden');
        sel.parentNode.insertBefore(dd, sel.nextSibling);
        const render = () => {
            const o = sel.options[sel.selectedIndex];
            const text = esc(o ? o.textContent.trim() : '-');
            if (inRow) {
                dd.innerHTML = `<span class="bi-select__v">${text}</span><span class="bi-select__chev">${DD_CHEV}</span>`;
                dd.classList.toggle('is-placeholder', !o || o.value === ''); // 「設定しない」は薄い色
            } else {
                dd.innerHTML = `<span class="sheet-dd__v">${text}</span>`;
            }
            dd.disabled = sel.disabled;
        };
        const pick = (v) => { setValue(sel, v); F.close(); };
        dd.addEventListener('click', () => F.open(dd, (pop) => {
            let sec = F.section(pop, '');
            [...sel.children].forEach((child) => {
                if (child.tagName === 'OPTGROUP') {
                    sec = F.section(pop, child.label);
                    [...child.children].forEach((o) => {
                        if (!o.disabled) F.option(sec, { label: o.textContent.trim(), on: sel.value === o.value, onClick: () => pick(o.value) });
                    });
                } else if (child.tagName === 'OPTION' && !child.disabled) {
                    F.option(sec, { label: child.textContent.trim(), on: sel.value === child.value, onClick: () => pick(child.value) });
                }
            });
        }));
        watchValue(sel, render);
        render();
        return render;
    }
    function enhanceSelects(ov) {
        ov.querySelectorAll('.post-modal-body select').forEach((sel) => {
            if (sel._sheet || sel.getAttribute('data-sheet-select') === 'native') return; // native: 標準の選ぶ欄のまま（アカウントタブの秘密の質問。B-123）
            const render = sel.getAttribute('data-sheet-select') === 'rows' ? buildRows(sel) : buildDropdown(sel);
            if (render) sel._sheet = render;
        });
    }

    // ---------------------------------------------------------------- 入力欄の下の判定
    const STATUS_SVG = {
        ok: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="8.2"/><path d="M6.4 10.3l2.4 2.4 4.8-5"/></svg>',
        err: '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="8.2"/><path d="M7.3 7.3l5.4 5.4M12.7 7.3l-5.4 5.4"/></svg>',
        idle: '<svg viewBox="0 0 20 20"><path d="M8.6 11.4a3.2 3.2 0 0 0 4.5 0l2.4-2.4a3.2 3.2 0 0 0-4.5-4.5l-.8.8"/><path d="M11.4 8.6a3.2 3.2 0 0 0-4.5 0L4.5 11a3.2 3.2 0 0 0 4.5 4.5l.8-.8"/></svg>',
        tag: '<svg viewBox="0 0 20 20"><path d="M7.5 3.5l-1.5 13M14 3.5l-1.5 13M3.8 7.5h13M3.2 12.5h13"/></svg>',
        wait: '<svg viewBox="0 0 20 20" class="sheet-status__spin"><circle cx="10" cy="10" r="7.5" opacity=".25"/><path d="M10 2.5a7.5 7.5 0 0 1 7.5 7.5"/></svg>',
    };
    // 何も入っていないときの案内（リンク・プレイヤータグだけ）
    function idleText(st) {
        if (st.id === 'link-status') return T('リンクを貼り付けてください', 'Paste a link');
        if (st.id === 'host-player-tag-status') return T('プレイヤータグを入力してください', 'Enter a player tag');
        return '';
    }
    function bindStatus(st) {
        if (st._sheet) return;
        st._sheet = true;
        const box = document.createElement('div');
        box.className = 'sheet-status is-empty';
        box.setAttribute('aria-live', 'polite');
        box.innerHTML = '<div class="sheet-status__in"><span class="sheet-status__icon"></span><span class="sheet-status__text"></span></div>';
        st.after(box);
        const icon = box.querySelector('.sheet-status__icon');
        const textEl = box.querySelector('.sheet-status__text');
        const field = st.parentElement && st.parentElement.querySelector('textarea, input[type="text"], input:not([type])');
        let last = 'none|';
        const has = (c) => st.classList.contains(c) || !!st.querySelector(`.${c}`);
        const render = () => {
            let text = st.textContent.trim().replace(/^(❌|✅|⚠️?)\s*/u, '');
            if (/^(OK|Okay)$/.test(text)) text = T('リンクを確認しました', 'Link looks good');
            let state;
            if (/^(\.\.\.|…)$/.test(text)) { state = 'wait'; text = ''; }
            else if (text) state = has('text-green-500') ? 'ok' : 'err';
            else if (field && field.value.trim()) state = idleText(st) ? 'wait' : 'none';
            else state = idleText(st) ? 'idle' : 'none';
            const shown = text || (state === 'wait' ? T('確認しています…', 'Checking…') : state === 'idle' ? idleText(st) : '');
            const key = `${state}|${shown}`;
            if (key === last) return;
            last = key;
            box.dataset.state = state;
            box.classList.toggle('is-empty', state === 'none');
            if (state === 'none') return;
            icon.innerHTML = state === 'idle' && st.id === 'host-player-tag-status' ? STATUS_SVG.tag : STATUS_SVG[state];
            textEl.textContent = shown;
            box.classList.remove('is-swap');
            void box.offsetWidth; // 入れ替わりの動きをやり直す
            box.classList.add('is-swap');
        };
        new MutationObserver(render).observe(st, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['class'] });
        if (field) field.addEventListener('input', render);
        render();
    }

    // ---------------------------------------------------------------- 下書き（sessionStorage）
    const DRAFT_PREFIX = 'biSheetDraft:';
    // 選んだ状態をクラスで持つボタン（なんでものカテゴリー・チームのカテゴリーとモード）
    const CHOICE_ATTRS = ['data-category', 'data-category-value', 'data-mode-value'];
    function draftFields(ov) {
        return [...ov.querySelectorAll('.post-modal-body input[id], .post-modal-body textarea[id], .post-modal-body select[id]')]
            .filter((el) => el.id !== 'terms-checkbox' && !['hidden', 'file', 'password'].includes(el.type));
    }
    function collectDraft(ov) {
        const fields = {};
        let filled = false;
        draftFields(ov).forEach((el) => {
            if (el.type === 'checkbox' || el.type === 'radio') {
                fields[el.id] = el.checked;
                if (el.checked) filled = true;
            } else {
                fields[el.id] = el.value;
                if (el.value && el.tagName !== 'SELECT') filled = true;
                if (el.tagName === 'SELECT' && el.value && el.selectedIndex > 0) filled = true;
            }
        });
        const choices = [];
        CHOICE_ATTRS.forEach((attr) => {
            ov.querySelectorAll(`.post-modal-body [${attr}].selected`).forEach((el) => {
                choices.push([attr, el.getAttribute(attr)]);
                filled = true;
            });
        });
        return filled ? { fields, choices } : null;
    }
    function saveDraft(ov) {
        const key = ov.dataset.sheetDraft;
        if (!key || ov._sheetRestoring || ov._sheetDraftCleared) return;
        try {
            const data = collectDraft(ov);
            if (data) sessionStorage.setItem(DRAFT_PREFIX + key, JSON.stringify(data));
            else sessionStorage.removeItem(DRAFT_PREFIX + key);
        } catch (e) { /* 保存できない（プライベートモードなど）ときは何もしない */ }
    }
    function clearDraft(ov) {
        const el = typeof ov === 'string' ? document.getElementById(ov) : ov;
        if (!el || !el.dataset.sheetDraft) return;
        clearTimeout(el._sheetDraftTimer);
        el._sheetDraftCleared = true;
        try { sessionStorage.removeItem(DRAFT_PREFIX + el.dataset.sheetDraft); } catch (e) { /* 何もしない */ }
    }
    function restoreDraft(ov) {
        let data = null;
        try { data = JSON.parse(sessionStorage.getItem(DRAFT_PREFIX + ov.dataset.sheetDraft) || 'null'); } catch (e) { data = null; }
        if (!data || !data.fields) return;
        // すでに何か入っている（ページの JS が入れた）ときは上書きしない
        if (collectDraft(ov)) return;
        ov._sheetRestoring = true;
        const fire = (el, type) => el.dispatchEvent(new Event(type, { bubbles: true }));
        const byId = (id) => { const el = document.getElementById(id); return el && ov.contains(el) ? el : null; };
        try {
            // 1. チェック（後から募集など）→ 2. カテゴリー・モード → 3. 文字 → 4. 選ぶ欄（選んだカテゴリーで出る欄が変わるため、この順）
            Object.entries(data.fields).forEach(([id, v]) => {
                const el = byId(id);
                if (el && (el.type === 'checkbox' || el.type === 'radio') && !el.disabled && el.checked !== Boolean(v)) {
                    el.checked = Boolean(v);
                    fire(el, 'change');
                }
            });
            (data.choices || []).forEach(([attr, v]) => {
                const el = ov.querySelector(`.post-modal-body [${attr}="${CSS.escape(String(v))}"]`);
                if (el && !el.classList.contains('selected')) el.click();
            });
            Object.entries(data.fields).forEach(([id, v]) => {
                const el = byId(id);
                if (!el || el.tagName === 'SELECT' || el.type === 'checkbox' || el.type === 'radio' || typeof v !== 'string' || !v) return;
                el.value = v;
                fire(el, 'input');
            });
            Object.entries(data.fields).forEach(([id, v]) => {
                const el = byId(id);
                if (!el || el.tagName !== 'SELECT' || !v) return;
                const apply = () => {
                    if (![...el.options].some((o) => o.value === v)) return false;
                    el.value = v;
                    fire(el, 'change');
                    return true;
                };
                // 選択肢をあとから読み込む欄（大会のリンク）は、届いたときに1回だけ戻す
                if (!apply()) {
                    const mo = new MutationObserver(() => { if (apply()) mo.disconnect(); });
                    mo.observe(el, { childList: true, subtree: true });
                    setTimeout(() => mo.disconnect(), 15000);
                }
            });
        } finally {
            ov._sheetRestoring = false;
        }
    }
    function bindDraft(ov) {
        if (!ov.dataset.sheetDraft || ov._sheetDraft) return;
        ov._sheetDraft = true;
        const body = ov.querySelector('.post-modal-body');
        if (!body) return;
        const later = () => {
            ov._sheetDraftCleared = false;
            clearTimeout(ov._sheetDraftTimer);
            ov._sheetDraftTimer = setTimeout(() => saveDraft(ov), 400);
        };
        ['input', 'change', 'click'].forEach((type) => body.addEventListener(type, later));
        // 閉じたとき・ページを離れるときにも残す（「直近の投稿内容を再利用する」は値をまとめて書き換えるため）
        window.addEventListener('pagehide', () => { if (ov._sheetOpened) saveDraft(ov); });
        ov._sheetOnOpen = () => {
            ov._sheetDraftCleared = false;
            if (!ov._sheetOpened) { ov._sheetOpened = true; restoreDraft(ov); }
        };
        ov._sheetOnClose = () => saveDraft(ov);
    }

    // ---------------------------------------------------------------- 上の赤い文（直して送り直す失敗）
    const ALERT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9.2"/><path d="M12 7.6v5.2M12 16.3h.01"/></svg>';
    function showAlert(ov, text) {
        const body = ov && ov.querySelector('.post-modal-body');
        if (!body) return false;
        let box = body.querySelector(':scope > .sheet-alert');
        if (!text) { if (box) box.hidden = true; return true; }
        if (!box) {
            box = document.createElement('div');
            box.className = 'sheet-alert';
            box.setAttribute('role', 'alert');
            box.innerHTML = ALERT_ICON + '<span class="sheet-alert__text"></span>';
            body.prepend(box);
        }
        box.querySelector('.sheet-alert__text').textContent = text;
        box.hidden = false;
        // 揺れる動きをやり直し、見えるように一番上へ
        box.classList.remove('is-shake');
        void box.offsetWidth;
        box.classList.add('is-shake');
        body.scrollTo({ top: 0, behavior: 'smooth' });
        return true;
    }

    // 失敗を上の赤い文で出す。detail: サーバーの理由（文字列）／null なら通信の失敗。what: 何ができなかったか（通信の失敗の文に使う）
    function showFail(ov, detail, what) {
        let text;
        if (detail === null) {
            text = what ? T(`${what}。通信状況を確認してください。`, `${what}. Check your connection.`) : T('通信に失敗しました。通信状況を確認してください。', 'Connection failed. Check your connection.');
        } else if (typeof detail === 'string' && detail.trim() && detail.length <= 200 && !/^\s*</.test(detail)) {
            text = detail.trim();
        } else {
            text = T('エラーが発生しました。時間をおいて再度お試しください。', 'Something went wrong. Please try again later.');
        }
        return showAlert(ov, text);
    }

    // ---------------------------------------------------------------- まとめ
    function enhance(ov) {
        if (!ov || ov._sheet) return;
        ov._sheet = true;
        bindDrag(ov);
        enhanceSelects(ov);
        ov.querySelectorAll('.post-modal-body .form-field-status').forEach(bindStatus);
        bindDraft(ov);
        const body = ov.querySelector('.post-modal-body');
        // 中身をスクロールしたら、開いているすりガラスの一覧は閉じる（位置がずれるため）
        if (body) body.addEventListener('scroll', () => { const F = window.BIGlassPop || window.BIBoardFilter; if (F) F.close(); }, { passive: true });
        let wasOpen = ov.classList.contains('active');
        new MutationObserver(() => {
            const open = ov.classList.contains('active');
            if (open === wasOpen) return;
            wasOpen = open;
            if (open) {
                // Alpine などが値を戻していることがあるので、選ぶ欄を描き直す
                ov.querySelectorAll('.post-modal-body select').forEach((sel) => { if (sel._sheet) sel._sheet(); });
                if (ov._sheetOnOpen) ov._sheetOnOpen();
            } else {
                const F = window.BIGlassPop || window.BIBoardFilter;
                if (F) F.close();
                showAlert(ov, '');
                if (ov._sheetOnClose) ov._sheetOnClose();
            }
        }).observe(ov, { attributes: true, attributeFilter: ['class'] });
    }
    // ---------------------------------------------------------------- Esc で閉じる
    // 一番手前に開いているもの（[data-back-closable].active の中で z-index が一番大きいもの）が
    // data-sheet-esc の付いたモーダルのときだけ閉じる。手前にログインの案内などがあればそちらの処理に任せる。
    // それらの処理より先に判断するため、capture で受ける
    function topOverlay() {
        let top = null;
        let topZ = -Infinity;
        document.querySelectorAll('[data-back-closable].active').forEach((el) => {
            const z = parseInt(getComputedStyle(el).zIndex, 10) || 0;
            if (z >= topZ) { top = el; topZ = z; }
        });
        return top;
    }
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented) return;
        // すりガラスの一覧が開いていれば、そちらを先に閉じる（glass_pop.js）
        const F = window.BIGlassPop || window.BIBoardFilter;
        if (F && typeof F.currentPop === 'function' && F.currentPop()) return;
        const ov = topOverlay();
        if (!ov || !ov.hasAttribute('data-sheet-esc')) return;
        const btn = ov.querySelector('[data-back-close]') || ov.querySelector('.post-modal-close-btn');
        if (!btn) return;
        e.preventDefault();
        btn.click();
    }, true);

    function init() {
        document.querySelectorAll('.post-modal-overlay').forEach(enhance);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();

    // alert は、古い sheet.js のとき（デプロイの直後のキャッシュ）に備えて呼ぶ側が無ければ小さなお知らせに戻す
    window.BISheet = { enhance, bindDrag, clearDraft, alert: showAlert, fail: showFail };
})();
