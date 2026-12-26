// /app/static/js/streak_bonus.js
// 連続ログインの節目の日の知らせ（docs/plans/mission_plan_2026-12-26.md 4章）。ボーナスを付与したページでだけ、base.html が読み込む。
// 通常の節目は画面内の通知（オフにしている端末では小さなお知らせ）、100日ごとは下からのシート（css/components/streak_sheet.css）
(function () {
    'use strict';
    const holder = document.getElementById('bi-streak-bonus');
    if (!holder) return;
    const { days, reward, next_days: nextDays, next_reward: nextReward, href, fire } = JSON.parse(holder.textContent);
    const ja = !(document.documentElement.lang || '').startsWith('en');
    const T = (a, b) => (ja ? a : b);
    const title = T(`${days}日連続ログイン！`, `${days}-day login streak!`);

    function notice() {
        const shown = window.BIToast && window.BIToast.show({
            title,
            text: T(`${reward}トークンを獲得しました。次は${nextDays}日目に${nextReward}トークン獲得できます。`, `You earned ${reward} tokens. Earn ${nextReward} more on day ${nextDays}.`),
            art: 'ui/win_streak.png', color: '#ff8a3d', href, group: 'login-streak',
        });
        if (!shown) window.biNotice(title + '\n' + T(`${reward}トークンを獲得しました`, `You earned ${reward} tokens`), 'ok');
    }

    function sheet() {
        const veil = document.createElement('div');
        veil.className = 'ms-veil';
        veil.innerHTML = `<div class="ms-cel" role="dialog" aria-modal="true" tabindex="-1"><div class="ms-cel__fire"><img src="${fire}" alt=""></div>
            <p class="ms-cel__days">${T(`<b>${days - 1}</b>日連続ログイン`, `<b>${days - 1}</b>-day login streak`)}</p>
            <span class="ms-cel__amt">${T(`+${reward}トークン`, `+${reward} tokens`)}</span>
            <p class="ms-cel__next">${T(`次のボーナスは${nextDays}日目に+${nextReward}トークン`, `Next bonus: +${nextReward} tokens on day ${nextDays}`)}</p>
            <button type="button" class="ms-cel__ok">OK</button></div>`;
        const before = document.activeElement;
        const panel = veil.querySelector('.ms-cel');
        panel.setAttribute('aria-label', title);
        const openedAt = performance.now();
        const close = () => {
            veil.classList.remove('is-on');
            document.removeEventListener('keydown', onKey);
            setTimeout(() => veil.remove(), 480);
            if (before && before.focus) before.focus({ preventScroll: true });
        };
        function onKey(e) {
            if (e.key === 'Escape') close();
            if (e.key === 'Tab') { e.preventDefault(); veil.querySelector('.ms-cel__ok').focus(); }
        }
        veil.addEventListener('click', (e) => {
            if (performance.now() - openedAt < 600) return; // 出てくる瞬間に、下の画面を押そうとした指で閉じない
            if (e.target === veil || e.target.closest('.ms-cel__ok')) close();
        });
        document.addEventListener('keydown', onKey);
        document.body.appendChild(veil);
        requestAnimationFrame(() => requestAnimationFrame(() => { veil.classList.add('is-on'); panel.focus({ preventScroll: true }); }));
        setTimeout(() => { veil.querySelector('.ms-cel__days b').textContent = days; }, 700);
    }

    // 全画面広告の準備中・表示中は、閉じるまで待つ（広告の下で消えたり、閉じた直後の指で押されたりしないように）
    const show = () => setTimeout(() => {
        if (window.biIsFullscreenAdActive && window.biIsFullscreenAdActive()) show();
        else (days % 100 === 0 ? sheet : notice)();
    }, 600);
    if (document.readyState === 'complete') show();
    else window.addEventListener('load', show, { once: true });
})();
