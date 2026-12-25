const assert = require('node:assert/strict');
const path = require('node:path');
const { test, before, after } = require('node:test');
const { chromium } = require('playwright');

let browser;
before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });

async function openPage(t, html, files) {
    const page = await browser.newPage({ viewport: { width: 375, height: 800 } });
    t.after(() => page.close());
    // URL の更新と localStorage を使えるようにし、外部には通信しない
    await page.route('**/*', route => route.fulfill({ contentType: 'text/html', body: html }));
    await page.goto('http://distribution.test/');
    for (const file of files) {
        const asset = { path: path.join(__dirname, '../../app/static', file) };
        if (file.endsWith('.css')) await page.addStyleTag(asset);
        else await page.addScriptTag(asset);
    }
    return page;
}

async function brawlerPage(t, values = [1234, 800, 5]) {
    const valueOrder = ['highest_trophies', 'trophies', 'max_win_streak'];
    const percents = [.1, .5, 1, 2, 5, 10, 15, 20, 25, 32, 40, 50, 100];
    const metrics = Object.fromEntries(valueOrder.map(key => [key, {
        step: 50, end: 1000, bins: [1000, 500], targets: percents.map(p => Math.ceil(100 - p)),
    }]));
    const config = {
        lang: 'ja', brawlerId: 1, metric: valueOrder[0], valueOrder, percents, grades: [['A+', 10], ['D-', 100]],
        detail: { id: 1, owners: 20000, date: '2026-12-25', floor: .1, metrics },
        hasMainAccount: true, accounts: [{ tag: 'A' }, { tag: 'B' }], icons: {},
        portraitUrl: '', guideUrl: '/1', placeholderId: '1', dataUrl: '/data', mineUrl: '/mine',
    };
    const page = await openPage(t, `
        <div id="brawler-dist">
            <select data-bd="select"><option>1</option><option>2</option></select>
            <div data-bd="metrics">${valueOrder.map(key => `<button data-metric="${key}">${key}</button>`).join('')}</div>
            <div data-bd="mine-row">
                <input type="checkbox" id="distMineCheckbox" checked>
                <select class="ranked-dist-mine-check__select"><option>A</option><option>B</option></select>
                <button class="ranked-dist-mine-check__refresh">更新</button>
            </div>
            <div data-bd="body" class="brawler-dist-body"></div>
            ${['portrait', 'meta', 'ranking', 'guide', 'unowned'].map(key => `<div data-bd="${key}"></div>`).join('')}
        </div>
        <script id="brawler-dist-config" type="application/json">${JSON.stringify(config)}</script>`,
        ['css/pages/brawler_distribution.css', 'js/player_account_selection.js', 'js/dist_graph.js']);
    // 最初の取得だけ成功させ、以降の応答順と失敗をテスト側で指定する
    await page.evaluate(values => {
        window.pending = [];
        window.fetch = async url => {
            if (url === '/mine?tag=A' && values) {
                const data = { available: true, values: { 1: values } };
                values = null;
                return Response.json(data);
            }
            return new Promise((resolve, reject) => pending.push({ resolve, reject, url }));
        };
    }, values);
    await page.addScriptTag({ path: path.join(__dirname, '../../app/static/js/pages/brawler_distribution.js') });
    return page;
}

test('読み込み中に元のキャラへ戻ると操作でき、遅れて届いた応答でも表示が変わらない', async t => {
    const page = await brawlerPage(t);
    const select = page.locator('[data-bd=select]');
    const pointer = () => page.locator('.brawler-dist-body').evaluate(el => getComputedStyle(el).pointerEvents);
    await select.selectOption('2');
    assert.equal(await pointer(), 'none');
    await select.selectOption('1');
    assert.equal(await pointer(), 'auto');
    await page.evaluate(() => pending[0].resolve(Response.json({ ok: true, detail: { id: 2, date: '2026-12-25', owners: 0, floor: null } })));
    assert.equal(await page.locator('[data-bd=value]').inputValue(), '1234');
    assert.equal(await pointer(), 'auto');
});

test('更新失敗時は同一アカウントの値だけを維持し、アカウント変更時にはすぐ消す', async t => {
    const page = await brawlerPage(t);
    const mine = page.locator('.ranked-dist-row--mine');
    await page.locator('.ranked-dist-mine-check__refresh').click();
    await page.evaluate(() => pending[0].reject(new Error('offline')));
    assert.match(await mine.innerText(), /1,234/);
    await page.selectOption('.ranked-dist-mine-check__select', 'B');
    assert.equal(await mine.count(), 0);
    await page.evaluate(() => pending[1].reject(new Error('offline')));
    await page.evaluate(() => pending[2].reject(new Error('offline')));
    assert.equal(await mine.count(), 0);
    assert.equal(await page.locator('[data-bd=value]').inputValue(), '1000');
});

test('A→B→A と切り替えたときは最新の取得結果だけを表示する', async t => {
    const page = await brawlerPage(t, null);
    const select = page.locator('.ranked-dist-mine-check__select');
    await select.selectOption('B');
    await select.selectOption('A');
    for (const i of [2, 1, 0]) {
        await page.evaluate(i => pending[i].resolve(Response.json({ available: true, values: { 1: [100 + i, 0, 0] } })), i);
    }
    assert.equal(await page.locator('[data-bd=value]').inputValue(), '102');
});

test('所持キャラの3指標は自分の値が0でも初期値に使い、手入力は維持する', async t => {
    const page = await brawlerPage(t, [0, 0, 0]);
    const input = page.locator('[data-bd=value]');
    for (const key of ['highest_trophies', 'trophies', 'max_win_streak']) {
        await page.locator(`[data-metric=${key}]`).click();
        assert.equal(await input.inputValue(), '0');
    }
    await page.uncheck('#distMineCheckbox');
    assert.equal(await input.inputValue(), '10');
    await page.check('#distMineCheckbox');
    assert.equal(await input.inputValue(), '0');
    await input.fill('8');
    await page.uncheck('#distMineCheckbox');
    assert.equal(await input.inputValue(), '8');
});

test('評価のない指標から戻るとプロフィールの内訳バーが復活する', async t => {
    const page = await openPage(t, `
        <section class="brawler-section--rated" data-rate="highest_trophies">
            <button data-rate-metric="highest_trophies">最多</button><button data-rate-metric="max_win_streak">連勝</button>
            <div class="pb-tally"><div class="pb-tally__bar"></div><div class="pb-tally__keys"></div></div>
            <div class="brawler-card-accordion" data-rate-keys="10,1500,SS;10001,0,-"></div>
        </section>`, ['css/pages/player.css', 'js/pages/brawler_rating.js']);
    await page.evaluate(() => window.biBrawlerRating.init());
    const bar = page.locator('.pb-tally__bar');
    assert.equal(await bar.isVisible(), true);
    await page.click('[data-rate-metric=max_win_streak]');
    assert.equal(await bar.isVisible(), false);
    await page.click('[data-rate-metric=highest_trophies]');
    assert.equal(await bar.isVisible(), true);
});

test('平均トロフィーの入力値と次の等級までの差を小数第2位まで表示する', async t => {
    const page = await openPage(t, '<div id="panel"></div>', ['js/dist_graph.js', 'js/pages/player_distribution.js']);
    for (const [key, ja] of [['average_current_trophies', true], ['average_highest_trophies', false]]) {
        await page.evaluate(({ key, ja }) => window.biPlayerDistPanel(document.querySelector('#panel'), {
            key, ja, icon: '', percents: [2, 10, 50, 100], grades: [['S', 2], ['A+', 10], ['C+', 50], ['D-', 100]],
            graph: { type: 'value', targets: [800.04, 700, 600, 0], bins: [100, 500], start: 0, step: 500, end: 1000 },
            mine: { value: 800.01, percent: 10 },
        }), { key, ja });
        assert.equal(await page.locator('input').inputValue(), '800.01');
        const diff = page.locator('.dist-find__sub');
        assert.equal(await diff.textContent(), ja ? 'Sまであと0.03' : '0.03 to S');
        await page.fill('input', '800.03');
        assert.equal(await diff.textContent(), ja ? 'Sまであと0.01' : '0.01 to S');
        await page.fill('input', '800.039');
        assert.equal(await diff.textContent(), ja ? 'Sまであと0.01未満' : '<0.01 to S');
    }
});
