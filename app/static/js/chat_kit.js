// /app/static/js/chat_kit.js
// チャットまわりの共通の部品（B-119 段階2）。掲示板のチャット・大会のチャットとお知らせ・大会のアイコンのメニュー・通知で使う。
// 見た目は css/components/chat_kit.css。
// - BIChatKit.formatTime: メッセージの時刻（見ている人の端末の時刻。今日「5:19」、昨日「昨日 5:19」、今年「12/5 5:19」、去年以前「2025/12/5 5:19」）
// - BIChatKit.prepareMenu / popMenu / isRetap: すりガラスのメニュー（行の左に線のアイコン、見えている行の間だけに細い線、
//   押した所から広がる、同じものをもう一度押したら閉じる）
// - BIChatKit.newPill: 「N件の新着メッセージ」（掲示板の新着のボタンと同じ形）と「ここから新着メッセージ」の線。
//   上へスクロールしている間に届いた、自分以外のメッセージを数え、下の端が見えたら既読として減らす
(function () {
    'use strict';
    if (window.BIChatKit) return;

    // ---------------------------------------------------------------- 時刻
    // サーバーの「2026-12-07 05:19:00Z」（Safari は間の空白を読めない）と ISO の両方を受け取る
    function parseTime(value) {
        if (!value) return null;
        const d = new Date(String(value).trim().replace(' ', 'T'));
        return Number.isNaN(d.getTime()) ? null : d;
    }
    function formatTime(value, lang) {
        const d = value instanceof Date ? value : parseTime(value);
        if (!d) return '';
        const time = `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`;
        const now = new Date();
        const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
        const diff = Math.round((day(now) - day(d)) / 86400000);
        if (diff === 0) return time;
        if (diff === 1) return `${lang === 'ja' ? '昨日' : 'Yesterday'} ${time}`;
        const md = `${d.getMonth() + 1}/${d.getDate()}`;
        return d.getFullYear() === now.getFullYear() ? `${md} ${time}` : `${d.getFullYear()}/${md} ${time}`;
    }
    // 投稿がどれくらい前か（掲示板のカードの「n分前」と同じ書き方。general_board.js の formatPostAgoText）
    function agoText(value, lang) {
        const d = value instanceof Date ? value : parseTime(value);
        if (!d) return '';
        const seconds = Math.floor((Date.now() - d.getTime()) / 1000);
        const days = Math.floor(seconds / 86400);
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.floor(seconds / 60);
        if (lang === 'ja') {
            if (days >= 10) return `${days}日前`;
            if (days) return `${days}日 ${hours - days * 24}時間前`;
            if (hours >= 10) return `${hours}時間前`;
            if (hours) return `${hours}時間 ${minutes - hours * 60}分前`;
            if (minutes) return `${minutes}分前`;
            return 'たった今';
        }
        if (days >= 10) return `${days}d ago`;
        if (days) return `${days}d ${hours - days * 24}h ago`;
        if (hours >= 10) return `${hours}h ago`;
        if (hours) return `${hours}h ${minutes - hours * 60}m ago`;
        if (minutes) return `${minutes}m ago`;
        return 'Just Now';
    }
    // サーバーが書いた時刻（<time data-chat-time="...">）を、端末の時刻で書き直す
    function localizeTimes(root, lang) {
        (root || document).querySelectorAll('time[data-chat-time]').forEach((el) => {
            const text = formatTime(el.dataset.chatTime, lang);
            if (text && el.textContent !== text) el.textContent = text;
        });
    }

    // ---------------------------------------------------------------- メニュー
    const ICONS = {
        reply: '<path d="M9 7L4 12l5 5"/><path d="M4 12h10a6 6 0 0 1 6 6v1"/>',
        copy: '<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
        trash: '<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/><path d="M9 7V4h6v3"/>',
        flag: '<path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/>',
        block: '<circle cx="12" cy="12" r="8.5"/><path d="M6 6l12 12"/>',
        ok: '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>',
        x: '<circle cx="12" cy="12" r="8.5"/><path d="M9 9l6 6M15 9l-6 6"/>',
        at: '<circle cx="12" cy="12" r="3.5"/><path d="M15.5 12v1.5a2.5 2.5 0 0 0 5 0V12a8.5 8.5 0 1 0-3.4 6.8"/>',
        gift: '<rect x="4" y="10" width="16" height="10" rx="1.5"/><path d="M3 7h18v3H3zM12 7v13"/><path d="M12 7c-1.5-3-5-3.5-5-1.5S10 7 12 7c2 0 5 .5 5-1.5S13.5 4 12 7z"/>',
        person: '<circle cx="12" cy="8" r="3.8"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>',
        shield: '<path d="M12 3l7.5 3v6c0 4.5-3.2 7.8-7.5 9-4.3-1.2-7.5-4.5-7.5-9V6z"/>',
        warn: '<path d="M10.3 5.2a2 2 0 0 1 3.4 0l7.2 12.6a2 2 0 0 1-1.7 3H4.8a2 2 0 0 1-1.7-3z"/><path d="M12 10v3.5M12 17h.01"/>',
        up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
        down: '<path d="M12 5v14M6 13l6 6 6-6"/>',
        bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
        // 通知オフ: ベルに斜線（斜線と交わる所はベルの線を切って重ならないようにする）
        bellOff: '<path d="M6.6 8.4A6 6 0 0 0 6 11v5l-1.5 2h11.7"/><path d="M8.2 6.4A6 6 0 0 1 18 11v5l.6.8"/><path d="M10 20.5a2 2 0 0 0 4 0"/><path d="M4 4l16 16"/>',
        repost: '<path d="M17 3l3 3-3 3"/><path d="M4 11V9a3 3 0 0 1 3-3h13"/><path d="M7 21l-3-3 3-3"/><path d="M20 13v2a3 3 0 0 1-3 3H4"/>',
        link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
        share: '<path d="M12 15V4M7.5 8.5L12 4l4.5 4.5"/><path d="M5 12v6.5A1.5 1.5 0 0 0 6.5 20h11a1.5 1.5 0 0 0 1.5-1.5V12"/>',
        info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8h.01"/>',
    };
    const ROW = '.chat-menu__action-btn, .tn-chat-menu__action';
    const ITEM = `${ROW}, .chat-menu__separator, .tn-chat-menu__sep, .tn-chat-menu__info, .chat-menu__emojis, .tn-chat-menu__emojis`;
    const shown = (el) => el.getClientRects().length > 0;

    function iconHtml(name) {
        return `<span class="bi-menu-icon" aria-hidden="true"><svg viewBox="0 0 24 24">${ICONS[name] || ICONS.info}</svg></span>`;
    }
    // 開く前（表示して位置を測る前）に呼ぶ。行の左にアイコン（data-icon）を入れ、文字を1つの span にまとめる
    // （名前の <b> が別の flex の項目になって、名前の前で改行されないように）。線は見えている行の間だけに引く
    function prepareMenu(menu) {
        if (!menu) return;
        // 広がる動きの途中（縮んだ大きさ）で位置を測らないように、先に外す
        menu.classList.remove('is-pop');
        menu.querySelectorAll(ROW).forEach((row) => {
            if (!row.querySelector(':scope > .bi-menu-label')) {
                const label = document.createElement('span');
                label.className = 'bi-menu-label';
                [...row.childNodes].forEach((n) => {
                    if (!(n.nodeType === 1 && n.classList.contains('bi-menu-icon'))) label.appendChild(n);
                });
                row.appendChild(label);
            }
            const name = row.dataset.icon;
            const icon = row.querySelector(':scope > .bi-menu-icon');
            if (name && (!icon || icon.dataset.name !== name)) {
                if (icon) icon.remove();
                row.insertAdjacentHTML('afterbegin', iconHtml(name));
                row.firstElementChild.dataset.name = name;
            }
        });
        let prevRow = false;
        menu.querySelectorAll(ITEM).forEach((el) => {
            if (!shown(el)) return;
            const isRow = el.matches(ROW);
            if (isRow) el.classList.toggle('has-line', prevRow);
            prevRow = isRow || el.matches('.tn-chat-menu__info');
        });
    }
    // 位置を決めて見せたあとに呼ぶ。押したものの側から広がる（animate=false は、開いたまま中身を差し替えたとき）。
    // 押したものは毎回覚えておく（isRetap）
    const triggers = new WeakMap();
    function popMenu(menu, trigger, animate = true) {
        if (!menu) return;
        triggers.set(menu, trigger || null);
        if (!animate) return;
        menu.classList.remove('is-pop');
        if (trigger && trigger.getBoundingClientRect) {
            const t = trigger.getBoundingClientRect();
            const r = menu.getBoundingClientRect();
            const x = t.left + t.width / 2 > r.left + r.width / 2 ? 'right' : 'left';
            const y = t.top + t.height / 2 > r.top + r.height / 2 ? 'bottom' : 'top';
            menu.style.transformOrigin = `${y} ${x}`;
        }
        void menu.offsetWidth;
        menu.classList.add('is-pop');
    }
    // 開いているメニューを、開いたときと同じもの（同じアイコン・メッセージ・名前）でもう一度押したか（押したら閉じる）
    function isRetap(menu, trigger, isOpen) {
        return Boolean(isOpen && trigger && triggers.get(menu) === trigger);
    }

    // ---------------------------------------------------------------- 新着メッセージ
    // opts: lang, list（スクロールする箱）, foot（ボタンを置く箱。position: relative）, find(id) → 要素,
    //       placeLine(el, line)（線を入れる。既定は要素の直前）, openLatest()（読み込んでいない新着を押したとき）, onChange(件数)
    const ARROW = '<svg viewBox="0 0 12 12"><path d="M6 2v7.5M2.5 6.5L6 10l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    function newPill(opts) {
        const ja = opts.lang === 'ja';
        let unread = []; // { id, face }（古い順）
        let line = null;
        let lineTimer = null;
        const pill = document.createElement('button');
        pill.type = 'button';
        pill.className = 'chat-newpill';
        pill.innerHTML = `<span class="chat-newpill__arrow" aria-hidden="true">${ARROW}</span>`
            + '<span class="chat-newpill__faces" aria-hidden="true"></span>'
            + '<span><span class="chat-newpill__count"></span><span class="chat-newpill__text"></span></span>';
        const countEl = pill.querySelector('.chat-newpill__count');
        const textEl = pill.querySelector('.chat-newpill__text');
        const facesEl = pill.querySelector('.chat-newpill__faces');
        opts.foot.appendChild(pill);

        const list = () => opts.list;
        const elOf = (u) => opts.find(u.id);
        function setCount(n) {
            if (window.BIReactions && window.BIReactions.setCount) window.BIReactions.setCount(countEl, n);
            else countEl.textContent = String(n);
        }
        function render() {
            const n = unread.length;
            if (n) {
                setCount(n);
                textEl.textContent = ja ? '件の新着メッセージ' : (n === 1 ? ' new message' : ' new messages');
                pill.setAttribute('aria-label', ja ? `${n}件の新着メッセージ` : `${n} new message${n === 1 ? '' : 's'}`);
            }
            pill.classList.toggle('is-on', n > 0);
            if (opts.onChange) opts.onChange(n);
            // 顔は、まだ読んでいないメッセージを送った人（新しい人が左、3人まで）
            const want = [];
            for (let i = unread.length - 1; i >= 0 && want.length < 3; i--) {
                const src = unread[i].face;
                if (src && !want.includes(src)) want.push(src);
            }
            const have = [...facesEl.children].map((face) => face.dataset.src);
            if (n && want.join('|') !== have.join('|')) {
                facesEl.textContent = '';
                want.forEach((src) => {
                    // 丸く切る箱（縁の色の輪）の中で、画像を拡大する（プレイヤーアイコンの外側の黒い縁を隠す）
                    const face = document.createElement('span');
                    face.className = 'chat-newpill__face';
                    face.dataset.src = src;
                    const img = document.createElement('img');
                    img.src = src;
                    img.alt = '';
                    face.appendChild(img);
                    if (!have.includes(src)) face.classList.add('is-new');
                    facesEl.appendChild(face);
                });
            }
            placeLine();
            // 読み終えたら、線は少しして消す
            if (!n && line && !lineTimer) {
                const l = line;
                lineTimer = setTimeout(() => {
                    lineTimer = null;
                    if (line === l) line = null;
                    l.classList.add('is-gone');
                    setTimeout(() => l.remove(), 600);
                }, 1800);
            }
        }
        // まだ読んでいない最初のメッセージの上に「ここから新着メッセージ」（読み込んでいなければ、読み込んだときに入れる）
        function placeLine() {
            if (!unread.length || (line && line.isConnected)) return;
            const el = elOf(unread[0]);
            if (!el) return;
            clearTimeout(lineTimer);
            lineTimer = null;
            line = document.createElement('div');
            line.className = 'chat-newline';
            line.setAttribute('role', 'separator');
            line.textContent = ja ? 'ここから新着メッセージ' : 'New messages';
            if (opts.placeLine) opts.placeLine(el, line);
            else el.parentNode.insertBefore(line, el);
        }
        // 下の端が見えたメッセージを既読にする（読み込んでいないものはそのまま）
        function check() {
            if (!unread.length) return;
            const bottom = list().getBoundingClientRect().bottom + 1;
            const before = unread.length;
            unread = unread.filter((u) => {
                const el = elOf(u);
                return !el || el.getBoundingClientRect().bottom > bottom;
            });
            if (unread.length !== before) render();
            else placeLine();
        }
        function add(id, face) {
            if (id == null || unread.some((u) => u.id === id)) return;
            unread.push({ id, face: face || '' });
            render();
        }
        function clear() {
            if (!unread.length) return;
            unread = [];
            render();
        }
        // 押すと、まだ読んでいない最初のメッセージが上に来るところまで（全部が1画面に入れば一番下）。読み込んでいなければ最新を開き直す
        pill.addEventListener('click', () => {
            const first = unread[0] && elOf(unread[0]);
            if (!first) {
                clear();
                if (opts.openLatest) opts.openLatest();
                return;
            }
            const l = list();
            const anchor = line && line.isConnected ? line : first;
            const top = anchor.getBoundingClientRect().top - l.getBoundingClientRect().top + l.scrollTop - 8;
            l.scrollTo({ top: Math.min(top, l.scrollHeight - l.clientHeight), behavior: 'smooth' });
        });
        list().addEventListener('scroll', check, { passive: true });
        return { add, check, clear, get count() { return unread.length; } };
    }

    window.BIChatKit = { formatTime, agoText, localizeTimes, parseTime, icons: ICONS, iconHtml, prepareMenu, popMenu, isRetap, newPill };
})();
