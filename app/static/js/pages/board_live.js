/**
 * 掲示板タブの一覧のリアルタイム更新（B-118 段階2）。board_shell.js の後に読む。検討メモは docs/plans/board_ui_plan_2026-12-06.md の10章。
 *
 * - WebSocket（/{lang}/boards/ws/live?board=…）で、その掲示板のできごとと自分あての通知が「ID と数だけ」届く（2秒ごとにまとめて）。
 * - 新しい投稿は、今の絞り込みのままフラグメント（ids=…）で取り直し、実際に表示されるものだけを数える。
 *   一番上を見ていればそのまま上に足し、下へスクロールしていれば「N件の新しい投稿」のボタンを出す（押すと一番上へ戻ってから足す）。
 * - 新着のボタンは、新しい順に並ぶタブだけ（なんでもの「最新」・チーム／フレンド／クラブ・テーマの「最新」・通知）。
 *   ほかのタブ・検索中は、いいね・コメントの数と削除だけを反映する。
 * - テーマ掲示板と通知は、一覧を取り直して並びが変わったもの（発言のあった掲示板・新しい通知）を数える。
 * - ほかの掲示板の画面では、通知が届いたら通知のアイコンのバッジを取り直す。
 *   画面内の通知（js/notify_live.js）につないでいるページでは、自分あての通知はそちらから bi-board-noti イベントで届く（2本で受け取らない）。
 * - 画面が隠れたら切り、戻ったら差分（新しい投稿・通知）を取り直す。切れたときは、つなぎ直す時刻をずらす（デプロイの再起動で一斉に切れるため）。
 */
(function () {
    'use strict';

    const S = window.BoardShell;
    const page = document.querySelector('.board-page__container[data-board]');
    if (!S || !page || !('WebSocket' in window)) return;

    const board = page.dataset.board;
    const lang = page.dataset.lang || 'ja';
    // 画面内の通知につないでいれば、自分あての通知はそちらから届く（js/notify_live.js はこの印を見てバッジを任せる）
    const viaNotify = Boolean(document.getElementById('bi-notify'));
    // 通知の画面は一覧のできごとがなく、自分あての通知だけを受け取る。画面内の通知につないでいれば、一覧の WebSocket は張らない
    const needSocket = !(board === 'notifications' && viaNotify);
    window.__boardLive = true;
    const POST_BOARDS = new Set(['team', 'friend', 'club', 'general']);
    const isPostBoard = POST_BOARDS.has(board);
    const HIDDEN_CLOSE_MS = 15000;  // 画面が隠れてから切るまで（タブをすぐ戻したときにつなぎ直さない）
    const AWAY_CATCHUP_MS = 5000;   // これより長く隠れていたら、つなぎ直して差分を取る
    const PEEK_MIN_GAP_MS = 5000;   // テーマ・通知の一覧の取り直しの間隔
    const BADGE_MIN_GAP_MS = 3000;
    const FETCH_JITTER_MS = 1200;   // 同じできごとを受け取った人が同時に取りに来ないよう、少しずらす

    let ws = null;
    let retry = 0;
    let retryTimer = 0;
    let closeTimer = 0;
    let hiddenAt = 0;
    let generation = 0;   // 一覧を読み直したら増える（読み直す前に取りに行った結果は捨てる）
    let pending = [];     // 投稿の掲示板: まだ足していないカード（新しい順）
    let pendingOverflow = false; // 戻ったときの差分が多すぎた（足すときは一覧ごと取り直す）
    let peekCount = 0;    // テーマ・通知: 取り直すと変わるものの数

    const loader = () => S.loader();
    const loaded = () => {
        const l = loader();
        return Boolean(l && !l.isLoading && !l.hasError);
    };
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const jitter = () => sleep(Math.random() * FETCH_JITTER_MS);

    // 新着のボタンを出すタブ（新しい順に並ぶもの）
    function eligible() {
        const l = loader();
        if (!l) return false;
        if (board === 'general') return l.tab === 'latest' && !l.q;
        if (board === 'theme') {
            const search = document.getElementById('themeSearchInput');
            return l.tab === 'latest' && !(search && search.value.trim());
        }
        if (board === 'notifications') return true;
        return !['only_participated_threads', 'only_own_posts'].includes(l.filter);
    }

    // ------------------------------------------------------------ 顔
    // 投稿した人（なんでも・テーマは書いた人、フレンドはプレイヤー、クラブはクラブのバッジ、通知は相手）。チームはカードの data-board-face
    const FACE_SELS = board === 'notifications'
        ? ['.notification-user-icons__image']
        : ['.general-post-card__author-icon', '.post-card__player-icon'];
    function faceOf(el) {
        if (el.dataset.boardFace) return el.dataset.boardFace;
        for (const sel of FACE_SELS) {
            const img = el.querySelector(sel);
            if (img) return img.getAttribute('src');
        }
        return '';
    }

    // ------------------------------------------------------------ 取り直し
    function fragmentUrl(extra) {
        const l = loader();
        const u = new URL(l.buildFragmentUrl(), location.origin);
        u.searchParams.delete('page');
        u.searchParams.delete('before_id');
        Object.entries(extra || {}).forEach(([k, v]) => u.searchParams.set(k, v));
        return u.toString();
    }
    function parseItems(html) {
        const tpl = document.createElement('template');
        tpl.innerHTML = html;
        return [...tpl.content.querySelectorAll(`${S.item}[data-board-item]`)];
    }
    // 投稿の掲示板: ids（届いた投稿）か after_id（表示中のいちばん新しい投稿より新しいもの）でカードを取る
    async function fetchCards(params) {
        const res = await fetch(fragmentUrl(params), { credentials: 'same-origin' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const more = res.headers.get('X-Board-Live-More') === '1';
        return { nodes: parseItems(await res.text()), more };
    }

    // ------------------------------------------------------------ 投稿の掲示板の新着
    // 表示中と同じもの（自分の投稿・リポストのあとに一覧を読み直した）は新着にしない
    function isFresh(node) {
        const shown = S.findItems(S.itemKey(node))[0];
        return !shown || S.stampOf(shown) !== S.stampOf(node);
    }
    // ボタンの数・顔を、ためているカードに合わせる（なくなったら隠す）
    function syncPill() {
        if (pending.length) S.showPill(pending.length, pending.map(faceOf));
        else if (!peekCount) S.hidePill();
    }
    function addPending(nodes) {
        const keys = new Set(nodes.map((n) => S.itemKey(n)));
        pending = nodes.concat(pending.filter((p) => !keys.has(S.itemKey(p))));
        if (S.atTop() && !pendingOverflow) {
            flushPosts();
            return;
        }
        syncPill();
    }
    // ためているカードにも、いいね・コメントの数を入れておく（足すときに今の数で出る）
    function setPendingCount(id, kind, n) {
        const sel = kind === 'like' ? '.post-card__good-button-count' : '.post-card__chat-count';
        pending.forEach((node) => {
            if (S.itemKey(node) !== id) return;
            const c = node.querySelector(sel);
            if (!c) return;
            c.textContent = String(n);
            c.dataset.count = String(n);
        });
    }
    function dropPending(id) {
        const before = pending.length;
        pending = pending.filter((p) => S.itemKey(p) !== id);
        return pending.length !== before;
    }
    async function flushPosts({ scroll = false } = {}) {
        if (!pending.length) return;
        S.hidePill();
        if (scroll) await S.scrollToTop();
        if (pendingOverflow) {
            // 離れていた間の新着が多すぎたときは、一覧ごと取り直す（間が抜けないように）
            pending = [];
            pendingOverflow = false;
            S.refresh({ scroll: false });
            return;
        }
        const l = loader();
        const nodes = pending.filter(isFresh);
        pending = [];
        if (!nodes.length) return;
        // 投稿がまだ1件もない一覧（箱を出している）は、一覧ごと取り直す
        if (!S.insertItems(nodes, { dupKeys: Boolean(l && l.eliminateDuplicates) })) {
            S.refresh({ scroll: false });
            return;
        }
        // ためていた間に時間がたっているので、「n分前」を今に合わせる
        if (l && typeof l.updateAgoTexts === 'function') l.updateAgoTexts(nodes[0].parentElement);
    }
    // 表示中の最後のカードが消えたら、一覧ごと取り直して「投稿はまだありません」などの箱を出す
    let emptyTimer = 0;
    function refreshIfEmpty() {
        if (!isPostBoard) return;
        clearTimeout(emptyTimer);
        emptyTimer = setTimeout(() => {
            if (loaded() && !S.firstItemKey() && !pending.length) S.refresh({ scroll: false });
        }, 700);
    }
    let newQueue = new Map(); // 投稿 ID → リポストか
    let newBusy = false;
    async function onNewPosts(list) {
        if (!isPostBoard) return;
        list.forEach(({ id, rp }) => {
            // 表示中の投稿は、リポスト（上へ移る）のときだけ取り直す
            if (!rp && S.findItems(id).length) return;
            newQueue.set(id, Boolean(rp) || newQueue.get(id) || false);
        });
        if (newBusy) return;
        newBusy = true;
        try {
            while (newQueue.size) {
                if (!loaded() || !eligible()) { newQueue.clear(); break; }
                const ids = [...newQueue.keys()].slice(0, 20);
                ids.forEach((id) => newQueue.delete(id));
                const gen = generation;
                await jitter();
                let result;
                try {
                    result = await fetchCards({ ids: ids.join(',') });
                } catch (e) {
                    break; // 取れなかったときは次の更新で追いつく
                }
                if (gen !== generation || !eligible()) continue;
                const nodes = result.nodes.filter(isFresh);
                if (nodes.length) addPending(nodes);
            }
        } finally {
            newBusy = false;
        }
    }
    // チーム募集の終了・再開: 表示中のカードだけを取り直して入れ替える（絞り込みで出なくなったら消す）
    async function onUpdated(ids) {
        if (!isPostBoard) return;
        // まだ足していないカードは、新着として取り直す（終了・再開のあとの形で足す。絞り込みで出なくなれば数えない）
        const queued = ids.filter((id) => dropPending(id));
        if (queued.length) {
            syncPill();
            onNewPosts(queued.map((id) => ({ id })));
        }
        const shown = ids.filter((id) => S.findItems(id).length);
        if (!shown.length || !loaded()) return;
        const gen = generation;
        await jitter();
        let result;
        try {
            result = await fetchCards({ ids: shown.join(',') });
        } catch (e) {
            return;
        }
        if (gen !== generation) return;
        const got = new Map(result.nodes.map((n) => [S.itemKey(n), n]));
        let removed = false;
        shown.forEach((id) => {
            const node = got.get(String(id));
            if (node) S.replaceItem(node);
            else removed = S.removeItem(id) || removed;
        });
        if (removed) refreshIfEmpty();
    }
    // 戻ったとき: 表示中のいちばん新しい投稿より新しいもの
    async function catchUpPosts() {
        if (!loaded() || !eligible()) return;
        const top = S.firstItemKey();
        if (!top) {
            // 投稿がない一覧（箱を出している）は、一覧ごと取り直す
            if (S.atTop()) S.refresh({ scroll: false });
            return;
        }
        if (!/^\d+$/.test(top)) return;
        const topEl = S.findItems(top)[0];
        const gen = generation;
        // ためていたカードは、離れていた間に消えた・変わったかもしれないので取り直す
        const held = pending.map((p) => S.itemKey(p));
        let result;
        let heldResult = null;
        try {
            const params = { after_id: top };
            // 出したときの並びの時刻（いちばん上の投稿がその後リポストされても、間の新着を取りこぼさない）
            const at = topEl ? S.stampOf(topEl) : '';
            if (at) params.after_at = at;
            [result, heldResult] = await Promise.all([
                fetchCards(params),
                held.length ? fetchCards({ ids: held.join(',') }) : Promise.resolve(null),
            ]);
        } catch (e) {
            return;
        }
        if (gen !== generation) return;
        if (heldResult) {
            const keep = new Map(heldResult.nodes.map((n) => [S.itemKey(n), n]));
            pending = pending.filter((p) => keep.has(S.itemKey(p))).map((p) => keep.get(S.itemKey(p)));
        }
        const nodes = result.nodes.filter(isFresh);
        if (result.more) pendingOverflow = true;
        if (nodes.length) addPending(nodes);
        else syncPill();
    }

    // ------------------------------------------------------------ テーマ掲示板・通知（一覧を取り直して比べる）
    let peekTimer = 0;
    let lastPeek = 0;
    let peekBusy = false;
    function schedulePeek() {
        if (board !== 'theme' && board !== 'notifications') return;
        clearTimeout(peekTimer);
        const wait = Math.max(0, PEEK_MIN_GAP_MS - (Date.now() - lastPeek)) + Math.random() * FETCH_JITTER_MS;
        peekTimer = setTimeout(peek, wait);
    }
    async function peek() {
        if (peekBusy) { schedulePeek(); return; }
        if (!loaded() || !eligible() || document.hidden) return;
        lastPeek = Date.now();
        // 一番上を見ていれば、そのまま取り直す（並びが変わったものに青い縁）
        if (S.atTop()) {
            peekCount = 0;
            S.hidePill();
            S.refresh({ scroll: false });
            return;
        }
        peekBusy = true;
        const gen = generation;
        try {
            // 通知は、数えるだけのときは既読にしない（押して取り直したときに既読になる）
            const res = await fetch(fragmentUrl(board === 'notifications' ? { peek: '1' } : {}), { credentials: 'same-origin' });
            if (!res.ok || gen !== generation) return;
            const items = parseItems(await res.text());
            if (gen !== generation) return;
            const changed = items.filter((el) => {
                const shown = S.findItems(S.itemKey(el))[0];
                return !shown || S.stampOf(shown) !== S.stampOf(el);
            });
            peekCount = changed.length;
            if (peekCount) S.showPill(peekCount, changed.map(faceOf));
            else S.hidePill();
        } catch (e) {
            // 次のできごとで取り直す
        } finally {
            peekBusy = false;
        }
    }
    async function flushPeek({ scroll = false } = {}) {
        if (!peekCount) return;
        peekCount = 0;
        S.hidePill();
        if (scroll) await S.scrollToTop();
        S.refresh({ scroll: false });
    }

    // ------------------------------------------------------------ 通知のバッジ（ほかの掲示板の画面）
    let lastBadge = 0;
    let badgeTimer = 0;
    function scheduleBadge() {
        if (board === 'notifications') return;
        clearTimeout(badgeTimer);
        const wait = Math.max(0, BADGE_MIN_GAP_MS - (Date.now() - lastBadge));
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
        badge.classList.remove('board-bump');
        void badge.offsetWidth;
        badge.classList.add('board-bump');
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

    // ------------------------------------------------------------ できごと
    function onBatch(items) {
        const news = [];
        const updated = [];
        let themeMsg = false;
        let noti = false;
        let pendingChanged = false;
        let removed = false;
        items.forEach((ev) => {
            if (!ev || typeof ev !== 'object') return;
            const id = ev.id != null ? String(ev.id) : '';
            switch (ev.e) {
                case 'new': news.push({ id, rp: ev.rp }); break;
                case 'del':
                    newQueue.delete(id);
                    if (dropPending(id)) pendingChanged = true;
                    if (isPostBoard && S.removeItem(id)) removed = true;
                    break;
                case 'upd': updated.push(id); break;
                case 'cnt':
                    S.setItemCount(id, ev.k, ev.n);
                    setPendingCount(id, ev.k, ev.n);
                    break;
                case 'msg': themeMsg = true; break;
                case 'noti': noti = true; break;
                default: break;
            }
        });
        // ためていた投稿が消されたときだけ、ボタンを合わせる（0件になったら隠す）
        if (pendingChanged) syncPill();
        if (removed) refreshIfEmpty();
        if (news.length) onNewPosts(news);
        if (updated.length) onUpdated(updated);
        if (themeMsg && board === 'theme') schedulePeek();
        if (noti) {
            if (board === 'notifications') schedulePeek();
            else scheduleBadge();
        }
    }

    // ------------------------------------------------------------ つなぐ・切る
    function connect() {
        clearTimeout(retryTimer);
        if (!needSocket) return;
        const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
        const socket = new WebSocket(`${proto}//${location.host}/${lang}/boards/ws/live?board=${encodeURIComponent(board)}${viaNotify ? '&noti=0' : ''}`);
        ws = socket;
        socket.onopen = () => { retry = 0; };
        socket.onmessage = (event) => {
            let data;
            try { data = JSON.parse(event.data); } catch (e) { return; }
            if (data && data.type === 'batch' && Array.isArray(data.items)) onBatch(data.items);
        };
        socket.onclose = (event) => {
            if (ws !== socket) return;
            ws = null;
            if (document.hidden || event.code === 1008) return; // 画面に戻ったときにつなぎ直す
            // デプロイの再起動などで一斉に切れたときに、全員が同時につなぎ直さないよう時刻をずらす
            const base = Math.min(30000, 1000 * 2 ** retry);
            retry += 1;
            const delay = base + Math.random() * (retry === 1 ? 8000 : base);
            retryTimer = setTimeout(() => { if (!ws && !document.hidden) connect(); }, delay);
        };
    }
    function disconnect() {
        clearTimeout(retryTimer);
        const old = ws;
        ws = null;
        if (old && old.readyState <= 1) old.close();
    }
    function catchUp() {
        if (isPostBoard) catchUpPosts();
        else if (board === 'theme' || board === 'notifications') schedulePeek();
        if (board !== 'notifications') scheduleBadge();
    }

    document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
            hiddenAt = Date.now();
            clearTimeout(closeTimer);
            closeTimer = setTimeout(() => { if (document.hidden) disconnect(); }, HIDDEN_CLOSE_MS);
            return;
        }
        clearTimeout(closeTimer);
        const away = hiddenAt ? Date.now() - hiddenAt : 0;
        hiddenAt = 0;
        // 長く離れていたとき（アプリから戻ったときなど。iOS は切れていても開いたままに見えることがある）は、つなぎ直して差分を取る
        if (away > AWAY_CATCHUP_MS) {
            disconnect();
            retry = 0;
            connect();
            catchUp();
        } else if (!ws || ws.readyState > 1) {
            connect();
        }
    });
    window.addEventListener('pagehide', disconnect);
    // 画面内の通知（js/notify_live.js）から届いた自分あての通知
    window.addEventListener('bi-board-noti', () => {
        if (board === 'notifications') schedulePeek();
        else scheduleBadge();
    });
    window.addEventListener('pageshow', (e) => {
        if (e.persisted && !document.hidden) {
            connect();
            catchUp();
        }
    });

    // ------------------------------------------------------------ 一覧の画面とのつなぎ
    S.hooks.onBeforeLoad = () => {
        generation += 1;
    };
    S.hooks.onRender = () => {
        // 読み直した一覧には、ためていた新着も入っている
        generation += 1;
        pending = [];
        pendingOverflow = false;
        peekCount = 0;
        newQueue.clear();
        S.hidePill();
    };
    S.hooks.onTop = () => {
        if (pending.length && S.atTop()) flushPosts();
        else if (peekCount && S.atTop()) flushPeek();
    };
    S.hooks.onPill = () => {
        if (pending.length) flushPosts({ scroll: true });
        else if (peekCount) flushPeek({ scroll: true });
        else S.hidePill();
    };

    if (!document.hidden) connect();
})();
