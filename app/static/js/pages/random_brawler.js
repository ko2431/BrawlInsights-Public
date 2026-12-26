// /app/static/js/pages/random_brawler.js
// キャラクタールーレット（B-128）。検討メモ docs/plans/random_brawler_plan_2026-12-10.md
// - rbApp: 画面の状態（Alpine）。抽選・絞り込み・履歴はすべて端末の中（localStorage）で、サーバーへの通信はしない
// - Stage: 結果の舞台。横長の帯が流れ、真ん中の枠で止まる。複数のときは帯を何列かに並べる（RD7）
(function () {
    'use strict';

    const D = window.RB_DATA || { brawlers: [], classes: [], rarities: [], accounts: [], owned: {}, accountState: 'guest' };
    const U = window.RB_URLS || {};
    const ja = (document.documentElement.lang || 'ja').startsWith('ja');
    const T = (j, e) => (ja ? j : e);
    const SEP = ja ? '・' : ', ';
    const KEY = 'rb.v1';
    const HKEY = 'rb.hist.v1';
    const HIST_MAX = 100;
    const PRESET_MAX = 10;
    const COUNT_MAX = 10;
    const AUTO_STOP_MS = 1500;

    // [id, name, rarity, classId] → オブジェクト
    const BRAWLERS = D.brawlers.map(([id, name, rarity, cls]) => ({ id, name, rarity, cls }));
    const BY_ID = new Map(BRAWLERS.map((b) => [b.id, b]));
    const RARITY = new Map(D.rarities.map((r) => [r.id, r.label]));
    const CLASSES = D.classes.map((c) => ({ id: c.id, label: ja ? c.ja : c.en }));
    const CLASS = new Map(CLASSES.map((c) => [c.id, c.label]));
    const ORDER = [...BRAWLERS].sort((a, b) => (a.rarity || 99) - (b.rarity || 99) || a.id - b.id);

    const portrait = (id) => `${U.portrait}${id}.png`;
    const guideUrl = (id) => String(U.guide || '').replace(/\/0(?=$|[/?#])/, `/${id}`);
    const nameOf = (id) => (BY_ID.get(id) || {}).name || '?';
    const rand = (n) => Math.floor(Math.random() * n);
    const sample = (arr, n) => {
        const a = arr.slice();
        for (let i = a.length - 1; i > 0; i--) { const j = rand(i + 1); [a[i], a[j]] = [a[j], a[i]]; }
        return a.slice(0, n);
    };
    const toast = (text, tone) => {
        if (window.BIToast && window.BIToast.mini) window.BIToast.mini(text, tone);
        else if (window.biNotice) window.biNotice(text, tone === 'ng' ? 'ng' : 'info');
    };
    const readJSON = (k, d) => { try { const v = JSON.parse(localStorage.getItem(k)); return v == null ? d : v; } catch (e) { return d; } };
    const writeJSON = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* 容量超過などは保存しない */ } };
    const intList = (v) => (Array.isArray(v) ? v.filter((x) => Number.isInteger(x)) : []);
    const native = () => !!(window.Capacitor && window.Capacitor.isNativePlatform && window.Capacitor.isNativePlatform() && window.Capacitor.Plugins && window.Capacitor.Plugins.Share);

    // 保存した条件を、今のデータで使える形にそろえる
    function cleanFilter(f) {
        const o = f && typeof f === 'object' ? f : {};
        return {
            base: ['all', 'owned', 'p11'].includes(o.base) ? o.base : 'all',
            account: typeof o.account === 'string' ? o.account : '',
            rarities: intList(o.rarities),
            classes: intList(o.classes),
            mode: o.mode === 'in' ? 'in' : 'ex',
            picks: intList(o.picks),
        };
    }

    // ---------------------------------------------------------------- 画像の先読み
    const loaded = new Set();
    const loading = new Map();
    function preload(src) {
        if (loaded.has(src)) return Promise.resolve();
        if (loading.has(src)) return loading.get(src);
        const p = new Promise((resolve) => {
            const img = new Image();
            const done = () => { loaded.add(src); loading.delete(src); resolve(); };
            img.onload = done;
            img.onerror = done;
            img.src = src;
            setTimeout(resolve, 1500);
        });
        loading.set(src, p);
        return p;
    }

    // ---------------------------------------------------------------- 結果の舞台（横の帯）
    const Stage = (() => {
        let el = null;
        let cands = [];
        let slots = [];
        let raf = 0;
        let onDone = null;
        let onEmpty = null;

        const now = () => performance.now();
        const easeOutQuad = (x) => 1 - (1 - x) * (1 - x);

        function h(tag, cls, html) {
            const n = document.createElement(tag);
            if (cls) n.className = cls;
            if (html != null) n.innerHTML = html;
            return n;
        }
        function width() { return Math.max(240, el.clientWidth - 24); }

        // 流れている間の顔ぶれ（読み込み済みを優先）
        function spinPick() {
            for (let k = 0; k < 6; k++) {
                const b = cands[rand(cands.length)];
                if (loaded.has(portrait(b.id))) return b.id;
            }
            return cands[rand(cands.length)].id;
        }

        // 帯: 位置 pos を動かし、見えている分だけ画像を並べる（流れた分は消す）
        class Strip {
            constructor(host, item, gap, view) {
                this.item = item; this.step = item + gap; this.view = view;
                this.pos = 0; this.items = new Map(); this.forced = new Map();
                this.el = h('span', 'rb-strip');
                host.append(this.el);
            }
            place(k) {
                const id = this.forced.has(k) ? this.forced.get(k) : spinPick();
                const img = h('img', 'rb-strip__it');
                img.alt = '';
                img.decoding = 'async';
                img.src = portrait(id);
                img.style.width = img.style.height = this.item + 'px';
                // 位置は left で決める（transform だと、弾む動きの scale が位置ごと伸び縮みして横から滑り込む）
                img.style.left = (k * this.step) + 'px';
                this.el.append(img);
                this.items.set(k, img);
            }
            clear() { this.items.forEach((n) => n.remove()); this.items.clear(); this.forced.clear(); }
            center(k) { return k * this.step - (this.view - this.item) / 2; }
            render() {
                const first = Math.floor(this.pos / this.step) - 1;
                const last = Math.ceil((this.pos + this.view) / this.step) + 1;
                for (const [k, node] of this.items) if (k < first || k > last) { node.remove(); this.items.delete(k); }
                for (let k = first; k <= last; k++) if (!this.items.has(k)) this.place(k);
                this.el.style.transform = `translate3d(${-this.pos}px, 0, 0)`;
            }
        }

        // 複数のときは帯を何列かに並べる。帯の幅は「真ん中の枠 ＋ 左右に少し流れるのが見える」くらいまで詰める
        function layout(W, N) {
            if (N === 1) return { item: 104, bw: W, colGap: 0 };
            const item = N === 2 ? 84 : N <= 4 ? 72 : N <= 6 ? 64 : 54;
            const colGap = 8;
            const minW = Math.round(item * 1.3);
            const maxCols = Math.max(1, Math.min(N, Math.floor((W + colGap) / (minW + colGap))));
            const rows = Math.ceil(N / maxCols);
            const cols = Math.ceil(N / rows); // 行ごとの数をそろえる（例: 4体は 3+1 ではなく 2+2）
            return { item, bw: Math.floor((W - colGap * (cols - 1)) / cols), colGap };
        }

        // レア度・タイプ（外から来た文字列は textContent で入れる）
        function fillMeta(box, b) {
            box.textContent = '';
            const add = (icon, label) => {
                const span = h('span', 'rb-meta');
                span.append(icon, document.createTextNode(label));
                box.append(span);
            };
            if (b.rarity && RARITY.get(b.rarity)) add(h('i', `rb-dot rb-r${Number(b.rarity) || 0}`), RARITY.get(b.rarity));
            if (b.cls && CLASS.get(b.cls)) {
                const img = h('img');
                img.alt = '';
                img.src = `${U.cls}${Number(b.cls) || 0}.png`;
                add(img, CLASS.get(b.cls));
            }
            if (!box.childNodes.length) box.innerHTML = '&nbsp;';
        }

        function markDone(s, id, pop) {
            const b = BY_ID.get(id) || { name: '?', rarity: 0 };
            s.done = true;
            s.row.className = `rb-bandrow is-done rb-r${Number(b.rarity) || 0}` + (pop ? ' is-pop' : '');
            s.row.href = guideUrl(id);
            s.row.removeAttribute('tabindex');
            s.row.removeAttribute('aria-hidden');
            s.name.textContent = b.name;
            if (s.meta) fillMeta(s.meta, b);
        }

        function renderEmpty() {
            const box = h('div', 'rb-stage-empty', `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5M8.5 11h5"/></svg><p>${T('条件に合うキャラクターがいません', 'No brawlers match')}</p>`);
            const btn = h('button', 'rb-mini rb-mini--ghost', T('条件を変更', 'Change filters'));
            btn.type = 'button';
            btn.addEventListener('click', () => { if (onEmpty) onEmpty(); });
            box.append(btn);
            el.append(box);
        }

        function render(opts) {
            cancelAnimationFrame(raf);
            raf = 0;
            onDone = null;
            cands = opts.cands;
            el.innerHTML = '';
            el.style.minHeight = '';
            slots = [];
            if (!cands.length) { renderEmpty(); return; }
            const N = Math.max(1, opts.count);
            const L = layout(width(), N);
            const gap = N === 1 ? 8 : 5;
            const wrap = h('div', 'rb-bands');
            wrap.style.setProperty('--bw', L.bw + 'px');
            wrap.style.setProperty('--col-gap', L.colGap + 'px');
            if (N === 1) wrap.classList.add('is-single');
            for (let i = 0; i < N; i++) {
                const row = h('a', 'rb-bandrow');
                row.setAttribute('tabindex', '-1');
                row.setAttribute('aria-hidden', 'true');
                const win = h('span', 'rb-band is-idle');
                win.style.height = L.item + 'px';
                win.style.setProperty('--item', L.item + 'px');
                // 左右の薄くなる幅（狭い帯では、両隣が少しだけ見える程度に）
                win.style.setProperty('--fade', Math.max(8, Math.min(56, Math.round(((L.bw - L.item) / 2) * 0.75))) + 'px');
                win.append(h('i', 'rb-band__mark'));
                const name = h('span', 'rb-bandrow__name', '&nbsp;');
                row.append(win, name);
                let meta = null;
                if (N === 1) { meta = h('span', 'rb-bandrow__meta', '&nbsp;'); row.append(meta); }
                wrap.append(row);
                const s = { i, row, win, name, meta, strip: new Strip(win, L.item, gap, L.bw) };
                s.strip.pos = s.strip.center(rand(1000));
                slots.push(s);
            }
            el.append(wrap);
            slots.forEach((s) => s.strip.render());
            if (opts.results && opts.results.length === N) opts.results.forEach((id, i) => land(slots[i], id, false));
            sample(cands, 24).forEach((b) => preload(portrait(b.id)));
        }

        // すぐに結果を出す（演出をスキップ・描き直し）
        function land(s, id, pop) {
            const st = s.strip;
            st.clear();
            const k = 500;
            st.forced.set(k, id);
            st.pos = st.center(k);
            s.win.classList.remove('is-idle', 'is-fast');
            st.render();
            const hit = st.items.get(k);
            if (hit) hit.classList.add('is-hit');
            s.win.classList.add('is-landed');
            markDone(s, id, pop);
        }

        function tick(s, t) {
            const st = s.strip;
            const dt = Math.min(48, t - (s.last || t));
            s.last = t;
            if (s.phase === 'spin' || (s.phase === 'wait' && t < s.stopAt)) {
                st.pos += s.v * dt;
            } else if (s.phase === 'wait') {
                // 止める位置を決める: 今見えている先に数コマ置いて、結果を真ん中に
                const k = Math.ceil((st.pos + st.view) / st.step) + 12;
                st.forced.set(k, s.result);
                s.target = k;
                s.p0 = st.pos;
                s.p1 = st.center(k);
                // 減速の始まりの速さが、流れている速さとそろう長さ（2 × 距離 ÷ 速さ）
                s.dur = Math.max(800, Math.min(1900, (2 * (s.p1 - s.p0)) / s.v));
                s.t0 = t;
                s.phase = 'ease';
            } else if (s.phase === 'ease') {
                const x = Math.min(1, (t - s.t0) / s.dur);
                st.pos = s.p0 + (s.p1 - s.p0) * easeOutQuad(x);
                if (x >= 1) { s.phase = 'bounce'; s.t0 = t; }
            } else if (s.phase === 'bounce') {
                // 止まる直前に少しだけ行き過ぎて戻る
                const x = Math.min(1, (t - s.t0) / 260);
                st.pos = s.p1 + Math.sin(Math.PI * x) * Math.min(7, st.item * 0.06);
                if (x >= 1) {
                    st.pos = s.p1;
                    st.render();
                    const hit = st.items.get(s.target);
                    if (hit) hit.classList.add('is-hit');
                    s.win.classList.remove('is-fast');
                    s.win.classList.add('is-landed');
                    markDone(s, s.result, true);
                    return;
                }
            }
            s.win.classList.toggle('is-fast', s.phase === 'spin' || s.phase === 'wait' || (s.phase === 'ease' && (t - s.t0) / s.dur < 0.45));
            st.render();
        }

        function loop() {
            const t = now();
            slots.forEach((s) => { if (!s.done) tick(s, t); });
            if (onDone && slots.every((s) => s.done)) {
                const cb = onDone;
                onDone = null;
                raf = 0;
                setTimeout(cb, 160);
                return;
            }
            raf = requestAnimationFrame(loop);
        }

        function spin(opts, results) {
            render({ ...opts, count: results.length, results: null });
            results.forEach((id) => preload(portrait(id)));
            el.style.minHeight = el.offsetHeight + 'px';
            slots.forEach((s, i) => {
                const st = s.strip;
                s.result = results[i];
                s.done = false;
                s.win.classList.remove('is-idle', 'is-landed');
                st.clear();
                st.pos = st.center(rand(1000));
                s.v = (st.step * 22) / 1000;
                s.phase = 'spin';
                s.last = 0;
                st.render();
            });
            cancelAnimationFrame(raf);
            raf = requestAnimationFrame(loop);
        }

        function stop(cb) {
            const t = now();
            // 結果の画像を読み込んでから止め始める（読み込み待ちは最大1.5秒）
            Promise.all(slots.map((s) => preload(portrait(s.result)))).then(() => {
                const t2 = Math.max(t, now());
                const gap = slots.length > 4 ? 90 : 140;
                slots.forEach((s) => { s.phase = 'wait'; s.stopAt = t2 + s.i * gap; });
                onDone = cb;
                if (!raf) raf = requestAnimationFrame(loop);
            });
        }

        function reveal(opts, results) {
            render({ ...opts, count: results.length, results: null });
            results.forEach((id, i) => land(slots[i], id, true));
        }

        return {
            init(node, o = {}) { el = node; onEmpty = o.onEmpty || null; },
            render, spin, stop, reveal,
        };
    })();

    // ---------------------------------------------------------------- 画面（Alpine）
    window.rbApp = () => ({
        // 表示
        tab: 'roulette',
        histView: 'list',
        countSort: 'desc',
        sheetOpen: false,
        q: '',
        saving: false,
        presetName: '',
        presetEdit: false,
        sep: SEP,
        // データ
        rarities: D.rarities,
        classes: CLASSES,
        accounts: D.accounts || [],
        // 端末に保存するもの
        count: 1,
        autoStop: false,
        skipAnim: false,
        noRepeat: false,
        drawn: [],
        f: cleanFilter(null),
        presets: [],
        history: [],
        // 抽選
        phase: 'idle',
        results: [],
        autoTimer: 0,
        pendingDrawn: null,
        needRedraw: false,

        init() {
            const s = readJSON(KEY, {}) || {};
            this.count = Math.min(COUNT_MAX, Math.max(1, Math.floor(+s.count) || 1));
            this.autoStop = !!s.autoStop;
            this.skipAnim = !!s.skipAnim && !this.autoStop; // 両立しない（RD10）
            this.noRepeat = !!s.noRepeat;
            this.drawn = intList(s.drawn);
            this.f = cleanFilter(s.f);
            this.presets = (Array.isArray(s.presets) ? s.presets : [])
                .filter((p) => p && typeof p.name === 'string' && p.name.trim())
                .slice(0, PRESET_MAX)
                .map((p) => ({ name: p.name.trim().slice(0, 16), f: cleanFilter(p.f) }));
            const hist = readJSON(HKEY, []);
            this.history = (Array.isArray(hist) ? hist : [])
                .filter((x) => x && Number.isFinite(x.t) && Array.isArray(x.ids) && x.ids.length)
                .slice(0, HIST_MAX)
                .map((x) => ({ t: x.t, ids: intList(x.ids), label: typeof x.label === 'string' ? x.label : '' }))
                .filter((x) => x.ids.length);
            // アカウント（ほかのツールと共通の記憶）
            if (this.accounts.length) {
                const tags = this.accounts.map((a) => a.tag);
                if (!tags.includes(this.f.account)) this.f.account = window.BIPlayerAccount ? window.BIPlayerAccount.load(this.accounts) : tags[0];
                if (!tags.includes(this.f.account)) this.f.account = tags[0];
            } else if (this.f.base !== 'all') {
                this.f.base = 'all';
            }

            Stage.init(this.$refs.stage, { onEmpty: () => this.openSheet() });
            this.redraw();
            this.$watch('candKey', () => { if (!this.busy) { this.phase = 'idle'; this.redraw(); } });
            this.$watch('tab', (v) => { if (v === 'roulette' && this.needRedraw && !this.busy) this.$nextTick(() => this.redraw()); });
            let rt = 0;
            let lastW = window.innerWidth;
            window.addEventListener('resize', () => {
                // スマホのアドレスバーの出し入れ（高さだけの変化）では描き直さない
                if (window.innerWidth === lastW) return;
                lastW = window.innerWidth;
                clearTimeout(rt);
                rt = setTimeout(() => { if (!this.busy) this.redraw(); }, 150);
            });
        },
        // 舞台を描き直す。履歴のタブを見ている間は幅が取れないので、ルーレットのタブに戻ったときに描く
        redraw() {
            if (this.tab !== 'roulette') { this.needRedraw = true; return; }
            this.needRedraw = false;
            const done = this.phase === 'done' && this.results.length > 0;
            // 対象が引く数より少なかったときは、結果の数で描く（引く数で描くと結果が消える）
            Stage.render({ count: done ? this.results.length : this.count, cands: this.candObjs(), results: done ? this.results : null });
        },
        save() {
            writeJSON(KEY, { count: this.count, autoStop: this.autoStop, skipAnim: this.skipAnim, noRepeat: this.noRepeat, drawn: this.drawn, f: this.f, presets: this.presets });
        },
        // 「自動で止める」と「演出をスキップ」は、片方をオンにするともう片方がオフになる（RD10）
        onAutoStop() { if (this.autoStop) this.skipAnim = false; this.save(); },
        onSkipAnim() { if (this.skipAnim) this.autoStop = false; this.save(); },

        // ---------------------------------------------------------------- 候補
        get busy() { return this.phase === 'spinning' || this.phase === 'stopping'; },
        get hasAccount() { return this.accounts.length > 0; },
        get baseIds() {
            if (this.f.base === 'all' || !this.hasAccount) return null;
            const rows = (D.owned || {})[this.f.account] || [];
            return new Set(rows.filter((r) => this.f.base === 'owned' || r[1] >= 11).map((r) => r[0]));
        },
        get matched() {
            const base = this.baseIds;
            const rs = this.f.rarities;
            const cs = this.f.classes;
            return ORDER.filter((b) => (!base || base.has(b.id)) && (!rs.length || rs.includes(b.rarity)) && (!cs.length || cs.includes(b.cls)));
        },
        get candidates() {
            const picks = new Set(this.f.picks);
            return this.matched.filter((b) => (this.f.mode === 'ex' ? !picks.has(b.id) : picks.has(b.id)));
        },
        get candKey() { return this.candidates.map((b) => b.id).join(','); },
        candObjs() { return this.candidates.map((b) => ({ ...b })); },
        get remaining() {
            const drawn = new Set(this.drawn);
            return this.candidates.filter((b) => !drawn.has(b.id));
        },
        get gridList() {
            const q = this.q.trim().toLowerCase();
            return q ? this.matched.filter((b) => b.name.toLowerCase().includes(q)) : this.matched;
        },
        isOn(id) { return this.f.mode === 'ex' ? !this.f.picks.includes(id) : this.f.picks.includes(id); },
        togglePick(id) {
            const i = this.f.picks.indexOf(id);
            if (i >= 0) this.f.picks.splice(i, 1); else this.f.picks.push(id);
            this.save();
        },
        selectAll() { this.f.mode = 'ex'; this.f.picks = []; this.save(); },
        selectNone() { this.f.mode = 'in'; this.f.picks = []; this.save(); },
        toggleIn(key, id) {
            const arr = this.f[key];
            const i = arr.indexOf(id);
            if (i >= 0) arr.splice(i, 1); else arr.push(id);
            this.save();
        },
        clearIn(key) { this.f[key] = []; this.save(); },
        setBase(b) {
            if (b !== 'all' && !this.hasAccount) {
                const st = D.accountState || 'guest';
                if (st === 'guest') { if (window.BINeedLogin) window.BINeedLogin.open('random'); }
                else if (st === 'none') toast(T('アカウントタブでプレイヤーアカウントを登録すると利用できます', 'Register a player account in the Account tab to use this'), 'info');
                else toast(T('プレイヤーデータを取得できませんでした', "Couldn't load your player data"), 'ng');
                return;
            }
            this.f.base = b;
            this.save();
        },
        setAccount(tag) {
            this.f.account = tag;
            if (window.BIPlayerAccount) window.BIPlayerAccount.save(tag);
            this.save();
        },

        // 対象の名前（「対象」の行・履歴に出す）
        get targetLabel() {
            const p = this.presets.find((x) => this.isCurrentPreset(x));
            if (p) return p.name;
            const parts = [];
            const f = this.f;
            let base = { all: T('すべて', 'All'), owned: T('所持キャラ', 'Owned'), p11: T('パワー11のみ', 'Power 11 only') }[f.base];
            if (f.base !== 'all' && this.accounts.length > 1) {
                const a = this.accounts.find((x) => x.tag === f.account);
                if (a) base += T(`（${a.name}）`, ` (${a.name})`);
            }
            const narrowed = f.rarities.length || f.classes.length || f.mode === 'in';
            if (f.base !== 'all' || !narrowed) parts.push(base);
            if (f.rarities.length === 1) parts.push(RARITY.get(f.rarities[0]));
            else if (f.rarities.length > 1) parts.push(T(`レア度${f.rarities.length}種類`, `${f.rarities.length} rarities`));
            if (f.classes.length === 1) parts.push(CLASS.get(f.classes[0]));
            else if (f.classes.length > 1) parts.push(T(`タイプ${f.classes.length}種類`, `${f.classes.length} classes`));
            const m = new Set(this.matched.map((b) => b.id));
            const k = f.picks.filter((id) => m.has(id)).length;
            if (f.mode === 'ex' && k) parts.push(T(`${k}体を除外`, `${k} excluded`));
            if (f.mode === 'in') parts.push(T(`選択した${k}体`, `${k} selected`));
            return parts.filter(Boolean).join(ja ? '・' : ' · ');
        },

        // ---------------------------------------------------------------- 保存した条件
        normF(f) { return JSON.stringify({ base: f.base, account: f.base === 'all' ? '' : f.account, rarities: [...f.rarities].sort(), classes: [...f.classes].sort(), mode: f.mode, picks: [...f.picks].sort((a, b) => a - b) }); },
        isCurrentPreset(p) { return this.normF(p.f) === this.normF(this.f); },
        openSave() {
            this.saving = true;
            this.$nextTick(() => { if (this.$refs.presetName) this.$refs.presetName.focus(); });
        },
        savePreset() {
            const name = this.presetName.trim().slice(0, 16);
            if (!name || this.presets.length >= PRESET_MAX) return;
            this.presets.push({ name, f: cleanFilter(JSON.parse(JSON.stringify(this.f))) });
            this.presetName = '';
            this.saving = false;
            this.save();
            toast(T('条件を保存しました', 'Settings saved'), 'ok');
        },
        applyPreset(p) {
            const f = cleanFilter(JSON.parse(JSON.stringify(p.f)));
            if (f.base !== 'all' && !this.hasAccount) f.base = 'all';
            if (this.accounts.length && !this.accounts.some((a) => a.tag === f.account)) f.account = this.f.account;
            this.f = f;
            this.save();
        },
        removePreset(i) { this.presets.splice(i, 1); if (!this.presets.length) this.presetEdit = false; this.save(); },

        // ---------------------------------------------------------------- シート
        openSheet() {
            if (this.busy) return;
            this.sheetOpen = true;
            this.q = '';
            document.body.classList.add('modal-open');
        },
        closeSheet() {
            this.sheetOpen = false;
            this.saving = false;
            this.presetEdit = false;
            setTimeout(() => { if (!document.querySelector('[data-back-closable].active')) document.body.classList.remove('modal-open'); }, 0);
        },

        // ---------------------------------------------------------------- 抽選
        get goLabel() {
            if (this.busy) return T('ストップ', 'Stop');
            if (this.phase === 'done') return T('もう一度', 'Spin again');
            return T('スタート', 'Start');
        },
        setCount(n) {
            if (this.busy) return;
            this.count = Math.min(COUNT_MAX, Math.max(1, n));
            this.phase = 'idle';
            this.save();
            this.redraw();
        },
        resetDrawn() { this.drawn = []; this.save(); toast(T('出たキャラクターの記録をリセットしました', 'Drawn list reset'), 'ok'); },
        onKey(e) {
            if (this.sheetOpen || this.tab !== 'roulette') return;
            if (e.key !== ' ' && e.key !== 'Enter') return;
            if (e.target && e.target.closest('input, textarea, select, button, a, [contenteditable]')) return;
            e.preventDefault();
            this.toggle();
        },
        toggle() {
            if (this.phase === 'spinning') this.stopNow();
            else if (this.phase !== 'stopping') this.start();
        },
        choose() {
            const cands = this.candidates.map((b) => b.id);
            const want = this.count;
            let notice = '';
            let picked = [];
            let nextDrawn = null; // 結果が出たとき（finish）の「出たキャラクター」の記録。回し始めの時点では変えない
            if (this.noRepeat) {
                const drawn = new Set(this.drawn);
                const pool = cands.filter((id) => !drawn.has(id));
                // 1回で引ける数（対象が引く数より少なければ、対象の数まで）
                const drawN = Math.min(want, cands.length);
                if (pool.length >= drawN) {
                    picked = sample(pool, drawN);
                    nextDrawn = Array.from(new Set(this.drawn.concat(picked)));
                } else {
                    // 一巡: 1周目の残りを全部引き、足りない分を2周目から引く。新しい周の記録は2周目から引いた分だけ
                    const first = sample(pool, pool.length);
                    const rest = cands.filter((id) => !first.includes(id));
                    const second = sample(rest, Math.min(drawN - first.length, rest.length));
                    picked = first.concat(second);
                    nextDrawn = second;
                    notice = T('対象のキャラクターが一巡したため、最初から抽選されます', 'Every brawler has been drawn. Starting over.');
                }
            } else {
                let pool = cands;
                // 1体ずつ引くときは、直前と同じキャラクターを続けて出さない
                if (want === 1 && pool.length > 1 && this.results.length === 1) pool = pool.filter((id) => id !== this.results[0]);
                picked = sample(pool, Math.min(want, pool.length));
            }
            if (picked.length < want && !notice) notice = T(`対象が${picked.length}体のため、${picked.length}体のみ抽選されます`, picked.length === 1 ? 'Only 1 brawler matches, so 1 was drawn' : `Only ${picked.length} brawlers match, so ${picked.length} were drawn`);
            return { picked, notice, nextDrawn };
        },
        start() {
            if (!this.candidates.length) {
                toast(T('条件に合うキャラクターがいません', 'No brawlers match'), 'info');
                return;
            }
            const { picked, notice, nextDrawn } = this.choose();
            this.pendingDrawn = nextDrawn;
            if (notice) toast(notice, 'info');
            this.results = picked;
            const opts = { count: this.count, cands: this.candObjs() };
            if (this.skipAnim) {
                Stage.reveal(opts, picked);
                this.finish();
                return;
            }
            this.phase = 'spinning';
            Stage.spin(opts, picked);
            clearTimeout(this.autoTimer);
            if (this.autoStop) this.autoTimer = setTimeout(() => this.stopNow(), AUTO_STOP_MS);
        },
        stopNow() {
            if (this.phase !== 'spinning') return;
            clearTimeout(this.autoTimer);
            this.phase = 'stopping';
            Stage.stop(() => this.finish());
        },
        finish() {
            this.phase = 'done';
            // 時刻は直前の件より必ず大きくする（同じミリ秒の2件でキーが重ならないように）
            const t = Math.max(Date.now(), ((this.history[0] && this.history[0].t) || 0) + 1);
            this.history.unshift({ t, ids: this.results.slice(), label: this.targetLabel });
            if (this.history.length > HIST_MAX) this.history.length = HIST_MAX;
            this.writeHistory();
            if (this.noRepeat && this.pendingDrawn) this.drawn = this.pendingDrawn;
            this.pendingDrawn = null;
            this.save();
            window.dispatchEvent(new CustomEvent('bi-mission-result', { detail: { key: 'random_brawler' } })); // デイリーミッション（js/mission_watch.js）
        },

        // ---------------------------------------------------------------- 結果のコピー・共有
        get resultText() { return this.results.map(nameOf).join(SEP); },
        get canShare() { return native() || (!!navigator.share && window.matchMedia('(pointer: coarse)').matches); },
        async copyResult() {
            const text = this.resultText;
            let ok = false;
            try {
                await navigator.clipboard.writeText(text);
                ok = true;
            } catch (e) {
                const ta = document.createElement('textarea');
                ta.value = text;
                ta.style.position = 'fixed';
                ta.style.opacity = '0';
                document.body.append(ta);
                ta.select();
                try { ok = document.execCommand('copy'); } catch (e2) { ok = false; }
                ta.remove();
            }
            toast(ok ? T('コピーしました', 'Copied') : T('コピーできませんでした', "Couldn't copy"), ok ? 'ok' : 'ng');
        },
        async shareResult() {
            const text = T(`キャラクタールーレットの結果: ${this.resultText}`, `Random Brawler result: ${this.resultText}`);
            const url = location.origin + location.pathname;
            try {
                if (native()) await window.Capacitor.Plugins.Share.share({ text, url });
                else await navigator.share({ text, url });
            } catch (e) { /* キャンセル */ }
        },

        // ---------------------------------------------------------------- 履歴
        portrait, guideUrl, nameOf,
        classIcon(id) { return `${U.cls}${id}.png`; },
        fmtTime(t) { const d = new Date(t); return `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`; },
        writeHistory() { writeJSON(HKEY, this.history.map(({ t, ids, label }) => ({ t, ids, label }))); },
        get historyGroups() {
            const groups = [];
            const today = new Date();
            today.setHours(0, 0, 0, 0);
            const wd = ['日', '月', '火', '水', '木', '金', '土'];
            for (const h of this.history) {
                const d = new Date(h.t);
                d.setHours(0, 0, 0, 0);
                const key = d.getTime();
                let g = groups[groups.length - 1];
                if (!g || g.key !== key) {
                    const diff = Math.round((today - d) / 86400000);
                    let label;
                    if (diff === 0) label = T('今日', 'Today');
                    else if (diff === 1) label = T('昨日', 'Yesterday');
                    else label = ja ? `${d.getMonth() + 1}月${d.getDate()}日（${wd[d.getDay()]}）` : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', weekday: 'short' });
                    g = { key, label, items: [] };
                    groups.push(g);
                }
                g.items.push(h);
            }
            return groups;
        },
        get counts() {
            const m = new Map();
            this.history.forEach((h) => h.ids.forEach((id) => m.set(id, (m.get(id) || 0) + 1)));
            const arr = [...m].map(([id, n]) => ({ id, n }));
            arr.sort((a, b) => (this.countSort === 'desc' ? b.n - a.n : a.n - b.n) || a.id - b.id);
            return arr;
        },
        get countMax() { return this.counts.reduce((x, c) => Math.max(x, c.n), 1); },
        get histMeta() {
            const total = this.history.reduce((x, h) => x + h.ids.length, 0);
            const n = this.history.length;
            return T(`${n}回・延べ${total}体`, `${n} ${n === 1 ? 'spin' : 'spins'} · ${total} ${total === 1 ? 'brawler' : 'brawlers'}`);
        },
        // 左へ滑って消えた後、行（その日の最後の1件なら日の見出しごと）の高さを縮めて詰める（RD12）
        removeHistory(h, row) {
            if (!row || h._leaving) return;
            h._leaving = true;
            const drop = () => {
                const i = this.history.indexOf(h);
                if (i >= 0) this.history.splice(i, 1);
                this.writeHistory();
            };
            if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { drop(); return; }
            const group = row.closest('.rb-hgroup');
            const last = group && group.querySelectorAll('.rb-hrow').length === 1;
            const target = last ? group : row;
            target.style.height = target.offsetHeight + 'px';
            target.style.overflow = 'hidden';
            row.classList.add('is-leaving');
            if (last) group.classList.add('is-leaving');
            // 先頭の行を消すときは、次の行の区切り線（上の端に残る）も消す
            // （x-for では先頭の行の前に template があるので、行かどうかで見る）
            const prev = row.previousElementSibling;
            const next = row.nextElementSibling;
            if (!last && !(prev && prev.classList.contains('rb-hrow')) && next && next.classList.contains('rb-hrow')) {
                next.classList.add('no-sep');
                setTimeout(() => next.classList.remove('no-sep'), 710);
            }
            // 滑り始めてから少し遅れて縮み始める（重ねて、途切れないように）
            setTimeout(() => {
                target.classList.add('is-collapsing');
                target.style.height = '0px';
                if (last) target.style.marginTop = '0px';
            }, 200);
            setTimeout(drop, 660);
        },
        clearHistory() {
            if (!window.confirm(T('履歴をすべて削除しますか？', 'Delete all history?'))) return;
            this.history = [];
            this.writeHistory();
            toast(T('履歴を削除しました', 'History deleted'), 'ok');
        },
    });
})();
