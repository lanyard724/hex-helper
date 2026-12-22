from hex_helper.game.lcu_client import is_mayhem_session, parse_champ_select_session
from hex_helper.game.live_client import parse_allgamedata
from hex_helper.game.lockfile import parse_lockfile_text


def test_parse_lockfile():
    creds = parse_lockfile_text("LeagueClient:12345:54321:secretToken123:https")
    assert creds is not None
    assert creds.pid == 12345
    assert creds.port == 54321
    assert creds.password == "secretToken123"
    assert parse_lockfile_text("bad_content") is None


def test_mayhem_session_and_champ_select():
    qid, mode, is_m = is_mayhem_session({"gameData": {"queue": {"id": 2400, "type": "KIWI"}}})
    assert qid == 2400
    assert is_m is True

    _, _, is_m_classic = is_mayhem_session({"gameData": {"queue": {"id": 450, "type": "ARAM"}}})
    assert is_m_classic is False
    _, _, is_m_forced = is_mayhem_session({"gameData": {"queue": {"id": 450, "type": "ARAM"}}}, force_all_modes=True)
    assert is_m_forced is True

    cs = parse_champ_select_session(
        {
            "localPlayerCellId": 2,
            "myTeam": [
                {"cellId": 1, "championId": 101},
                {"cellId": 2, "championId": 222},
            ],
            "benchChampions": [{"championId": 10}, {"championId": 236}],
        }
    )
    assert cs.my_hero_id == "222"
    assert cs.team_hero_ids == ("101", "222")
    assert cs.bench_hero_ids == ("10", "236")


def test_parse_live_allgamedata():
    payload = {
        "activePlayer": {
            "riotId": "Alan#CN1",
            "currentGold": 2350.5,
            "championStats": {"attackDamage": 145.0, "armor": 68.0},
        },
        "gameData": {"gameTime": 420.0},
        "allPlayers": [
            {
                "riotId": "Alan#CN1",
                "championName": "金克丝",
                "rawChampionName": "game_character_displayname_Jinx",
                "team": "ORDER",
                "isDead": True,
                "level": 10,
                "scores": {"kills": 5, "deaths": 2, "assists": 7},
                "items": [{"itemID": 3085}, {"itemID": 3006}],
            },
            {
                "riotId": "Enemy1#CN1",
                "championName": "亚托克斯",
                "rawChampionName": "game_character_displayname_Aatrox",
                "team": "CHAOS",
                "isDead": False,
                "level": 11,
                "scores": {"kills": 8, "deaths": 1, "assists": 3},
                "items": [{"itemID": 3075}],
            },
        ],
    }
    snap = parse_allgamedata(payload)
    assert snap is not None
    assert snap.my_player.champion_name == "金克丝"
    assert snap.my_player.is_dead is True
    assert snap.current_gold == 2350.5
    assert snap.my_player.item_ids == ("3085", "3006")
    assert len(snap.allies) == 1
    assert len(snap.enemies) == 1
    assert snap.enemies[0].champion_name == "亚托克斯"
    assert snap.enemies[0].kills == 8


def _make_player(
    *,
    riot_id: str = "",
    game_name: str = "",
    tag_line: str = "",
    summoner_name: str = "",
    champ: str = "金克丝",
    raw_champ: str = "game_character_displayname_Jinx",
    team: str = "ORDER",
    level: int = 10,
    keystone_id: int = 8008,
    primary_tree_id: int = 8000,
    secondary_tree_id: int = 8200,
) -> dict:
    obj: dict = {
        "championName": champ,
        "rawChampionName": raw_champ,
        "team": team,
        "isDead": False,
        "level": level,
        "scores": {"kills": 2, "deaths": 1, "assists": 3},
        "items": [],
        "runes": {
            "keystone": {"id": keystone_id},
            "primaryRuneTree": {"id": primary_tree_id},
            "secondaryRuneTree": {"id": secondary_tree_id},
        },
    }
    if riot_id:
        obj["riotId"] = riot_id
    if game_name:
        obj["riotIdGameName"] = game_name
    if tag_line:
        obj["riotIdTagLine"] = tag_line
    if summoner_name:
        obj["summonerName"] = summoner_name
    return obj


def test_parse_allgamedata_tier1_full_riot_id_synthesis_and_order_independence():
    # Me is FIRST in allPlayers (same team collision) -> Tier 1 MUST NOT be overwritten by later teammate
    payload_first = {
        "activePlayer": {
            "riotId": "SameName",  # lacks '#', must synthesize from riotIdGameName + riotIdTagLine
            "riotIdGameName": " SameName ",
            "riotIdTagLine": "11111",
            "summonerName": "SameName",
            "currentGold": 1500.0,
        },
        "gameData": {"gameTime": 300.0},
        "allPlayers": [
            _make_player(
                riot_id="SameName",
                game_name="SameName",
                tag_line="11111",
                summoner_name="SameName",
                champ="金克丝",
                raw_champ="game_character_displayname_Jinx",
                team="ORDER",
            ),
            _make_player(
                riot_id="SameName # 22222",
                game_name="SameName",
                tag_line="22222",
                summoner_name="SameName",
                champ="卢锡安",
                raw_champ="game_character_displayname_Lucian",
                team="ORDER",
            ),
            _make_player(
                riot_id="EnemyA#9999",
                champ="亚托克斯",
                raw_champ="game_character_displayname_Aatrox",
                team="CHAOS",
            ),
        ],
    }
    snap_first = parse_allgamedata(payload_first)
    assert snap_first is not None
    assert snap_first.my_player is not None
    assert snap_first.my_player.champion_name == "金克丝"
    assert snap_first.my_player.riot_id == "SameName#11111"
    assert len(snap_first.allies) == 2
    assert len(snap_first.enemies) == 1

    # Me is LAST in allPlayers across teams (CHAOS vs ORDER, case/whitespace variance)
    payload_last = {
        "activePlayer": {
            "riotId": " samename # 22222 ",
            "summonerName": "SameName",
            "currentGold": 1800.0,
        },
        "gameData": {"gameTime": 320.0},
        "allPlayers": [
            _make_player(
                riot_id="SameName#11111",
                summoner_name="SameName",
                champ="金克丝",
                raw_champ="game_character_displayname_Jinx",
                team="ORDER",
            ),
            _make_player(
                riot_id="",
                game_name="SameName",
                tag_line="22222",
                summoner_name="SameName",
                champ="亚托克斯",
                raw_champ="game_character_displayname_Aatrox",
                team="CHAOS",
            ),
        ],
    }
    snap_last = parse_allgamedata(payload_last)
    assert snap_last is not None
    assert snap_last.my_player is not None
    assert snap_last.my_player.champion_name == "亚托克斯"
    assert snap_last.my_player.riot_id == "SameName#22222"
    assert snap_last.my_player.team == "CHAOS"


def test_parse_allgamedata_tier2_non_colliding_bare_name():
    payload = {
        "activePlayer": {
            "summonerName": "UniqueSolo",
            "currentGold": 900.0,
        },
        "gameData": {"gameTime": 180.0},
        "allPlayers": [
            _make_player(riot_id="SameName#11111", summoner_name="SameName", champ="金克丝", team="ORDER"),
            _make_player(riot_id="SameName#22222", summoner_name="SameName", champ="亚托克斯", team="CHAOS"),
            _make_player(
                riot_id="UniqueSolo#7777",
                summoner_name="UniqueSolo",
                champ="阿狸",
                raw_champ="game_character_displayname_Ahri",
                team="ORDER",
            ),
        ],
    }
    snap = parse_allgamedata(payload)
    assert snap is not None
    assert snap.my_player is not None
    assert snap.my_player.champion_name == "阿狸"


def test_parse_allgamedata_tier3_fingerprint_disambiguation_and_fallback():
    # Absent tagLine + colliding bare name -> disambiguate via level + keystone + trees
    payload_absent = {
        "activePlayer": {
            "riotId": "SameName",
            "summonerName": "SameName",
            "level": 12,
            "fullRunes": {
                "keystone": {"id": 8128},
                "primaryRuneTree": {"id": 8100},
                "secondaryRuneTree": {"id": 8200},
            },
            "currentGold": 2200.0,
        },
        "gameData": {"gameTime": 500.0},
        "allPlayers": [
            _make_player(
                riot_id="Other#0001",
                champ="拉克丝",
                raw_champ="game_character_displayname_Lux",
                team="ORDER",
                level=12,
                keystone_id=8128,
                primary_tree_id=8100,
                secondary_tree_id=8200,
            ),
            _make_player(
                riot_id="SameName#11111",
                summoner_name="SameName",
                champ="金克丝",
                raw_champ="game_character_displayname_Jinx",
                team="ORDER",
                level=12,
                keystone_id=8008,
                primary_tree_id=8000,
                secondary_tree_id=8200,
            ),
            _make_player(
                riot_id="SameName#22222",
                summoner_name="SameName",
                champ="布兰德",
                raw_champ="game_character_displayname_Brand",
                team="CHAOS",
                level=12,
                keystone_id=8128,
                primary_tree_id=8100,
                secondary_tree_id=8200,
            ),
        ],
    }
    snap = parse_allgamedata(payload_absent)
    assert snap is not None
    assert snap.my_player is not None
    assert snap.my_player.champion_name == "布兰德"
    assert snap.my_player.riot_id == "SameName#22222"

    # Unmatched tagLine + colliding bare name -> also uses Tier 3 fingerprint
    payload_unmatched = dict(payload_absent)
    payload_unmatched["activePlayer"] = {
        "riotId": "SameName#99999",
        "level": 12,
        "fullRunes": {
            "keystone": {"id": 8008},
            "primaryRuneTree": {"id": 8000},
            "secondaryRuneTree": {"id": 8200},
        },
    }
    snap_unmatched = parse_allgamedata(payload_unmatched)
    assert snap_unmatched is not None
    assert snap_unmatched.my_player is not None
    assert snap_unmatched.my_player.champion_name == "金克丝"

    # Tied / zero fingerprint score -> falls back to first matching bare-name candidate (NOT Other#0001)
    payload_tie = dict(payload_absent)
    payload_tie["activePlayer"] = {"riotId": "SameName"}
    snap_tie = parse_allgamedata(payload_tie)
    assert snap_tie is not None
    assert snap_tie.my_player is not None
    assert snap_tie.my_player.champion_name == "金克丝"


def test_parse_allgamedata_colliding_bare_names_excluded_from_event_lookup():
    payload = {
        "activePlayer": {"riotId": "SameName#11111", "currentGold": 1200.0},
        "gameData": {"gameTime": 240.0},
        "allPlayers": [
            _make_player(
                riot_id="SameName#11111",
                summoner_name="SameName",
                champ="金克丝",
                raw_champ="game_character_displayname_Jinx",
                team="ORDER",
            ),
            _make_player(
                riot_id="SameName#22222",
                summoner_name="SameName",
                champ="劫",
                raw_champ="game_character_displayname_Zed",
                team="ORDER",
            ),
            _make_player(
                riot_id="EnemySolo#33333",
                summoner_name="EnemySolo",
                champ="亚托克斯",
                raw_champ="game_character_displayname_Aatrox",
                team="CHAOS",
            ),
        ],
        "events": {
            "Events": [
                # Bare colliding name in event MUST NOT resolve to me or leak PII
                {
                    "EventID": 1,
                    "EventName": "ChampionKill",
                    "EventTime": 100.0,
                    "KillerName": "SameName",
                    "VictimName": "EnemySolo",
                    "Assisters": ["SameName"],
                },
                # Full gameName#tagLine resolves cleanly to exact player (teammate Zed, NOT me)
                {
                    "EventID": 2,
                    "EventName": "ChampionKill",
                    "EventTime": 120.0,
                    "KillerName": "SameName#22222",
                    "VictimName": "EnemySolo#33333",
                    "Assisters": ["SameName#11111"],
                },
                # Full ID for me as victim, plus unmatched colliding tag must not fall back
                {
                    "EventID": 3,
                    "EventName": "ChampionKill",
                    "EventTime": 140.0,
                    "KillerName": "SameName#99999",
                    "VictimName": "SameName#11111",
                },
            ]
        },
    }
    snap = parse_allgamedata(payload)
    assert snap is not None
    ev1, ev2, ev3 = snap.raw_events

    assert ev1["killer_hero"] == ""
    assert ev1["killer_is_me"] is False
    assert ev1["killer_is_ally"] is False
    assert ev1["assister_is_me"] is False
    assert ev1["victim_hero"] == "Aatrox"
    assert ev1["victim_is_me"] is False

    assert ev2["killer_hero"] == "Zed"
    assert ev2["killer_is_me"] is False
    assert ev2["killer_is_ally"] is True
    assert ev2["victim_hero"] == "Aatrox"
    assert ev2["assister_heroes"] == ["Jinx"]
    assert ev2["assister_is_me"] is True

    assert ev3["killer_hero"] == ""
    assert ev3["killer_is_me"] is False
    assert ev3["victim_hero"] == "Jinx"
    assert ev3["victim_is_me"] is True
