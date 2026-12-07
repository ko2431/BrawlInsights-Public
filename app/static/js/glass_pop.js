// /app/static/js/glass_pop.js
// すりガラスのポップアップ・独自セレクト・数量ピッカーの共通部品（window.BIGlassPop）。
// 見た目は css/components/glass_pop.css。
// - 掲示板フィルター（js/board_filter.js）・モーダル内の選ぶ欄（js/sheet.js）・詳細分析タブ・アカウント設定で共用
// - 画面の上下・スマホの下タブバーに重ならない位置へ自動で収める
// - data-glass-select="row|block" の <select> は自動で独自セレクト化し、Alpine.js（x-model / x-for / :disabled）と同期する
(function () {
    'use strict';
    if (window.BIGlassPop) return;

    const ja = (document.documentElement.lang || 'ja').startsWith('ja');
    const T = (j, e) => (ja ? j : e);
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const CHECK = '<svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 9.5l3.5 3.5 7.5-8"/></svg>';
    const CHEV = '<svg viewBox="0 0 12 8" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.2 1.8l4.8 4.6 4.8-4.6"/></svg>';

    // ---------------------------------------------------------------- ポップアップ土台
    let cur = null; // { pop, anchor, rebuild, opts, scrollY }

    function isInputFocusedInPop() {
        if (!cur) return false;
        const a = document.activeElement;
        return !!(a && cur.pop.contains(a) && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA'));
    }

    function place(pop, anchor, opts = {}) {
        if (!pop || !anchor || !document.body.contains(anchor)) return;
        const r = anchor.getBoundingClientRect();
        const vw = document.documentElement.clientWidth;
        const vh = (window.visualViewport && window.visualViewport.height) || window.innerHeight;
        // スマホの下のタブバー（.footer-mobile-nav。PC では隠れている）に重ならないように。
        // モーダルの中から開いたときは、タブバーはモーダルの裏なので気にしない
        const nav = document.body.classList.contains('modal-open') ? null : document.querySelector('.footer-mobile-nav');
        const navRect = nav ? nav.getBoundingClientRect() : null;
        const navTop = navRect && navRect.height > 0 ? navRect.top : vh;
        const bottomLimit = Math.min(vh, navTop) - 10;

        if (opts.matchAnchorWidth) {
            pop.style.minWidth = `${Math.min(Math.max(220, Math.round(r.width)), vw - 20)}px`;
        }
        pop.style.maxHeight = '';
        const w = pop.offsetWidth;
        const preferredLeft = opts.align === 'right' ? r.right - w : r.left;
        const left = Math.max(10, Math.min(preferredLeft, vw - w - 10));

        const below = Math.max(0, bottomLimit - (r.bottom + 6));
        const above = Math.max(0, r.top - 6 - 10);
        const cap = opts.maxHeight || 420;
        const naturalH = pop.scrollHeight;
        const h = Math.min(naturalH, cap);

        let top;
        let origin;
        if (h <= below || below >= above) {
            top = r.bottom + 6;
            origin = 'top';
            pop.style.maxHeight = `${Math.min(cap, Math.max(140, below))}px`;
        } else {
            const avail = Math.min(cap, Math.max(140, above));
            pop.style.maxHeight = `${avail}px`;
            top = r.top - 6 - Math.min(naturalH, avail);
            origin = 'bottom';
        }
        pop.style.left = `${Math.round(left)}px`;
        pop.style.top = `${Math.round(Math.max(10, top))}px`;
        const anchorMid = r.left + r.width / 2;
        pop.style.transformOrigin = `${origin} ${anchorMid - left < w / 2 ? 'left' : 'right'}`;
    }

    function close(restoreFocus = false) {
        if (!cur) return;
        const { pop, anchor, opts } = cur;
        cur = null;
        if (anchor && anchor.isConnected) anchor.setAttribute('aria-expanded', 'false');
        pop.classList.add('is-closing');
        setTimeout(() => pop.remove(), 190);
        if (opts && typeof opts.onClose === 'function') opts.onClose();
        if (restoreFocus && anchor && anchor.isConnected && typeof anchor.focus === 'function') {
            anchor.focus({ preventScroll: true });
        }
    }

    function open(anchor, build, opts = {}) {
        if (!anchor) return null;
        if (cur && cur.anchor === anchor) { close(); return null; }
        close();
        const pop = document.createElement('div');
        pop.className = `bi-pop${opts.className ? ` ${opts.className}` : ''}`;
        pop.setAttribute('role', opts.role || 'dialog');
        if (opts.ariaLabel) pop.setAttribute('aria-label', opts.ariaLabel);
        document.body.appendChild(pop);

        const state = { pop, anchor, opts, scrollY: window.scrollY, rebuild: null };
        const rebuild = () => {
            const scroll = pop.scrollTop;
            pop.textContent = '';
            build(pop, rebuild);
            pop.scrollTop = scroll;
            place(pop, state.anchor, opts);
        };
        state.rebuild = rebuild;
        cur = state;

        rebuild();
        anchor.setAttribute('aria-expanded', 'true');

        // 選択中の項目があれば見える位置へスクロールしておく
        if (opts.scrollToActive !== false) {
            const onEl = pop.querySelector('.bi-pop__opt.is-on');
            if (onEl && typeof onEl.scrollIntoView === 'function') {
                onEl.scrollIntoView({ block: 'nearest' });
            }
        }
        return pop;
    }

    function reposition(nextAnchor) {
        if (!cur) return;
        if (nextAnchor) {
            if (cur.anchor && cur.anchor !== nextAnchor && cur.anchor.isConnected) {
                cur.anchor.setAttribute('aria-expanded', 'false');
            }
            cur.anchor = nextAnchor;
            nextAnchor.setAttribute('aria-expanded', 'true');
        }
        place(cur.pop, cur.anchor, cur.opts);
    }

    function isOpenFor(anchor) {
        return !!(cur && (!anchor || cur.anchor === anchor));
    }

    function currentPop() {
        return cur ? cur.pop : null;
    }

    document.addEventListener('pointerdown', (e) => {
        if (!cur) return;
        if (cur.pop.contains(e.target) || (cur.anchor && cur.anchor.contains(e.target))) return;
        close();
    }, true);

    window.addEventListener('scroll', () => {
        if (!cur) return;
        if (cur.opts.keepOpenOnScroll || isInputFocusedInPop()) {
            place(cur.pop, cur.anchor, cur.opts);
            return;
        }
        // モバイルの僅かな揺れで誤って閉じないよう、一定量動いたときだけ閉じる
        if (Math.abs(window.scrollY - cur.scrollY) > 16) close();
    }, { passive: true });

    window.addEventListener('resize', () => {
        if (!cur) return;
        if (isInputFocusedInPop()) {
            place(cur.pop, cur.anchor, cur.opts);
            return;
        }
        close();
    });

    document.addEventListener('keydown', (e) => {
        if (!cur) return;
        if (e.key === 'Escape') {
            e.preventDefault();
            close(true);
            return;
        }
        if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !isInputFocusedInPop()) {
            const opts = [...cur.pop.querySelectorAll('.bi-pop__opt:not(:disabled)')];
            if (!opts.length) return;
            e.preventDefault();
            const idx = opts.indexOf(document.activeElement);
            const next = e.key === 'ArrowDown'
                ? (idx < 0 ? 0 : (idx + 1) % opts.length)
                : (idx <= 0 ? opts.length - 1 : idx - 1);
            opts[next].focus();
        }
    });

    // ---------------------------------------------------------------- 中身の部品ビルダー
    function section(pop, title) {
        const sec = document.createElement('div');
        sec.className = 'bi-pop__sec';
        if (title) {
            const t = document.createElement('p');
            t.className = 'bi-pop__t';
            t.textContent = title;
            sec.appendChild(t);
        }
        pop.appendChild(sec);
        return sec;
    }

    function option(parent, { label, sub, icon, iconClass, on, multi, disabled, onClick }) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `bi-pop__opt${on ? ' is-on' : ''}`;
        if (disabled) b.disabled = true;
        b.setAttribute(multi ? 'aria-pressed' : 'aria-checked', on ? 'true' : 'false');
        if (!multi) b.setAttribute('role', 'menuitemradio');
        b.innerHTML = (icon ? `<img class="bi-pop__icon${iconClass ? ` ${iconClass}` : ''}" src="${esc(icon)}" alt="">` : '')
            + `<span class="bi-pop__label">${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span>`
            + (multi ? `<span class="bi-pop__box">${CHECK}</span>` : `<span class="bi-pop__check">${CHECK}</span>`);
        if (!disabled && onClick) b.addEventListener('click', onClick);
        parent.appendChild(b);
        return b;
    }

    function switchRow(parent, { label, sub, on, onClick }) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `bi-pop__opt bi-pop__opt--switch${on ? ' is-on' : ''}`;
        b.setAttribute('role', 'switch');
        b.setAttribute('aria-checked', on ? 'true' : 'false');
        b.innerHTML = `<span class="bi-pop__label">${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span>`
            + `<input type="checkbox" class="bi-switch bi-switch--sm" tabindex="-1" aria-hidden="true"${on ? ' checked' : ''}>`;
        if (onClick) b.addEventListener('click', onClick);
        parent.appendChild(b);
        return b;
    }

    function head(parent, title, linkLabel, onLink) {
        const h = document.createElement('div');
        h.className = 'bi-pop__head';
        h.innerHTML = `<span>${esc(title)}</span>`;
        if (linkLabel) {
            const l = document.createElement('button');
            l.type = 'button';
            l.className = 'bi-pop__link';
            l.textContent = linkLabel;
            if (onLink) l.addEventListener('click', onLink);
            h.appendChild(l);
        }
        parent.appendChild(h);
        return h;
    }

    function reset(pop, label, onClick) {
        const foot = document.createElement('div');
        foot.className = 'bi-pop__foot';
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'bi-pop__link';
        b.textContent = label;
        if (onClick) b.addEventListener('click', onClick);
        foot.appendChild(b);
        pop.appendChild(foot);
        return foot;
    }

    // ---------------------------------------------------------------- 標準 <select> の独自セレクト化
    function setSelectValue(sel, v) {
        if (sel.value === v) return;
        sel.value = v;
        sel.dispatchEvent(new Event('input', { bubbles: true }));
        sel.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function watchSelect(sel, render) {
        let scheduled = false;
        const schedule = () => {
            if (scheduled) return;
            scheduled = true;
            queueMicrotask(() => {
                scheduled = false;
                render();
            });
        };
        const proto = HTMLSelectElement.prototype;
        ['value', 'selectedIndex'].forEach((key) => {
            const d = Object.getOwnPropertyDescriptor(proto, key);
            if (!d || !d.set) return;
            Object.defineProperty(sel, key, {
                configurable: true,
                get() { return d.get.call(this); },
                set(v) { d.set.call(this, v); schedule(); },
            });
        });
        sel.addEventListener('change', schedule);
        sel.addEventListener('input', schedule);
        new MutationObserver(schedule).observe(sel, {
            childList: true,
            subtree: true,
            characterData: true,
            attributes: true,
            attributeFilter: ['disabled', 'selected', 'value'],
        });
        return schedule;
    }

    function resolveAccessibleLabel(sel) {
        const explicit = sel.getAttribute('aria-label');
        if (explicit) return explicit;
        if (sel.id) {
            const lbl = document.querySelector(`label[for="${CSS.escape(sel.id)}"]`);
            if (lbl) return lbl.textContent.replace(/[:：]\s*$/, '').trim();
        }
        const row = sel.closest('.info-item');
        const rowLabel = row && row.querySelector('.info-item__label');
        if (rowLabel) return rowLabel.textContent.replace(/[:：]\s*$/, '').trim();
        return '';
    }

    function enhanceSelect(sel, opts = {}) {
        if (!sel || sel._glassSelect) return sel && sel._glassSelect;
        const variant = opts.variant || sel.getAttribute('data-glass-select') || 'row';
        const showDisabled = opts.showDisabled ?? sel.hasAttribute('data-glass-select-show-disabled');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = `bi-select bi-select--${variant}`;
        btn.setAttribute('aria-haspopup', 'listbox');
        btn.setAttribute('aria-expanded', 'false');
        const label = resolveAccessibleLabel(sel);
        if (label) btn.setAttribute('aria-label', label);

        sel.classList.add('bi-select-native-hidden');
        sel.parentNode.insertBefore(btn, sel.nextSibling);

        const render = () => {
            const o = sel.options[sel.selectedIndex] || [...sel.options].find((x) => x.value === sel.value) || sel.options[0];
            const text = o ? o.textContent.trim() : '-';
            btn.innerHTML = `<span class="bi-select__v">${esc(text)}</span><span class="bi-select__chev">${CHEV}</span>`;
            btn.disabled = sel.disabled;
            btn.classList.toggle('is-placeholder', !o || o.value === '');
        };

        const pick = (v) => {
            setSelectValue(sel, v);
            close();
        };

        btn.addEventListener('click', () => {
            if (sel.disabled) return;
            open(btn, (pop) => {
                let sec = section(pop, '');
                const addOpt = (o) => {
                    if (o.disabled && !showDisabled) return;
                    option(sec, {
                        label: o.textContent.trim(),
                        on: sel.value === o.value,
                        disabled: o.disabled,
                        onClick: () => pick(o.value),
                    });
                };
                [...sel.children].forEach((child) => {
                    if (child.tagName === 'OPTGROUP') {
                        sec = section(pop, child.label);
                        [...child.children].forEach((o) => { if (o.tagName === 'OPTION') addOpt(o); });
                    } else if (child.tagName === 'OPTION') {
                        addOpt(child);
                    }
                });
            }, {
                align: variant === 'row' ? 'right' : 'left',
                matchAnchorWidth: variant === 'block',
                ariaLabel: label || undefined,
            });
        });

        const schedule = watchSelect(sel, render);
        render();
        // Alpine.js の初期化直後に値・x-for 選択肢が反映されることがあるため、次フレームでも同期する
        requestAnimationFrame(render);
        document.addEventListener('alpine:initialized', schedule, { once: true });

        sel._glassSelect = render;
        return render;
    }

    function enhanceAll(root = document) {
        root.querySelectorAll('select[data-glass-select]').forEach((sel) => enhanceSelect(sel));
    }

    // ---------------------------------------------------------------- 数量ピッカー（売却UI向け）
    function openQuantityPicker(anchor, spec) {
        const step = Math.max(1, Number(spec.step) || 1);
        const rawMax = Math.max(0, Number(spec.max) || 0);
        const max = rawMax - (rawMax % step);
        if (max < step) return null;

        const snap = (n) => {
            let v = Number(n);
            if (!Number.isFinite(v) || v < step) v = step;
            v = Math.round(v / step) * step;
            if (v < step) v = step;
            if (v > max) v = max;
            return v;
        };

        const curNum = Number(spec.value);
        let val = Number.isInteger(curNum) && curNum >= step && curNum <= max ? snap(curNum) : snap(spec.initial || step);
        let touched = Number.isInteger(curNum) && curNum >= step && curNum <= max;

        return open(anchor, (pop) => {
            const headEl = document.createElement('div');
            headEl.className = 'bi-qty__head';
            headEl.innerHTML = `<div class="bi-qty__preview"><span class="bi-qty__amount"></span><span class="bi-qty__earn"></span></div>`
                + `<div class="bi-qty__meta"><span class="bi-qty__rate">${esc(spec.rateText || '')}</span><span class="bi-qty__remain"></span></div>`;
            pop.appendChild(headEl);

            const stepper = document.createElement('div');
            stepper.className = 'bi-qty__stepper';
            const minusBtn = document.createElement('button');
            minusBtn.type = 'button';
            minusBtn.className = 'bi-qty__step';
            minusBtn.setAttribute('aria-label', T('減らす', 'Decrease'));
            minusBtn.textContent = '−';

            const input = document.createElement('input');
            input.type = 'number';
            input.className = 'bi-qty__input';
            input.inputMode = 'numeric';
            input.min = String(step);
            input.max = String(max);
            input.step = String(step);
            input.setAttribute('aria-label', spec.ariaLabel || T('数量', 'Amount'));

            const plusBtn = document.createElement('button');
            plusBtn.type = 'button';
            plusBtn.className = 'bi-qty__step';
            plusBtn.setAttribute('aria-label', T('増やす', 'Increase'));
            plusBtn.textContent = '＋';

            stepper.append(minusBtn, input, plusBtn);
            pop.appendChild(stepper);

            const range = document.createElement('input');
            range.type = 'range';
            range.className = 'bi-qty__range';
            range.min = String(step);
            range.max = String(max);
            range.step = String(step);
            range.setAttribute('aria-label', spec.ariaLabel || T('数量', 'Amount'));
            if (max > step) pop.appendChild(range);

            const chipsWrap = document.createElement('div');
            chipsWrap.className = 'bi-qty__chips';
            const chipItems = typeof spec.buildChips === 'function' ? spec.buildChips(max, step) : [];
            const chipBtns = [];
            chipItems.forEach(({ label, value }) => {
                const b = document.createElement('button');
                b.type = 'button';
                b.className = 'bi-qty__chip';
                b.dataset.v = String(value);
                b.textContent = label;
                b.addEventListener('click', () => apply(value, true));
                chipsWrap.appendChild(b);
                chipBtns.push(b);
            });
            if (chipBtns.length) pop.appendChild(chipsWrap);

            const foot = document.createElement('div');
            foot.className = 'bi-qty__foot';
            const clearBtn = document.createElement('button');
            clearBtn.type = 'button';
            clearBtn.className = 'bi-pop__link';
            clearBtn.textContent = T('クリア', 'Clear');
            clearBtn.addEventListener('click', () => {
                if (typeof spec.onClear === 'function') spec.onClear();
                close();
            });
            const doneBtn = document.createElement('button');
            doneBtn.type = 'button';
            doneBtn.className = 'bi-qty__done';
            doneBtn.textContent = T('この数にする', 'Set Amount');
            doneBtn.addEventListener('click', () => {
                apply(val, true);
                close();
            });
            foot.append(clearBtn, doneBtn);
            pop.appendChild(foot);

            const amountEl = headEl.querySelector('.bi-qty__amount');
            const earnEl = headEl.querySelector('.bi-qty__earn');
            const remainEl = headEl.querySelector('.bi-qty__remain');

            function syncUI() {
                amountEl.textContent = spec.formatAmount ? spec.formatAmount(val) : `${spec.icon || ''} ${val.toLocaleString('en-US')}`.trim();
                earnEl.textContent = spec.formatEarn ? spec.formatEarn(val) : '';
                remainEl.textContent = spec.formatRemain ? spec.formatRemain(val, rawMax) : '';
                if (document.activeElement !== input) input.value = String(val);
                range.value = String(val);
                minusBtn.disabled = val <= step;
                plusBtn.disabled = val >= max;
                chipBtns.forEach((b) => b.classList.toggle('is-on', Number(b.dataset.v) === val));
                clearBtn.style.visibility = touched ? 'visible' : 'hidden';
            }

            function apply(next, commit) {
                val = snap(next);
                if (commit) {
                    touched = true;
                    if (typeof spec.onChange === 'function') spec.onChange(val);
                }
                syncUI();
            }

            minusBtn.addEventListener('click', () => apply(val - step, true));
            plusBtn.addEventListener('click', () => apply(val + step, true));
            range.addEventListener('input', () => apply(Number(range.value), true));
            input.addEventListener('input', () => {
                const n = Number(input.value);
                if (Number.isFinite(n) && n >= step && n <= max && n % step === 0) {
                    val = n;
                    touched = true;
                    if (typeof spec.onChange === 'function') spec.onChange(val);
                    syncUI();
                }
            });
            input.addEventListener('blur', () => apply(input.value, true));
            input.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    apply(input.value, true);
                    close();
                }
            });

            syncUI();
        }, {
            className: 'bi-pop--qty',
            align: spec.align || 'left',
            ariaLabel: spec.ariaLabel,
            scrollToActive: false,
        });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => enhanceAll());
    else enhanceAll();

    window.BIGlassPop = {
        open,
        close,
        reposition,
        isOpenFor,
        currentPop,
        section,
        option,
        switchRow,
        head,
        reset,
        enhanceSelect,
        enhanceAll,
        openQuantityPicker,
        CHECK,
        CHEV,
    };
})();
