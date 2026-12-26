/**
 * アプリ版の「戻る」ボタン（.back-button）と、ナビゲーションバー（＜ ＞。base.html）の動き。
 *
 * 戻るボタン: 直前のページが同じタブなら history.back()、別のタブなら親のページ（data-back-fallback か、タブの最初のページ）へ。
 * 直前のページのタブは、ページを離れるとき（pagehide）に記録し、次のページが自分の履歴（history.state.biBack）に写して持つ。
 * 履歴に持つので、あとで戻る・進むで来たときも、そのページの「直前のページ」のタブが分かる。
 * 記録がないとき（このファイルを入れる前の履歴・アプリの起動直後など）は、リファラーの URL からタブを推測する。
 *
 * ナビゲーションバー: 履歴の中の位置（history.state.biNav.i）と、進める先の最後（sessionStorage）で、押せるかを決める。
 *
 * 戻り先の名前のある戻るボタン（a[data-back-link]。components/back_link.html）: 直前のページが戻り先と同じページ（パスが同じ）なら、
 * 開き直さずに history.back() で戻る（スクロールの位置・開いていたタブなどが残る）。それ以外はリンクのとおりに開く。
 *
 * <head> で読む（ページのスクリプトより先に pushState・replaceState を包むため）。document.body は関数の中でだけ見る。
 */
(function () {
    'use strict';

    const LAST_KEY = 'bi-back-last';    // 離れたページ { url, tab, i, t }
    const MAX_KEY = 'bi-nav-max';       // 進める先の最後の位置
    const LAST_TTL_MS = 60 * 1000;      // これより前に離れた記録は、直前のページとみなさない
    const VALID_TABS = new Set(['home', 'stats', 'tools', 'board', 'account']);

    // リファラーの推測用（記録がないとき）。パスの2つ目 → タブ。ログインまわりの画面のタブ（auth.py の _TAB_BY_PATH_SEGMENT）も同じ表
    const TAB_PATH_SEGMENT = {
        stats: 'stats',
        tools: 'tools',
        tournaments: 'tools',
        boards: 'board',
        account: 'account',
        sponsor: 'account',
        admin: 'account',
        player: 'home',
        club: 'home',
        help: 'home',
    };

    // --- 履歴の状態 ---------------------------------------------------------------------------

    function isPlainState(state) {
        return state == null || (typeof state === 'object' && Object.getPrototypeOf(state) === Object.prototype);
    }

    function storageGet(key) {
        try { return JSON.parse(sessionStorage.getItem(key)); } catch (e) { return null; }
    }

    function storageSet(key, value) {
        try { sessionStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* 使えない環境では推測に任せる */ }
    }

    // このページのタブ。タブに属さないページ（規約・ヘルプ・ログインなど）は ''
    function getCurrentTabId() {
        const pageId = (document.body && document.body.dataset.pageId) || '';
        return VALID_TABS.has(pageId) ? pageId : '';
    }

    function getNavigationType() {
        try {
            const entry = performance.getEntriesByType('navigation')[0];
            if (entry && entry.type) return entry.type;
        } catch (e) { /* 古い WebView */ }
        const legacy = performance.navigation && performance.navigation.type;
        return legacy === 1 ? 'reload' : legacy === 2 ? 'back_forward' : 'navigate';
    }

    const nativePush = history.pushState.bind(history);
    const nativeReplace = history.replaceState.bind(history);

    function currentEntry() {
        const state = history.state;
        return {
            back: state && state.biBack ? state.biBack : null,
            nav: state && state.biNav ? state.biNav : null,
        };
    }

    // 新しく開いたページ（リンク・タブバー・location.href）なら、直前のページの記録を自分の履歴に写す
    function recordArrival() {
        const type = getNavigationType();
        if (type !== 'navigate' && type !== 'prerender') return;
        if (!isPlainState(history.state)) return;
        const last = storageGet(LAST_KEY);
        const fresh = last && typeof last.t === 'number' && Date.now() - last.t < LAST_TTL_MS;
        const index = fresh && typeof last.i === 'number' ? last.i + 1 : 0;
        const extra = { biNav: { i: index } };
        if (fresh) extra.biBack = { tab: last.tab || '', url: last.url || '' };
        nativeReplace(Object.assign({}, history.state, extra), '');
        storageSet(MAX_KEY, index);
    }

    // ページの中で履歴を足す（サブタブ・モーダル・htmx など）。直前は同じページなので同じタブ
    history.pushState = function (state, ...rest) {
        if (isPlainState(state)) {
            const nav = currentEntry().nav;
            const index = nav ? nav.i + 1 : null;
            state = Object.assign({}, state, { biBack: { sameDoc: true } });
            if (index !== null) {
                state.biNav = { i: index };
                storageSet(MAX_KEY, index);
            }
        }
        const result = nativePush(state, ...rest);
        window.dispatchEvent(new Event('bi-history-change'));
        return result;
    };

    // 置き換えで記録が消えないように、今の履歴の記録を引き継ぐ
    history.replaceState = function (state, ...rest) {
        if (isPlainState(state)) {
            const { back, nav } = currentEntry();
            if ((back && !(state && state.biBack)) || (nav && !(state && state.biNav))) {
                state = Object.assign({}, state);
                if (back && !state.biBack) state.biBack = back;
                if (nav && !state.biNav) state.biNav = nav;
            }
        }
        return nativeReplace(state, ...rest);
    };

    window.addEventListener('pagehide', () => {
        const nav = currentEntry().nav;
        storageSet(LAST_KEY, {
            url: window.location.href,
            tab: getCurrentTabId(),
            i: nav ? nav.i : null,
            t: Date.now(),
        });
    });

    recordArrival();

    // --- 戻り先 -------------------------------------------------------------------------------

    function isTruthyQueryFlag(value) {
        if (value == null) return false;
        const normalized = String(value).trim().toLowerCase();
        return normalized !== '' && normalized !== 'false' && normalized !== '0';
    }

    function getTabIdFromSearchParams(searchParams) {
        const tab = (searchParams.get('tab') || '').trim().toLowerCase();
        if (VALID_TABS.has(tab)) return tab;
        if (isTruthyQueryFlag(searchParams.get('is_stats_tab'))) return 'stats';
        if (isTruthyQueryFlag(searchParams.get('is_tools_tab'))) return 'tools';
        return '';
    }

    function getLangFromPath(pathname) {
        const parts = pathname.split('/').filter(Boolean);
        return parts[0] || document.documentElement.lang || 'ja';
    }

    function getTabIdFromPath(pathname) {
        const parts = pathname.split('/').filter(Boolean);
        if (parts.length <= 1) return 'home';
        return TAB_PATH_SEGMENT[parts[1]] || 'home';
    }

    function getTabRootUrl(tabId, lang) {
        switch (tabId) {
            case 'stats':
                return `/${lang}/stats`;
            case 'tools':
                return `/${lang}/tools`;
            case 'board': {
                const defaultBoard = localStorage.getItem('bi_default_board') || 'team';
                const board = ['team', 'friend', 'club', 'general', 'theme'].includes(defaultBoard)
                    ? defaultBoard
                    : 'team';
                return `/${lang}/boards/${board}`;
            }
            case 'account':
                return `/${lang}/account`;
            case 'home':
            default:
                return `/${lang}`;
        }
    }

    function resolveFallbackUrl(button) {
        const explicit =
            (button && button.getAttribute('data-back-fallback')) ||
            (button && button.closest('[data-back-fallback]')?.getAttribute('data-back-fallback')) ||
            document.body?.getAttribute('data-back-fallback');
        if (explicit) return explicit;

        const lang = getLangFromPath(window.location.pathname);
        return getTabRootUrl(getCurrentTabId() || 'home', lang);
    }

    // 記録がないときの推測: リファラーが別のタブか
    function isReferrerOtherTab() {
        const referrer = document.referrer;
        if (!referrer) return false;
        let refUrl;
        try {
            refUrl = new URL(referrer);
        } catch {
            return false;
        }
        if (refUrl.origin !== window.location.origin) return false;

        const queryTab = getTabIdFromSearchParams(refUrl.searchParams);
        const referrerTab = queryTab || getTabIdFromPath(refUrl.pathname);
        return referrerTab !== (getCurrentTabId() || 'home');
    }

    // 直前のページへ戻ってよいか（false なら親のページへ）
    function shouldGoBack() {
        const { back, nav } = currentEntry();
        const canGoBack = nav ? nav.i > 0 : window.history.length > 1;
        if (!canGoBack) return false;
        const currentTab = getCurrentTabId();
        if (back) {
            if (back.sameDoc) return true;
            // タブに属さないページは、どこから来ても直前のページへ
            if (!currentTab) return true;
            return back.tab === currentTab;
        }
        if (!currentTab) return true;
        return !isReferrerOtherTab();
    }

    function smartBack(button) {
        if (shouldGoBack()) {
            history.back();
            return;
        }
        window.location.href = resolveFallbackUrl(button || null);
    }

    // ナビゲーションバー用: 戻れるか・進めるか
    function navPosition() {
        const nav = currentEntry().nav;
        if (!nav) return { canBack: window.history.length > 1, canForward: false };
        const max = storageGet(MAX_KEY);
        return { canBack: nav.i > 0, canForward: typeof max === 'number' && nav.i < max };
    }

    // 戻り先の名前のある戻るボタン: 直前のページが戻り先と同じなら履歴で戻る
    function onBackLinkClick(event) {
        const link = event.target.closest('a[data-back-link]');
        if (!link || event.defaultPrevented) return;
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        const { back, nav } = currentEntry();
        if (!back || back.sameDoc || !back.url || !(nav && nav.i > 0)) return;
        let target;
        let previous;
        try {
            target = new URL(link.href, window.location.href);
            previous = new URL(back.url, window.location.href);
        } catch (e) {
            return;
        }
        if (target.origin !== previous.origin || target.pathname !== previous.pathname) return;
        event.preventDefault();
        history.back();
    }

    function onBackButtonClick(event) {
        const button = event.target.closest('.back-button');
        if (!button) return;
        event.preventDefault();
        event.stopPropagation();
        smartBack(button);
    }

    function onBackButtonKeydown(event) {
        if (event.key !== 'Enter' && event.key !== ' ') return;
        const button = event.target.closest('.back-button');
        if (!button) return;
        event.preventDefault();
        smartBack(button);
    }

    document.addEventListener('click', onBackButtonClick, true);
    document.addEventListener('click', onBackLinkClick);
    document.addEventListener('keydown', onBackButtonKeydown, true);

    window.BrawlInsightsSmartBack = {
        go: smartBack,
        shouldGoBack,
        resolveFallbackUrl,
        isReferrerOtherTab,
        navPosition,
    };
})();
