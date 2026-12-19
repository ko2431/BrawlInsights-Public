const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const ctx = vm.createContext({ window: { BIPlayerAccount: { load: () => '' } } });
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../app/static/js/pages/cost_calc.js'), 'utf8'), ctx);

const pp = [20, 30, 50, 80, 130, 210, 340, 550, 890, 1440];
const coins = [20, 35, 75, 140, 290, 480, 800, 1250, 1875, 2800];
const sum = values => values.reduce((total, n) => total + n, 0);
const powerCosts = Object.fromEntries(Array.from({length: 11}, (_, i) =>
    [i + 1, [sum(pp.slice(i)), sum(coins.slice(i))]]));

test('全パワー区間と購入可能なアクセサリーの組み合わせで人数分のコストを計算する', () => {
    const app = ctx.upgradeCalculator({powerCosts});
    for (let from = 1; from <= 10; from++) {
        for (let to = from + 1; to <= 11; to++) {
            app.power = {from, to};
            const basePP = sum(pp.slice(from - 1, to - 1));
            const baseCoins = sum(coins.slice(from - 1, to - 1));
            for (let gadget = 0; gadget <= (to >= 7 ? 2 : 0); gadget++)
            for (let starPower = 0; starPower <= (to >= 9 ? 2 : 0); starPower++)
            for (let normalGear = 0; normalGear <= (to >= 8 ? 6 : 0); normalGear++)
            for (let buffie = 0; buffie <= 3; buffie++)
            for (let mask = 0; mask < 8; mask++) {
                const hyperrareGear = mask & 1;
                const mythicGear = (mask >> 1) & 1;
                const hypercharge = (mask >> 2) & 1;
                if ((hyperrareGear && to < 8) || (mythicGear && to < 10) || (hypercharge && to < 11)) continue;
                app.accessories = {gadget, starPower, normalGear, buffie, hyperrareGear, mythicGear, hypercharge};
                const extra = (gadget + normalGear + buffie) * 1000 + (starPower + mythicGear) * 2000
                    + hyperrareGear * 1500 + hypercharge * 5000;
                for (const n of [1, 3]) {
                    app.brawlerCount = n;
                    const result = app.totals;
                    assert.equal(result.coins, (baseCoins + extra) * n);
                    assert.equal(result.powerPoints, (basePP + buffie * 2000) * n);
                }
            }
        }
    }
});

test('目標パワーが解放条件を下回ると対象の購入数だけをリセットする', () => {
    const app = ctx.upgradeCalculator({powerCosts});
    for (const key of Object.keys(app.accessories)) app.accessories[key] = 1;
    for (const [level, keys] of [[11,['hypercharge']], [10,['mythicGear']], [9,['starPower']],
        [8,['normalGear','hyperrareGear']], [7,['gadget']]]) {
        for (const key of keys) assert.equal(app.accessories[key], 1);
        app.setPower('to', level - 1);
        for (const key of keys) assert.equal(app.accessories[key], 0);
    }
    assert.equal(app.accessories.buffie, 1);
});

test('残り必要コストの全設定で、カスタム計算の人数と独立して不足分を合算する', () => {
    const app = ctx.upgradeCalculator({powerCosts});
    app.brawlerCount = 3;
    app.remaining = true;
    assert.equal(app.totals, null);
    assert.equal(app.scope.power, 'all');
    app.player = {
        power: {max: {powerPoints: 1440, coins: 2800}, all: {powerPoints: 5180, coins: 10565}},
        gadget: {one: 2, complete: 4}, starPower: {one: 2, complete: 5},
        normalGear: {1: 1, 2: 3, 3: 5, 4: 8, 5: 11, complete: 14},
        hypercharge: {complete: 2}, buffie: {complete: 5},
    };
    for (const [power, basePP, baseCoins] of [['none',0,0], ['max',1440,2800], ['all',5180,10565]])
    for (const [gadget, g] of [['none',0], ['one',2000], ['complete',4000]])
    for (const [starPower, s] of [['none',0], ['one',4000], ['complete',10000]])
    for (const [normalGear, gear] of Object.entries({none:0,1:1,2:3,3:5,4:8,5:11,complete:14}))
    for (const hypercharge of ['none','complete'])
    for (const buffie of ['none','complete']) {
        app.scope = {power, gadget, starPower, normalGear, hypercharge, buffie};
        const result = app.totals;
        assert.equal(result.powerPoints, basePP + (buffie === 'complete' ? 10000 : 0));
        assert.equal(result.coins, baseCoins + g + s + gear * 1000
            + (hypercharge === 'complete' ? 10000 : 0) + (buffie === 'complete' ? 5000 : 0));
    }
});
