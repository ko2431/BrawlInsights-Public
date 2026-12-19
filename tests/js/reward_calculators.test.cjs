const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const read = file => fs.readFileSync(path.join(__dirname, '../../app', file), 'utf8');
const ctx = vm.createContext({ URLSearchParams, withDropBoxMenu: app => app });
for (const name of ['reward_calculator', 'pages/reward_calc', 'pages/trophy_reward_calc', 'pages/starrdrop_calc']) {
    vm.runInContext(read('static/js/' + name + '.js'), ctx);
}
const road = JSON.parse(read('data/trophy_rewards.json'));
const data = JSON.parse(read('data/drop_boxes.json'));
const trophyApp = () => ctx.createTrophyCalculator({
    milestones: road.milestones, keys: road.display_order, maxTrophy: road.max_trophy, highestUrl: '/highest',
});

test('全角・桁区切り・空欄を扱い、負数や小数を別の整数に変換しない', () => {
    assert.equal(ctx.parseRewardCount('１２，３４５'), 12345);
    assert.equal(ctx.parseRewardCount(''), 0);
    for (const value of ['1.5', '-5', '1e4', '1,2', 'Infinity', '1234567890']) {
        assert.equal(ctx.parseRewardCount(value), null);
    }
});

test('両パスの全グレードと全スイッチの組み合わせで、受取済みの分だけ除外される', () => {
    for (const pro of [false, true]) {
        const app = ctx.passCalculator(pro);
        const rewards = vm.runInContext(pro ? 'proPassRewards' : 'brawlPassRewards', ctx);
        const tracks = Object.keys(rewards);
        for (let mask = 0; mask < 2 ** tracks.length; ++mask) {
            tracks.forEach((key, i) => app.included[key] = !!(mask & (1 << i)));
            for (const paid of [true, false]) {
                app.paidFromStart = paid;
                const expected = {};
                for (let tier = pro ? 100 : 60; tier >= (pro ? 0 : -1); --tier) {
                    for (const key of tracks) {
                        for (const [resource, table] of Object.entries(rewards[key])) {
                            expected[resource] ??= 0;
                            if (!app.included[key]) continue;
                            if (paid && key !== 'free') {
                                if (tier === (pro ? 100 : 60)) expected[resource] += Object.values(table).reduce((a,b) => a+b, 0);
                            } else expected[resource] += table[tier + 1] || 0;
                        }
                    }
                    app.currentTier = tier;
                    app.calculateRewards();
                    assert.deepEqual({...app.totals}, expected);
                }
            }
        }
    }
});

test('全報酬地点の境界で開始値を除外し目標値を含む', () => {
    const app = trophyApp();
    assert.equal(road.milestones.at(-1).trophy, road.max_trophy);
    for (const { trophy, rewards } of road.milestones) {
        app.startInput = trophy - 1;
        app.endInput = trophy;
        app.calculateRewards();
        const expected = Object.fromEntries(road.display_order.map(key => [key, 0]));
        for (const reward of rewards) expected[reward.type] += reward.amount;
        assert.deepEqual({...app.totals}, expected);
        app.startInput = trophy;
        app.calculateRewards();
        assert.ok(Object.values(app.totals).every(n => n === 0));
    }
    app.startInput = road.max_trophy + 1;
    app.calculateRewards();
    assert.equal(app.totals, null);
    assert.equal(app.reversed, true);
});

test('最多トロフィーの読み込み中の手入力、失敗時の値を保持する', async () => {
    const app = trophyApp();
    app.$refs = {player: {value: '#SUB'}};
    ctx.fetch = async url => ({ok: url === '/highest?player_tag=%23SUB', json: async () => ({highest: 23456})});
    await app.loadHighest();
    assert.equal(app.startInput, '23456');
    const pending = app.loadHighest();
    app.startInput = '5000';
    await pending;
    ctx.fetch = async () => ({ok: false});
    await app.loadHighest();
    assert.equal(app.failed, true);
    assert.equal(app.startInput, '5000');
});

test('全ボックスで分裂・レア度・確定枠を含めた1回の期待値を照合', () => {
    const mean = n => typeof n === 'string' && n.includes('-') ? n.split('-').reduce((a,b) => a+Number(b),0)/2 : Number(n);
    for (const [key, box] of Object.entries(data.boxes)) {
        const app = ctx.createBoxCalculator({data});
        app.selectedBoxKey = key;
        app.calculateEV();
        const expected = {};
        const splits = box.split?.enabled ? box.split.distribution : [{probability:1, count:1}];
        for (const split of splits) {
            for (const pool of Object.values(box.has_rarity_selector ? box.rarities : {box})) {
                const copies = split.count * split.probability / splits.reduce((sum,r) => sum+r.probability,0) * (pool.drop_probability ?? 1);
                const items = pool.items_per_open || box.items_per_open;
                for (let i = 0; i < items; ++i) {
                    const rows = i < pool.premium_drops ? pool.premium_rewards : pool.rewards;
                    const total = rows.reduce((sum,r) => sum + r.probability, 0);
                    for (const r of rows) {
                        expected[r.type] = (expected[r.type] || 0) + copies * mean(r.amount) * r.probability / total;
                    }
                }
            }
        }
        assert.deepEqual(Object.keys(app.expectedValues).sort(), Object.keys(expected).sort(), key);
        for (const [type, value] of Object.entries(expected)) {
            assert.ok(Math.abs(app.expectedValues[type] - value) < 1e-8, key + '/' + type);
        }
    }
});

test('確定スタードロップの重みとボックス固有の代替報酬を優先する', () => {
    const app = ctx.createBoxCalculator({data});
    app.starrDrops = 0;
    app.mythicDrops = 2;
    app.legendaryDrops = 1;
    app.calculateEV();
    const rarities = data.boxes.starrdrop.rarities;
    const coins = pool => pool.rewards.filter(r => r.type === 'coins').reduce((sum,r) => sum+r.amount*r.probability,0);
    assert.ok(Math.abs((app.expectedValues.coins || 0) - 2*coins(rarities.mythic) - coins(rarities.legendary)) < 1e-8);
    app.substitutes.gadgets = true;
    const totals = {};
    app.applyPool(totals, [{type:'gadgets', probability:0.999, amount:2, substitute:{type:'coins',amount:300}}], 3);
    assert.equal(totals.coins, 1800);
});
