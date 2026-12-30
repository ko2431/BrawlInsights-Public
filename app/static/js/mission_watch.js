// /app/static/js/mission_watch.js
// デイリーミッションの達成の判定（docs/plans/mission_plan_2026-12-26.md 10.2）。
// 今日の未達成のミッションに当たるページでだけ、base.html が読み込む。設定は #bi-mission-watch（services/mission_service.py の watch_config）。
// - view     中身が出てから、合計2秒表示したら達成（別のタブ・アプリに移っている間は数えない）
// - operate  [data-mission-area] の中で、本人が値・スイッチ・メニュー・タブを変えたら達成（自動の読み込みでの変化は数えない）
// - result   各画面が結果を出したときに bi-mission-result イベントで知らせる（detail: { key, jobId }）
// - server   投稿・いいねなどサーバーが判定するもの。応答のヘッダー X-BI-Mission（受け取れるミッションの数）で分かる
// 達成したら小さなお知らせを出し、window の bi-mission-done イベント（detail: { claimable }）でバッジに知らせる
(function () {
    'use strict';
    const holder = document.getElementById('bi-mission-watch');
    if (!holder) return;
    let config;
    try { config = JSON.parse(holder.textContent); } catch (e) { return; }
    const url = holder.dataset.url;
    const ja = !(document.documentElement.lang || '').startsWith('en');
    const VIEW_MS = 2000;
    const TICK_MS = 250;
    const GESTURE_MS = 3000; // 値の変化が、本人の操作によるものとみなす時間
    const pages = config.pages || [];
    const state = {}; // key → 'sending' | 'done'
    const originalFetch = window.fetch;

    function notify(claimable) {
        window.biNotice(ja ? 'ミッション達成\nアカウントタブで10トークンを受け取れます' : 'Mission complete\nClaim 10 tokens in the Account tab', 'ok');
        window.dispatchEvent(new CustomEvent('bi-mission-done', { detail: { claimable } }));
    }

    // 操作の直後に全画面広告が出る画面（応募など）では、広告が閉じてから出す
    function notifyAfterAd(claimable) {
        setTimeout(() => {
            if (window.biIsFullscreenAdActive && window.biIsFullscreenAdActive()) notifyAfterAd(claimable);
            else notify(claimable);
        }, 100);
    }

    async function complete(key, jobId) {
        if (state[key]) return;
        state[key] = 'sending';
        try {
            const res = await originalFetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                keepalive: true, // 送っている間にページを移っても、最後まで届ける
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ key, job_id: jobId || null }),
            });
            if (!res.ok) throw new Error('HTTP ' + res.status);
            state[key] = 'done';
            const data = await res.json();
            if (data.done) notify(data.claimable);
        } catch (e) {
            delete state[key]; // 通信の失敗は、次の操作・表示でもう一度送る
            throw e;
        }
    }

    // ---------------------------------------------------------------- サーバーの判定
    if (config.server) {
        window.fetch = async function (...args) {
            const res = await originalFetch.apply(this, args);
            const claimable = res.headers.get('X-BI-Mission');
            if (claimable !== null) notifyAfterAd(Number(claimable));
            return res;
        };
    }

    // ---------------------------------------------------------------- 2秒の表示
    // 中身を後から読み込むページ（プレイヤー・ランキングなど）は、読み込みが終わってから数える
    function contentReady() {
        if (document.readyState === 'loading') return false;
        return [...document.querySelectorAll('[x-data*="ragmentLoader("]')].every((root) => {
            const data = window.Alpine && window.Alpine.$data ? window.Alpine.$data(root) : null;
            return data && !data.isLoading && !data.isSwitching && !data.hasError;
        });
    }
    function tabOpen(tab) {
        if (!tab) return true;
        return !!document.querySelector(`[data-shell-sub-tab="${tab}"][aria-current="page"], [data-mission-tab="${tab}"][aria-current="page"]`);
    }
    const views = pages.filter((p) => p.judge === 'view');
    if (views.length) {
        const shown = {};
        let failures = 0;
        const timer = setInterval(() => {
            const rest = views.filter((p) => !state[p.key]);
            if (!views.some((p) => state[p.key] !== 'done') || failures >= 3) { clearInterval(timer); return; }
            if (document.visibilityState !== 'visible' || !rest.length || !contentReady()) return;
            rest.forEach((p) => {
                if (!tabOpen(p.tab)) return;
                shown[p.key] = (shown[p.key] || 0) + TICK_MS;
                if (shown[p.key] >= VIEW_MS) complete(p.key).catch(() => { failures += 1; shown[p.key] = 0; });
            });
        }, TICK_MS);
    }

    // ---------------------------------------------------------------- 操作
    const operate = pages.find((p) => p.judge === 'operate');
    if (operate) {
        let lastGesture = 0;
        const gesture = (e) => { if (e.isTrusted) lastGesture = Date.now(); };
        ['pointerdown', 'keydown', 'touchstart'].forEach((type) => document.addEventListener(type, gesture, { capture: true, passive: true }));
        const inArea = (target) => target instanceof Element && target.closest('[data-mission-area]')
            && !target.closest('.help-tip, [x-data*="showManualBackButton"]');
        const hit = () => complete(operate.key).catch(() => {});
        // 値の変化。画面の側のコードが起こす change（独自のメニューなど）も、直前に本人の操作があれば数える
        ['input', 'change'].forEach((type) => document.addEventListener(type, (e) => {
            if (inArea(e.target) && (e.isTrusted || Date.now() - lastGesture < GESTURE_MS)) hit();
        }, true));
        document.addEventListener('click', (e) => {
            if (e.isTrusted && inArea(e.target) && e.target.closest('button, [role="tab"], [role="switch"]')) hit();
        }, true);
    }

    // ---------------------------------------------------------------- 結果
    window.addEventListener('bi-mission-result', (e) => {
        const { key, jobId } = e.detail || {};
        if (pages.some((p) => p.key === key)) complete(key, jobId).catch(() => {});
    });
})();
