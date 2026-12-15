"""Self-contained unit test suite for ez-pick (runs cleanly on Linux/Windows CI without MTGA)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import ez_pick as m


def make_card(
    grp_id: int,
    name: str,
    mana: str = "{1}{R}",
    cmc: int = 2,
    colors: tuple[str, ...] = ("R",),
    rarity: str = "C",
    types: tuple[str, ...] = ("Creature",),
    subtypes: tuple[str, ...] = (),
    power: str = "2",
    toughness: str = "2",
    text: str = "",
    ci: tuple[str, ...] | None = None,
) -> m.CardInfo:
    return m.CardInfo(
        grp_id=grp_id,
        name_en=name,
        name_it=name,
        expansion="TRK",
        rarity=rarity,
        mana_cost=mana,
        cmc=cmc,
        colors=colors,
        color_identity=ci if ci is not None else colors,
        types=types,
        subtypes=subtypes,
        power=power,
        toughness=toughness,
        text_en=text,
        text_it=text,
    )


class MockCardDB(m.CardDatabase):
    def __init__(self, cards: list[m.CardInfo]) -> None:
        self.cards = {c.grp_id: c for c in cards}
        self.by_name = {c.name_en.lower(): c for c in cards}
        self.db_path = None


class Mock17Lands(m.SeventeenLandsClient):
    def __init__(self, ratings: list[m.CardRating17L]) -> None:
        super().__init__()
        self.ratings_by_id = {r.mtga_id: r for r in ratings if r.mtga_id is not None}
        self.ratings_by_name = {r.name.lower(): r for r in ratings}


class TestEzPickCore(unittest.TestCase):
    def setUp(self) -> None:
        self.mtn = make_card(1, "Mountain", mana="", cmc=0, colors=(), rarity="L", types=("Land",), power="", toughness="", ci=("R",))
        self.swamp = make_card(2, "Swamp", mana="", cmc=0, colors=(), rarity="L", types=("Land",), power="", toughness="", ci=("B",))
        self.isl = make_card(3, "Island", mana="", cmc=0, colors=(), rarity="L", types=("Land",), power="", toughness="", ci=("U",))
        self.andoria = make_card(4, "Andoria", mana="", cmc=0, colors=(), rarity="L", types=("Land",), subtypes=("Planet",), power="", toughness="", text="This land enters tapped.\nWhen this land enters, you gain 1 life.\n{T}: Add {U} or {R}.", ci=("U", "R"))

        self.gray_adira = make_card(
            10, "Gray and Adira, Forever Joined", mana="{2}{(U/R)}{(U/R)}", cmc=4,
            colors=("U", "R"), rarity="U", power="2", toughness="3",
            text="At the beginning of combat on your turn, if you've cast a noncreature spell this turn, create a token that's a copy of target creature you control.",
        )
        self.duras = make_card(
            11, "The Duras Sisters", mana="{(B/R)}{(B/R)}", cmc=2,
            colors=("B", "R"), rarity="U", power="3", toughness="2",
            text="When The Duras Sisters die, create a 2/1 red Klingon Warrior creature token with haste.",
        )
        self.eject = make_card(
            12, "Eject the Warp Core", mana="{1}{B}", cmc=2,
            colors=("B",), rarity="C", types=("Instant",), power="", toughness="",
            text="Target creature gets -2/-2 until end of turn. If kicked, -6/-6.",
        )
        self.xeno = make_card(
            13, "Xenobotanist", mana="{1}{G}", cmc=2,
            colors=("G",), rarity="C", power="1", toughness="3",
            text="{T}: Add one mana of any color.",
        )
        self.sickbay = make_card(
            14, "Sickbay", mana="{5}", cmc=5,
            colors=(), rarity="U", types=("Artifact",), power="", toughness="",
            text="Whenever a creature you control enters, you gain 1 life.\nAt the beginning of combat on your turn, put X +1/+1 counters on target creature you control.",
        )
        self.kirk = make_card(
            15, "Captain James T. Kirk", mana="{2}{R}", cmc=3,
            colors=("R",), rarity="M", power="2", toughness="2",
            text="Whenever Captain Kirk enters or attacks, create a 1/1 red Officer creature token.",
        )
        self.open_comm = make_card(
            16, "Open Communications", mana="{U}", cmc=1,
            colors=("U",), rarity="C", types=("Sorcery",), power="", toughness="",
            text="Draw a card.\nBeam me up {2}{U}",
        )
        self.plasma = make_card(
            17, "Plasma Cascade", mana="{2}{R}", cmc=3,
            colors=("R",), rarity="C", types=("Instant",), power="", toughness="",
            text="Plasma Cascade deals 3 damage to any target. You may discard a card. If you do, draw a card.",
        )
        self.cyb = make_card(
            18, "Cybernetic Specialist", mana="{2}", cmc=2,
            colors=(), rarity="C", power="2", toughness="1",
            text="When this creature enters, surveil 1.",
        )
        self.cha = make_card(
            19, "Cha'DIch Investigator", mana="{4}{B}", cmc=5,
            colors=("B",), rarity="C", power="4", toughness="4",
            text="When this creature enters, create a 2/1 red Klingon Warrior creature token with haste.",
        )
        self.filler_u = make_card(20, "Blue Filler", mana="{2}{U}", cmc=3, colors=("U",), rarity="C", power="2", toughness="2")
        self.filler_w = make_card(21, "White Filler", mana="{1}{W}", cmc=2, colors=("W",), rarity="C", power="2", toughness="2")

        all_cards = [
            self.mtn, self.swamp, self.isl, self.andoria,
            self.gray_adira, self.duras, self.eject, self.xeno,
            self.sickbay, self.kirk, self.open_comm, self.plasma,
            self.cyb, self.cha, self.filler_u, self.filler_w,
        ]
        ratings = [
            m.CardRating17L("Eject the Warp Core", 12, gih_wr=0.592, gih_games=800, alsa=3.0, seen_count=900, pick_count=260),
            m.CardRating17L("Xenobotanist", 13, gih_wr=0.594, gih_games=900, alsa=3.1, seen_count=900, pick_count=290),
            m.CardRating17L("Cha'DIch Investigator", 19, gih_wr=0.612, gih_games=510, gp_wr=0.592, alsa=6.5, seen_count=700, pick_count=126),
            m.CardRating17L("Captain James T. Kirk", 15, seen_count=120, pick_count=92),
            m.CardRating17L("Plasma Cascade", 17, gih_wr=0.570, gih_games=700, alsa=3.2, seen_count=800, pick_count=240),
            m.CardRating17L("Sickbay", 14, gp_wr=0.567, play_rate=0.90, alsa=3.2, seen_count=400, pick_count=145),
        ]
        self.db = MockCardDB(all_cards)
        self.stats = Mock17Lands(ratings)
        self.scorer = m.DraftScorer(self.db, self.stats)
        self.prof = m.MatchProfessor(self.db, self.scorer)

    def test_hybrid_mana_castability_and_pips(self) -> None:
        self.assertTrue(self.gray_adira.is_castable_with(["B", "R"]))
        self.assertEqual(self.gray_adira.off_color_pips_for(["B", "R"]), 0)
        eff = self.gray_adira.effective_pips_for(["B", "R"])
        self.assertEqual(eff["R"], 2.0)
        self.assertEqual(eff["U"], 0.0)

        self.assertTrue(self.duras.is_castable_with(["U", "R"]))
        self.assertEqual(self.duras.effective_pips_for(["U", "R"])["R"], 2.0)
        self.assertEqual(self.duras.effective_pips_for(["U", "R"])["B"], 0.0)
        self.assertFalse(self.duras.is_castable_with(["W", "U"]))

    def test_basic_land_floor_and_counterpick(self) -> None:
        wu_pool = [20, 21] * 8
        scored, _ = self.scorer.score_pack([1, 12], wu_pool, pack_num=2, pick_num=12, locked_colors=["W", "U"])
        self.assertEqual(scored[0].card.name_en, "Eject the Warp Core")
        self.assertEqual(scored[0].role_badge, "🛡️ HATE")
        self.assertEqual(scored[-1].card.name_en, "Mountain")
        self.assertEqual(scored[-1].total_score, 1.0)
        self.assertEqual(scored[-1].grade, "F")

    def test_pack1_table_signals_detector(self) -> None:
        sig_scores, best_map, sig_gids = self.scorer.detect_pack_signals([13, 20, 21], pack_num=1, pick_num=6)
        self.assertGreater(sig_scores["G"], 1.5)
        self.assertIn(13, sig_gids)
        self.assertEqual(best_map["G"][0], "Xenobotanist")

    def test_auto_deckbuilder_40_cards_and_karsten_floor(self) -> None:
        # 16 Red cards + 6 Black cards (including 4 early Black drops) + 1 Hybrid -> should build 40 cards with min 7 Swamps!
        pool = ([15] * 2 + [17] * 4 + [11] * 2 + [10] * 2 + [18] * 6) + ([12] * 4 + [19] * 3) + [20, 21, 1]
        deck = self.scorer.build_40_card_deck(pool, locked_colors=["R", "B"])
        self.assertEqual(len(deck["main"]) + sum(deck["basics"].values()), 40)
        self.assertGreaterEqual(deck["basics"].get("B", 0), 7)
        self.assertNotIn("U", deck["basics"])

    def test_log_watcher_bot_human_draft_and_match_cleanup(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8") as tf:
            tlog = tf.name
            tf.write("[UnityCrossThreadLogger]DETAILED LOGS: ENABLED\n")
            tf.write("[UnityCrossThreadLogger]<== BotDraftDraftStatus(1)\n")
            tf.write(json.dumps({"DraftId": "b1", "EventName": "QuickDraft_TRK", "DraftStatus": "PickNext", "PackNumber": 0, "PickNumber": 0, "DraftPack": ["12", "13", "15"], "PickedCards": []}) + "\n")
        try:
            w = m.LogWatcher(tlog)
            self.assertTrue(w.poll())
            self.assertEqual(w.active_mode, "DRAFT")
            self.assertEqual(w.draft_pack, [12, 13, 15])

            # Match start with deckCards -> MatchCompleted auto-clears
            with open(tlog, "a", encoding="utf-8") as f:
                f.write(json.dumps({"matchGameRoomStateChangedEvent": {"gameRoomInfo": {"stateType": "MatchGameRoomStateType_Playing", "gameRoomConfig": {"reservedPlayers": [{"systemSeatId": 1, "playerName": "Opp"}, {"systemSeatId": 2, "playerName": "Me", "eventId": "QuickDraft"}]}}}}) + "\n")
                f.write(json.dumps({"greToClientEvent": {"greToClientMessages": [{"type": "GREMessageType_ConnectResp", "systemSeatIds": [2], "connectResp": {"deckMessage": {"deckCards": [12, 12, 15, 1, 2]}}}]}}) + "\n")
            self.assertTrue(w.poll())
            self.assertTrue(w.match_active)
            rem, tot = w.get_remaining_deck()
            self.assertEqual(tot, 5)
            self.assertEqual(rem[12], 2)

            with open(tlog, "a", encoding="utf-8") as f:
                f.write('[UnityCrossThreadLogger]STATE CHANGED {"old":"Playing","new":"MatchCompleted"}\n')
            self.assertTrue(w.poll())
            self.assertFalse(w.match_active)
            self.assertEqual(w.players, {})
        finally:
            os.remove(tlog)

    def test_professor_v2_combos_radar_blocks_and_mulligan(self) -> None:
        w = m.LogWatcher("dummy.log")
        w.my_seat = 2
        w.player_life = {1: 12, 2: 18}
        w.turn_info = {"turnNumber": 5, "phase": "Phase_Main1", "activePlayer": 2}
        w.objects = {
            1: {"instanceId": 1, "grpId": 10, "controllerSeatId": 2, "cardTypes": ["CardType_Creature"], "power": {"value": 2}, "toughness": {"value": 3}},
            2: {"instanceId": 2, "grpId": 15, "controllerSeatId": 2, "cardTypes": ["CardType_Creature"], "power": {"value": 2}, "toughness": {"value": 2}},
            3: {"instanceId": 3, "grpId": 14, "controllerSeatId": 2},
            4: {"instanceId": 4, "grpId": 3, "controllerSeatId": 2},
            5: {"instanceId": 5, "grpId": 1, "controllerSeatId": 2},
            6: {"instanceId": 6, "grpId": 1, "controllerSeatId": 1},
            7: {"instanceId": 7, "grpId": 1, "controllerSeatId": 1},
        }
        w.zones = {
            1: {"type": "ZoneType_Battlefield", "objectInstanceIds": [1, 2, 3, 4, 5, 6, 7]},
            2: {"type": "ZoneType_Hand", "ownerSeatId": 1, "objectInstanceIds": [90, 91]},
        }
        ana = self.prof.analyze(w, [self.andoria, self.open_comm], {17: 1, 1: 5}, 6)
        self.assertTrue(any("Gray & Adira" in x for x in ana["combo_lines"]))
        self.assertTrue(any("Sickbay" in x for x in ana["combo_lines"]))
        self.assertTrue(any("Captain's Tutelage" in x for x in ana["radar_lines"]))

        # Mulligan color-screw detection
        w.turn_info = {"turnNumber": 1, "phase": "Phase_Main1", "activePlayer": 2}
        w.objects = {}
        w.zones = {}
        mull = self.prof.analyze(w, [self.isl, self.isl, self.isl, self.kirk, self.plasma, self.plasma, self.kirk], {}, 33)
        self.assertIn("MULLIGAN", mull["headline"])


if __name__ == "__main__":
    unittest.main()
