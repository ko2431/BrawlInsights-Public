// /app/static/js/pages/missions.js
// アカウントタブのデイリーミッション（components/daily_missions.html。docs/plans/mission_plan_2026-12-26.md 7章）。
// - 連続ログインの丸の線を描き、今日をスマホは左から2番目、ほかは3番目に置く
// - 「受け取る」・記録の復活（POST して、その場で書き換える）
// - 期間限定の「トークンを使って獲得」の受け取り・残り時間。同じページで消費したときは、箱を取り直して累計を更新する
// - 戻るで前の画面がそのまま出たとき・しばらく離れて戻ったときは、箱を取り直す
// 所持数は bi-tokens-updated、バッジは bi-mission-count のイベントで知らせる（account_settings.html・base.html が受ける）
(function () {
    'use strict';
    const root = document.querySelector('[data-daily-missions]');
    if (!root) return;
    const ja = !(document.documentElement.lang || '').startsWith('en');
    const T = (a, b) => (ja ? a : b);
    const SEEN_KEY = 'bi_mission_seen';
    const REFRESH_AFTER_MS = 30000;
    const CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.6l4.6 4.6L19 7.4"/></svg>';
    const box = () => root.querySelector('#daily-missions');
    let busy = false;

    // 今見えている受け取れるものを覚える。次に来たとき、増えていれば「トークンとチケット」を開く
    function remember() {
        try { localStorage.setItem(SEEN_KEY, (box() && box().dataset.marks) || ''); } catch (e) { /* 覚えられなければ、次も開くだけ */ }
    }
    const setCount = (claimable) => window.dispatchEvent(new CustomEvent('bi-mission-count', { detail: { claimable } }));
    let isOwnUpdate = false; // 自分で知らせた所持数の変化では、箱を取り直さない
    function setTokens(tokens) {
        isOwnUpdate = true;
        window.dispatchEvent(new CustomEvent('bi-tokens-updated', { detail: { tokens } }));
        isOwnUpdate = false;
    }

    // ---------------------------------------------------------------- 連続ログインの線
    function drawStreak() {
        const streak = root.querySelector('[data-streak]');
        if (!streak) return;
        const line = JSON.parse(streak.dataset.line);
        const track = streak.querySelector('.ms-track');
        let html = '';
        for (let day = line.first; day <= line.last; day++) {
            const bonus = line.bonus[day];
            const done = day <= line.today;
            const cls = (done ? ' is-done' : '') + (bonus ? ' is-goal' : '') + (bonus >= 100 ? ' is-w3' : '') + (day === line.today ? ' is-today' : '');
            html += `<div class="ms-day${cls}"${day === line.today ? ' aria-current="date"' : ''}><span>${done ? CHECK : '+' + (bonus || line.base)}</span>${day}</div>`;
        }
        track.innerHTML = html;
        const [left, right] = ['-1', '1'].map((dir) => streak.querySelector(`[data-streak-move="${dir}"]`));
        const edge = () => {
            const max = track.scrollWidth - track.clientWidth;
            track.classList.toggle('is-left', track.scrollLeft > 4);
            track.classList.toggle('is-end', track.scrollLeft >= max - 4);
            left.hidden = track.scrollLeft <= 4;
            right.hidden = track.scrollLeft >= max - 4;
        };
        track.addEventListener('scroll', edge, { passive: true });
        const place = () => {
            if (!track.clientWidth) return false; // サブタブ・見出しが閉じている間は幅がない
            const before = window.matchMedia('(max-width: 539px)').matches ? 1 : 2;
            const today = track.children[line.today - line.first];
            const width = today.offsetWidth;
            track.scrollLeft = Math.max(0, (line.today - line.first - before) * width);
            edge();
            return true;
        };
        if (!place()) {
            const watcher = new ResizeObserver(() => { if (place()) watcher.disconnect(); });
            watcher.observe(track);
        }
    }
    function moveStreak(direction) {
        const track = root.querySelector('.ms-track');
        const width = track.children[0].offsetWidth;
        const smooth = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
        track.scrollBy({ left: direction * width * Math.max(3, Math.floor(track.clientWidth / width) - 3), behavior: smooth });
    }

    // ---------------------------------------------------------------- 通信
    async function post(url, body) {
        const res = await fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body || {}),
        });
        const data = await res.json().catch(() => ({}));
        return { ok: res.ok && data.success, status: res.status, data };
    }
    function fail(result) {
        const text = typeof result.data.message === 'string' ? result.data.message : '';
        if (result.status >= 400 && result.status < 500 && text) window.biNotice(text, 'info');
        else window.biNotice.err();
    }
    async function refresh() {
        try {
            const res = await fetch(root.dataset.url, { credentials: 'same-origin' });
            if (!res.ok || res.redirected) return;
            root.innerHTML = await res.text();
            start();
            // 広告の残り回数は、押したときの判定（account_settings.html の tokenAdRemaining）も表示とそろえる
            window.dispatchEvent(new CustomEvent('bi-token-ad-left', { detail: { left: Number(box().dataset.adLeft) || 0 } }));
        } catch (e) { /* 取り直せなければ、今の表示のまま */ }
    }

    async function claim(button) {
        if (busy) return;
        busy = true;
        button.disabled = true;
        const spend = 'spendClaim' in button.dataset; // 「トークンを使って獲得」の段階
        const { date, slot, event, step } = button.dataset;
        try {
            const result = spend ? await post(root.dataset.spendClaimUrl, { event_id: Number(event), step: Number(step) })
                : await post(root.dataset.claimUrl, { date, slot: Number(slot) });
            if (result.ok) {
                button.closest('[data-mission-row], .ms-step').classList.add('is-claimed', 'is-pop');
                const done = document.createElement('span');
                done.className = spend ? 'ms-step__st is-ok' : 'ms-row__ok';
                done.innerHTML = CHECK;
                done.append(T('受取済み', 'Claimed'));
                button.replaceWith(done);
                const mark = spend ? `spend${event}:${step}` : `${date}:${slot}`;
                box().dataset.marks = box().dataset.marks.split(',').filter((x) => x !== mark).join(',');
                setTokens(result.data.tokens);
                setCount(result.data.claimable);
                remember();
            } else {
                fail(result);
                if (result.status >= 400 && result.status < 500 && result.data.result !== 'limit') await refresh(); // 取り消し・受け取り済みなど
            }
        } catch (e) {
            window.biNotice.net();
        }
        button.disabled = false;
        busy = false;
    }
    async function restore(button) {
        if (busy) return;
        busy = true;
        button.disabled = true;
        try {
            const result = await post(root.dataset.restoreUrl);
            if (result.ok) {
                setTokens(result.data.tokens);
                window.biNotice(T(`連続ログインの記録が復活しました\n${result.data.days}日連続`, `Streak restored\n${result.data.days} days`), 'ok');
                await refresh();
            } else {
                fail(result);
                if (result.data.result === 'none') await refresh();
            }
        } catch (e) {
            window.biNotice.net();
        }
        button.disabled = false;
        busy = false;
    }
    function showLostStep(step) {
        root.querySelectorAll('[data-lost-step]').forEach((el) => { el.hidden = el.dataset.lostStep !== step; });
    }

    root.addEventListener('click', (e) => {
        const on = (selector) => e.target.closest(selector);
        let el;
        if ((el = on('[data-mission-claim], [data-spend-claim]'))) claim(el);
        else if ((el = on('[data-streak-move]'))) moveStreak(Number(el.dataset.streakMove));
        else if (on('[data-lost-open]')) showLostStep('confirm');
        else if (on('[data-lost-close]')) showLostStep('ask');
        else if ((el = on('[data-lost-ok]'))) restore(el);
    });

    // ---------------------------------------------------------------- 「トークンを使って獲得」の残り時間（表記は player_tracking.js とそろえる）
    // サーバーが渡した残りの秒数から数える（端末の時計がずれていても、終わる前に取り直しを繰り返さないように）
    let spendEndsAt = 0;
    function startSpendTimer() {
        const el = root.querySelector('[data-spend-left]');
        spendEndsAt = el ? Date.now() + Number(el.dataset.spendLeft) * 1000 : 0;
        showSpendLeft();
    }
    function showSpendLeft() {
        const el = root.querySelector('[data-spend-left]');
        if (!el || !spendEndsAt) return;
        const total = Math.ceil((spendEndsAt - Date.now()) / 60000);
        if (total <= 0) {
            if (document.visibilityState !== 'visible') return; // 見ていない画面では取り直さない（戻ったときに確かめる）
            spendEndsAt = 0; // 取り直しは1回だけ。まだ開催中なら、新しい残り時間から数え直す
            refresh();
            return;
        }
        const d = Math.floor(total / 1440), h = Math.floor((total % 1440) / 60), m = total % 60;
        el.textContent = d > 0 ? T(`あと${d}日${h}時間`, `${d}d ${h}h left`)
            : h > 0 ? T(`あと${h}時間${m}分`, `${h}h ${m}m left`) : T(`あと${m}分`, `${m}m left`);
    }
    setInterval(showSpendLeft, 30000);

    // ---------------------------------------------------------------- 取り直し
    let spendTimer = 0;
    window.addEventListener('bi-tokens-updated', () => { // 同じページでの応募・ミニゲームの参加など
        if (isOwnUpdate || !root.querySelector('[data-spend]')) return;
        clearTimeout(spendTimer);
        spendTimer = setTimeout(() => { if (!busy) refresh(); }, 600);
    });
    let hiddenAt = 0;
    window.addEventListener('pageshow', (e) => { if (e.persisted) refresh(); });
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'hidden') hiddenAt = Date.now();
        else if (hiddenAt && Date.now() - hiddenAt > REFRESH_AFTER_MS && !busy) refresh();
    });
    window.addEventListener('bi-mission-done', () => refresh()); // このページで達成したとき（開催中のプレゼント企画を見る）

    // 前にアカウントタブを見た後で新しく達成したものがあれば、「トークンとチケット」を開く。
    // Alpine が最初のサブタブを決める前（このファイルの読み込み時）に、最後に開いたサブタブとして入れておく。
    // URL で行き先が決まっているときは、account_settings.html がそちらを優先する。再読み込みでは切り替えない
    function openTokensTabIfNew() {
        const nav = performance.getEntriesByType('navigation')[0];
        if (nav && nav.type === 'reload') return;
        try {
            const seen = (localStorage.getItem(SEEN_KEY) || '').split(',');
            const marks = (box().dataset.marks || '').split(',').filter(Boolean);
            if (marks.some((mark) => !seen.includes(mark))) sessionStorage.setItem('bi_account_subtab', 'tokens');
        } catch (e) { /* 覚えられない端末では、いつものサブタブを開く */ }
    }

    function start() {
        drawStreak();
        startSpendTimer();
        setCount(Number(box().dataset.claimable) || 0);
        remember();
    }
    openTokensTabIfNew();
    start();
})();
