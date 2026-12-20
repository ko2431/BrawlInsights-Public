"""ミニゲーム型企画の管理（minigame_campaign_service・minigame_assets）の計算のテスト。"""
import unittest
from datetime import datetime, timedelta, timezone

from app.services import minigame_assets as ma
from app.services import minigame_campaign_service as mcs
from app.services import minigame_service as ms


def _campaign(**kwargs) -> mcs.Campaign:
    base = {
        "id": 1, "round_no": 100, "name_ja": "第100回プレゼント企画", "name_en": "Giveaway #100", "game_type": "card_flip_multi1",
        "starts_at": datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc), "ends_at": datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc),
        "prizes": mcs.default_prizes(), "price_ad_tokens": 10, "price_token_tokens": 25, "ad_daily_limit": 5,
        "expected_total_plays": 1000, "is_invalid": False, "is_published": True, "terms_extra_ja": None, "terms_extra_en": None,
        "settings": mcs.merged_settings(mcs.new_settings()),
    }
    base.update(kwargs)
    return mcs.Campaign(**base)


class BonusTest(unittest.TestCase):
    def test_milestones_repeat_after_last_step(self):
        s = mcs.new_settings()
        self.assertEqual(mcs.bonus_milestones(s, 20), [(5, 5), (10, 20), (20, 10)])
        self.assertEqual(mcs.bonus_milestones(s, 125)[-3:], [(100, 30), (110, 10), (120, 10)])

    def test_totals(self):
        s = mcs.new_settings()
        self.assertEqual([mcs.bonus_total(s, n) for n in (4, 10, 30, 50, 100, 120)], [0, 25, 55, 85, 155, 175])
        self.assertEqual(mcs.bonus_total(mcs.merged_settings({}), 100), 0)  # 古い企画はボーナスなし

    def test_bonus_text(self):
        text = mcs.bonus_text(mcs.new_settings(), "ja")
        self.assertTrue(text.startswith("5回で+5、10回で+20"))
        self.assertTrue(text.endswith("以後10回ごとに+10"))
        self.assertEqual(mcs.bonus_text(mcs.merged_settings({}), "ja"), "")


class RateTest(unittest.TestCase):
    def test_probabilities_stock_and_weight(self):
        probs = mcs.tier_probabilities(mcs.default_prizes(), 1000)
        self.assertAlmostEqual(probs[1], 0.003)
        self.assertAlmostEqual(probs[2] + probs[3], 0.997)
        self.assertAlmostEqual(probs[2] / probs[3], 10 / 90)

    def test_stock_capped_at_95_percent(self):
        prizes = {"tiers": [
            {"rank": 1, "allocation": "stock", "quantity": 2000, "items": [{"type": "token", "amount": 1}]},
            {"rank": 2, "allocation": "weight", "quantity": 1, "items": [{"type": "none"}]},
        ]}
        probs = mcs.tier_probabilities(prizes, 1000)
        self.assertAlmostEqual(probs[1], 0.95)
        self.assertAlmostEqual(probs[2], 0.05)

    def test_return_rates_with_values_and_bonus(self):
        prizes = {"tiers": [
            {"rank": 1, "allocation": "stock", "quantity": 1, "items": [{"type": "gift", "name_ja": "ギフト", "name_en": "Gift"}], "value_tokens": 5000},
            {"rank": 2, "allocation": "weight", "quantity": 1, "items": [{"type": "ad_skip_ticket", "amount": 1}]},
            {"rank": 3, "allocation": "weight", "quantity": 1, "items": [{"type": "auto_track_elixir", "amount": 30}]},
        ]}
        r = mcs.return_rates(prizes, 25, 10, 1000, mcs.merged_settings({}))
        # アプリ内: (1-0.001) × (10 + 10) / 2 ＝ 9.99、全体はギフト 5000 × 0.001 を足す
        self.assertAlmostEqual(r["ev_app"], 9.99)
        self.assertAlmostEqual(r["ev_all"], 9.99 + 5)
        self.assertAlmostEqual(r["table"][0]["token_app"], 9.99 / 25)
        self.assertEqual(r["unvalued"], [])
        r2 = mcs.return_rates(prizes, 25, 10, 1000, mcs.new_settings())
        ten = next(row for row in r2["table"] if row["plays"] == 10)
        self.assertAlmostEqual(ten["token_app"], (9.99 + 2.5) / 25)  # 10回で25トークンのボーナス

    def test_unvalued_tiers_are_reported(self):
        prizes = {"tiers": [
            {"rank": 1, "allocation": "stock", "quantity": 1, "items": [{"type": "battle_log_retention", "months": 1}]},
            {"rank": 2, "allocation": "weight", "quantity": 1, "items": [{"type": "token", "amount": 5}]},
        ]}
        self.assertEqual(mcs.return_rates(prizes, 25, 10, 100, {})["unvalued"], [1])


class AssetTest(unittest.TestCase):
    def test_standard_assets_pass(self):
        for game, n in ma.CARD_ASSETS:
            self.assertEqual(ma.validate_assets(game, n, ma.standard_assets(game, n)), [], (game, n))
            self.assertEqual(ms.verify_assets(game, n, None, tries=10), [], (game, n))

    def test_minimum_counts(self):
        self.assertEqual(ma.asset_spec("card_flip_multi1", 5)["decoys"], (1, 6))
        self.assertEqual(ma.asset_spec("card_flip_multi2", 3), {"ranks": [], "decoys": None, "pool": (3, 8)})
        self.assertEqual(ma.asset_spec("scratch1", 8)["decoys"][0], 1)
        self.assertEqual(ma.asset_spec("scratch1", 6)["decoys"][0], 0)
        self.assertEqual(ma.asset_spec("bingo1", 5)["pool"][0], 3)

    def test_too_few_and_duplicates_are_stopped(self):
        a = ma.standard_assets("card_flip_multi1", 3)
        a["decoys"] = []
        self.assertTrue(any("はずれ" in e for e in ma.validate_assets("card_flip_multi1", 3, a)))
        b = ma.standard_assets("card_flip_single", 2)
        b["ranks"]["2"] = b["ranks"]["1"]
        self.assertTrue(any("同じ絵柄" in e for e in ma.validate_assets("card_flip_single", 2, b)))
        c = ma.standard_assets("bingo1", 4)
        c["pool"][0] = "spray/1.webp"
        self.assertTrue(any("見つかりません" in e for e in ma.validate_assets("bingo1", 4, c)))

    def test_verify_catches_combination_without_decoy(self):
        a = ma.standard_assets("card_flip_multi2", 8)
        a["decoys"] = []
        self.assertTrue(ms.verify_assets("card_flip_multi2", 8, a, tries=40))

    def test_normalize_keeps_only_used_slots(self):
        raw = {"ranks": {"1": "spray/68000004.webp", "9": "x"}, "decoys": ["spray/68000098.webp"], "pool": ["spray/68000095.webp"]}
        self.assertEqual(ma.normalize_assets("card_flip_single", 2, raw), {"ranks": {"1": "spray/68000004.webp", "2": ""}, "decoys": [], "pool": []})


class NewGamesTest(unittest.TestCase):
    """2026-12 に足した種類（minigame_types_plan）。盤が狙いの等級に見えるか・表と注記・参加前の盤。"""

    def _payload(self, game, n, rank):
        return ms.build_animation_payload(game, n, rank, {"rank": rank, "items": []})

    def _howto(self, game, n, lang="ja"):
        tiers = [{"rank": r, "items": [{"type": "token", "amount": 10}]} for r in range(1, n + 1)]
        return ms.build_howto({"game_type": game, "prizes": {"tiers": tiers}, "settings": {}}, lang, "")

    def test_numbingo_hits_target_balls(self):
        from app.services.minigame_games import numbingo
        for n in range(2, 9):
            for rank in range(1, n + 1):
                for _ in range(60):
                    p = self._payload("numbingo1", n, rank)
                    self.assertEqual(p["interaction"], "bingo75_draw")
                    self.assertEqual(len(set(p["balls"])), len(p["balls"]))
                    self.assertEqual(numbingo.judge(n, p, {}), rank, (n, rank, p["balls"]))
                    self.assertEqual(p["card"][12], 0)

    def test_treasure_and_amida_judge(self):
        from app.services.minigame_games import GAMES
        for game in ("treasure1", "amida1", "amida2"):
            for n in range(3 if game == "amida2" else 2, 9):
                chosen = ma.resolve_assets(game, n, None)
                for rank in range(1, n + 1):
                    for _ in range(30):
                        p = self._payload(game, n, rank)
                        self.assertEqual(GAMES[game].judge(n, p, chosen), rank, (game, n, rank))

    def test_amida_rungs_are_not_adjacent(self):
        for _ in range(200):
            p = self._payload("amida1", 5, 2)
            self.assertEqual(len(p["other_faces"]), 4)
            levels: dict[int, list[int]] = {}
            for level, g in p["rungs"]:
                levels.setdefault(level, []).append(g)
            for gs in levels.values():
                self.assertFalse(any(g + 1 in gs for g in gs))

    def test_treasure_digs_and_rest(self):
        p = self._payload("treasure1", 8, 1)
        self.assertEqual(p["digs"], 6)
        self.assertIn("G", p["reveal"])
        self.assertNotIn("G", p["rest"])
        p = self._payload("treasure1", 5, 5)
        self.assertEqual(p["reveal"].count("T"), 0)
        self.assertIn("G", p["rest"])

    def test_slot_uses_combination_rules(self):
        for n in (3, 5, 8):
            slot, scratch = self._howto("slot1", n), self._howto("scratch1", n)
            self.assertEqual(slot["note"], scratch["note"])
            self.assertIn("リール", slot["lead"])
            self.assertEqual([r["other"] for r in slot["legend"]], [r["other"] for r in scratch["legend"]])
            self.assertTrue(slot["legend"][-1]["other"])
        self.assertFalse(any(r["other"] for r in self._howto("slot1", 2)["legend"]))
        p = self._payload("slot1", 5, 1)
        self.assertEqual(p["interaction"], "slot_reels")
        self.assertEqual(len(set(p["reveal_faces"])), 1)
        self.assertTrue(set(p["reveal_faces"]) <= set(p["strip_faces"]))

    def test_howto_rows(self):
        bingo = self._howto("numbingo1", 8)
        self.assertEqual([r["condition_text"] for r in bingo["legend"]][:2], ["4球でビンゴ", "5球以内でビンゴ"])
        self.assertEqual(bingo["legend"][-1]["condition_text"], "ビンゴなし")
        self.assertEqual(bingo["note"], "ボールは最大12球まで引くことができます。")
        treasure = self._howto("treasure1", 2)
        self.assertEqual(treasure["legend"][1]["condition_html"], "その他")
        self.assertIn("他の宝の数にかかわらず", treasure["note"])
        self.assertEqual(self._howto("treasure1", 2, "en")["legend"][1]["condition_html"], "Other")
        self.assertIn("6回", self._howto("treasure1", 8)["lead"])
        self.assertTrue(all(len(r["faces"]) == 1 for r in self._howto("amida2", 5)["legend"]))
        self.assertFalse(any(r["other"] for r in self._howto("card_flip_single", 3)["legend"]))

    def test_tiers_and_assets(self):
        self.assertNotIn(("amida2", 2), ma.CARD_ASSETS)
        self.assertIn(("amida2", 3), ma.CARD_ASSETS)
        self.assertFalse(ma.has_asset_slots("numbingo1", 5))
        self.assertTrue(ma.has_asset_slots("treasure1", 4))
        self.assertEqual(ma.validate_assets("numbingo1", 5, ma.standard_assets("numbingo1", 5)), [])
        self.assertFalse(mcs.form_values(_campaign(game_type="numbingo1", settings=mcs.merged_settings({"assets": {"ranks": {}, "decoys": [], "pool": []}})))["assets_custom"])
        a = ma.standard_assets("treasure1", 4)
        a["ranks"]["1"] = ""
        a["pool"] = []
        errors = ma.validate_assets("treasure1", 4, a)
        self.assertTrue(any("1等の宝の絵柄を選択" in e for e in errors))
        self.assertTrue(any("普通の宝の絵柄は1つ以上" in e for e in errors))

    def test_idle_board(self):
        self.assertEqual(ms.build_idle_board("card_flip_multi1", 5), {})
        self.assertEqual(len(ms.build_idle_board("amida2", 6)["goal_faces"]), 6)
        self.assertEqual(ms.build_idle_board("numbingo1", 3), {"max_balls": 12})
        self.assertTrue(ms.build_idle_board("slot1", 8)["strip_faces"])
        self.assertTrue(ms.build_idle_board("treasure1", 8)["item_face"].endswith("68000057.webp"))


class CampaignTest(unittest.TestCase):
    def test_state(self):
        now = datetime(2026, 11, 12, tzinfo=timezone.utc)
        self.assertEqual(_campaign().state(now), "live")
        self.assertEqual(_campaign(is_published=False).state(now), "draft")
        self.assertEqual(_campaign(is_invalid=True).state(now), "canceled")
        self.assertEqual(_campaign().state(now - timedelta(days=5)), "scheduled")
        self.assertEqual(_campaign().state(now + timedelta(days=10)), "ended")

    def test_terms_and_start_content(self):
        c = _campaign()
        terms = mcs.terms_html(c, "ja")
        self.assertIn("参加ボーナス: 5回で+5", terms)
        self.assertIn("1回25トークンで参加できます", terms)
        self.assertIn("72時間", terms)
        self.assertNotIn("ミニゲーム", terms)
        self.assertIn("結果は参加の時点でサーバー側の抽選により決定されています。", terms)
        self.assertIn("Results are drawn on the server", mcs.terms_html(c, "en"))
        content = mcs.start_content_html(c, "ja")
        self.assertIn("どの結果でどの景品になるかは、アカウントタブで確認できます。", content)
        self.assertIn("■ 参加ボーナス", content)
        self.assertNotIn("ミニゲーム", content)
        self.assertIn("Each play costs 25 tokens", mcs.start_content_html(c, "en"))

    def test_howto_limits(self):
        c = _campaign(settings=mcs.merged_settings({**mcs.new_settings(), "daily_limit": 20, "total_limit": 100}))
        self.assertIn("参加は1日20回まで・期間中100回までです。", mcs.howto_text(c, "ja"))


if __name__ == "__main__":
    unittest.main()


class BoxTest(unittest.TestCase):
    """アカウントタブの箱（minigame_box_service）。"""

    def setUp(self):
        from app.services import minigame_box_service as mbs
        self.mbs = mbs
        self.s = mcs.merged_settings(mcs.new_settings())

    def test_gauge_starts_at_zero_and_keeps_claimed_in_one_cell(self):
        g = self.mbs.gauge(self.s, 37, {5, 10, 20, 30}, "ja")
        labels = [m["short"] for m in g["marks"]]
        self.assertEqual(labels, ["0回", "30回", "40回 <b>+10</b>", "50回 <b>+20</b>", "60回 <b>+10</b>"])
        self.assertEqual(g["next"], (40, 10))
        self.assertTrue(next(m for m in g["marks"] if m["priority"])["long"].startswith("40回 ボーナス"))
        self.assertGreater(g["fill"], g["marks"][1]["pct"])  # 30回のマスは塗り切っている

    def test_gauge_ready_milestones_stay_visible(self):
        g = self.mbs.gauge(self.s, 52, {5, 10, 20, 30}, "ja")
        self.assertEqual([m["cls"].strip() for m in g["marks"][2:4]], ["mga__mark--ready", "mga__mark--ready"])
        self.assertEqual(g["next"], (60, 10))

    def test_gauge_without_claims_has_three_cells(self):
        g = self.mbs.gauge(self.s, 3, set(), "ja")
        self.assertEqual([m["short"] for m in g["marks"]], ["0回", "5回 <b>+5</b>", "10回 <b>+20</b>", "20回 <b>+10</b>"])

    def test_gauge_with_cap_and_lost(self):
        settings = mcs.merged_settings({**mcs.new_settings(), "daily_limit": 10, "total_limit": 30})
        g = self.mbs.gauge(settings, 12, {5, 10}, "ja", cap=30, reach=25)
        self.assertEqual(g["marks"][-1]["short"], "30回 <b>+20</b>")
        self.assertIn("mga__mark--lost", g["marks"][-1]["cls"])
        self.assertIsNotNone(g["lost_pct"])
        maxed = self.mbs.gauge(settings, 30, {5, 10, 20, 30}, "ja", cap=30)
        self.assertTrue(maxed["maxed"])

    def test_no_gauge_without_bonus_or_cap(self):
        self.assertIsNone(self.mbs.gauge(mcs.merged_settings({}), 12, set(), "ja"))

    def test_box_mode(self):
        now = datetime(2026, 11, 12, tzinfo=timezone.utc)
        c = _campaign()
        self.assertEqual(self.mbs.box_mode(c, False, now), "live")
        early = _campaign(starts_at=now + timedelta(hours=10), ends_at=now + timedelta(days=7))
        self.assertEqual(self.mbs.box_mode(early, False, now), "upcoming")  # 予告は24時間前から
        self.assertEqual(self.mbs.box_mode(early, True, now), "preview")  # 管理者は先行プレイ
        draft = _campaign(starts_at=now + timedelta(hours=10), ends_at=now + timedelta(days=7), is_published=False)
        self.assertIsNone(self.mbs.box_mode(draft, False, now))
        self.assertEqual(self.mbs.box_mode(draft, True, now), "preview")
        far = _campaign(starts_at=now + timedelta(days=3), ends_at=now + timedelta(days=7))
        self.assertIsNone(self.mbs.box_mode(far, True, now))
        self.assertEqual(self.mbs.box_mode(_campaign(), False, now + timedelta(days=6)), "ended")

    def test_reachable_total(self):
        settings = mcs.merged_settings({**mcs.new_settings(), "daily_limit": 10, "total_limit": 100})
        c = _campaign(settings=settings)  # 11/10 0:00〜11/17 0:00（UTC）
        now = datetime(2026, 11, 15, 3, 0, tzinfo=timezone.utc)
        self.assertEqual(self.mbs.reachable_total(c, 40, 4, now), 40 + 6 + 10)  # 今日の残り6＋16日の10
        self.assertIsNone(self.mbs.reachable_total(_campaign(), 40, 4, now))
