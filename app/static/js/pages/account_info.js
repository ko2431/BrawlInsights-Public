// /app/static/js/pages/account_info.js
// アカウントタブの「変更」・プレイヤーアカウントの登録／メインの変更・ログアウト・削除のシート（B-123 段階②）。
// マークアップは templates/components/account_sheets.html、判定・アイコン認証のカードは js/form_kit.js（window.BIForm）。
// - [data-acct-open="username|password|questions|logout|delete"] のボタンで開く
// - プレイヤーアカウントは account_settings.html の playerAccountsManager が bi-acct-player イベントで開く
//   （detail: { asMain, accounts: [{ tag, name }], hasFreeSlot }）
(function () {
    'use strict';
    const root = document.getElementById('acct-sheets');
    if (!root || !window.BIForm || !window.BIForm.checks) return; // 古い form_kit.js（デプロイの直後のキャッシュ）なら何もしない
    const F = window.BIForm;
    const C = F.checks;
    const T = F.T;
    const lang = (location.pathname.split('/')[1] || 'ja') === 'en' ? 'en' : 'ja';
    const U = root.dataset;
    const byId = (id) => document.getElementById(id);
    const toast = (text, tone) => { if (window.BIToast && text) window.BIToast.mini(text, tone || 'ok'); };
    const FLASH_KEY = 'bi_player_accounts_flash'; // 再読み込みのあとに通知（playerAccountsManager の init が出す）
    let username = U.username || '';

    // ---------------------------------------------------------------- 開く・閉じる
    const sheets = {};
    root.querySelectorAll('[data-acct-sheet]').forEach((ov) => { sheets[ov.dataset.acctSheet] = ov; });
    const primaryOf = (ov) => ov.querySelector('[data-acct-primary]');
    const ctrl = {}; // シートごとの { reset(), submit() }

    function open(key, detail) {
        const ov = sheets[key];
        if (!ov || ov.classList.contains('active')) return;
        if (ctrl[key] && ctrl[key].reset) ctrl[key].reset(detail);
        const body = ov.querySelector('.post-modal-body');
        if (body) body.scrollTop = 0;
        ov.classList.add('active');
        document.body.classList.add('modal-open');
        // PC では最初の入力欄へ（スマホはキーボードでシートが押し上がるので、触ってから）
        if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) {
            const first = ov.querySelector('section:not([hidden]) input:not([type="hidden"]):not([readonly]):not([disabled])');
            if (first) setTimeout(() => first.focus({ preventScroll: true }), 300);
        }
    }
    function close(ov) {
        if (!ov.classList.contains('active')) return;
        ov.classList.remove('active');
        if (!document.querySelector('[data-back-closable].active')) document.body.classList.remove('modal-open');
    }
    document.addEventListener('click', (e) => {
        const opener = e.target.closest('[data-acct-open]');
        if (opener) { e.preventDefault(); open(opener.dataset.acctOpen); return; }
        const ov = e.target.closest('[data-acct-sheet]');
        if (!ov) return;
        if (e.target === ov || e.target.closest('[data-acct-close]')) { close(ov); return; }
        const primary = e.target.closest('[data-acct-primary]');
        if (primary && !primary.disabled && ctrl[ov.dataset.acctSheet]) ctrl[ov.dataset.acctSheet].submit();
    });
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        const ov = root.querySelector('[data-acct-sheet].active');
        if (ov) close(ov);
    });
    // Enter で、右上のボタン（次へ・保存）を押す
    root.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' || e.isComposing || e.target.tagName !== 'INPUT') return;
        const ov = e.target.closest('[data-acct-sheet]');
        if (!ov) return;
        e.preventDefault();
        if (ov.dataset.acctSheet === 'player' && !byId('acct-tag-next').disabled) { byId('acct-tag-next').click(); return; }
        const p = primaryOf(ov);
        if (p && !p.disabled) p.click();
    });
    window.addEventListener('bi-acct-player', (e) => open('player', e.detail || {}));

    // 右上のボタンを「処理中」に（文はそのまま、押せなくする）
    function working(btn, on) {
        btn.dataset.working = on ? '1' : '';
        btn.classList.toggle('is-working', !!on);
        if (on) btn.disabled = true;
    }
    const isWorking = (btn) => btn.dataset.working === '1';
    const clear = (input) => { input.value = ''; F.status(C.statusOf(input), { s: 'none' }); };
    function setStep(ov, n) {
        ov.querySelectorAll('[data-acct-step]').forEach((s) => { s.hidden = +s.dataset.acctStep !== n; });
    }
    const NET = T('通信できませんでした。もう一度お試しください', "Couldn't connect. Please try again");

    // ---------------------------------------------------------------- ユーザー名
    (function () {
        const ov = sheets.username;
        if (!ov) return;
        const input = byId('acct-username');
        const btn = primaryOf(ov);
        const check = C.username(input, update, { current: username });
        function update() { if (!isWorking(btn)) btn.disabled = !check.ok(); }
        ctrl.username = {
            reset() { input.value = username; check.setCurrent(username); check.check(); },
            async submit() {
                working(btn, true);
                const { ok, data } = await F.postJson(U.urlUsername, { new_username: input.value });
                working(btn, false);
                if (ok && data.success) {
                    username = data.new_username || input.value.trim();
                    document.querySelectorAll('[data-acct-username]').forEach((el) => { el.textContent = username; });
                    document.querySelectorAll('.acct-hidden-user').forEach((el) => { el.value = username; });
                    close(ov);
                    toast(T('ユーザー名を変更しました', 'Username changed'));
                    return;
                }
                check.fail(data.message || NET);
            },
        };
    })();

    // ---------------------------------------------------------------- 今のパスワードの確認（パスワード・秘密の質問の1つ目）
    function currentStep(ov, input, onVerified) {
        const btn = primaryOf(ov);
        const st = C.statusOf(input);
        input.addEventListener('input', () => {
            F.status(st, { s: 'none' });
            if (!isWorking(btn)) btn.disabled = !input.value;
        });
        return async function verify() {
            working(btn, true);
            const { ok, data } = await F.postJson(U.urlVerify, { current_password: input.value });
            working(btn, false);
            if (ok && data.verified) { onVerified(); return; }
            btn.disabled = !input.value;
            F.status(st, { s: 'err', t: data.message || NET });
        };
    }

    // ---------------------------------------------------------------- パスワード
    (function () {
        const ov = sheets.password;
        if (!ov) return;
        const cur = byId('acct-pw-current');
        const pw = byId('acct-pw-new');
        const pw2 = byId('acct-pw-new2');
        const btn = primaryOf(ov);
        let step = 1;
        const verify = currentStep(ov, cur, () => { step = 2; setStep(ov, 2); btn.textContent = T('保存', 'Save'); update(); });
        function update() {
            if (step !== 2) return;
            const a = C.vPass(pw.value);
            const b = C.vConf(pw.value, pw2.value);
            F.status(C.statusOf(pw), a);
            F.status(C.statusOf(pw2), b);
            if (!isWorking(btn)) btn.disabled = !(C.isOk(a) && C.isOk(b));
        }
        [pw, pw2].forEach((el) => el.addEventListener('input', update));
        ctrl.password = {
            reset() {
                step = 1;
                setStep(ov, 1);
                [cur, pw, pw2].forEach(clear);
                btn.textContent = T('次へ', 'Next');
                btn.disabled = true;
            },
            async submit() {
                if (step === 1) { verify(); return; }
                working(btn, true);
                const body = new FormData();
                body.append('current_password', cur.value);
                body.append('new_password', pw.value);
                body.append('new_password_confirm', pw2.value);
                let res = null;
                let data = {};
                try {
                    res = await fetch(U.urlPassword, { method: 'POST', body, credentials: 'same-origin' });
                    data = await res.json();
                } catch (e) { /* 下で */ }
                working(btn, false);
                if (res && res.ok && data.success) {
                    // セッションは消えている。ユーザー名を入れたログインへ（そこで「パスワードを変更しました」の通知）
                    location.href = data.login_url || `/${lang}/login`;
                    return;
                }
                if (data.reverify_current) {
                    ctrl.password.reset();
                    F.status(C.statusOf(cur), { s: 'err', t: data.message || NET });
                    return;
                }
                update();
                F.status(C.statusOf(pw2), { s: 'err', t: data.message || NET });
            },
        };
    })();

    // ---------------------------------------------------------------- 秘密の質問
    (function () {
        const ov = sheets.questions;
        if (!ov) return;
        const cur = byId('acct-sq-current');
        const q = [1, 2].map((n) => ({ sel: byId(`acct-q${n}-q`), ans: byId(`acct-q${n}-a`), st: byId(`acct-q${n}-status`) }));
        const btn = primaryOf(ov);
        let step = 1;
        let allOk = false;
        const verify = currentStep(ov, cur, () => { step = 2; setStep(ov, 2); btn.textContent = T('保存', 'Save'); update(); });
        function update() {
            if (step !== 2) return;
            allOk = true;
            q.forEach((x, i) => {
                const other = q[1 - i].sel;
                [...x.sel.options].forEach((o) => { o.disabled = !!o.value && o.value === other.value; });
                x.sel.parentElement.classList.toggle('is-empty', !x.sel.value);
                const st = C.vQuestion(x.sel, x.ans, other);
                F.status(x.st, st);
                if (!C.isOk(st)) allOk = false;
            });
            if (!isWorking(btn)) btn.disabled = !allOk;
        }
        q.forEach((x) => {
            x.sel.addEventListener('change', update);
            x.ans.addEventListener('input', update);
        });
        ctrl.questions = {
            reset() {
                step = 1;
                setStep(ov, 1);
                clear(cur);
                q.forEach((x) => { x.sel.value = ''; x.ans.value = ''; F.status(x.st, { s: 'none' }); });
                btn.textContent = T('次へ', 'Next');
                btn.disabled = true;
            },
            async submit() {
                if (step === 1) { verify(); return; }
                if (!allOk) return;
                working(btn, true);
                const newQuestions = {};
                q.forEach((x) => { newQuestions[parseInt(x.sel.value, 10)] = x.ans.value; });
                const { ok, data } = await F.postJson(U.urlQuestions, { current_password: cur.value, new_questions: newQuestions });
                working(btn, false);
                if (ok && data.success) {
                    close(ov);
                    toast(T('秘密の質問を変更しました', 'Security questions changed'));
                    return;
                }
                if (data.reverify_current) {
                    ctrl.questions.reset();
                    F.status(C.statusOf(cur), { s: 'err', t: data.message || NET });
                    return;
                }
                update();
                F.status(q[1].st, { s: 'err', t: data.message || NET });
            },
        };
    })();

    // ---------------------------------------------------------------- プレイヤーアカウント（サブの登録・メインの変更）
    (function () {
        const ov = sheets.player;
        if (!ov) return;
        const input = byId('acct-tag');
        const next = byId('acct-tag-next');
        const note = byId('acct-main-note');
        const btn = primaryOf(ov);
        const title = ov.querySelector('.post-modal-title');
        const label = ov.querySelector('label[for="acct-tag"]');
        let ctx = { asMain: false, accounts: [], hasFreeSlot: true };
        let verified = false;

        function known(tag) {
            const i = ctx.accounts.findIndex((a) => a.tag === tag);
            if (i < 0) return null;
            if (i === 0) return T('このプレイヤーは今のメインアカウントです', 'This player is already your main account');
            if (ctx.asMain) return T('サブアカウントに登録済みです。「並び替え」で一番上に移すと、メインアカウントになります', 'Already a sub account. Move it to the top with “Reorder” to make it your main account');
            return T('このプレイヤーは登録済みです', 'This player is already registered');
        }
        const check = C.tag(input, update, { known });
        const verifier = C.tagVerify(byId('acct-verify'), input, (s) => { verified = s === 'ok'; update(); });
        input.addEventListener('input', () => verifier.reset());
        function update() {
            next.disabled = !(check.ok() && verifier.state() === 'off');
            if (!isWorking(btn)) btn.disabled = !verified;
        }
        next.addEventListener('click', async () => {
            if (next.disabled) return;
            F.busy(next);
            const r = await verifier.start();
            F.idle(next);
            if (!r.ok && !r.stale) check.fail(r.message || T('確認を始められませんでした。もう一度お試しください', "Couldn't start. Please try again"));
            if (r.ok) verifier.setWho(check.player());
            update();
        });
        ctrl.player = {
            reset(detail) {
                ctx = Object.assign({ asMain: false, accounts: [], hasFreeSlot: true }, detail || {});
                const main = ctx.asMain;
                title.textContent = main ? T('メインアカウントを変更', 'Change main account') : T('サブアカウントを登録', 'Add a sub account');
                label.textContent = main ? T('新しいメインアカウントのプレイヤータグ', 'Player tag of your new main account') : T('サブアカウントのプレイヤータグ', 'Player tag of the sub account');
                btn.textContent = main ? T('変更', 'Change') : T('登録', 'Add');
                const cur = (ctx.accounts[0] && ctx.accounts[0].name) || '';
                note.hidden = !main;
                note.textContent = !main ? '' : ctx.hasFreeSlot
                    ? T(`今のメインアカウント「${cur}」は、サブアカウントに移動されます。`, `Your current main account, “${cur}”, will move to a sub account.`)
                    : T(`空きスロットがないため、今のメインアカウント「${cur}」の登録は解除されます。`, `There are no empty slots, so your current main account, “${cur}”, will be unregistered.`);
                input.value = '';
                verified = false;
                verifier.reset();
                check.check();
                update();
            },
            async submit() {
                if (!verified) return;
                working(btn, true);
                const { ok, data } = await F.postJson(U.urlPlayer, { player_tag: input.value.trim(), as_main: !!ctx.asMain });
                if (ok && data.success) {
                    try { sessionStorage.setItem(FLASH_KEY, data.message || ''); } catch (e) { /* 出せなくてもよい */ }
                    location.reload();
                    return;
                }
                working(btn, false);
                update();
                F.status(byId('acct-verify-status'), { s: 'err', t: data.message || NET });
            },
        };
    })();

    // ---------------------------------------------------------------- ログアウト
    (function () {
        const ov = sheets.logout;
        if (!ov) return;
        const btn = ov.querySelector('[data-acct-logout]');
        btn.addEventListener('click', async () => {
            F.busy(btn, T('ログアウトしています…', 'Logging out…'));
            // この端末のプッシュ通知の登録を消してから（共有の端末で、前の人の通知が届かないように）
            try { if (window.BIPush) await window.BIPush.beforeLogout(); } catch (e) { /* ログアウトは続ける */ }
            location.href = U.urlLogout;
        });
        ctrl.logout = { reset() { F.idle(btn); btn.disabled = false; } };
        window.addEventListener('pageshow', (e) => { if (e.persisted) ctrl.logout.reset(); });
    })();

    // ---------------------------------------------------------------- アカウントの削除
    (function () {
        const ov = sheets.delete;
        if (!ov) return;
        const pass = byId('acct-del-pass');
        const word = byId('acct-del-word');
        const btn = primaryOf(ov);
        const WORD = T('かくにん', 'CONFIRM');
        function wordState() {
            const w = word.value.trim();
            if (!w || (WORD.startsWith(w) && w !== WORD)) return { s: 'none' };
            if (w === WORD) return { s: 'ok', t: 'OK' };
            return { s: 'err', t: T(`「${WORD}」と入力してください`, `Type “${WORD}”`) };
        }
        function update() {
            const ws = wordState();
            F.status(C.statusOf(word), ws);
            if (!isWorking(btn)) btn.disabled = !(pass.value && C.isOk(ws));
        }
        pass.addEventListener('input', () => { F.status(C.statusOf(pass), { s: 'none' }); update(); });
        word.addEventListener('input', update);
        ctrl.delete = {
            reset() { clear(pass); clear(word); update(); },
            async submit() {
                working(btn, true);
                const { ok, data } = await F.postJson(U.urlDelete, { current_password: pass.value });
                if (ok && data.success) {
                    // この端末のプッシュ通知の購読状態を消してから（共有端末で前の購読が残らないように）
                    try { if (window.BIPush) await window.BIPush.beforeLogout(); } catch (e) { /* 遷移は続ける */ }
                    // セッションは消えている。アカウントタブへ（そこで「アカウントが削除されました」の通知）
                    location.href = `/${lang}/account`;
                    return;
                }
                working(btn, false);
                update();
                F.status(C.statusOf(pass), { s: 'err', t: data.message || NET });
            },
        };
    })();
})();
