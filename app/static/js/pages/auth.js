// /app/static/js/pages/auth.js
// ログインまわりの5画面の動き（B-123。検討メモ docs/plans/account_ui_plan_2026-12-08.md）。
// 画面は .auth[data-auth] で分ける: login・register・forgot-username・forgot-password・reset。
// 入力欄の下の判定・アイコン認証のカードは js/form_kit.js（window.BIForm）。
(function () {
    'use strict';
    const root = document.querySelector('.auth[data-auth]');
    if (!root || !window.BIForm) return;
    const F = window.BIForm;
    const T = F.T;
    const lang = (location.pathname.split('/')[1] || 'ja') === 'en' ? 'en' : 'ja';
    const $ = (sel) => root.querySelector(sel);
    const statusOf = (input) => document.getElementById(`${input.id}-status`);
    const debounce = (fn, ms) => {
        let t = 0;
        return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
    };
    const isOk = (st) => !!st && st.s === 'ok';
    const len = (s) => [...s].length; // 絵文字なども1文字と数える

    // ---------------------------------------------------------------- 判定（文はモックで決めたもの）
    function vPass(v) {
        if (!v) return { s: 'idle', t: T('8〜32文字の英数字', '8–32 letters and numbers') };
        if (!/^[a-zA-Z0-9]+$/.test(v)) return { s: 'err', t: T('英数字だけが使えます', 'Use only letters and numbers') };
        if (v.length < 8) return { s: 'idle', t: T(`あと${8 - v.length}文字`, `${8 - v.length} more`) };
        if (v.length > 32) return { s: 'err', t: T('32文字以内で入力してください', 'Use 32 characters or fewer') };
        return { s: 'ok', t: T('使用できます', 'Looks good') };
    }
    function vConf(p, c) {
        if (!c) return { s: 'none' };
        if (p === c) return { s: 'ok', t: T('一致しました', 'Passwords match') };
        if (p.startsWith(c)) return { s: 'none' }; // 入力の途中
        return { s: 'err', t: T('一致していません', "Passwords don't match") };
    }

    // 送信中（ボタンを「処理中」に。戻るで戻ってきたら元に戻す）
    function sending(btn) {
        F.busy(btn, btn.dataset.busy || '');
        window.addEventListener('pageshow', (e) => { if (e.persisted) { F.idle(btn); btn.disabled = false; } }, { once: true });
    }

    // ユーザー名の判定（登録）。空・短い・長いはその場で、あとはサーバー（使えない名前・重複）
    function usernameChecker(input, onChange) {
        const el = statusOf(input);
        let st = { s: 'idle' };
        let seq = 0;
        const set = (next) => { st = next; F.status(el, st); onChange(); };
        const remote = debounce(async (value, my) => {
            const { data, ok } = await F.postJson(`/${lang}/validate/username`, { username: value });
            if (my !== seq) return;
            if (!ok && !data.text) { set({ s: 'err', t: T('確認できませんでした。もう一度お試しください', "Couldn't check. Please try again") }); return; }
            set(data.is_valid ? { s: 'ok', t: data.text || T('使用できます', 'Available') } : { s: 'err', t: data.text || T('このユーザー名は使用できません', "This username can't be used") });
        }, 550);
        function check() {
            const v = input.value.trim();
            const my = ++seq;
            if (!v) return set({ s: 'idle', t: T('2〜32文字。日本語や絵文字も使用できます', '2–32 characters. Emoji are OK too') });
            if (len(v) < 2) return set({ s: 'err', t: T('2文字以上で入力してください', 'Use at least 2 characters') });
            if (len(v) > 32) return set({ s: 'err', t: T('32文字以内で入力してください', 'Use 32 characters or fewer') });
            set({ s: 'wait' });
            remote(v, my);
        }
        input.addEventListener('input', check);
        return { check, ok: () => isOk(st) };
    }

    // プレイヤータグの判定（登録・ユーザー名を忘れた）。サーバーで名前とアイコンを確かめる
    function tagChecker(input, onChange) {
        const el = statusOf(input);
        let st = { s: 'idle' };
        let player = null;
        let seq = 0;
        F.tagInput(input);
        const set = (next) => { st = next; F.status(el, st); onChange(); };
        const remote = debounce(async (value, my) => {
            const { data } = await F.postJson(`/${lang}/validate/player-tag`, { player_tag: value });
            if (my !== seq) return;
            if (data.is_valid) {
                player = { name: data.player_name, tag: data.formatted_tag, icon: data.icon_url };
                if (input.value !== data.formatted_tag) input.value = data.formatted_tag;
                set({ s: 'ok', t: T(`${data.player_name}（${data.formatted_tag}）`, `${data.player_name} (${data.formatted_tag})`) });
            } else {
                player = null;
                set({ s: 'err', t: data.message || T('プレイヤーが見つかりません', 'Player not found') });
            }
        }, 650);
        function check() {
            const v = input.value.trim();
            const my = ++seq;
            player = null;
            if (v.length < 4) return set({ s: 'idle', i: 'tag', t: T('プレイヤータグを入力してください', 'Enter a player tag') });
            set({ s: 'wait' });
            remote(v, my);
        }
        input.addEventListener('input', check);
        return { check, ok: () => isOk(st), player: () => player, fail: (t) => set({ s: 'err', t }) };
    }

    // アイコン認証のカード（登録・ユーザー名を忘れた。どちらもタグを送る）
    function tagVerify(card, input, onChange) {
        return F.verify(card, {
            async request() {
                const { data } = await F.postJson(`/${lang}/account/request-verification`, { player_tag: input.value.trim() });
                return { ok: !!data.success, icon: data.instructed_icon_id, message: data.message };
            },
            async check() {
                const { data } = await F.postJson(`/${lang}/account/check-verification`, { player_tag: input.value.trim() });
                return { verified: !!data.verified, reason: data.error_reason_key, message: data.message };
            },
            onChange,
        });
    }

    // ================================================================ ログイン
    function initLogin() {
        const form = $('#auth-login-form');
        const user = $('#auth-username');
        const pass = $('#auth-password');
        const btn = $('#auth-login-btn');
        // ボタンはいつも押せる（パスワードの自動入力は、触るまで値が JS に見えないことがあるため）。空なら送らずにその欄へ
        form.addEventListener('submit', (e) => {
            if (!user.value.trim()) { e.preventDefault(); user.focus(); return; }
            if (!pass.value) { e.preventDefault(); pass.focus(); return; }
            sending(btn);
        });
        // 「このユーザー名でログイン」・再設定のあと: ユーザー名が入った状態で開き、パスワードの欄へ
        if (user.hasAttribute('data-named') && user.value && !pass.value) pass.focus({ preventScroll: true });
    }

    // ================================================================ パスワードを忘れた（ユーザー名）
    function initForgotPassword() {
        const form = $('#auth-fp-form');
        const user = $('#auth-username');
        const btn = $('#auth-fp-btn');
        form.addEventListener('submit', (e) => {
            if (!user.value.trim()) { e.preventDefault(); user.focus(); return; }
            sending(btn);
        });
    }

    // ================================================================ アカウント作成（3つの手順）
    function initRegister() {
        const form = $('#auth-reg-form');
        const steps = [...root.querySelectorAll('.auth-step')];
        const bar = [...$('#auth-steps').children];
        const back = document.getElementById('auth-back');
        const loginUrl = root.dataset.loginUrl;
        const user = $('#auth-username');
        const pass = $('#auth-password');
        const pass2 = $('#auth-password2');
        const q = [1, 2].map((n) => ({ sel: $(`#auth-q${n}-q`), ans: $(`#auth-q${n}-a`), st: $(`#auth-q${n}-status`) }));
        const tag = $('#auth-tag');
        const tagNext = $('#auth-tag-next');
        const create = $('#auth-create');
        const alertEl = $('#auth-alert');
        let step = 1;
        let qOk = false;
        let verified = false;

        const nameCheck = usernameChecker(user, update);
        const tagCheck = tagChecker(tag, update);
        const verifier = tagVerify($('#auth-verify'), tag, (s) => { verified = s === 'ok'; update(); });
        // タグを書き換えたら、確認はやり直し
        tag.addEventListener('input', () => verifier.reset());

        function passOk() {
            const a = vPass(pass.value);
            const b = vConf(pass.value, pass2.value);
            F.status(statusOf(pass), a);
            F.status(statusOf(pass2), b);
            return isOk(a) && isOk(b);
        }
        // 秘密の質問: もう一方で選んだ質問は選べない。判定は質問ごと
        function checkQuestions() {
            let all = true;
            q.forEach((x, i) => {
                const other = q[1 - i];
                const id = x.sel.value;
                [...x.sel.options].forEach((o) => { o.disabled = !!o.value && o.value === other.sel.value; });
                x.sel.parentElement.classList.toggle('is-empty', !id);
                const a = x.ans.value.trim();
                let st;
                if (!id && !a) st = { s: 'idle', t: T('質問を選んで、答えを入力してください', 'Choose a question and enter your answer') };
                else if (id && id === other.sel.value) st = { s: 'err', t: T('もう1つの質問と同じです', 'Same as the other question') };
                else if (!id) st = { s: 'idle', t: T('質問を選んでください', 'Choose a question') };
                else if (!a) st = { s: 'idle', t: T('答えを入力してください', 'Enter your answer') };
                else st = { s: 'ok', t: 'OK' };
                F.status(x.st, st);
                if (!isOk(st)) all = false;
            });
            qOk = all;
        }
        const ok1 = () => nameCheck.ok() && passOk();
        function update() {
            const s1 = ok1();
            root.querySelector('[data-next="2"]').disabled = !s1;
            root.querySelector('[data-next="3"]').disabled = !qOk;
            tagNext.disabled = !(tagCheck.ok() && verifier.state() === 'off');
            create.disabled = !(s1 && qOk && verified);
        }
        // 最初に戻すべき手順（入力が欠けている手順）
        const firstGap = () => (!ok1() ? 1 : !qOk ? 2 : 3);

        function show(n, how) {
            const prev = step;
            step = n;
            steps.forEach((s) => {
                const on = +s.dataset.step === n;
                s.hidden = !on;
                s.classList.remove('is-fwd', 'is-back');
                if (on && how !== 'none' && prev !== n) {
                    void s.offsetWidth;
                    s.classList.add(n > prev ? 'is-fwd' : 'is-back');
                }
            });
            bar.forEach((li, i) => {
                li.className = i + 1 < n ? 'is-done' : i + 1 === n ? 'is-on' : '';
            });
            // 上の戻るボタン: ①はログインへ、②③は前の手順へ（履歴で戻る）
            if (back) {
                back.querySelector('.back-link__label').textContent = n === 1 ? T('ログイン', 'Log in') : T('戻る', 'Back');
                back.setAttribute('href', n === 1 ? loginUrl : '#');
                if (n === 1) back.setAttribute('data-back-link', ''); else back.removeAttribute('data-back-link');
            }
            if (prev !== n) {
                const top = root.getBoundingClientRect().top + window.scrollY - 70;
                if (window.scrollY > top) window.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
            }
        }
        function go(n) {
            if (n === step) return;
            show(n);
            history.pushState({ authStep: n }, '');
        }
        root.querySelectorAll('[data-next]').forEach((b) => b.addEventListener('click', () => {
            const n = +b.dataset.next;
            if (n > firstGap()) return;
            go(n);
        }));
        if (back) {
            back.addEventListener('click', (e) => {
                if (step === 1) return;
                e.preventDefault();
                history.back();
            });
        }
        window.addEventListener('popstate', (e) => {
            const want = (e.state && e.state.authStep) || 1;
            const n = Math.min(want, firstGap());
            show(n);
            if (n !== want) history.replaceState({ authStep: n }, '');
        });

        user.addEventListener('input', update);
        [pass, pass2].forEach((el) => el.addEventListener('input', update));
        q.forEach((x) => {
            x.sel.addEventListener('change', () => { checkQuestions(); update(); });
            x.ans.addEventListener('input', () => { checkQuestions(); update(); });
        });
        tagNext.addEventListener('click', async () => {
            if (tagNext.disabled) return;
            F.busy(tagNext);
            const r = await verifier.start();
            F.idle(tagNext);
            if (!r.ok && !r.stale) tagCheck.fail(r.message || T('確認を始められませんでした。もう一度お試しください', "Couldn't start. Please try again"));
            if (r.ok) verifier.setWho(tagCheck.player());
            update();
        });
        form.addEventListener('submit', (e) => {
            if (create.disabled || !(ok1() && qOk && verified)) { e.preventDefault(); return; }
            sending(create);
        });
        // Enter で送られないように（手順の途中では次へ進むだけ）
        form.addEventListener('keydown', (e) => {
            if (e.key !== 'Enter' || e.target.tagName !== 'INPUT' || e.isComposing) return;
            e.preventDefault();
            const btn = step < 3 ? root.querySelector(`[data-next="${step + 1}"]`) : (verifier.state() === 'off' ? tagNext : null);
            if (btn && !btn.disabled) btn.click();
        });

        // 最初の判定（エラーで開き直したときは入力が残っている）
        nameCheck.check();
        passOk();
        checkQuestions();
        if (tag.value) {
            tagCheck.check();
            // エラーで開き直したとき: このタグの確認が済んでいれば、確認済みのまま
            if (root.dataset.verifiedTag && root.dataset.verifiedTag === F.normalizeTag(tag.value)) {
                verifier.setVerified({ name: root.dataset.verifiedName, tag: root.dataset.verifiedTag, icon: root.dataset.verifiedIcon });
            }
        } else {
            F.status(statusOf(tag), { s: 'idle', i: 'tag', t: T('プレイヤータグを入力してください', 'Enter a player tag') });
        }
        update();
        history.replaceState(Object.assign({}, history.state, { authStep: 1 }), '');
        show(1, 'none');
        if (alertEl && !alertEl.hidden) alertEl.scrollIntoView({ block: 'center' });
    }

    // ================================================================ ユーザー名を忘れた
    function initForgotUsername() {
        const form = $('#auth-fu-form');
        const tag = $('#auth-tag');
        const next = $('#auth-tag-next');
        const alertEl = $('#auth-alert');
        const result = $('#auth-result');
        const loginUrl = root.dataset.loginUrl;
        const tagCheck = tagChecker(tag, update);
        const verifier = tagVerify($('#auth-verify'), tag, (s) => { update(); if (s === 'ok') lookup(); });
        // タグを書き換えたら、確認と結果はやり直し
        tag.addEventListener('input', () => { verifier.reset(); hideResult(); });

        function update() { next.disabled = !(tagCheck.ok() && verifier.state() === 'off'); }
        function hideResult() { result.hidden = true; F.alert(alertEl, ''); }
        function namedLoginUrl(name) {
            const u = new URL(loginUrl, location.origin);
            u.searchParams.set('username', name);
            return u.pathname + u.search;
        }
        async function lookup() {
            const { data, ok } = await F.postJson(root.dataset.lookupUrl, { player_tag: tag.value.trim() });
            if (!ok || !data.username) {
                F.alert(alertEl, data.message || T('該当するアカウントが見つかりませんでした', 'No matching account was found'));
                return;
            }
            $('#auth-result-name').textContent = data.username;
            $('#auth-result-login').setAttribute('href', namedLoginUrl(data.username));
            result.hidden = false;
            const r = result.getBoundingClientRect();
            if (r.bottom > window.innerHeight - 80) window.scrollTo({ top: window.scrollY + r.bottom - window.innerHeight + 100, behavior: 'smooth' });
        }
        next.addEventListener('click', async () => {
            if (next.disabled) return;
            F.alert(alertEl, '');
            F.busy(next);
            const r = await verifier.start();
            F.idle(next);
            if (!r.ok && !r.stale) tagCheck.fail(r.message || T('確認を始められませんでした。もう一度お試しください', "Couldn't start. Please try again"));
            if (r.ok) verifier.setWho(tagCheck.player());
            update();
        });
        form.addEventListener('submit', (e) => e.preventDefault());
        form.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.isComposing && e.target === tag) { e.preventDefault(); if (!next.disabled) next.click(); }
        });
        if (tag.value) tagCheck.check();
        else F.status(statusOf(tag), { s: 'idle', i: 'tag', t: T('プレイヤータグを入力してください', 'Enter a player tag') });
        update();
    }

    // ================================================================ パスワードの再設定
    function initReset() {
        const form = $('#auth-reset-form');
        const a1 = $('#auth-a1');
        const a2 = $('#auth-a2');
        const ast = statusOf(a2);
        const cell = $('#auth-np-cell');
        const lock = $('#auth-lock');
        const np = $('#auth-np');
        const np2 = $('#auth-np2');
        const btn = $('#auth-reset-btn');
        const bar = [...$('#auth-steps').children];
        const alertEl = $('#auth-alert');
        let qOk = !!root.dataset.questionsVerified;
        let vOk = false;
        let seq = 0;

        const verifier = F.verify($('#auth-verify'), {
            async request() {
                const { data } = await F.postJson(root.dataset.requestUrl);
                return { ok: !!data.success, icon: data.instructed_icon_id, message: data.message };
            },
            async check() {
                const { data } = await F.postJson(root.dataset.checkUrl);
                return { verified: !!data.verified, reason: data.error_reason_key, message: data.message };
            },
            onChange(s) { vOk = s === 'ok'; update(); },
        });
        const who = { name: root.dataset.whoName, tag: root.dataset.whoTag, icon: root.dataset.whoIcon };
        verifier.setWho(who);

        // 2つの答えをまとめて判定する（両方に何か入ってから。どちらが違うかは出さない）
        const remote = debounce(async (my) => {
            const answers = {};
            answers[a1.dataset.qid] = a1.value;
            answers[a2.dataset.qid] = a2.value;
            const { data, status } = await F.postJson(root.dataset.answersUrl, { answers });
            if (my !== seq) return;
            qOk = !!data.verified;
            if (status === 400) {
                F.status(ast, { s: 'err', t: data.message || T('もう一度最初からお試しください', 'Please start over') });
            } else {
                F.status(ast, qOk ? { s: 'ok', t: T('正解', 'Correct') } : { s: 'err', t: T('答えが正しくありません', 'The answers are not correct') });
            }
            update();
        }, 650);
        function checkAnswers() {
            const my = ++seq;
            qOk = false;
            if (!a1.value.trim() || !a2.value.trim()) F.status(ast, { s: 'none' });
            else { F.status(ast, { s: 'wait' }); remote(my); }
            update();
        }
        function update() {
            const open = qOk && vOk;
            cell.classList.toggle('is-locked', !open);
            lock.hidden = open;
            [np, np2].forEach((el) => { el.disabled = !open; });
            bar.forEach((li, i) => { li.className = i + 1 < (open ? 3 : 2) ? 'is-done' : i + 1 === (open ? 3 : 2) ? 'is-on' : ''; });
            const p = open ? vPass(np.value) : { s: 'none' };
            const c = open ? vConf(np.value, np2.value) : { s: 'none' };
            F.status(statusOf(np), p);
            F.status(statusOf(np2), c);
            btn.disabled = !(open && isOk(p) && isOk(c));
        }

        if (qOk) {
            F.status(ast, { s: 'ok', t: T('正解', 'Correct') });
        } else {
            [a1, a2].forEach((el) => el.addEventListener('input', checkAnswers));
        }
        [np, np2].forEach((el) => el.addEventListener('input', update));
        form.addEventListener('submit', (e) => {
            if (btn.disabled) { e.preventDefault(); return; }
            sending(btn);
        });
        if (root.dataset.iconVerified) {
            verifier.setVerified(who);
        } else {
            // 開いたらすぐ、指示のアイコンをもらう
            verifier.start().then((r) => {
                if (!r.ok && !r.stale) {
                    const card = $('#auth-verify');
                    card.hidden = false;
                    card.classList.add('is-noicon');
                    F.status(card.querySelector('.fk-status'), { s: 'err', t: r.message || T('確認を始められませんでした。ページを読み込み直してください', "Couldn't start. Please reload the page") });
                    card.querySelector('.fk-verify__btn').hidden = true;
                }
            });
        }
        update();
        if (alertEl && !alertEl.hidden) alertEl.scrollIntoView({ block: 'center' });
    }

    const INIT = {
        login: initLogin,
        'forgot-password': initForgotPassword,
        register: initRegister,
        'forgot-username': initForgotUsername,
        reset: initReset,
    };
    const run = INIT[root.dataset.auth];
    if (run) run();
})();
