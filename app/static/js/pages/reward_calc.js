// ブロスタパスの報酬データ
const brawlPassRewards = {
    free: {
        coins: {2: 1000, 8: 1000, 14: 1000, 20: 1000, 22: 1000, 30: 1000, 34: 1000, 36: 1000, 40: 1000, 44: 1000, 48: 500, 52: 1000, 58: 1000},
        powerPoints: {1: 1000, 10: 1000, 24: 500, 49: 200, 54: 200, 57: 200, 59: 500},
        credits: {4: 200, 12: 200, 16: 100, 25: 500, 28: 100, 32: 200, 46: 100},
        bling: {56: 2000},
        gems: {6: 10, 18: 10, 26: 10, 38: 10, 42: 10},
        starrDrops: {7: 1, 9: 1, 11: 1, 13: 1, 15: 1, 17: 1, 19: 1, 23: 1, 27: 1, 31: 1, 33: 1, 35: 1, 39: 1, 41: 1, 45: 1, 47: 1, 51: 1, 53: 1},
        legendaryStarrDrops: {60: 1},
        chaosDrops: {5: 1, 21: 1, 29: 1, 37: 1, 43: 1, 50: 1},
        megaBoxes: {3: 1, 55: 1},
        resourceKeys: {0: 1}
    },
    brawlPass: {
        coins: {1: 1000, 14: 500, 20: 1000, 34: 1000, 40: 500, 42: 1000, 44: 1000, 48: 1000, 51: 500, 55: 1000, 57: 1000},
        powerPoints: {2: 500, 10: 500, 24: 500, 30: 500, 50: 500},
        credits: {4: 100, 8: 100, 12: 100, 16: 100, 22: 100, 25: 1000, 28: 100, 32: 100, 33: 200, 36: 100, 46: 100, 49: 100, 53: 100, 58: 200},
        bling: {3: 1000, 7: 100, 9: 500, 11: 100, 15: 100, 19: 500, 23: 100, 27: 100, 31: 100, 35: 100, 39: 100, 43: 100, 47: 100, 52: 100, 56: 100},
        gems: {6: 10, 18: 10, 26: 10, 38: 10, 41: 10},
        resourceKeys: {0: 1},
        brawlerKeys: {54: 1}
    },
    brawlPassPlus: {
        coins: {5: 3000},
        powerPoints: {6: 1500},
        bling: {7: 1500},
        gems: {1: 100},
        resourceKeys: {3: 1},
        buffieKeys: {0: 1},
        brawlerKeys: {4: 1}
    }
};

// プロパスの報酬データ
const proPassRewards = {
    free: {
        gems: {14: 5, 21: 5, 34: 5, 41: 5, 54: 5, 61: 5, 74: 5, 81: 5, 94: 5, 98: 5},
        starrDrops: {3: 1, 7: 1, 9: 1, 11: 1, 13: 1, 17: 1, 23: 1, 27: 1, 29: 1, 31: 1, 33: 1, 37: 1, 43: 1, 47: 1, 49: 1, 51: 1, 53: 1, 57: 1, 59: 1, 63: 1, 67: 1, 69: 1, 71: 1, 73: 1, 77: 1, 79: 1, 83: 1, 87: 1, 89: 1, 93: 1, 97: 1},
        mythicStarrDrops: {15: 1, 25: 1, 45: 1, 55: 1, 65: 1, 75: 1, 85: 1, 95: 1},
        legendaryStarrDrops: {5: 1, 20: 1, 35: 1, 40: 1, 50: 1, 70: 1, 90: 1, 99: 1},
        rankedStarrDrops: {2: 1, 4: 1, 6: 1, 8: 1, 12: 1, 16: 1, 18: 1, 22: 1, 24: 1, 26: 1, 28: 1, 32: 1, 36: 1, 38: 1, 42: 1, 44: 1, 46: 1, 48: 1, 52: 1, 56: 1, 58: 1, 62: 1, 64: 1, 66: 1, 68: 1, 72: 1, 76: 1, 78: 1, 82: 1, 84: 1, 86: 1, 88: 1, 92: 1, 96: 1},
        hyperchargeStarrDrops: {1: 1}
    },
    proPass: {
        coins: {1: 10000},
        gems: {2: 10, 3: 5, 4: 10, 6: 10, 7: 5, 8: 10, 9: 5, 11: 5, 12: 10, 13: 5, 14: 10, 16: 10, 17: 5, 18: 10, 19: 5, 21: 5, 22: 10, 23: 5, 24: 10, 26: 10, 27: 5, 28: 10, 29: 5, 31: 5, 32: 10, 33: 5, 34: 10, 36: 10, 37: 5, 38: 10, 39: 5, 41: 5, 42: 10, 43: 5, 44: 10, 46: 10, 47: 5, 48: 10, 49: 5, 51: 5, 52: 10, 53: 5, 54: 10, 56: 10, 57: 5, 58: 10, 59: 5, 61: 5, 62: 10, 63: 5, 64: 10, 66: 10, 67: 5, 68: 10, 69: 5, 71: 5, 72: 10, 73: 5, 74: 10, 76: 10, 77: 5, 78: 10, 79: 5, 81: 5, 82: 10, 83: 5, 84: 10, 86: 10, 87: 5, 88: 10, 89: 5, 91: 5, 92: 10, 93: 5, 94: 10, 96: 10, 97: 5, 98: 10, 99: 10}
    }
};

function passCalculator(isPro) {
    const rewards = isPro ? proPassRewards : brawlPassRewards;
    return {
        currentTier: isPro ? 0 : -1,
        included: Object.fromEntries(Object.keys(rewards).map(key => [key, true])),
        paidFromStart: false,
        totals: null,

        calculateRewards() {
            const totals = {};
            for (const [pass, resources] of Object.entries(rewards)) {
                const allPaid = pass !== 'free' && this.paidFromStart;
                for (const [key, tiers] of Object.entries(resources)) {
                    totals[key] ??= 0;
                    if (!this.included[pass]) continue;
                    for (const [tier, amount] of Object.entries(tiers)) {
                        if (allPaid || Number(tier) > this.currentTier) totals[key] += amount;
                    }
                }
            }
            this.totals = totals;
        }
    };
}
