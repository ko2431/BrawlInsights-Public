// /app/static/js/notify_live.js
// 画面内の通知（B-122 フェーズ2。検討メモ docs/plans/notify_ui_plan_2026-12-08.md の14章）。
// 最近掲示板を使った人・大会に関わっている人のページだけで読み込む（base.html の #bi-notify）。
// - 1本の WebSocket（/{lang}/boards/ws/notify）で、掲示板・運営からの通知（bn）と大会の通知（tn_notify・tn_unread）を受け取り、
//   共通の通知（js/toast.js の BIToast）を出す。見出し・本文・絵・リンクはサーバーが作る（live_notify・tournament_notify）。
// - 掲示板: ナビの掲示板のバッジを取り直す（掲示板の一覧の画面では board_live.js に bi-board-noti イベントで任せる）。
//   同じスレッドへの書き込みは1つにまとめ（件数と最新の人・中身に書き換える）、消えた後10分はそのスレッドはバッジだけ。
//   通知の画面を開いている間は出さない（一覧の新着ボタンで足す）。開いているチャットの通知も出さない。
// - 大会: 未読のバッジ（data-tn-badge）を更新し、開いているページの通知は出さない。window の tn-notify イベントでも流す
//   （主催者メニューの自動更新）。
// - 見ている印: 画面が見えていて画面内の通知を出す設定なら "v"（25秒ごと）、隠れたら・オフにしたら "h" を送る。
//   サーバーは見ている人には、画面内にも出る通知のプッシュを送らない。隠れて15秒たったら切り、戻ったらつなぎ直す。
(function () {
    'use strict';
    const root = document.getElementById('bi-notify');
    if (!root || window.__biNotifyStarted || !('WebSocket' in window)) return;
    window.__biNotifyStarted = true;

    const lang = root.dataset.lang === 'en' ? 'en' : 'ja';
    const PING_MS = 25000;
    const HIDDEN_CLOSE_MS = 15000;  // 隠れてから切るまで（すぐ戻ったときにつなぎ直さない）
    const AWAY_CATCHUP_MS = 5000;   // これより長く隠れていたら、つなぎ直してバッジを取り直す
    const BADGE_MIN_GAP_MS = 3000;
    const QUIET_MS = 10 * 60 * 1000; // 同じスレッドの通知が消えた後、バッジだけにする時間
    const QUIET_KEY = 'bi_toast_quiet';

    let ws = null;
    let retry = 0;
    let retryTimer = 0;
    let closeTimer = 0;
    let pingTimer = 0;
    let hiddenAt = 0;
    let tnCount = parseInt(root.dataset.tnUnread || '0', 10) || 0;

    const pick = (map) => (map && typeof map === 'object' ? (map[lang] || map.ja || '') : (map || ''));
    const toastOn = () => Boolean(window.BIToast && window.BIToast.enabled());
    const seeing = () => !document.hidden && toastOn();
    const samePath = (href) => {
        try { return new URL(href, location.origin).pathname === location.pathname; } catch (e) { return false; }
    };

    // ------------------------------------------------------------ 見ている印
    function send(text) {
        if (!ws || ws.readyState !== 1) return;
        try { ws.send(text); } catch (e) { /* 切れていれば、つなぎ直したときに送る */ }
    }
    function report() {
        send(seeing() ? 'v' : 'h');
    }

    // ------------------------------------------------------------ 大会
    function setTnBadge(n) {
        tnCount = Math.max(0, n);
        const text = tnCount > 99 ? '99+' : String(tnCount);
        // ツールタブ・「その他」サブタブ・大会開催ツールのバナー・大会開催ツールのトップの「大会の通知」
        document.querySelectorAll('[data-tn-badge]').forEach((el) => {
            const format = el.dataset.tnBadgeFormat;
            el.textContent = format ? format.replace('{n}', text) : text;
            el.hidden = !tnCount;
        });
    }
    function onTournament(message) {
        const path = `/${lang}/${message.path || 'tournaments'}`;
        // いま開いているページの通知は出さない（画面はチャットの配信で読み込み直される。リプライはチャットに届く）
        if (!window.BIToast || location.pathname === path.split('?')[0]) return;
        // 見出し・本文がない（デプロイの途中で古いプロセスから届いた）ときは、1文を見出しにする
        const head = pick(message.head);
        window.BIToast.show({
            title: head || pick(message.text),
            text: head ? pick(message.body) : '',
            href: path,
            face: message.face || '',
            art: message.art || 'ui/trophy.png',
            color: message.color || '#f5a400',
            urgent: Boolean(message.urgent),
        });
    }

    // ------------------------------------------------------------ 掲示板のバッジ（ナビ・掲示板の通知のアイコン）
    let lastBadge = 0;
    let badgeTimer = 0;
    function scheduleBadge() {
        clearTimeout(badgeTimer);
        const wait = Math.max(0, BADGE_MIN_GAP_MS - (Date.now() - lastBadge)) + Math.random() * 600;
        badgeTimer = setTimeout(refreshBadge, wait);
    }
    function upsertBadge(wrapper, className, show, text) {
        const existing = wrapper.querySelector(`.${className.split(' ')[0]}`);
        if (!show) {
            if (existing) existing.remove();
            return;
        }
        const badge = existing || document.createElement('span');
        if (!existing) {
            badge.className = className;
            wrapper.appendChild(badge);
        }
        if (badge.textContent === text) return;
        badge.textContent = text;
        badge.classList.remove('bi-bump');
        void badge.offsetWidth;
        badge.classList.add('bi-bump');
    }
    async function refreshBadge() {
        lastBadge = Date.now();
        let data;
        try {
            const res = await fetch(`/${lang}/boards/notifications/badge`, { credentials: 'same-origin' });
            if (!res.ok) return;
            data = await res.json();
        } catch (e) {
            return;
        }
        const show = Boolean(data.show && data.text);
        document.querySelectorAll('.notifications-icon-wrapper').forEach((w) => upsertBadge(w, 'notifications-badge', show, data.text));
        document.querySelectorAll('.footer-mobile-nav__item[data-tab-id="board"] .nav-icon-wrapper').forEach((w) => upsertBadge(w, 'nav-tab-badge', show, data.text));
        document.querySelectorAll('.header-pc__nav-link[data-tab-id="board"] .header-pc__nav-badges').forEach((w) => upsertBadge(w, 'nav-tab-badge nav-tab-badge--pc', show, data.text));
    }

    // ------------------------------------------------------------ 同じスレッドのまとめ
    const groups = {}; // group → { count, alive }（いま出ている通知）
    function readQuiet() {
        try { return JSON.parse(localStorage.getItem(QUIET_KEY) || '{}') || {}; } catch (e) { return {}; }
    }
    function isQuiet(group) {
        return (readQuiet()[group] || 0) > Date.now();
    }
    function setQuiet(group) {
        // ページを移っても・ほかのタブでも続くよう、端末に残す（期限の過ぎたものは書くときに捨てる）
        const now = Date.now();
        const quiet = readQuiet();
        Object.keys(quiet).forEach((k) => { if (!(quiet[k] > now)) delete quiet[k]; });
        quiet[group] = now + QUIET_MS;
        try { localStorage.setItem(QUIET_KEY, JSON.stringify(quiet)); } catch (e) { /* 保存できなければ、このページの間だけ */ }
    }

    function onBoard(m) {
        // バッジ: 掲示板の一覧の画面は board_live.js が取り直す（通知の画面は新着のボタン）
        if (window.__boardLive) window.dispatchEvent(new CustomEvent('bi-board-noti', { detail: m }));
        else scheduleBadge();
        if (!window.BIToast || /^\/(ja|en)\/boards\/notifications\/?$/.test(location.pathname)) return;
        const href = pick(m.href);
        // 開いているチャットの通知（リアクションなど）は出さない。警告は、警告文をチャットに送らないこともあるので出す
        if (!m.urgent && href.includes('/boards/chat/') && samePath(href)) return;
        const item = {
            title: pick(m.head),
            text: pick(m.body),
            href,
            face: m.face || '',
            plain: Boolean(m.plain),
            art: m.art || '',
            color: m.color || '',
            icon: m.icon || '',
            urgent: Boolean(m.urgent),
            danger: Boolean(m.danger),
        };
        if (!m.group) {
            window.BIToast.show(item);
            return;
        }
        // 同じスレッド: 出ていれば件数と最新の人・中身に書き換える。消えた後10分はバッジだけ
        item.group = m.group;
        const current = groups[m.group];
        if (current && current.alive) {
            current.count += 1;
            item.title = pick(m.ghead).replace('{n}', String(current.count));
            item.text = item.text ? `${m.from}${lang === 'ja' ? '：' : ': '}${item.text}` : (m.from || '');
            item.href = href.replace(/&message_id=\d+/, ''); // まとめた通知はスレッドを開く
            window.BIToast.show(item);
            return;
        }
        if (isQuiet(m.group)) return;
        const entry = { count: 1, alive: true };
        item.onClose = () => {
            entry.alive = false;
            if (groups[m.group] === entry) delete groups[m.group];
            setQuiet(m.group);
        };
        groups[m.group] = entry;
        if (!window.BIToast.show(item)) delete groups[m.group];
    }

    // ------------------------------------------------------------ 受け取る
    function onEvent(data) {
        if (!data || typeof data !== 'object') return;
        if (data.type === 'bn') {
            onBoard(data.data || {});
        } else if (data.type === 'tn_notify') {
            setTnBadge(tnCount + 1);
            onTournament(data.data || {});
            // 画面側でも使う（主催者メニューは「確認待ち」の通知で読み込み直す。common.js の tnWatchLobby）
            window.dispatchEvent(new CustomEvent('tn-notify', { detail: data.data || {} }));
        } else if (data.type === 'tn_unread') {
            setTnBadge(parseInt(data.count, 10) || 0);
        }
    }

    // ------------------------------------------------------------ つなぐ・切る
    function connect() {
        clearTimeout(retryTimer);
        const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
        const socket = new WebSocket(`${proto}//${location.host}/${lang}/boards/ws/notify`);
        ws = socket;
        socket.onopen = () => {
            retry = 0;
            report();
            clearInterval(pingTimer);
            pingTimer = setInterval(() => { if (ws === socket && seeing()) send('v'); }, PING_MS);
        };
        socket.onmessage = (event) => {
            let data;
            try { data = JSON.parse(event.data); } catch (e) { return; }
            onEvent(data);
        };
        socket.onclose = (event) => {
            if (ws !== socket) return;
            ws = null;
            clearInterval(pingTimer);
            if (document.hidden || event.code === 1008) return; // 画面に戻ったときにつなぎ直す／ログアウト
            // デプロイの再起動などで一斉に切れたときに、全員が同時につなぎ直さないよう時刻をずらす
            const base = Math.min(30000, 1000 * 2 ** retry);
            retry += 1;
            const delay = base + Math.random() * (retry === 1 ? 8000 : base);
            retryTimer = setTimeout(() => { if (!ws && !document.hidden) connect(); }, delay);
        };
    }
    function disconnect() {
        clearTimeout(retryTimer);
        clearInterval(pingTimer);
        const old = ws;
        ws = null;
        if (old && old.readyState <= 1) old.close();
    }

    document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
            hiddenAt = Date.now();
            send('h'); // ゲームのアプリなどに切り替えたら、すぐにプッシュで届くように
            clearTimeout(closeTimer);
            closeTimer = setTimeout(() => { if (document.hidden) disconnect(); }, HIDDEN_CLOSE_MS);
            return;
        }
        clearTimeout(closeTimer);
        const away = hiddenAt ? Date.now() - hiddenAt : 0;
        hiddenAt = 0;
        // 長く離れていたとき（iOS では切れていても開いたままに見えることがある）は、つなぎ直す。大会の未読数はつないだときに届く
        if (!ws || ws.readyState > 1 || away > AWAY_CATCHUP_MS) {
            disconnect();
            retry = 0;
            connect();
            if (away > AWAY_CATCHUP_MS && !window.__boardLive) scheduleBadge();
        } else {
            report();
        }
    });
    window.addEventListener('pagehide', disconnect);
    window.addEventListener('pageshow', (e) => {
        if (!e.persisted || document.hidden || ws) return;
        connect();
        if (!window.__boardLive) scheduleBadge();
    });
    // アカウントタブのオプションで画面内の通知を切り替えたとき
    window.addEventListener('bi-toast-setting', report);

    if (!document.hidden) connect();
})();
