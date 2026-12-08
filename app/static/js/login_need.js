// /app/static/js/login_need.js
// 「ログインが必要です」のシート（B-123 段階③。検討メモ docs/plans/account_ui_plan_2026-12-08.md）。未ログインのページで読み込む（base.html）。
// 今までの alert()「この機能を利用するにはログインが必要です。アカウントタブより〜」の代わり。見た目は css/components/login_cta.css。
//
// BINeedLogin.open(key | { icon, title, desc })  シートを出す。key は下の NEED の名前
// <button data-need-login="key">                   押すとシートを出す（ほかの click の処理より先に受け、止める）
// ログイン・アカウントを作成には、今のページを戻り先（next）として付ける（ログインしたら、このページへ戻るだけ）
(function () {
    'use strict';
    if (window.BINeedLogin) return;
    const ja = !(document.documentElement.lang || '').startsWith('en');
    const T = (a, b) => (ja ? a : b);
    const lang = ja ? 'ja' : 'en';

    // 文はモックの「導線の文言の一覧」で決めたもの（4.2・4.3）
    const COND = T('あなたのメインアカウントの情報で条件が判定されます。', 'Conditions are checked with your main account.');
    const NEED = {
        search: { icon: 'lock', t: T('ログインすると、検索オプションを利用できます', 'Log in to use search options') },
        reward: { icon: 'lock', t: T('ログインするとこの報酬を受け取れます', 'Log in to receive this reward') },
        stats: { icon: 'chart', t: T('ログインすると、メインアカウントのデータを表示できます', "Log in to show your main account's data"), d: T('分布の中での自分の位置を確認できます。', 'See where you stand in the distribution.') },
        random: { icon: 'lock', t: T('ログインすると、メインアカウントのキャラで絞り込めます', "Log in to filter by your main account's brawlers") },
        power11: { icon: 'lock', t: T('ログインすると、パワー11のキャラのみを絞り込んで表示できます', 'Log in to show only your Power 11 brawlers') },
        profileTicket: { icon: 'lock', t: T('ログインすると、広告スキップチケットで生成できます', 'Log in to generate with ad skip tickets') },
        notify: { icon: 'bell', t: T('ログインすると通知を利用できます', 'Log in to use notifications') },
        later: { icon: 'users', t: T('ログインすると、「後から募集」を利用できます', 'Log in to use Later Recruitment') },
        generalPost: { icon: 'pen', t: T('ログインすると、なんでも掲示板に投稿できます', 'Log in to post on the General Board'), d: T('スパムを防ぐため、投稿にはログインが必要です。', 'Logging in is required to prevent spam.') },
        joinTeam: { icon: 'users', t: T('ログインすると、条件付きの募集に参加できます', 'Log in to join recruitments with conditions'), d: COND },
        joinFriend: { icon: 'users', t: T('ログインすると、条件付きの募集にフレンド申請できます', 'Log in to send friend requests to recruitments with conditions'), d: COND },
        joinClub: { icon: 'users', t: T('ログインすると、条件付きのクラブ募集に参加できます', 'Log in to join club recruitments with conditions'), d: COND },
        generalLink: { icon: 'lock', t: T('ログインすると、条件付きの投稿のリンクを開けます', 'Log in to open links on posts with conditions'), d: COND },
        teamChat: { icon: 'chat', t: T('ログインすると、この募集のチャットに参加できます', 'Log in to join this recruitment chat') },
        chat: { icon: 'chat', t: T('ログインするとチャットに参加できます', 'Log in to join the chat') },
        like: { icon: 'lock', t: T('ログインするといいねできます', 'Log in to like posts') },
        repost: { icon: 'lock', t: T('ログインするとリポストできます', 'Log in to repost') },
        gift: { icon: 'lock', t: T('ログインすると、トークンを贈る機能を利用できます', 'Log in to send tokens'), d: T('他のユーザーに、感謝の気持ちを込めてトークンを贈ることができます。無料で利用できます。', "Send tokens to other users as a thank-you. It's free.") },
        bookmarkPlayer: { icon: 'bookmark', t: T('ログインすると、このプレイヤーをブックマークできます', 'Log in to bookmark this player'), d: T('最大25人まで。複数端末での共有が可能です。', 'Up to 25 players, shared across your devices.') },
        bookmarkClub: { icon: 'bookmark', t: T('ログインすると、このクラブをブックマークできます', 'Log in to bookmark this club'), d: T('最大25件まで。複数端末での共有が可能です。', 'Up to 25 clubs, shared across your devices.') },
    };
    const PATHS = {
        lock: '<rect x="5.2" y="10.6" width="13.6" height="9.6" rx="2.6"/><path d="M8.4 10.6V8.2a3.6 3.6 0 0 1 7.2 0v2.4"/>',
        chart: '<path d="M4.5 19.5h15"/><path d="M7.5 16v-4M12 16V7.5M16.5 16v-6"/>',
        bell: '<path d="M6.4 16.2V11a5.6 5.6 0 0 1 11.2 0v5.2l1.4 1.8H5z"/><path d="M10.2 20.2a1.9 1.9 0 0 0 3.6 0"/>',
        users: '<circle cx="9" cy="8.6" r="3.2"/><path d="M3.6 18.8c.9-2.8 3-4.3 5.4-4.3s4.5 1.5 5.4 4.3"/><path d="M15.3 5.6a3.1 3.1 0 0 1 0 6M17.2 14.6c1.6.5 2.7 1.9 3.2 4"/>',
        pen: '<path d="M4.5 19.5l1-4.3L15.8 4.9a1.9 1.9 0 0 1 2.7 0l.6.6a1.9 1.9 0 0 1 0 2.7L8.8 18.5z"/><path d="M13.8 6.9l3.3 3.3"/>',
        chat: '<path d="M5 6.6c0-1.2 1-2.1 2.2-2.1h9.6c1.2 0 2.2.9 2.2 2.1v7.1c0 1.2-1 2.1-2.2 2.1H11l-4.1 3.4v-3.4h-.7C6 15.8 5 14.9 5 13.7V6.6z"/>',
        bookmark: '<path d="M7.2 4.4h9.6c.6 0 1 .4 1 1v14.2l-5.8-3.9-5.8 3.9V5.4c0-.6.4-1 1-1z"/>',
        person: '<circle cx="12" cy="8.3" r="3.8"/><path d="M4.8 19.8c1.2-3.5 4-5.3 7.2-5.3s6 1.8 7.2 5.3"/>',
    };
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    // 中央にそろえて何行かになる見出し: 句読点・助詞の後ろで折り返す（CSS の keep-all と組み合わせる。日本語だけ。「この」の後ろと「のみ」の途中は避ける）
    const wb = (t) => (ja ? esc(t).replace(/、/g, '、<wbr>').replace(/(この)|(を|に|の(?!み)|が|は)(?=[^、<]{4,})/g, (m, kono) => (kono ? kono : `${m}<wbr>`)) : esc(t));

    let ov = null;
    function build() {
        ov = document.createElement('div');
        ov.className = 'need-sheet';
        ov.setAttribute('data-back-closable', '');
        ov.innerHTML = `<div class="need-sheet__panel" role="dialog" aria-modal="true" aria-labelledby="need-sheet-title">
            <header class="need-sheet__head"><button type="button" class="need-sheet__close" data-back-close aria-label="${T('閉じる', 'Close')}"></button><h2 class="need-sheet__htitle">${T('ログインが必要です', 'Log in required')}</h2><span aria-hidden="true"></span></header>
            <div class="need-sheet__body">
                <section class="need-sheet__card"><span class="need-sheet__icon"></span><p class="need-sheet__title" id="need-sheet-title"></p><p class="need-sheet__text" hidden></p></section>
                <div class="need-sheet__actions"><a class="lc-btn lc-btn--primary lc-btn--block" data-need-to="login">${T('ログイン', 'Log in')}</a><a class="lc-btn lc-btn--secondary lc-btn--block" data-need-to="register">${T('アカウントを作成', 'Create an account')}</a></div>
                <p class="need-sheet__note">${T('メールアドレスなしですぐに作成できます。', 'No email needed. It only takes a minute.')}</p>
            </div>
        </div>`;
        document.body.appendChild(ov);
        ov.addEventListener('click', (e) => {
            if (e.target === ov || e.target.closest('.need-sheet__close')) close();
        });
        if (window.BrawlInsightsModalBack && window.BrawlInsightsModalBack.register) window.BrawlInsightsModalBack.register(ov);
        // 下へ引いて閉じる（B-119 の sheet.js があるページだけ）
        if (window.BISheet && window.BISheet.bindDrag) {
            window.BISheet.bindDrag(ov, { content: '.need-sheet__panel', head: '.need-sheet__head', body: '.need-sheet__body', close: '.need-sheet__close' });
        }
    }
    function open(spec) {
        const n = typeof spec === 'string' ? NEED[spec] : spec;
        if (!n) return;
        if (!ov) build();
        ov.querySelector('.need-sheet__icon').innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${PATHS[n.icon] || PATHS.lock}</svg>`;
        ov.querySelector('.need-sheet__title').innerHTML = wb(n.t || n.title || '');
        const text = ov.querySelector('.need-sheet__text');
        text.textContent = n.d || n.desc || '';
        text.hidden = !(n.d || n.desc);
        const next = encodeURIComponent(location.pathname + location.search);
        ov.querySelector('[data-need-to="login"]').href = `/${lang}/login?next=${next}`;
        ov.querySelector('[data-need-to="register"]').href = `/${lang}/register?next=${next}`;
        void ov.offsetWidth; // 作った直後でも下から出す
        ov.classList.add('active');
        document.body.classList.add('modal-open');
    }
    function close() {
        if (!ov || !ov.classList.contains('active')) return;
        ov.classList.remove('active');
        if (!document.querySelector('[data-back-closable].active')) document.body.classList.remove('modal-open');
    }
    // 押すとシート: ページの処理（onclick・Alpine）より先に受ける
    document.addEventListener('click', (e) => {
        const el = e.target.closest && e.target.closest('[data-need-login]');
        if (!el) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        open(el.getAttribute('data-need-login'));
    }, true);
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });

    window.BINeedLogin = { open, close, texts: NEED };
})();
