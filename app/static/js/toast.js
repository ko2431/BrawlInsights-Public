// /app/static/js/toast.js
// 画面内の通知（トースト）・小さなお知らせ（B-122。検討メモ docs/plans/notify_ui_plan_2026-12-08.md）。見た目は css/components/toast.css。
// 全ページで読み込む（base.html）。
//
// BIToast.show(item)  通知を1件出す。item:
//   title・text      見出し（太字）と本文（2行まで）
//   href             押したときに開く URL（言語つきのパス）
//   face             相手のアイコン（あれば顔、右下に art の印）。plain なら拡大しない（運営の印など、縁のない絵）
//   art・color       ゲームの絵（/static/images/ からのパス）と淡い角丸の色（顔がないとき）
//   icon             'warn'（赤い地に白い「！」）・'heart'（リアクション）。art より優先
//   urgent・danger   急ぎ（「対応が必要」の札・左の線。閉じるまで残す）／警告（札と線が赤）
//   group            同じ値の通知が出ていれば、新しく出さずにその通知を書き換える（掲示板のスレッドなど）
//   onClose          消えたとき（閉じた・払った・時間がたった・開いた）に呼ぶ
//   画面内の通知をオフにしている端末（アカウントタブのオプション。localStorage）では出さず、null を返す
// BIToast.mini(text, tone)  小さなお知らせ（tone: 'ok' | 'ng' | 'info'。検討メモ docs/plans/toast_expand_plan_2026-12-08.md）。
//   通知が出ていればその下に並ぶ。オフの端末でも出す。text の改行の後は細い灰色の2行目（理由・次にすること・数の変化）。
//   出している時間は文の長さで 2.6〜6 秒（失敗は 0.5 秒長く）。ページからは base.html の window.biNotice(text, tone) を通して呼ぶ
// BIToast.later(text, tone)  読み込み直した後に出す（sessionStorage。base.html の biNotice.later と同じ保存先）
// BIToast.enabled() / setEnabled(on)  画面内の通知を出すか（端末ごと）。切り替えたら window の bi-toast-setting イベント
(function () {
    'use strict';
    if (window.BIToast) return;

    const lang = (document.documentElement.lang || '').startsWith('en') ? 'en' : 'ja';
    const T = (ja, en) => (lang === 'ja' ? ja : en);
    const OFF_KEY = 'bi_toast_off';
    const SHOW_MS = 8000;
    const MAX_KEPT = 4;       // 重ねて持つのは4件まで（見えるのは前の1件と後ろの2枚の縁）
    const PEEK = 9;           // 後ろの通知の縁が見える高さ
    const GAP = 8;
    const LATER_KEY = 'bi_toast_later';
    const isPc = () => window.matchMedia('(min-width: 840px)').matches;
    const svg = (body) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
    const ICON = {
        x: svg('<path d="M6 6l12 12M18 6 6 18"/>'),
        ok: svg('<circle cx="12" cy="12" r="9"/><path d="M7.8 12.3l2.8 2.8 5.6-6"/>'),
        ng: svg('<circle cx="12" cy="12" r="9"/><path d="M12 7.6v5.2M12 16.3h.01"/>'),
        info: svg('<circle cx="12" cy="12" r="9"/><path d="M12 11.2v5.2M12 7.7h.01"/>'),
    };
    // 共通の絵（通知画面のテンプレートでも同じ形を使う）
    const HEART_PATH = 'M12 20.6c-.3 0-.6-.1-.8-.3C7.6 17.5 3 13.9 3 9.4 3 6.6 5.1 4.5 7.7 4.5c1.7 0 3.2.9 4.3 2.4 1.1-1.5 2.6-2.4 4.3-2.4 2.6 0 4.7 2.1 4.7 4.9 0 4.5-4.6 8.1-8.2 10.9-.2.2-.5.3-.8.3z';
    const HEART = `<span class="bi-heart bi-heart--rim"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${HEART_PATH}" fill="currentColor"/></svg></span>`;
    const WARN = '<span class="bi-warn-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6.2v7.6" stroke="currentColor" stroke-width="3" stroke-linecap="round"/><circle cx="12" cy="17.8" r="1.8" fill="currentColor"/></svg></span>';
    const IMG_BASE = '/static/images/';
    const FALLBACK_FACE = IMG_BASE + 'player_icon/0.png';

    function enabled() {
        try { return localStorage.getItem(OFF_KEY) !== '1'; } catch (e) { return true; }
    }
    function setEnabled(on) {
        try {
            if (on) localStorage.removeItem(OFF_KEY);
            else localStorage.setItem(OFF_KEY, '1');
        } catch (e) { /* 保存できなければ、今のまま */ }
        if (!on) Toaster.clear();
        window.dispatchEvent(new CustomEvent('bi-toast-setting', { detail: { enabled: enabled() } }));
    }

    // ---------------------------------------------------------------- 1件の通知の中身
    function el(tag, cls, text) {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text != null) node.textContent = text;
        return node;
    }
    function img(src, fallback) {
        const node = document.createElement('img');
        node.alt = '';
        node.decoding = 'async';
        node.src = src;
        if (fallback) node.addEventListener('error', () => { if (node.getAttribute('src') !== fallback) node.src = fallback; }, { once: true });
        return node;
    }
    function artSrc(art) {
        return !art ? '' : (art.startsWith('/') ? art : IMG_BASE + art);
    }
    function buildMedia(item) {
        const media = el('span', 'bi-toast__media');
        if (item.icon === 'warn') {
            media.innerHTML = WARN;
        } else if (item.face) {
            const face = el('span', 'bi-toast__face' + (item.plain ? ' bi-toast__face--plain' : ''));
            face.appendChild(img(item.face, FALLBACK_FACE));
            media.appendChild(face);
            const badge = el('span', 'bi-toast__badge' + (item.icon === 'heart' ? ' bi-toast__badge--heart' : ''));
            if (item.icon === 'heart') badge.innerHTML = HEART;
            else if (item.art) badge.appendChild(img(artSrc(item.art)));
            if (badge.firstChild) media.appendChild(badge);
        } else if (item.icon === 'heart') {
            media.innerHTML = HEART;
        } else {
            const tile = el('span', 'bi-toast__tile');
            if (item.color) tile.style.setProperty('--c', item.color);
            if (item.art) tile.appendChild(img(artSrc(item.art)));
            media.appendChild(tile);
        }
        return media;
    }
    function timeLabel(at) {
        const min = Math.floor((Date.now() - at) / 60000);
        if (min < 1) return T('今', 'now');
        return T(`${min}分前`, `${min}m ago`);
    }
    function build(item) {
        const node = el(item.href ? 'a' : 'div', 'bi-toast' + (item.urgent ? ' is-urgent' : '') + (item.danger ? ' is-danger' : ''));
        if (item.href) node.href = item.href;
        node.setAttribute('role', 'status');
        node.appendChild(buildMedia(item));
        const main = el('span', 'bi-toast__main');
        const head = el('span', 'bi-toast__head');
        head.appendChild(el('span', 'bi-toast__title', item.title || ''));
        if (item.urgent) head.appendChild(el('span', 'bi-toast__flag', item.danger ? T('警告', 'Warning') : T('対応が必要', 'Action needed')));
        head.appendChild(el('span', 'bi-toast__time', T('今', 'now')));
        main.appendChild(head);
        main.appendChild(el('span', 'bi-toast__text', item.text || ''));
        node.appendChild(main);
        const close = el('button', 'bi-toast__close');
        close.type = 'button';
        close.setAttribute('aria-label', T('閉じる', 'Close'));
        close.innerHTML = ICON.x;
        node.appendChild(close);
        return node;
    }

    // ---------------------------------------------------------------- 通知を重ねる・出し入れする
    const Toaster = (() => {
        let stack = null;
        let open = false;
        let leaveTimer = 0;
        let clockTimer = 0;
        let blockClickUntil = 0; // 後ろの縁を押して広げた直後は、指の下に来た別の通知を開かない
        const items = []; // 新しい順

        const live = () => items.filter((x) => !x.leaving);
        const sideways = () => isPc();

        function ensure() {
            if (stack && stack.isConnected) return;
            stack = el('div', 'bi-toast-stack');
            stack.setAttribute('aria-live', 'polite');
            document.body.appendChild(stack);
            stack.addEventListener('mouseenter', () => { clearTimeout(leaveTimer); setOpen(true); });
            stack.addEventListener('mouseleave', () => { clearTimeout(leaveTimer); leaveTimer = setTimeout(() => setOpen(false), 260); });
            document.addEventListener('pointerdown', (e) => { if (open && !e.target.closest('.bi-toast-stack')) setOpen(false); }, true);
            // タップの click は、広げた後の並びで当たり直す（指の下に来た通知が開いてしまう）ので、少しの間だけ止める
            stack.addEventListener('click', (e) => {
                if (performance.now() < blockClickUntil) {
                    e.preventDefault();
                    e.stopPropagation();
                }
            }, true);
            window.addEventListener('resize', layout);
        }

        function setOpen(v) {
            if (!stack || open === v) return;
            open = v;
            stack.classList.toggle('is-open', v);
            live().forEach((x) => (v ? pause(x) : resume(x)));
            layout();
        }

        function layout() {
            if (!stack) return;
            const xs = live();
            const collapsed = !open && xs.length > 1;
            stack.classList.toggle('is-collapsed', collapsed);
            // 本来の高さを測る（重ねている間は、後ろの通知の高さを前の通知にそろえる）
            xs.forEach((x) => { x.node.style.height = ''; });
            const h0 = xs.length ? xs[0].node.offsetHeight : 0;
            let y = 0;
            xs.forEach((x, i) => {
                const node = x.node;
                node.style.zIndex = String(100 - i);
                if (collapsed) {
                    const s = 1 - Math.min(i, 3) * 0.05;
                    if (i > 0) node.style.height = h0 + 'px';
                    node.style.setProperty('--y', (i === 0 ? 0 : h0 + Math.min(i, 2) * PEEK - s * h0) + 'px');
                    node.style.setProperty('--s', String(s));
                    node.classList.toggle('is-back', i > 0);
                    node.classList.toggle('is-hidden', i > 2);
                    node.tabIndex = i > 0 ? -1 : 0;
                } else {
                    node.style.setProperty('--y', y + 'px');
                    node.style.setProperty('--s', '1');
                    node.classList.remove('is-back', 'is-hidden');
                    node.removeAttribute('tabindex');
                    y += node.offsetHeight + GAP;
                }
            });
            const height = xs.length ? (collapsed ? h0 + Math.min(xs.length - 1, 2) * PEEK : y - GAP) : 0;
            stack.style.height = height + 'px';
            Mini.offset(height);
        }

        // --- 消えるまでの時間（カーソルを乗せている間・押している間は止める。急ぎは閉じるまで残す）
        function start(x) {
            if (x.remain === Infinity || x.leaving) return;
            clearTimeout(x.timer);
            x.t0 = Date.now();
            x.timer = setTimeout(() => dismiss(x), x.remain);
        }
        function pause(x) {
            if (x.remain === Infinity || !x.t0) return;
            clearTimeout(x.timer);
            x.remain = Math.max(1500, x.remain - (Date.now() - x.t0));
            x.t0 = 0;
        }
        function resume(x) { if (!open && !x.t0) start(x); }

        function dismiss(x, side) {
            if (x.leaving) return;
            x.leaving = true;
            clearTimeout(x.timer);
            const node = x.node;
            node.style.translate = '';
            node.classList.remove('is-dragging');
            if (side) node.classList.add('is-side');
            node.classList.add('is-leave');
            if (!live().length) setOpen(false);
            setTimeout(() => {
                node.remove();
                const i = items.indexOf(x);
                if (i >= 0) items.splice(i, 1);
                if (!live().length) setOpen(false);
            }, 460);
            layout();
            if (typeof x.onClose === 'function') {
                try { x.onClose(); } catch (e) { /* 呼び出し側の失敗で通知を止めない */ }
            }
        }

        // 1分ごとに「今」「N分前」を書き換える（急ぎの通知は閉じるまで残るため）
        function tick() {
            live().forEach((x) => {
                const t = x.node.querySelector('.bi-toast__time');
                if (t) t.textContent = timeLabel(x.at);
            });
            clockTimer = live().length ? setTimeout(tick, 60000) : 0;
        }

        function update(x, item) {
            x.node.querySelector('.bi-toast__title').textContent = item.title || '';
            x.node.querySelector('.bi-toast__text').textContent = item.text || '';
            const face = x.node.querySelector('.bi-toast__face img');
            if (face && item.face) face.src = item.face;
            if (item.href && x.node.tagName === 'A') x.node.href = item.href;
            x.at = Date.now();
            x.node.querySelector('.bi-toast__time').textContent = timeLabel(x.at);
            x.node.classList.remove('is-bump');
            void x.node.offsetWidth;
            x.node.classList.add('is-bump');
            pause(x);
            if (x.remain !== Infinity) x.remain = SHOW_MS;
            resume(x);
            layout();
        }

        function add(item) {
            ensure();
            if (item.group) {
                const same = live().find((x) => x.group === item.group);
                if (same) { update(same, item); return same; }
            }
            const node = build(item);
            const x = { node, group: item.group || null, at: Date.now(), leaving: false, t0: 0, timer: 0,
                remain: item.urgent ? Infinity : SHOW_MS, onClose: item.onClose };
            node.classList.add('is-enter');
            stack.prepend(node);
            items.unshift(x);
            bind(x, item);
            live().slice(MAX_KEPT).forEach((old) => dismiss(old));
            layout();
            requestAnimationFrame(() => requestAnimationFrame(() => node.classList.remove('is-enter')));
            if (open) pause(x); else start(x);
            if (!clockTimer) clockTimer = setTimeout(tick, 60000);
            return x;
        }

        // --- 押す・払う（スマホは上へ、PC は右へも払うと閉じる）
        function bind(x, item) {
            const node = x.node;
            let p = null;
            let suppressClick = false;
            node.querySelector('.bi-toast__close').addEventListener('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                dismiss(x, sideways());
            });
            node.addEventListener('pointerdown', (e) => {
                suppressClick = false;
                if (e.button !== 0 || e.target.closest('.bi-toast__close') || x.leaving) return;
                p = { x0: e.clientX, y0: e.clientY, t0: performance.now(), moved: false, dx: 0, dy: 0, id: e.pointerId };
                pause(x);
            });
            node.addEventListener('pointermove', (e) => {
                if (!p || e.pointerId !== p.id) return;
                p.dx = e.clientX - p.x0;
                p.dy = e.clientY - p.y0;
                if (!p.moved && Math.hypot(p.dx, p.dy) < 6) return;
                if (!p.moved) {
                    p.moved = true;
                    p.axis = sideways() && Math.abs(p.dx) > Math.abs(p.dy) ? 'x' : 'y';
                    node.classList.add('is-dragging');
                    try { node.setPointerCapture(e.pointerId); } catch (err) { /* なし */ }
                }
                if (p.axis === 'x') node.style.translate = `${p.dx > 0 ? p.dx : p.dx / 5}px 0`;
                else node.style.translate = `0 ${p.dy < 0 ? p.dy : p.dy / 5}px`;
            });
            const end = (e) => {
                if (!p || (e && e.pointerId !== p.id)) return;
                const q = p;
                p = null;
                if (!q.moved) {
                    // 押した: 後ろに重なっている通知なら広げる（開かない）
                    if (node.classList.contains('is-back')) {
                        suppressClick = true;
                        blockClickUntil = performance.now() + 450;
                        setOpen(true);
                    }
                    else resume(x);
                    return;
                }
                suppressClick = true;
                const dt = Math.max(1, performance.now() - q.t0);
                const gone = q.axis === 'x' ? (q.dx > 60 || q.dx / dt > 0.5) : (-q.dy > 28 || -q.dy / dt > 0.4);
                if (gone) dismiss(x, q.axis === 'x');
                else {
                    node.classList.remove('is-dragging');
                    node.style.translate = '';
                    resume(x);
                }
            };
            node.addEventListener('pointerup', end);
            node.addEventListener('pointercancel', end);
            node.addEventListener('click', (e) => {
                if (e.target.closest('.bi-toast__close')) return;
                if (suppressClick) {
                    suppressClick = false;
                    e.preventDefault();
                    return;
                }
                if (typeof item.onOpen === 'function') item.onOpen(e);
                dismiss(x);
            });
        }

        function clear() { live().forEach((x) => dismiss(x)); }
        const height = () => (stack && live().length ? stack.offsetHeight : 0);
        return { add, clear, height };
    })();

    // ---------------------------------------------------------------- 小さなお知らせ
    const Mini = (() => {
        let node = null;
        let timer = 0;
        function offset(h) {
            if (node) node.style.setProperty('--below', (h ? h + GAP : 0) + 'px');
        }
        // 日本語は 1.5 秒＋1文字 0.07 秒、英語は 1.5 秒＋1文字 0.03 秒。2.6〜6 秒、失敗は 0.5 秒長く
        function duration(text, tone) {
            const n = text.replace(/\s/g, '').length;
            const ms = Math.min(6000, Math.max(2600, 1500 + n * (lang === 'ja' ? 70 : 30)));
            return tone === 'ng' ? ms + 500 : ms;
        }
        function show(text, tone) {
            text = String(text || '').trim();
            if (!text) return;
            if (tone !== 'ok' && tone !== 'info') tone = 'ng';
            if (node) node.remove();
            node = el('div', 'bi-toast-mini is-' + tone);
            node.setAttribute('role', tone === 'ng' ? 'alert' : 'status');
            node.setAttribute('aria-live', tone === 'ng' ? 'assertive' : 'polite');
            node.innerHTML = ICON[tone];
            const [head, ...rest] = text.split('\n').map((line) => line.trim()).filter(Boolean);
            const body = el('span', 'bi-toast-mini__text');
            body.appendChild(el('span', '', head));
            rest.forEach((line) => body.appendChild(el('span', 'bi-toast-mini__sub', line)));
            node.appendChild(body);
            document.body.appendChild(node);
            offset(Toaster.height());
            const cur = node;
            requestAnimationFrame(() => requestAnimationFrame(() => cur.classList.add('is-on')));
            clearTimeout(timer);
            timer = setTimeout(() => {
                cur.classList.remove('is-on');
                setTimeout(() => { cur.remove(); if (node === cur) node = null; }, 600);
            }, duration(text, tone));
        }
        return { show, offset };
    })();

    window.BIToast = {
        show(item) {
            if (!item || !enabled()) return null;
            const x = Toaster.add(item);
            return x ? { close: () => x.node.querySelector('.bi-toast__close').click() } : null;
        },
        mini: (text, tone) => Mini.show(text, tone),
        later(text, tone) {
            if (!text) return;
            try { sessionStorage.setItem(LATER_KEY, JSON.stringify({ text, tone: tone || 'ok' })); } catch (e) { /* 出せなくても操作は済んでいる */ }
        },
        enabled,
        setEnabled,
        icons: { heart: HEART, warn: WARN },
    };

    // ---------------------------------------------------------------- 入口（base.html の window.biNotice と同じ）
    // デプロイの reload 中に古い base.html（入口なし）と新しい JS が組み合わさっても動くよう、なければここで用意する
    if (!window.biNotice) {
        window.biNotice = (text, tone) => { if (text) Mini.show(text, tone || 'ok'); };
        window.biNotice.later = (text, tone) => window.BIToast.later(text, tone);
        window.biNotice.fail = (head, detail) => {
            if (typeof detail !== 'string' || detail.length > 120 || /^\s*</.test(detail)) detail = '';
            Mini.show(head + (detail ? '\n' + detail.trim() : ''), 'ng');
        };
        window.biNotice.net = () => Mini.show(T('通信に失敗しました\n通信状況を確認してください', 'Connection failed\nCheck your connection'), 'ng');
        window.biNotice.err = () => Mini.show(T('エラーが発生しました\n時間をおいて再度お試しください', 'Something went wrong\nPlease try again later'), 'ng');
    }

    // ---------------------------------------------------------------- 移った先で出す小さなお知らせ（B-123）
    // サーバーがリダイレクト・応答に付ける cookie（bi_toast。60秒）を読んで消す。付けるのは app/utils/flash_toast.py
    const FLASH = {
        login: T('ログインしました', 'Logged in'),
        logout: T('ログアウトしました', 'Logged out'),
        register: T('アカウントが作成されました', 'Your account has been created'),
        reset: T('パスワードを再設定しました', 'Your password has been reset'),
        password: T('パスワードを変更しました', 'Your password has been changed'),
        deleted: T('アカウントが削除されました', 'Your account has been deleted'),
    };
    const flash = (document.cookie.match(/(?:^|;\s*)bi_toast=([a-z_]+)/) || [])[1];
    if (flash) {
        document.cookie = 'bi_toast=; Max-Age=0; path=/; SameSite=Lax';
        if (FLASH[flash]) setTimeout(() => Mini.show(FLASH[flash], 'ok'), 350);
    }
    // 読み込み直した後に出す小さなお知らせ（BIToast.later・biNotice.later）
    let later = null;
    try {
        later = JSON.parse(sessionStorage.getItem(LATER_KEY) || 'null');
        sessionStorage.removeItem(LATER_KEY);
    } catch (e) { later = null; }
    if (later && later.text && !flash) setTimeout(() => Mini.show(later.text, later.tone), 350);
})();
