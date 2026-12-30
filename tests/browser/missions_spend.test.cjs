// 「トークンを使って獲得」の残り時間と、終わったときの箱の取り直し（app/static/js/pages/missions.js）
const assert = require('node:assert/strict');
const path = require('node:path');
const { test, before, after } = require('node:test');
const { chromium } = require('playwright');

let browser;
before(async () => { browser = await chromium.launch(); });
after(async () => { await browser?.close(); });

const LEFT = '<div class="ms-box" data-spend><span data-spend-left="60" data-spend-ends="ENDS"></span></div>';
const html = (spend) => `<div id="daily-missions" data-marks="" data-claimable="0" data-ad-left="0"></div>${spend}`;

// サーバーでの終了は60秒後。端末の時計は skew ミリ秒だけ進んでいる
async function open(t, skew, afterRefresh) {
    const page = await browser.newPage();
    t.after(() => page.close());
    let requests = 0;
    const live = LEFT.replace('ENDS', new Date(Date.now() + 60000).toISOString());
    await page.clock.install({ time: Date.now() + skew });
    await page.route('**/*', (route) => {
        const isBox = route.request().url().endsWith('/box');
        if (isBox) requests += 1;
        route.fulfill({ contentType: 'text/html; charset=utf-8', body: isBox ? html(afterRefresh === 'live' ? live : '')
            : `<!doctype html><html lang="ja"><body><div data-daily-missions data-url="/box">${html(live)}</div></body></html>` });
    });
    await page.goto('http://missions.test/');
    await page.addScriptTag({ path: path.join(__dirname, '../../app/static/js/pages/missions.js') });
    return { page, count: () => requests, settle: () => new Promise((resolve) => setTimeout(resolve, 300)) };
}

test('端末の時計が進んでいても、残り時間は正しく、取り直しを繰り返さない', async (t) => {
    const { page, count, settle } = await open(t, 2 * 60000, 'live');
    await settle();
    assert.equal(count(), 0);
    assert.equal(await page.textContent('[data-spend-left]'), 'あと1分');
});

test('終わったら1回だけ取り直して、箱が消える', async (t) => {
    const { page, count, settle } = await open(t, 0, 'ended');
    await page.clock.runFor(95000);
    await settle();
    await page.clock.runFor(120000);
    await settle();
    assert.equal(count(), 1);
    assert.equal(await page.locator('[data-spend]').count(), 0);
});

test('サーバーがまだ開催中と答えたら、新しい残り時間から数え直す', async (t) => {
    const { page, count, settle } = await open(t, 0, 'live');
    await page.clock.runFor(95000); // 30秒ごとに確かめるので、60〜90秒の間に取り直す
    await settle();
    assert.equal(count(), 1);
    await page.clock.runFor(20000);
    await settle();
    assert.equal(count(), 1);
});
