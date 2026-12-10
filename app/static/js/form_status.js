// /app/static/js/form_status.js
// 結果の帯（.form-field-status.server-response）の「処理中」（B-121）。管理画面だけで読み込む（base.html の is_admin_section）。
// 管理画面は「保存中…」「追加中…」を success: false で出すため、そのままだと赤いエラーの帯になる。
// 文が「…」（または「...」）で終わっている間は data-state="wait" を付け、灰色のくるくるにする（見た目は components.css）。
(function () {
    'use strict';
    if (window.BIFormStatus) return;

    const WAIT_RE = /(…|\.\.\.)$/;

    function update(el) {
        const wait = WAIT_RE.test(el.textContent.trim());
        if (wait && el.dataset.state !== 'wait') el.dataset.state = 'wait';
        else if (!wait && el.dataset.state === 'wait') delete el.dataset.state;
    }

    function bind(el) {
        if (el._biFormStatus) return;
        el._biFormStatus = true;
        update(el);
        new MutationObserver(() => update(el)).observe(el, { childList: true, characterData: true, subtree: true });
    }

    function scan(root) {
        (root || document).querySelectorAll('.form-field-status.server-response').forEach(bind);
    }

    window.BIFormStatus = { scan };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => scan());
    else scan();
    // x-if などで後から出てくる帯も拾う
    document.addEventListener('alpine:initialized', () => scan());
})();
