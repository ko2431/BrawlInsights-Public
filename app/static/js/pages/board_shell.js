/**
 * 掲示板タブの一覧の画面（チーム・フレンド・クラブ・なんでも・テーマ・通知）の共通の動き。css/pages/board_shell.css と組で使う。
 * 検討メモは docs/plans/board_ui_plan_2026-12-06.md（B-118）。
 *
 * - 種類のタブ＋サブタブ（サブタブがない画面は種類のタブだけ）を上に貼り付ける。スマホは下へスクロールした分だけ隠し、上へ戻した分だけ出す
 * - 引っ張って更新（一番上なら、どこから引いても掲示板の更新。動くのは一覧だけ）・更新ボタン・今のタブをもう一度押す
 * - 更新は一覧を残したまま1ページ目を取り直し、新しく入ったものに青い縁、変わった数は数字を入れ替える
 * - 「さらに表示」は下まで来たら自動で読み込む（失敗したときだけボタンを出す）
 * - 「n分前」・いいねの数は、変わった数字だけ入れ替える
 * - 新着のボタン（「N件の新しい投稿」）と、届いたカードの出し入れ・数の入れ替え（できごとの受け取りは board_live.js）
 *
 * 各掲示板の読み込み（*_board.js・notifications.js）は、init で BoardShell.attach(loader)、
 * load の始めに BoardShell.beforeLoad、中身を入れたあとに BoardShell.afterRender を呼ぶ。
 */
(function () {
    'use strict';

    const page = document.querySelector('.board-page__container[data-board]');
    const root = document.documentElement;
    const board = page ? page.dataset.board : '';
    const lang = page ? page.dataset.lang : (root.lang || 'ja');
    const ja = lang === 'ja';
    const T = (j, e) => (ja ? j : e);
    const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const ITEM = board === 'notifications' ? '.notification' : '.post-card-wrapper';
    let loader = null;

    // ------------------------------------------------------------ 小さなお知らせ
    let toastEl = null;
    let toastTimer = 0;
    function toast(msg) {
        if (!toastEl) {
            toastEl = document.createElement('div');
            toastEl.className = 'board-toast';
            toastEl.setAttribute('role', 'status');
            toastEl.setAttribute('aria-live', 'polite');
            document.body.appendChild(toastEl);
        }
        toastEl.textContent = msg;
        toastEl.classList.add('is-on');
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => toastEl.classList.remove('is-on'), 2200);
    }

    // ------------------------------------------------------------ 数字の入れ替え（js/reactions.js の setCount と同じ。増えたら上へ、減ったら下へ）
    function setCount(el, count) {
        if (!el) return;
        const next = String(count);
        const prev = el.dataset.count != null ? el.dataset.count : el.textContent.trim();
        el.dataset.count = next;
        if (prev === next) return;
        el.classList.add('bi-react-count');
        if (prev === '' || reduced()) {
            el.textContent = next;
            return;
        }
        const up = Number(next) > Number(prev);
        el.classList.remove('is-up', 'is-down');
        el.textContent = '';
        const incoming = document.createElement('span');
        incoming.className = 'bi-react-count__in';
        incoming.textContent = next;
        const outgoing = document.createElement('span');
        outgoing.className = 'bi-react-count__out';
        outgoing.setAttribute('aria-hidden', 'true');
        outgoing.textContent = prev;
        el.append(incoming, outgoing);
        void el.offsetWidth;
        el.classList.add(up ? 'is-up' : 'is-down');
        outgoing.addEventListener('animationend', () => outgoing.remove(), { once: true });
    }

    // 「n分前」: 変わった数字だけを入れ替える（「3分前」→「4分前」は 3 だけ、「19分前」→「20分前」は 19 → 20）。
    // 形が変わるとき（たった今 → 1分前）は全体。最初に入れるときは動かさない
    function rollSpan(from, to) {
        const w = document.createElement('span');
        w.className = 'bi-react-count board-roll';
        const incoming = document.createElement('span');
        incoming.className = 'bi-react-count__in';
        incoming.textContent = to;
        const outgoing = document.createElement('span');
        outgoing.className = 'bi-react-count__out';
        outgoing.setAttribute('aria-hidden', 'true');
        outgoing.textContent = from;
        w.append(incoming, outgoing);
        requestAnimationFrame(() => w.classList.add('is-up'));
        outgoing.addEventListener('animationend', () => outgoing.remove(), { once: true });
        return w;
    }
    function setAgo(el, next) {
        if (!el || !next) return;
        const prev = el.dataset.ago;
        el.dataset.ago = next;
        if (prev === next) return;
        if (prev == null || reduced() || document.hidden) {
            el.textContent = next;
            return;
        }
        const a = prev.match(/\d+|\D+/g) || [];
        const b = next.match(/\d+|\D+/g) || [];
        const isNum = (t) => /^\d/.test(t);
        const same = a.length === b.length && a.every((t, i) => isNum(t) === isNum(b[i]) && (isNum(t) || t === b[i]));
        el.textContent = '';
        if (!same) {
            el.append(rollSpan(prev, next));
            return;
        }
        b.forEach((t, i) => {
            if (t === a[i]) { el.append(t); return; }
            if (t.length !== a[i].length) { el.append(rollSpan(a[i], t)); return; }
            [...t].forEach((ch, j) => el.append(ch === a[i][j] ? ch : rollSpan(a[i][j], ch)));
        });
    }

    // ------------------------------------------------------------ カードの下ごしらえ
    // ブロスタ情報の「リンクを開く」が入りきらないときは「リンク」、「チャットに参加」のアイコンは入りきるときだけ。
    // 中身は中央寄せなので scrollWidth でははみ出しを測れない。文字の幅を Range で測り、アイコン・間・左右の余白と足して比べる
    function textWidth(node) {
        const r = document.createRange();
        r.selectNodeContents(node);
        return r.getBoundingClientRect().width;
    }
    function fits(button, parts) {
        const cs = getComputedStyle(button);
        const gap = parseFloat(cs.columnGap) || 0;
        const pad = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight) + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth);
        const need = parts.reduce((s, w) => s + w, 0) + gap * (parts.length - 1) + pad + 4;
        return need <= button.getBoundingClientRect().width;
    }
    function fitLabels(scope) {
        (scope || document).querySelectorAll('.board-brand__name[data-short]').forEach((n) => {
            const b = n.closest('.post-card__link-button');
            n.textContent = n.dataset.full;
            if (!b || !b.offsetWidth) return;
            const icon = b.querySelector('.board-brand__icon').getBoundingClientRect().width;
            if (!fits(b, [icon, textWidth(n), 8])) n.textContent = n.dataset.short;
        });
        (scope || document).querySelectorAll('.board-chatjoin').forEach((b) => {
            if (!b.offsetWidth) return;
            const label = b.querySelector('.board-chatjoin__label');
            if (!label) return;
            b.classList.toggle('is-narrow', !fits(b, [14, textWidth(label)]));
        });
    }
    function prepare(scope) {
        if (!scope) return;
        scope.querySelectorAll('.post-card__good-button-count, .post-card__chat-count').forEach((c) => {
            if (c.dataset.count == null) c.dataset.count = c.textContent.trim();
        });
        if (board === 'notifications') markUnread(scope);
        requestAnimationFrame(() => fitLabels(scope));
    }
    let fitTimer = 0;
    window.addEventListener('resize', () => {
        clearTimeout(fitTimer);
        fitTimer = setTimeout(() => fitLabels(page), 120);
    });

    // 通知: 開く前に読んだ時刻より新しい（まだ見ていない）通知に印を付ける
    function markUnread(scope) {
        const since = page.dataset.unreadSince ? Date.parse(page.dataset.unreadSince) : 0;
        scope.querySelectorAll('.notification[data-unread-at]').forEach((n) => {
            const at = Date.parse(n.dataset.unreadAt || '');
            n.classList.toggle('is-unread', Number.isFinite(at) && at > since);
        });
    }

    // ------------------------------------------------------------ 更新（一覧を残したまま取り直す）
    function itemKey(el) { return el.dataset.boardItem || ''; }
    // 並びの時刻（なんでものリポスト・テーマの発言・まとめた通知に新しく届いたもので変わる）
    function stampOf(el) {
        if (el.dataset.boardStamp) return el.dataset.boardStamp;
        if (el.dataset.unreadAt) return el.dataset.unreadAt;
        const t = el.querySelector('[data-created-at]');
        return t ? t.dataset.createdAt || '' : '';
    }
    function snapshot(container) {
        const ids = new Set();
        const counts = new Map();
        const stamps = new Map();
        if (!container) return { ids, counts, stamps, had: false };
        container.querySelectorAll(`${ITEM}[data-board-item]`).forEach((el) => {
            const key = itemKey(el);
            ids.add(key);
            stamps.set(key, stampOf(el));
            const like = el.querySelector('.post-card__good-button-count');
            const chat = el.querySelector('.post-card__chat-count');
            counts.set(key, {
                like: like ? (like.dataset.count ?? like.textContent.trim()) : null,
                chat: chat ? (chat.dataset.count ?? chat.textContent.trim()) : null,
            });
        });
        return { ids, counts, stamps, had: ids.size > 0 };
    }
    function ring(el) {
        if (reduced()) return;
        el.classList.remove('board-arrive');
        void el.offsetWidth;
        el.classList.add('board-arrive');
        // 青い縁（2.8秒）が消えてから外す（入ってくる動きは先に終わる）
        el.addEventListener('animationend', function done(e) {
            if (e.animationName !== 'boardArriveRing') return;
            el.classList.remove('board-arrive');
            el.removeEventListener('animationend', done);
        });
    }
    function markArrivals(container, prev) {
        if (!prev || !prev.had) return;
        // 青い縁は、前から出ていたものより上に入ったもの（新着）だけ。削除などで下から繰り上がったものには付けない。
        // 前から出ていても並びの時刻が変わったもの（リポスト・テーマの発言・まとめた通知）は、上へ移ってきたので付ける
        let reachedOld = false;
        container.querySelectorAll(`${ITEM}[data-board-item]`).forEach((el) => {
            const key = itemKey(el);
            if (!prev.ids.has(key)) {
                if (reachedOld) return;
                ring(el);
                return;
            }
            reachedOld = true;
            const before = prev.stamps ? prev.stamps.get(key) : undefined;
            if (before !== undefined && before !== stampOf(el)) ring(el);
            // 数が変わったところは、前の数から入れ替える
            const old = prev.counts.get(key);
            if (!old) return;
            [['like', '.post-card__good-button-count'], ['chat', '.post-card__chat-count']].forEach(([k, sel]) => {
                const c = el.querySelector(sel);
                if (!c || old[k] == null) return;
                const next = c.textContent.trim();
                if (next === old[k]) return;
                c.dataset.count = old[k];
                c.textContent = old[k];
                setCount(c, next);
            });
        });
    }

    // ------------------------------------------------------------ 貼り付く行
    const rows = {};
    const anchors = {};
    const ORDER = ['types', 'subs', 'filters'];
    if (page) {
        ORDER.forEach((k) => {
            rows[k] = page.querySelector(`[data-board-row="${k}"]`);
            anchors[k] = page.querySelector(`[data-board-anchor="${k}"]`);
        });
    }
    const probe = document.querySelector('.board-safe-probe');
    const edge = document.querySelector('.board-edge');
    const isPC = () => window.innerWidth >= 840;
    const safeTop = () => (probe ? probe.offsetHeight : 0);
    let tops = {};
    let heights = {};
    let margins = {};
    let baseTop = 0;
    // スマホで下へスクロールしたときに隠す量（px）。スクロールした分だけ増減させ、行の top をその分だけ上げる。
    // sticky の top を下げるだけなので、一番上の近くでは行はそのまま中身と一緒に流れ、離れてからは上へ戻した分だけ上から出てくる
    let hideH = 0;
    let hideMax = 0;

    function navHeadH() {
        if (!isPC()) return 0;
        return parseFloat(getComputedStyle(root).getPropertyValue('--nav-head-h')) || 46;
    }
    // 種類のタブ＋サブタブ（サブタブがない画面は種類のタブだけ）
    function stickyKeys() { return ['types', 'subs'].filter((k) => rows[k]); }
    function canHide() { return !isPC() && stickyKeys().length > 0; }
    function measure() {
        if (!page) return;
        baseTop = navHeadH() + safeTop();
        const keys = stickyKeys();
        // 貼り付いた行と上の端（PC はヘッダー）の間を少し空ける
        let y = baseTop + (isPC() ? 10 : 6);
        let lastBottom = baseTop;
        tops = {};
        heights = {};
        ORDER.forEach((k) => {
            const r = rows[k];
            if (!r) return;
            const on = keys.includes(k);
            r.classList.toggle('is-sticky', on);
            if (!on) { r.style.top = ''; r.classList.remove('is-stuck', 'is-last', 'is-snapping'); return; }
            tops[k] = y;
            // 高さは端数まで使う（丸めると 0.5px の隙間から中身が見える）。2段目の帯は上の行に 1px 重ねる
            heights[k] = r.getBoundingClientRect().height;
            margins[k] = parseFloat(getComputedStyle(r).marginTop) || 0;
            r.style.setProperty('--board-strip-up', k === keys[0] ? `${y}px` : '1px');
            lastBottom = y + heights[k];
            y = lastBottom;
        });
        // 画面の上の端より上まで（アプリ版は時刻・電池の下も通り抜ける）
        hideMax = canHide() ? lastBottom + 4 : 0;
        hideH = Math.min(hideH, hideMax);
        applyTops();
        update();
    }
    function applyTops() {
        stickyKeys().forEach((k) => { rows[k].style.top = `${tops[k] - hideH}px`; });
    }
    function visibleBottom() {
        let b = baseTop;
        stickyKeys().forEach((k) => {
            if (rows[k].classList.contains('is-stuck')) b = Math.max(b, rows[k].getBoundingClientRect().bottom);
        });
        return b;
    }
    function update() {
        const keys = stickyKeys();
        keys.forEach((k) => {
            // 本来の位置（目印のすぐ下）より下に描かれていたら、貼り付いている
            const natural = anchors[k] ? anchors[k].getBoundingClientRect().top + margins[k] : 0;
            rows[k].classList.toggle('is-stuck', rows[k].getBoundingClientRect().top > natural + 0.5);
        });
        // 帯の下線は、見えているいちばん下の行だけ
        let last = null;
        keys.forEach((k) => {
            rows[k].classList.remove('is-last');
            if (rows[k].classList.contains('is-stuck') && rows[k].getBoundingClientRect().bottom > baseTop + 1) last = rows[k];
        });
        if (last) last.classList.add('is-last');
        // アプリ版（上にセーフエリアがあるとき）は、行を隠している間も時刻・電池の下をぼかして読みやすくする
        if (edge) {
            edge.classList.toggle('is-on', safeTop() > 0 && window.scrollY > 2);
            edge.style.setProperty('--gtabs-edge-h', `${Math.round(baseTop + 14)}px`);
        }
        placePill();
        updateFab(window.scrollY);
    }
    let lastY = window.scrollY;
    let lastDir = 0;
    let snapTimer = 0;
    let snapping = false;
    function stopSnap() {
        snapping = false;
        stickyKeys().forEach((k) => rows[k].classList.remove('is-snapping'));
    }
    function onScroll() {
        const y = window.scrollY;
        const dy = y - lastY;
        lastY = y;
        if (dy) lastDir = Math.sign(dy);
        if (canHide()) {
            const next = y <= 0 ? 0 : Math.min(hideMax, Math.max(0, hideH + dy));
            if (next !== hideH) {
                if (snapping) stopSnap();
                hideH = next;
                applyTops();
            }
            clearTimeout(snapTimer);
            snapTimer = setTimeout(snap, 150);
        } else if (hideH) {
            hideH = 0;
            applyTops();
        }
        update();
        // 新着がたまっているときに一番上まで戻ったら、そのまま足す（board_live.js）
        if (y <= TOP_SLOP && hooks.onTop) hooks.onTop();
    }
    // スクロールが止まったとき、半分だけ見えている行は、最後に動かした向きに合わせて出しきる・隠しきる
    function snap() {
        if (!canHide() || hideH <= 0 || hideH >= hideMax) return;
        const keys = stickyKeys();
        if (!keys.some((k) => rows[k].classList.contains('is-stuck'))) return;
        hideH = lastDir < 0 ? 0 : hideMax;
        snapping = true;
        keys.forEach((k) => rows[k].classList.add('is-snapping'));
        applyTops();
        const until = performance.now() + 460;
        const tick = () => {
            update();
            if (snapping && performance.now() < until) requestAnimationFrame(tick);
            else stopSnap();
        };
        requestAnimationFrame(tick);
    }
    // 貼り付いた行を出す（タブを切り替えたときなど）
    function revealRows() {
        if (!hideH) return;
        hideH = 0;
        applyTops();
        update();
    }
    if (page) {
        let ticking = false;
        window.addEventListener('scroll', () => {
            if (ticking) return;
            ticking = true;
            requestAnimationFrame(() => { ticking = false; onScroll(); });
        }, { passive: true });
        window.addEventListener('resize', () => { measure(); placeInk(false); });
        if ('ResizeObserver' in window) {
            const ro = new ResizeObserver(() => { measure(); placeInk(false); });
            ORDER.forEach((k) => { if (rows[k]) ro.observe(rows[k]); });
            // 掲示板企画の帯は後から入る
            const banner = page.querySelector('.bcb-slot-wrap');
            if (banner) ro.observe(banner);
        }
    }

    // ------------------------------------------------------------ サブタブの下線
    const subsNav = page ? page.querySelector('.board-subs') : null;
    function placeInk(instant) {
        if (!subsNav) return;
        const ink = subsNav.querySelector('.board-ink');
        const active = subsNav.querySelector('.board-sub.is-active');
        if (!ink) return;
        if (!active || !active.offsetWidth) { ink.style.width = '0px'; return; }
        const label = active.querySelector('.board-sub__label') || active;
        const nr = subsNav.getBoundingClientRect();
        const lr = label.getBoundingClientRect();
        const w = Math.max(lr.width + 12, 22);
        const x = lr.left - nr.left + lr.width / 2 - w / 2;
        if (instant) ink.classList.remove('is-ready');
        ink.style.width = `${w}px`;
        ink.style.transform = `translateX(${x}px)`;
        if (instant) requestAnimationFrame(() => requestAnimationFrame(() => ink.classList.add('is-ready')));
    }
    // 選んだタブは各掲示板の js が is-active で切り替えるので、変わったら線を動かす
    if (subsNav && 'MutationObserver' in window) {
        new MutationObserver(() => placeInk(false)).observe(subsNav, { subtree: true, attributes: true, attributeFilter: ['class'] });
    }

    // ------------------------------------------------------------ 一覧の先頭へ
    const pullZone = page ? page.querySelector('[data-board-pull]') : null;
    function listTopTarget() {
        if (!pullZone) return 0;
        const listTop = pullZone.getBoundingClientRect().top + window.scrollY;
        const stuckH = stickyKeys().reduce((s, k) => s + rows[k].offsetHeight, 0);
        return Math.max(0, listTop - baseTop - stuckH - 10);
    }
    // 一覧の先頭が、貼り付いた行のすぐ下に来るように戻す（下へスクロールしていたときだけ）
    function scrollToListTop(smooth) {
        revealRows();
        const target = listTopTarget();
        if (window.scrollY > target) window.scrollTo({ top: target, behavior: smooth && !reduced() ? 'smooth' : 'auto' });
    }
    function waitScrollTop(maxY) {
        return new Promise((resolve) => {
            const until = performance.now() + 900;
            const tick = () => {
                if (window.scrollY <= maxY + 2 || performance.now() > until) resolve();
                else requestAnimationFrame(tick);
            };
            requestAnimationFrame(tick);
        });
    }

    // ------------------------------------------------------------ 更新
    const refreshBtns = page ? [...page.querySelectorAll('[data-board-reload]')] : [];
    let refreshing = false;
    async function refresh({ scroll = true } = {}) {
        if (refreshing || !loader) return;
        refreshing = true;
        root.classList.add('board-refreshing');
        refreshBtns.forEach((b) => b.classList.add('is-spinning'));
        try {
            // 下へスクロールしていたら、一覧の先頭へ戻してから取り直す（見ている投稿の下で中身が入れ替わらないように）
            if (scroll && window.scrollY > listTopTarget() + 4) {
                scrollToListTop(true);
                await waitScrollTop(listTopTarget());
            }
            await loader.reloadPosts();
        } finally {
            refreshing = false;
            root.classList.remove('board-refreshing');
            refreshBtns.forEach((b) => b.classList.remove('is-spinning'));
        }
    }
    refreshBtns.forEach((btn) => btn.addEventListener('click', () => refresh()));
    // 読み込みに失敗したときの「もう一度読み込む」（仮のカードから読み直す）
    if (page) {
        page.addEventListener('click', (e) => {
            if (!e.target.closest('[data-board-retry]') || !loader) return;
            loader.load({ updateHistory: false });
        });
    }

    // 今のタブをもう一度押したら、上へ戻す（一番上にいるときは更新）
    function tapActive() {
        if (window.scrollY > 40) window.scrollTo({ top: 0, behavior: reduced() ? 'auto' : 'smooth' });
        else refresh({ scroll: false });
    }
    if (page) {
        page.addEventListener('click', (e) => {
            const active = e.target.closest('.board-type.is-active, .board-sub.is-active');
            if (active) {
                e.preventDefault();
                e.stopImmediatePropagation();
                tapActive();
                return;
            }
            // 別のサブタブは、読み込みを待たずに選んだ形にする（読み込みは各掲示板の js）
            const sub = e.target.closest('.board-sub');
            if (sub && subsNav && subsNav.contains(sub)) {
                subsNav.querySelectorAll('.board-sub').forEach((x) => x.classList.toggle('is-active', x === sub));
            }
        }, true);
    }

    // ------------------------------------------------------------ 投稿ボタン（下へスクロール中は＋だけ）
    const fab = document.getElementById('fab');
    let fabLastY = window.scrollY;
    function updateFab(y) {
        if (!fab) return;
        if (y > fabLastY + 4 && y > 120) fab.classList.add('is-mini');
        else if (y < fabLastY - 4 || y < 60) fab.classList.remove('is-mini');
        fabLastY = y;
    }

    // ------------------------------------------------------------ 引っ張って更新（一番上なら、どこから引いても一覧の更新）
    // 動くのは一覧だけ。ブラウザ自身の「引っ張って再読み込み」は掲示板では起こさない（touchmove を止め、Android は overscroll-behavior）
    const pullBody = pullZone ? pullZone.querySelector('.board-pullbody') : null;
    const ptr = pullZone ? pullZone.querySelector('.board-ptr') : null;
    const THRESHOLD = 72;
    const HOLD = 52;
    let pull = null;
    // 一覧の下にあるもの（「〜について」・バナーなど）も一緒に下げる。
    // 投稿がないとき・失敗したときは一覧が短いので、一覧だけを下げると下のものに重なる
    function followers() {
        const list = [];
        for (let el = pullZone.nextElementSibling; el; el = el.nextElementSibling) {
            if (el.tagName !== 'TEMPLATE' && el.tagName !== 'SCRIPT') list.push(el);
        }
        return list;
    }
    let settleTimer = 0;
    function setPull(dist) {
        const p = Math.min(dist / THRESHOLD, 1);
        const y = dist > 0 ? `translateY(${dist}px)` : '';
        pullBody.style.transform = y;
        // 引いている間は指に付いてくる。離したあとは一覧と同じ速さ・動きで戻る（ほかの transition は消さないよう、動く間だけ付ける）
        const pulling = pullZone.classList.contains('is-pulling');
        clearTimeout(settleTimer);
        followers().forEach((el) => {
            el.style.transition = pulling ? 'none' : 'transform .55s var(--board-ease)';
            el.style.transform = y;
        });
        if (!pulling && !dist) {
            settleTimer = setTimeout(() => followers().forEach((el) => { el.style.transition = ''; }), 600);
        }
        ptr.style.setProperty('--board-ptr-y', `${dist}px`);
        ptr.style.setProperty('--board-ptr-p', p.toFixed(3));
        ptr.classList.toggle('is-on', dist > 4 || ptr.classList.contains('is-refreshing'));
    }
    // 引くほど重くなる
    function damp(raw) { return raw <= 0 ? 0 : Math.min(150, raw * 0.55 - (raw * raw) / 2600); }
    // 中でスクロールできる箱（投稿の本文など）が一番上でなければ、そちらのスクロールを優先する
    function insideScrolled(target) {
        for (let el = target; el && el !== document.body; el = el.parentElement) {
            if (el.scrollTop > 0 && el.scrollHeight > el.clientHeight) return true;
        }
        return false;
    }
    function canStartPull(target) {
        if (!pullZone || !loader || refreshing || window.scrollY > 0) return false;
        if (document.body.classList.contains('modal-open')) return false;
        if (!page.contains(target)) return false;
        if (target.closest('input, select, textarea, [contenteditable="true"]')) return false;
        return !insideScrolled(target);
    }
    function startPull(x, y, target) {
        if (!canStartPull(target)) return;
        pull = { startX: x, startY: y, dist: 0, moved: false };
    }
    // 下へ引いた最初の動きから止める（iOS は最初の touchmove を止めないと、そのあとは止められない）
    function movePull(x, y) {
        if (!pull) return false;
        const raw = y - pull.startY;
        // 横に動かし始めたときは引っ張って更新にしない（横にスクロールするものを止めない）
        if (!pull.moved && Math.abs(x - pull.startX) > Math.abs(raw)) {
            pull = null;
            return false;
        }
        if (raw <= 0) {
            if (pull.moved) { pull.dist = 0; setPull(0); }
            if (raw < -4 && !pull.moved) pull = null;
            return false;
        }
        if (!pull.moved) {
            pull.moved = true;
            pullZone.classList.add('is-pulling');
            ptr.classList.remove('is-settling');
            root.classList.add('board-dragging');
        }
        pull.dist = damp(raw);
        setPull(pull.dist);
        return true;
    }
    function endPull() {
        if (!pull) return;
        const { dist, moved } = pull;
        pull = null;
        root.classList.remove('board-dragging');
        if (!moved) return;
        pullZone.classList.remove('is-pulling');
        ptr.classList.add('is-settling');
        if (dist >= THRESHOLD) doPullRefresh();
        else setPull(0);
    }
    function doPullRefresh() {
        ptr.classList.add('is-refreshing');
        setPull(HOLD);
        if (navigator.vibrate) navigator.vibrate(10);
        const started = performance.now();
        refresh({ scroll: false }).finally(() => {
            // すぐ終わっても、印が一瞬で消えないようにする（くるくるを少し見せてから戻す）
            const wait = Math.max(0, 800 - (performance.now() - started));
            setTimeout(() => {
                ptr.classList.remove('is-refreshing');
                setPull(0);
            }, wait);
        });
    }
    if (pullZone && pullBody && ptr) {
        window.addEventListener('touchstart', (e) => {
            if (e.touches.length === 1) startPull(e.touches[0].clientX, e.touches[0].clientY, e.target);
            else pull = null;
        }, { passive: true });
        window.addEventListener('touchmove', (e) => {
            if (!pull) return;
            if (movePull(e.touches[0].clientX, e.touches[0].clientY) && e.cancelable) e.preventDefault();
        }, { passive: false });
        window.addEventListener('touchend', endPull);
        window.addEventListener('touchcancel', endPull);
        // Android の Chrome などの「引っ張って再読み込み」を止める（一覧の更新に置きかえる）。
        // アプリ版の Android はすでに none（端の伸びも止めている。AdMob のバナーが伸びないため）なので、そのままにする
        if (getComputedStyle(root).overscrollBehaviorY === 'auto') root.style.overscrollBehaviorY = 'contain';
    }

    // ------------------------------------------------------------ さらに表示（下まで来たら自動で読み込む）
    let moreObserver = null;
    function observeMore(contentRoot) {
        if (!('IntersectionObserver' in window) || !loader) return;
        if (!moreObserver) {
            moreObserver = new IntersectionObserver((entries) => {
                entries.forEach((entry) => {
                    if (!entry.isIntersecting) return;
                    const btn = entry.target;
                    if (btn.classList.contains('is-error') || !btn.isConnected) return;
                    if (typeof loader.loadMore === 'function') loader.loadMore();
                });
            }, { rootMargin: '0px 0px 600px 0px' });
        }
        moreObserver.disconnect();
        const btn = (contentRoot || page).querySelector('.board-load-more');
        if (btn) moreObserver.observe(btn);
    }
    function moreSkeleton(contentRoot, on) {
        const host = contentRoot || page;
        host.querySelectorAll('.board-more-skel').forEach((s) => s.remove());
        if (!on) return;
        const tpl = document.getElementById('boardMoreSkeleton');
        const btn = host.querySelector('.board-load-more');
        if (!tpl || !btn) return;
        const node = tpl.content.firstElementChild.cloneNode(true);
        btn.before(node);
    }
    function moreError(contentRoot) {
        const btn = (contentRoot || page).querySelector('.board-load-more');
        if (!btn) return;
        btn.classList.add('is-error');
        btn.textContent = T('読み込めませんでした。もう一度読み込む', 'Couldn’t load. Try again');
    }

    // ------------------------------------------------------------ 新着のボタンとカードの出し入れ（できごとは board_live.js から）
    const TOP_SLOP = 8; // これより上なら「一番上を見ている」
    const hooks = {};   // board_live.js が入れる: onBeforeLoad / onRender / onTop / onPill
    let pill = null;
    let pillCount = null;
    let pillFaces = null;
    let pillText = null;
    function ensurePill() {
        if (pill || !page) return pill;
        pill = document.createElement('button');
        pill.type = 'button';
        pill.className = 'board-newpill';
        pill.innerHTML = '<span class="board-newpill__arrow" aria-hidden="true"><svg viewBox="0 0 12 12"><path d="M6 10V2.5M2.5 5.5L6 2l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></span>'
            + '<span class="board-newpill__faces" aria-hidden="true"></span>'
            + '<span class="board-newpill__label"><span class="board-newpill__count"></span><span class="board-newpill__text"></span></span>';
        pillCount = pill.querySelector('.board-newpill__count');
        pillFaces = pill.querySelector('.board-newpill__faces');
        pillText = pill.querySelector('.board-newpill__text');
        pill.addEventListener('click', () => { if (hooks.onPill) hooks.onPill(); });
        document.body.appendChild(pill);
        return pill;
    }
    function pillUnit(n) {
        const s = n === 1 ? '' : 's';
        if (board === 'notifications') return T('件の新しい通知', ` new notification${s}`);
        if (board === 'theme') return T('件の掲示板に新しい発言', ` board${s} with new messages`);
        return T('件の新しい投稿', ` new post${s}`);
    }
    // faces: 顔の画像の URL（新しい人が左。3人まで）
    function showPill(count, faces = []) {
        if (!ensurePill()) return;
        const wasOn = pill.classList.contains('is-on');
        if (wasOn) setCount(pillCount, count);
        else { pillCount.dataset.count = String(count); pillCount.textContent = String(count); }
        pillText.textContent = pillUnit(count);
        const before = new Set([...pillFaces.querySelectorAll('img')].map((i) => i.dataset.src));
        pillFaces.textContent = '';
        [...new Set(faces.filter(Boolean))].slice(0, 3).forEach((src) => {
            const img = document.createElement('img');
            img.src = src;
            img.alt = '';
            img.dataset.src = src;
            img.decoding = 'async';
            img.addEventListener('error', () => img.remove(), { once: true });
            if (wasOn && !before.has(src)) img.classList.add('is-new');
            pillFaces.appendChild(img);
        });
        placePill();
        pill.classList.add('is-on');
    }
    function hidePill() {
        if (pill) pill.classList.remove('is-on');
    }
    // 一番上を見ているときは一覧の上の端、下へスクロールしているときは見えている貼り付いた行のすぐ下
    function placePill() {
        if (!pill || !pullZone) return;
        const underRows = Math.max(visibleBottom(), baseTop) + 10;
        const listEdge = pullZone.getBoundingClientRect().top - 2;
        const anchored = listEdge > underRows;
        pill.classList.toggle('is-anchored', anchored);
        pill.style.setProperty('--board-pill-top', `${Math.round(anchored ? listEdge : underRows)}px`);
    }
    // 一番上を見ていて、引っ張って更新・更新・モーダルの途中でない
    function atTop() {
        return window.scrollY <= TOP_SLOP && !pull && !refreshing && !document.hidden
            && !document.body.classList.contains('modal-open');
    }
    // 一番上へ戻す（新着のボタンを押したとき）。着いたら resolve
    function scrollToTop() {
        revealRows();
        if (window.scrollY <= TOP_SLOP) return Promise.resolve();
        window.scrollTo({ top: 0, behavior: reduced() ? 'auto' : 'smooth' });
        return waitScrollTop(0);
    }
    function contentRoot() {
        return page ? page.querySelector('.board-fragment__content') : null;
    }
    function listBox() {
        const c = contentRoot();
        return c ? c.querySelector('.posts__container') : null;
    }
    function findItems(key) {
        const c = contentRoot();
        if (!c || !key) return [];
        return [...c.querySelectorAll(`${ITEM}[data-board-item="${CSS.escape(String(key))}"]`)];
    }
    // 投稿の ID から、表示中のカード（テーマ掲示板は掲示板の ID から）
    function findByPostId(id) {
        const c = contentRoot();
        if (!c) return [];
        if (board === 'theme') return [...c.querySelectorAll(`${ITEM}[data-board-thread="${CSS.escape(String(id))}"]`)];
        return findItems(id);
    }
    function firstItemKey() {
        const box = listBox();
        const first = box ? box.querySelector(`${ITEM}[data-board-item]`) : null;
        return first ? itemKey(first) : '';
    }
    // 消すカードが見えている位置より上なら、読んでいるところが動かないようにスクロールを合わせる
    function keepAnchor(fn) {
        const box = listBox();
        const cards = box ? [...box.querySelectorAll(`${ITEM}[data-board-item]`)] : [];
        const anchor = cards.find((c) => c.getBoundingClientRect().bottom > baseTop + 1);
        const before = anchor ? anchor.getBoundingClientRect().top : 0;
        fn();
        if (anchor && anchor.isConnected && window.scrollY > TOP_SLOP) {
            const diff = anchor.getBoundingClientRect().top - before;
            if (Math.abs(diff) > 0.5) window.scrollBy(0, diff);
        }
    }
    // 届いたカードを一覧の上に足す（同じ投稿・連投を除くときは同じ人の前のカードを外す）。足せたら true
    function insertItems(nodes, { dupKeys = false } = {}) {
        const box = listBox();
        if (!box || !nodes.length) return false;
        const top = box.firstElementChild;
        nodes.forEach((n) => {
            findItems(itemKey(n)).forEach((x) => x.remove());
            // 連投を除く一覧では、同じ人（プレイヤー・クラブ）の前のカードを外す（サーバーの DISTINCT ON と同じ目印）
            if (dupKeys && n.dataset.boardDup && n.dataset.boardDup !== '|') {
                box.querySelectorAll(`${ITEM}[data-board-dup="${CSS.escape(n.dataset.boardDup)}"]`).forEach((x) => x.remove());
            }
        });
        const anchor = top && top.isConnected ? top : box.firstElementChild;
        nodes.forEach((n) => box.insertBefore(n, anchor));
        nodes.forEach(ring);
        prepare(box);
        requestAnimationFrame(() => { measure(); placeInk(false); });
        return true;
    }
    // その場で入れ替える（募集の終了・再開。縁は付けない）
    function replaceItem(node) {
        const olds = findItems(itemKey(node));
        if (!olds.length) return false;
        olds[0].replaceWith(node);
        olds.slice(1).forEach((x) => x.remove());
        prepare(node.parentElement || page);
        return true;
    }
    // 表示中の投稿が削除されたときは、その場でふわっと消す
    function removeItem(key, { byPostId = false } = {}) {
        const els = byPostId ? findByPostId(key) : findItems(key);
        els.forEach((el) => {
            const r = el.getBoundingClientRect();
            const offscreen = r.bottom <= baseTop || r.top >= window.innerHeight;
            if (offscreen || reduced()) {
                keepAnchor(() => el.remove());
                return;
            }
            el.classList.add('board-leave');
            setTimeout(() => keepAnchor(() => el.remove()), 520);
        });
        return els.length > 0;
    }
    // いいね・コメントの数（変わった数字だけ入れ替える）
    function setItemCount(id, kind, n) {
        const sel = kind === 'like' ? '.post-card__good-button-count' : '.post-card__chat-count';
        findByPostId(id).forEach((el) => {
            const c = el.querySelector(sel);
            if (!c) return;
            // 自分が押している途中のいいねは、押した側の結果に任せる
            const btn = c.closest('.post-card__good-button');
            if (btn && btn.dataset.processing === '1') return;
            const cur = c.dataset.count != null ? c.dataset.count : c.textContent.trim();
            if (cur !== String(n)) setCount(c, n);
        });
    }

    // ------------------------------------------------------------ 読み込みとのつなぎ
    let firstLoad = true;
    function beforeLoad({ soft = false } = {}) {
        if (hooks.onBeforeLoad) hooks.onBeforeLoad({ soft });
        // タブ・絞り込みを切り替えたときは、一覧の先頭が貼り付いた行のすぐ下に来るように戻す（最初の読み込みは戻さない）
        if (!soft && !firstLoad) scrollToListTop(false);
    }
    function afterRender(container, { soft = false, prev = null } = {}) {
        firstLoad = false;
        if (hooks.onRender) hooks.onRender({ soft });
        if (!container) return;
        prepare(container);
        if (soft) {
            markArrivals(container, prev);
        } else {
            const content = container.querySelector('.board-fragment__content');
            if (content && !reduced()) {
                content.classList.remove('is-fadein');
                void content.offsetWidth;
                content.classList.add('is-fadein');
            }
        }
        observeMore(container);
        requestAnimationFrame(() => { measure(); placeInk(false); });
    }
    function softError() {
        toast(T('更新できませんでした。通信の状態を確かめてください。', 'Couldn’t refresh. Check your connection.'));
    }
    function attach(l) {
        loader = l;
    }

    if (page) {
        measure();
        placeInk(true);
        // 画像（タブのアイコン）が読み込まれたら測り直す
        window.addEventListener('load', () => { measure(); placeInk(false); });
    }

    window.BoardShell = {
        attach,
        beforeLoad,
        afterRender,
        snapshot,
        softError,
        prepare,
        setAgo,
        setCount,
        toast,
        observeMore,
        moreSkeleton,
        moreError,
        refresh,
        scrollToListTop,
        // 一覧のリアルタイム更新（board_live.js）
        hooks,
        board,
        item: ITEM,
        loader: () => loader,
        itemKey,
        stampOf,
        atTop,
        scrollToTop,
        showPill,
        hidePill,
        findItems,
        firstItemKey,
        insertItems,
        replaceItem,
        removeItem,
        setItemCount,
        isRefreshing: () => refreshing,
    };
})();
