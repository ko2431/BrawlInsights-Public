// /app/static/js/form_kit.js
// 入力欄・判定（B-121）・アイコン認証のカードの動き（B-123。検討メモ docs/plans/account_ui_plan_2026-12-08.md）。
// 見た目は css/components/form_kit.css、マークアップは templates/components/form_kit.html のマクロ。
//
// BIForm.status(el, st)      判定を書き換える。st: { s: 'none'|'idle'|'wait'|'ok'|'err'|'warn', t: 文, i: 絵の名前（任意） }
//                            文と状態が同じなら何もしない。変わったら小さく入れ替わる動き。'none' は畳む
// BIForm.alert(el, text)     上のエラーを出す（text が空なら隠す）
// BIForm.tagInput(input)     プレイヤータグの欄: 大文字にし、先頭に # を付け、使えない文字を除く
// BIForm.postJson(url, body) JSON を送る。{ ok, status, data } を返す（通信に失敗したら ok: false, data: {}）
// BIForm.busy(btn, text)     ボタンを「処理中」（くるくる＋文）にする。BIForm.idle(btn) で戻す
// BIForm.verify(card, o)     アイコン認証のカード。o.request() → { ok, icon, message }、o.check() → { verified, reason, message }、
//                            o.onChange(state)。戻り値の start()・reset()・setWho(who)・setVerified(who)・state()
// BIForm.checks              判定: vPass・vConf・vQuestion（値 → 判定）、username・tag（入力欄に付ける）、tagVerify（タグを送るカード）
(function () {
    'use strict';
    if (window.BIForm) return;

    const ja = !(document.documentElement.lang || '').startsWith('en');
    const T = (a, b) => (ja ? a : b);
    const sv = (body, w) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w || 1.9}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
    const SVG = {
        ok: sv('<circle cx="12" cy="12" r="9.2"/><path d="M7.9 12.3l2.7 2.7 5.5-5.8"/>'),
        err: sv('<circle cx="12" cy="12" r="9.2"/><path d="M9.2 9.2l5.6 5.6M14.8 9.2l-5.6 5.6"/>'),
        warn: sv('<circle cx="12" cy="12" r="9.2"/><path d="M12 7.4v5l3 1.9"/>'),
        idle: sv('<circle cx="12" cy="12" r="9.2"/><path d="M12 11v5.3M12 7.8h.01"/>'),
        tag: sv('<path d="M9.4 4.3 7.8 19.7M16.2 4.3l-1.6 15.4M4.8 9.2h15M4 14.8h15"/>'),
        check: sv('<path d="M5.6 12.6l4.1 4.1 8.7-9.1"/>', 2.6),
        wait: '<svg viewBox="0 0 24 24" class="fk-spin" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5" opacity=".25"/><path d="M12 3.5a8.5 8.5 0 0 1 8.5 8.5"/></svg>',
    };
    const CHECKING = T('確認しています…', 'Checking…');

    // ---------------------------------------------------------------- 判定
    function status(el, st) {
        if (!el) return;
        const s = (st && st.s) || 'none';
        const text = s === 'wait' && !(st && st.t) ? CHECKING : ((st && st.t) || '');
        const key = `${s}|${(st && st.i) || ''}|${text}`;
        if (el.dataset.key === key) return;
        const first = el.dataset.key == null;
        el.dataset.key = key;
        el.dataset.state = s;
        el.classList.toggle('is-empty', s === 'none');
        if (s === 'none') return;
        el.querySelector('.fk-status__icon').innerHTML = SVG[(st && st.i) || s] || '';
        el.querySelector('.fk-status__text').textContent = text;
        if (first) return;
        el.classList.remove('is-swap');
        void el.offsetWidth; // 入れ替わりの動きをやり直す
        el.classList.add('is-swap');
    }

    function alert(el, text) {
        if (!el) return;
        if (!text) { el.hidden = true; return; }
        el.querySelector('.fk-alert__text').textContent = text;
        el.hidden = false;
        // 揺れる動きをやり直す
        el.style.animation = 'none';
        void el.offsetWidth;
        el.style.animation = '';
    }

    // ---------------------------------------------------------------- ボタン
    function busy(btn, text) {
        if (!btn) return;
        if (btn.dataset.fkLabel == null) btn.dataset.fkLabel = btn.innerHTML;
        btn.disabled = true;
        btn.innerHTML = SVG.wait + (text ? `<span>${text}</span>` : '');
    }
    function idle(btn) {
        if (!btn || btn.dataset.fkLabel == null) return;
        btn.innerHTML = btn.dataset.fkLabel;
        delete btn.dataset.fkLabel;
    }
    // 「もう一度確認する」は3秒待つ（残りの秒をボタンの中に出す）
    function cooldown(btn, sec, done) {
        let n = sec || 3;
        const base = btn.innerHTML;
        btn.dataset.cool = '1';
        btn.disabled = true;
        const tick = () => {
            if (!btn.isConnected || btn.dataset.cool !== '1') return;
            if (n <= 0) {
                btn.innerHTML = base;
                btn.disabled = false;
                delete btn.dataset.cool;
                if (done) done();
                return;
            }
            btn.innerHTML = `${base}<span class="fk-count">${n}</span>`;
            n -= 1;
            setTimeout(tick, 1000);
        };
        tick();
    }

    // ---------------------------------------------------------------- パスワードの目のボタン（どのページでも）
    document.addEventListener('click', (e) => {
        const b = e.target.closest('.fk-pw__eye');
        if (!b) return;
        e.preventDefault();
        const wrap = b.closest('.fk-pw');
        const input = wrap && wrap.querySelector('input');
        if (!input) return;
        const show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        wrap.classList.toggle('is-shown', show);
        b.setAttribute('aria-pressed', show ? 'true' : 'false');
        b.setAttribute('aria-label', show ? T('パスワードを隠す', 'Hide password') : T('パスワードを表示', 'Show password'));
    });

    // ---------------------------------------------------------------- プレイヤータグの欄
    // 全角の英数字・＃（日本語キーボードの変換で入るもの）は NFKC で半角にしてから整える
    const normalizeTag = (v) => {
        const t = String(v || '').normalize('NFKC').toUpperCase().replace(/[^#0-9A-Z]/g, '').replace(/#/g, '');
        return t ? '#' + t : '';
    };
    // IME で変換中に値を書き換えると、変換中の文字と二重になって文字が増える。
    // 変換中は触らず、確定（compositionend）の時点で整えて input を送り直す。
    const composing = new WeakSet();
    const isComposing = (input, e) => composing.has(input) || !!(e && e.isComposing);
    function tagInput(input) {
        if (input.dataset.biTagInput) return;
        input.dataset.biTagInput = '1';
        input.addEventListener('compositionstart', () => composing.add(input));
        input.addEventListener('compositionend', () => {
            composing.delete(input);
            // Safari は compositionend の後に input が来るため、1拍待ってから整える
            setTimeout(() => {
                if (composing.has(input)) return;
                const v = normalizeTag(input.value);
                if (v !== input.value) input.value = v;
                input.dispatchEvent(new Event('input', { bubbles: true }));
            }, 0);
        });
        input.addEventListener('input', (e) => {
            if (isComposing(input, e)) return;
            const v = normalizeTag(input.value);
            if (v === input.value) return;
            // カーソルの位置は、その手前までを整えた長さで保つ
            let pos = null;
            try { pos = input.selectionStart; } catch (err) { /* 対応しない type */ }
            const head = pos == null ? v : normalizeTag(input.value.slice(0, pos));
            const before = head ? head.length : (v && pos > 0 ? 1 : 0);
            input.value = v;
            try { input.setSelectionRange(before, before); } catch (err) { /* 対応しない type */ }
        });
    }

    async function postJson(url, body) {
        try {
            const res = await fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: body == null ? undefined : JSON.stringify(body),
                credentials: 'same-origin',
            });
            let data = {};
            try { data = await res.json(); } catch (e) { /* 空の応答 */ }
            return { ok: res.ok, status: res.status, data: data || {} };
        } catch (e) {
            return { ok: false, status: 0, data: {} };
        }
    }

    // ---------------------------------------------------------------- アイコン認証のカード
    // 状態: off（隠す）→ instruct（アイコンの指示）→ verifying（確認中）→ ok／notyet（まだ反映されていない）／error
    function verify(card, o) {
        const btn = card.querySelector('.fk-verify__btn');
        const icon = card.querySelector('[data-fk-verify-icon]');
        const who = card.querySelector('.fk-verify__who');
        const st = card.querySelector('.fk-status');
        let state = 'off';
        let token = 0; // タグが変わったら、前の応答を捨てる

        const LABEL = {
            instruct: T('確認する', 'Check'),
            again: T('もう一度確認する', 'Check again'),
            verifying: T('確認しています…', 'Checking…'),
            ok: T('確認済み', 'Verified'),
        };
        function set(next, msg) {
            state = next;
            card.dataset.st = next;
            card.hidden = next === 'off';
            delete btn.dataset.cool;
            if (next === 'verifying') btn.innerHTML = SVG.wait + LABEL.verifying;
            else if (next === 'ok') btn.innerHTML = SVG.check + LABEL.ok;
            else if (next === 'notyet' || next === 'error') btn.innerHTML = LABEL.again;
            else btn.innerHTML = LABEL.instruct;
            btn.disabled = next === 'verifying' || next === 'ok';
            if (next === 'verifying') status(st, { s: 'wait' });
            else if (next === 'ok') status(st, { s: 'ok', t: T('アイコンは元に戻しても問題ありません', 'You can change your icon back now') });
            else if (next === 'notyet') status(st, { s: 'warn', t: msg || T('変更の反映を確認できませんでした。少し待ってからもう一度ご確認ください。', "We couldn't see the change yet. Please wait a moment and check again.") });
            else if (next === 'error') status(st, { s: 'err', t: msg || T('確認できませんでした。もう一度お試しください。', "Couldn't check. Please try again.") });
            else status(st, { s: 'none' });
            if ((next === 'notyet' || next === 'error') && !card.dataset.expired) cooldown(btn, 3);
            if (o.onChange) o.onChange(next);
        }
        function setWho(p) {
            if (!who) return;
            if (!p || !p.name) { who.hidden = true; return; }
            const img = who.querySelector('img');
            if (p.icon) img.src = p.icon; else img.removeAttribute('src');
            img.hidden = !p.icon;
            who.querySelector('b').textContent = p.name;
            who.querySelector('small').textContent = p.tag || '';
            who.hidden = false;
        }
        // 指示のアイコンをもらって、カードを出す。失敗したら { ok: false, message } を返す（カードは出さない）
        async function start() {
            const my = ++token;
            delete card.dataset.expired;
            const r = await o.request();
            if (my !== token) return { ok: false, stale: true };
            if (!r || !r.ok || !r.icon) return { ok: false, message: (r && r.message) || '' };
            card.classList.remove('is-noicon');
            icon.src = `/static/images/player_icon/${r.icon}.webp`;
            set('instruct');
            return { ok: true };
        }
        async function check() {
            if (state === 'verifying' || state === 'ok' || btn.dataset.cool) return;
            // 期限が切れていたら、指示のアイコンからやり直す
            if (card.dataset.expired) {
                busyRestart();
                return;
            }
            const my = token;
            set('verifying');
            const r = await o.check();
            if (my !== token) return;
            if (r && r.verified) { set('ok'); return; }
            if (r && r.reason === 'icon_mismatch') { set('notyet'); return; }
            if (r && r.reason === 'no_cached_id') {
                card.dataset.expired = '1';
                set('error', T('確認の期限が切れました。「アイコンを選び直す」を押してください。', 'This check has expired. Tap “Choose a new icon”.'));
                btn.innerHTML = T('アイコンを選び直す', 'Choose a new icon');
                btn.disabled = false;
                return;
            }
            set('error', r && r.message);
        }
        async function busyRestart() {
            btn.disabled = true;
            btn.innerHTML = SVG.wait + LABEL.verifying;
            const r = await start();
            if (!r.ok && !r.stale) {
                set('error', r.message);
            }
        }
        btn.addEventListener('click', (e) => { e.preventDefault(); check(); });
        return {
            start,
            reset() { token += 1; delete card.dataset.expired; set('off'); },
            setWho,
            // すでに確認済み（エラーで開き直したときなど）。指示のアイコンは分からないので、札とボタンだけ
            setVerified(p) {
                if (p) setWho(p);
                card.classList.add('is-noicon');
                set('ok');
            },
            state: () => state,
        };
    }

    // ---------------------------------------------------------------- 判定（ログインまわり・アカウントタブで同じ。文はモックで決めたもの）
    const lang = (location.pathname.split('/')[1] || 'ja') === 'en' ? 'en' : 'ja';
    const debounce = (fn, ms) => {
        let t = 0;
        return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
    };
    const isOk = (st) => !!st && st.s === 'ok';
    const len = (s) => [...s].length; // 絵文字なども1文字と数える
    const statusOf = (input) => document.getElementById(`${input.id}-status`);

    function vPass(v) {
        if (!v) return { s: 'idle', t: T('8〜32文字の英数字', '8–32 letters and numbers') };
        if (!/^[a-zA-Z0-9]+$/.test(v)) return { s: 'err', t: T('英数字のみ使用できます', 'Use only letters and numbers') };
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
    // 秘密の質問（選ぶ欄＋答え）。other: もう一方の選ぶ欄
    function vQuestion(sel, ans, other) {
        const id = sel.value;
        const a = ans.value.trim();
        if (!id && !a) return { s: 'idle', t: T('質問を選択し、答えを入力してください', 'Choose a question and enter your answer') };
        if (id && id === other.value) return { s: 'err', t: T('もう1つの質問と同じです', 'Same as the other question') };
        if (!id) return { s: 'idle', t: T('質問を選択してください', 'Choose a question') };
        if (!a) return { s: 'idle', t: T('答えを入力してください', 'Enter your answer') };
        return { s: 'ok', t: 'OK' };
    }

    // ユーザー名の判定。空・短い・長いはその場で、あとはサーバー（使えない名前・重複）。
    // o.current: 今のユーザー名（同じなら判定を出さず、ok にしない。アカウントタブの変更）
    function usernameChecker(input, onChange, o) {
        const opt = o || {};
        const el = statusOf(input);
        let st = { s: 'idle' };
        let seq = 0;
        const set = (next) => { st = next; status(el, st); onChange(); };
        const remote = debounce(async (value, my) => {
            const { data, ok } = await postJson(`/${lang}/validate/username`, { username: value });
            if (my !== seq) return;
            if (!ok && !data.text) { set({ s: 'err', t: T('確認できませんでした。もう一度お試しください。', "Couldn't check. Please try again.") }); return; }
            set(data.is_valid ? { s: 'ok', t: data.text || T('使用できます', 'Available') } : { s: 'err', t: data.text || T('このユーザー名は使用できません', "This username can't be used") });
        }, 550);
        function check() {
            const v = input.value.trim(); // タグ用の normalizeTag は英数字以外を消すので使わない
            const my = ++seq;
            if (opt.current != null && v === opt.current) return set({ s: 'none' });
            if (!v) return set({ s: 'idle', t: T('2〜32文字。日本語や絵文字も使用できます。', '2–32 characters. Emoji are allowed too.') });
            if (len(v) < 2) return set({ s: 'err', t: T('2文字以上で入力してください', 'Use at least 2 characters') });
            if (len(v) > 32) return set({ s: 'err', t: T('32文字以内で入力してください', 'Use 32 characters or fewer') });
            set({ s: 'wait' });
            remote(v, my);
        }
        input.addEventListener('input', check);
        return {
            check,
            ok: () => isOk(st),
            setCurrent(v) { opt.current = v; },
            fail: (t) => { seq += 1; set({ s: 'err', t }); },
        };
    }

    // プレイヤータグの判定。サーバーで名前とアイコンを確かめる。
    // o.known(tag): 登録済みのタグなら案内の文を返す（アカウントタブのプレイヤーアカウント。判定は ok にしない）
    function tagChecker(input, onChange, o) {
        const opt = o || {};
        const el = statusOf(input);
        let st = { s: 'idle' };
        let player = null;
        let seq = 0;
        tagInput(input);
        const set = (next) => { st = next; status(el, st); onChange(); };
        const known = (tag) => (opt.known ? opt.known(tag) : null);
        const remote = debounce(async (value, my) => {
            const { data } = await postJson(`/${lang}/validate/player-tag`, { player_tag: value });
            if (my !== seq) return;
            if (data.is_valid) {
                if (input.value !== data.formatted_tag && !isComposing(input)) input.value = data.formatted_tag;
                const msg = known(data.formatted_tag);
                if (msg) { player = null; set({ s: 'idle', t: msg }); return; }
                player = { name: data.player_name, tag: data.formatted_tag, icon: data.icon_url };
                set({ s: 'ok', t: T(`${data.player_name}（${data.formatted_tag}）`, `${data.player_name} (${data.formatted_tag})`) });
            } else {
                player = null;
                set({ s: 'err', t: data.message || T('プレイヤーが見つかりません', 'Player not found') });
            }
        }, 650);
        function check() {
            const v = normalizeTag(input.value);
            const my = ++seq;
            player = null;
            if (v.length < 4) return set({ s: 'idle', i: 'tag', t: T('プレイヤータグを入力してください', 'Enter a player tag') });
            const msg = known(v.replace(/O/g, '0'));
            if (msg) return set({ s: 'idle', t: msg });
            set({ s: 'wait' });
            remote(v, my);
        }
        // 変換中も判定は進める（値は書き換えない。確定後に tagInput が input を送り直す）
        input.addEventListener('input', check);
        return { check, ok: () => isOk(st), player: () => player, fail: (t) => set({ s: 'err', t }) };
    }

    // アイコン認証のカード（タグを送るもの: 登録・ユーザー名を忘れた・アカウントタブのプレイヤーアカウント）
    function tagVerify(card, input, onChange) {
        return verify(card, {
            async request() {
                const { data } = await postJson(`/${lang}/account/request-verification`, { player_tag: input.value.trim() });
                return { ok: !!data.success, icon: data.instructed_icon_id, message: data.message };
            },
            async check() {
                const { data } = await postJson(`/${lang}/account/check-verification`, { player_tag: input.value.trim() });
                return { verified: !!data.verified, reason: data.error_reason_key, message: data.message };
            },
            onChange,
        });
    }

    window.BIForm = {
        T, SVG, status, alert, busy, idle, cooldown, normalizeTag, tagInput, postJson, verify, debounce,
        checks: { vPass, vConf, vQuestion, username: usernameChecker, tag: tagChecker, tagVerify, isOk, statusOf },
    };
})();
