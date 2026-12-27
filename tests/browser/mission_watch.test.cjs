// デイリーミッションの達成の判定（app/static/js/mission_watch.js）を、手元の小さなサーバーと本物のブラウザで確認する
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { test, before, after, beforeEach } = require('node:test');
const { chromium } = require('playwright');

const script = fs.readFileSync(path.join(__dirname, '../../app/static/js/mission_watch.js'), 'utf8');
let browser;
let server;
let origin;
let sent = [];

const pageHtml = (judge) => `<!doctype html><html lang="ja"><body>
    <script type="application/json" id="bi-mission-watch" data-url="/complete">${JSON.stringify({ pages: [{ key: 'demo', judge }], server: false })}</script>
    <script>window.notices = []; window.biNotice = (text) => notices.push(text);</script>
    <script>${script}</script></body></html>`;

before(async () => {
    server = http.createServer((req, res) => {
        if (req.url === '/complete') {
            let body = '';
            req.on('data', (chunk) => { body += chunk; });
            req.on('end', async () => {
                // 本番のサーバー（uvicorn）は、本文を読む前に接続が切れると 400 になり、達成が記録されない
                await new Promise((resolve) => setTimeout(resolve, 300));
                if (res.destroyed) return;
                sent.push(JSON.parse(body));
                res.setHeader('Content-Type', 'application/json');
                res.end(JSON.stringify({ done: true, claimable: 1 }));
            });
            return;
        }
        res.setHeader('Content-Type', 'text/html; charset=utf-8');
        res.end(req.url === '/next' ? '<p>次のページ</p>' : pageHtml(req.url.slice(1)));
    });
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
    origin = `http://127.0.0.1:${server.address().port}`;
    browser = await chromium.launch();
});
after(async () => { await browser?.close(); server?.closeAllConnections(); server?.close(); });
beforeEach(() => { sent = []; });

async function open(t, judge) {
    const page = await browser.newPage();
    t.after(() => page.close());
    await page.goto(`${origin}/${judge}`);
    return page;
}

test('見るミッションは、2秒表示すると1回だけ達成になる', async (t) => {
    const page = await open(t, 'view');
    await page.waitForTimeout(1300);
    assert.equal(sent.length, 0, '2秒たつ前に達成になった');
    await page.waitForTimeout(1700);
    assert.deepEqual(sent, [{ key: 'demo', job_id: null }]);
    assert.match((await page.evaluate(() => notices))[0], /ミッション達成/);
    await page.waitForTimeout(2300);
    assert.equal(sent.length, 1, '達成を2回送った');
});

test('2秒たつ前に離れると、達成にならない', async (t) => {
    const page = await open(t, 'view');
    await page.waitForTimeout(800);
    await page.goto(`${origin}/next`);
    await page.waitForTimeout(2000);
    assert.equal(sent.length, 0);
});

test('達成を送っている間にページを移っても、達成が記録される', async (t) => {
    const page = await open(t, 'result');
    await page.evaluate(() => {
        window.dispatchEvent(new CustomEvent('bi-mission-result', { detail: { key: 'demo' } }));
    });
    await page.waitForTimeout(50); // サーバーに届いた後、処理が終わる前に移る
    await page.goto(`${origin}/next`);
    await page.waitForTimeout(700);
    assert.deepEqual(sent, [{ key: 'demo', job_id: null }]);
});
