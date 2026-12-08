// /app/static/js/board_repost.js
// なんでも掲示板の投稿のリポスト（掲示板のカード・チャットのメニューで共通）。window.BIRepost として使う。
// 押せるかどうかの最終判定はサーバー（app/services/board_repost_service.py）。ここでは表示時の状態から、
// グレーアウトと押したときの理由のアラートを出す。時刻で変わる判定は押したときにも確かめ直す。
(function () {
    'use strict';
    if (window.BIRepost) return;

    function parseUtc(str) {
        if (!str) return null;
        const date = new Date(str.includes('T') ? str : str.replace(' ', 'T'));
        return Number.isNaN(date.getTime()) ? null : date;
    }

    // カード・メニュー項目の data-repost-* から状態を読む
    function readState(el) {
        const d = el.dataset;
        return {
            postId: d.postId,
            cost: parseInt(d.repostCost || '0', 10),
            tokens: parseInt(d.repostTokens || '0', 10),
            prohibited: d.repostProhibited === '1',
            postAvailableAt: d.repostPostAt || null,
            userAvailableAt: d.repostUserAt || null,
        };
    }

    function writeState(el, state) {
        el.dataset.repostTokens = String(state.tokens);
        el.dataset.repostPostAt = state.postAvailableAt || '';
        el.dataset.repostUserAt = state.userAvailableAt || '';
    }

    // 今リポストできない理由（できるなら null）。待ち時間は投稿単位・ユーザー単位の遅いほう
    function evaluate(state) {
        if (state.prohibited) return { code: 'prohibit_posting' };
        const now = Date.now();
        const postAt = parseUtc(state.postAvailableAt)?.getTime() || 0;
        const userAt = parseUtc(state.userAvailableAt)?.getTime() || 0;
        if (postAt > now || userAt > now) {
            return postAt >= userAt
                ? { code: 'cooldown', waitSeconds: (postAt - now) / 1000 }
                : { code: 'user_interval', waitSeconds: (userAt - now) / 1000 };
        }
        if (state.tokens < state.cost) return { code: 'insufficient_tokens' };
        return null;
    }

    function formatWait(seconds, lang) {
        const total = Math.max(1, Math.ceil(seconds / 60));
        const hours = Math.floor(total / 60);
        const minutes = total % 60;
        if (lang === 'ja') {
            if (hours && minutes) return `${hours}時間${minutes}分`;
            return hours ? `${hours}時間` : `${minutes}分`;
        }
        const parts = [];
        if (hours) parts.push(`${hours} hour${hours !== 1 ? 's' : ''}`);
        if (minutes) parts.push(`${minutes} minute${minutes !== 1 ? 's' : ''}`);
        return parts.join(' ');
    }

    function blockedMessage(blocked, state, lang) {
        const wait = formatWait(blocked.waitSeconds || 0, lang);
        const ja = lang === 'ja';
        switch (blocked.code) {
            case 'prohibit_posting':
                return ja ? '投稿が制限されているためリポストできません' : "You can't repost because posting is restricted";
            case 'cooldown':
                return ja ? `この投稿はあと${wait}でリポストできます` : `You can repost this post in ${wait}`;
            case 'user_interval':
                return ja
                    ? `リポストは30分に1回までです\nあと${wait}でリポストできます`
                    : `You can repost once every 30 minutes\nYou can repost again in ${wait}`;
            default:
                return ja
                    ? `トークンが不足しているためリポストできません\n（必要: ${state.cost}・所持: ${state.tokens}）`
                    : `Not enough tokens to repost\n(Needed: ${state.cost}, you have: ${state.tokens})`;
        }
    }

    // グレーアウトの切り替え（押せないときも押下で理由を出すため disabled にはしない）
    function applyState(el, mutedClass) {
        const blocked = evaluate(readState(el));
        el.classList.toggle(mutedClass, Boolean(blocked));
        el.setAttribute('aria-disabled', blocked ? 'true' : 'false');
    }

    // 確認 → リポスト → 結果の小さなお知らせ。成功したらサーバーの応答（新しい状態を含む）を返す
    async function run(el, lang) {
        if (el.dataset.processing === '1') return null;
        const state = readState(el);
        const blocked = evaluate(state);
        if (blocked) {
            window.biNotice(blockedMessage(blocked, state, lang), 'info');
            return null;
        }
        const after = state.tokens - state.cost;
        const message = lang === 'ja'
            ? `${state.cost}トークン消費して、この投稿をリポストしますか？\n投稿が「最新」のタイムラインに掲載されます。\n（トークン数: ${state.tokens} → ${after}）`
            : `Spend ${state.cost} tokens to repost this post?\nIt will be shown at the top of the "Latest" timeline.\n(Tokens: ${state.tokens} → ${after})`;
        if (!confirm(message)) return null;

        el.dataset.processing = '1';
        try {
            const response = await fetch(`/${lang}/boards/posts/${state.postId}/repost`, { method: 'POST' });
            const data = await response.json().catch(() => ({}));
            if (!response.ok || !data.success) {
                if (response.status === 401) {
                    if (window.BINeedLogin) window.BINeedLogin.open('repost'); else location.href = `/${lang}/login?next=${encodeURIComponent(location.pathname + location.search)}`;
                } else {
                    window.biNotice.fail(lang === 'ja' ? 'リポストできませんでした' : "Couldn't repost", data.detail);
                }
                return null;
            }
            writeState(el, {
                tokens: data.tokens,
                postAvailableAt: data.post_available_at,
                userAvailableAt: data.user_available_at,
            });
            window.biNotice(data.message || (lang === 'ja' ? '投稿をリポストしました' : 'Post reposted'));
            return data;
        } catch {
            window.biNotice.net();
            return null;
        } finally {
            el.dataset.processing = '0';
        }
    }

    window.BIRepost = { applyState, run, writeState, parseUtc };
})();
