"""Offline Patch 26.24 item catalog, CN slang dictionary, and fuzzy search for HexBuildCalibrator."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
from pathlib import Path

from hex_helper.data.locale_pack import t2s_normalize
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.ui.pinyin_match import to_pinyin_initials

CATEGORY_COMPLETE = "complete"
CATEGORY_BOOTS = "boots"
CATEGORY_GUARDIAN = "guardian"
CATEGORY_COMPONENT = "component"

CATEGORY_LABELS: dict[str, str] = {
    CATEGORY_COMPLETE: "成装",
    CATEGORY_BOOTS: "鞋子",
    CATEGORY_GUARDIAN: "开局装",
    CATEGORY_COMPONENT: "过渡小件",
}

CATALOG_CATEGORY_OPTIONS: tuple[tuple[str, str], ...] = (
    ("all", "全部"),
    (CATEGORY_COMPLETE, "成装"),
    (CATEGORY_BOOTS, "鞋子"),
    (CATEGORY_GUARDIAN, "开局装"),
    (CATEGORY_COMPONENT, "过渡小件"),
)

_CATEGORY_ORDER: dict[str, int] = {
    CATEGORY_COMPLETE: 0,
    CATEGORY_BOOTS: 1,
    CATEGORY_GUARDIAN: 2,
    CATEGORY_COMPONENT: 3,
}

GUARDIAN_STARTER_IDS: tuple[str, ...] = ("2051", "3112", "3177", "3184")
COMPONENT_GW_800_IDS: tuple[str, ...] = ("3916", "3123", "3076")

ITEM_SLANG_ALIASES: dict[str, tuple[str, ...]] = {
    # AP / Mage
    "3089": ("帽子", "大帽", "死亡帽", "灭世帽"),
    "3157": ("金身", "沙漏", "中娅"),
    "3165": ("鬼书", "秘典", "AP重伤"),
    "6655": ("卢登", "卢登的回声", "卢登的伙伴"),
    "2503": ("火炬", "黑火炬", "黯炎"),
    "6653": ("大面具", "兰德里", "面具"),
    "4645": ("影焰", "法爆"),
    "4646": ("风暴狂涌", "电刑法杖", "风涌"),
    "3135": ("法穿棒", "虚空棒", "虚空杖"),
    "3137": ("蜕生", "回血法穿棒", "法穿花"),
    "3115": ("纳什", "纳什之牙"),
    "3100": ("巫妖", "巫妖之祸"),
    "6657": ("时光", "时光杖"),
    "3003": ("大天使", "炽天使", "炽天使之拥", "AP眼泪"),
    "3118": ("残疫", "大招火"),
    "4633": ("裂隙", "峡谷制造者", "全能吸血书"),
    "4629": ("星界", "星界驱驰"),
    "4628": ("视界", "视界专注"),
    "3116": ("冰杖", "瑞莱"),
    "3102": ("女妖", "女妖面纱"),
    "3152": ("火箭腰带", "推推棒", "腰带"),
    "3146": ("科技枪", "双吸枪", "枪刃"),
    "2510": ("黄昏与黎明", "耀光刀"),
    "3430": ("毁坏仪式", "法爆盾"),
    "8010": ("放血者", "AP黑切"),
    # Enchanter / Support
    "6617": ("月石", "月石再生器"),
    "3504": ("香炉", "炽热香炉"),
    "6616": ("流水", "水杖", "流水法杖"),
    "3107": ("救赎",),
    "6621": ("黎明核心", "黎明"),
    "4011": ("花晓", "花晓之剑", "奶剑"),
    "2526": ("耳语头环", "头环", "歌之权冠", "皇冠", "辅助眼泪"),
    "3222": ("坩埚", "米凯尔", "解控"),
    "2065": ("皇冠", "舒瑞娅", "加速球"),
    "4005": ("帝国", "帝国指令"),
    "6620": ("海力亚", "圣杯"),
    "2524": ("音管", "班德尔音管"),
    "3190": ("鸟盾", "钢铁烈阳"),
    "3109": ("骑士之誓", "基佬盾"),
    "3050": ("基克", "基克的聚合"),
    # Tank / HP
    "3065": ("绿甲", "振奋", "振奋盔甲"),
    "3068": ("日炎", "火甲", "日炎圣盾"),
    "6664": ("璀璨", "璀璨回响", "魔抗日炎"),
    "3084": ("心之钢", "钢", "大钢"),
    "3083": ("狂徒", "狂徒甲", "狂徒铠甲"),
    "3143": ("蓝盾", "兰顿", "兰顿之兆"),
    "3075": ("反甲", "反伤甲", "荆棘甲"),
    "3110": ("冰心", "冰霜之心"),
    "2502": ("无终恨意", "无终"),
    "2501": ("霸王血铠", "血铠"),
    "6665": ("贾修", "千变者", "千变者贾修"),
    "6662": ("冰拳", "冰脉", "冰脉护手"),
    "4401": ("自然", "自然之力", "魔抗甲"),
    "2504": ("败魔", "魔抗盾"),
    "3742": ("板甲", "亡板", "亡者的板甲"),
    "8020": ("深渊", "深渊面具"),
    "3119": ("凛冬", "凛冬之临", "末日寒冬", "肉眼泪"),
    "2525": ("护带", "原生质护带"),
    # Marksman / On-Hit / Crit
    "3153": ("破败", "王者", "破败王者之刃"),
    "3124": ("羊刀", "鬼索"),
    "3085": ("飓风", "分裂弓"),
    "3031": ("无尽", "无尽之刃"),
    "3072": ("饮血", "饮血剑"),
    "6676": ("收集者", "收割者"),
    "3087": ("电刀",),
    "3033": ("大轻语", "凡性", "重伤轻语", "AD重伤"),
    "3036": ("大轻语", "多米尼克", "领主", "穿甲弓"),
    "3302": ("界弓", "双修弓"),
    "3091": ("智慧末刃", "魔抗刀"),
    "3094": ("火炮", "疾射火炮"),
    "3095": ("岚切",),
    "3508": ("吸蓝刀", "夺萃", "夺萃之镰"),
    "3046": ("绿叉", "幻影", "幻影之舞"),
    "6672": ("海妖", "海妖杀手"),
    "6673": ("盾弓", "不朽盾弓"),
    "6675": ("迅刃", "烁刃", "纳沃利"),
    "3032": ("育恩塔尔", "荒野箭", "云台"),
    "2512": ("猎魔人", "弩箭"),
    "2522": ("实现器",),
    "2523": ("镜片", "C44"),
    "4004": ("幽魂弯刀",),
    # Fighter / Assassin / Bruiser
    "6695": ("蛇牙", "巨蛇", "破盾刀"),
    "6333": ("死舞", "死亡之舞"),
    "3053": ("血手", "斯特拉克"),
    "3071": ("黑切", "黑色切割者"),
    "6631": ("挺进", "挺进破坏者"),
    "3748": ("巨九", "巨型九头蛇"),
    "3074": ("贪欲", "贪九", "贪欲九头蛇"),
    "3078": ("三相", "三相之力"),
    "6610": ("焚天",),
    "3161": ("青龙刀", "朔极", "朔极之矛"),
    "3156": ("大饮魔刀", "饮魔刀"),
    "3139": ("水银刀", "水银弯刀", "弯刀"),
    "3142": ("幽梦", "樱花刀"),
    "3814": ("夜刃", "夜之锋刃", "AD女妖"),
    "6692": ("星蚀",),
    "6694": ("赛瑞尔达", "减速弓", "冰弓"),
    "6696": ("公理", "公理圆弧", "大招刀"),
    "6697": ("狂妄", "杀人刀"),
    "6698": ("亵渎", "亵渎九头蛇", "穿甲九头蛇"),
    "6699": ("电震", "电剑", "电震涡流剑"),
    "6609": ("链锯剑", "炼金朋克链锯剑", "战士重伤"),
    "3179": ("排眼刀", "黯影阔剑", "阔剑"),
    "3181": ("破舰", "破舰者"),
    "3073": ("刚壁", "海克斯注力刚壁"),
    "3039": ("阿塔玛", "粪叉"),
    "3004": ("魔宗", "魔切", "AD眼泪"),
    "2517": ("无穷饥渴", "饥渴"),
    # ARAM Guardian starters
    "2051": ("守护者号角", "号角", "守护者", "开局装"),
    "3112": ("守护者法球", "法球", "守护者", "开局装"),
    "3177": ("守护者之刃", "守护者剑", "守护者", "开局装"),
    "3184": ("守护者战锤", "战锤", "守护者", "开局装"),
    # 800G Grievous Wounds components
    "3916": ("800重伤", "800法强重伤", "AP小重伤", "小鬼书", "宝珠", "重伤小件"),
    "3123": ("800重伤", "800AD重伤", "AD小重伤", "小轻语", "死刑", "重伤小件"),
    "3076": ("800重伤", "800反甲", "小反甲", "背心", "重伤小件"),
    # 7 ARAM Tier-2 Boots
    "3006": ("攻速鞋", "狂战鞋", "二级鞋"),
    "3008": ("暴食鞋", "吸血鞋", "全能吸血鞋", "二级鞋"),
    "3009": ("三速鞋", "轻灵鞋", "二级鞋"),
    "3020": ("法穿鞋", "法鞋", "二级鞋"),
    "3047": ("护甲鞋", "布甲鞋", "物抗鞋", "铁板鞋", "二级鞋"),
    "3111": ("水银鞋", "魔抗鞋", "韧性鞋", "二级鞋"),
    "3158": ("CD鞋", "冷却鞋", "急速鞋", "减CD鞋", "明朗鞋", "二级鞋"),
}


@dataclass(frozen=True)
class CatalogItem:
    """Offline item entry available for selection in the 6-slot build editor."""

    item_id: str
    name: str
    gold: int
    category: str
    category_label: str
    aliases: tuple[str, ...]
    pinyin: str
    icon_path: Path | None


def _resolve_item_icon(
    seed_dir: Path,
    norm_id: str,
    raw_id: str,
    extra_icon_dirs: Sequence[Path],
) -> Path | None:
    candidates: list[Path] = [seed_dir / "icons" / "item" / f"{norm_id}.png"]
    if raw_id and raw_id != norm_id:
        candidates.append(seed_dir / "icons" / "item" / f"{raw_id}.png")
    for raw_dir in extra_icon_dirs:
        d = Path(raw_dir)
        candidates.append(d / f"{norm_id}.png")
        candidates.append(d / "item" / f"{norm_id}.png")
        if raw_id and raw_id != norm_id:
            candidates.append(d / f"{raw_id}.png")
            candidates.append(d / "item" / f"{raw_id}.png")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _load_json_dict(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _normalize_category_filter(category: str) -> str:
    c = str(category or "all").strip().lower()
    if c in ("", "all", "全部"):
        return "all"
    if c in ("complete", "complete_equipment", "成装"):
        return CATEGORY_COMPLETE
    if c in ("boots", "鞋子"):
        return CATEGORY_BOOTS
    if c in ("guardian", "开局装"):
        return CATEGORY_GUARDIAN
    if c in ("component", "过渡小件"):
        return CATEGORY_COMPONENT
    return c


class CalibratorItemCatalog:
    """Offline 26.24 item catalog covering complete items, Tier-2 boots, Guardians, and 800G GW."""

    def __init__(self, items: Sequence[CatalogItem]) -> None:
        self._by_id: dict[str, CatalogItem] = {}
        for item in items:
            if item.item_id not in self._by_id:
                self._by_id[item.item_id] = item
        self._ordered: list[CatalogItem] = sorted(
            self._by_id.values(),
            key=lambda it: (_CATEGORY_ORDER.get(it.category, 99), -it.gold, it.item_id),
        )
        # Precompute normalized searchable forms for deterministic fast UI filtering.
        self._search_index: list[tuple[CatalogItem, str, str, tuple[tuple[str, str], ...]]] = []
        for it in self._ordered:
            name_low = it.name.lower()
            name_fold = t2s_normalize(name_low).lower()
            alias_forms = tuple(
                (a.lower(), t2s_normalize(a.lower()).lower())
                for a in it.aliases
                if a.strip()
            )
            self._search_index.append((it, name_low, name_fold, alias_forms))

    @classmethod
    def from_bundled_seed(
        cls,
        seed_dir: Path,
        *,
        extra_icon_dirs: Sequence[Path] = (),
    ) -> CalibratorItemCatalog:
        base = Path(seed_dir)
        meta_path = base / "datasets" / "16.24" / "normal" / "item_metadata.json"
        item_meta = _load_json_dict(meta_path)
        if not item_meta:
            raise FileNotFoundError(f"Missing 16.24 item_metadata.json at {meta_path}")
        dd_raw = _load_json_dict(base / "static" / "ddragon_items.json")
        dd_data = dd_raw.get("data") if isinstance(dd_raw.get("data"), dict) else {}

        collected: dict[str, tuple[str, str, int, str]] = {}

        def _register(raw_id: str, cat: str, meta_entry: dict) -> None:
            norm_id = normalize_item_id(raw_id)
            if not norm_id:
                return
            meta_total = int(meta_entry.get("total") or 0)
            dd_entry = dd_data.get(raw_id) or dd_data.get(norm_id) or {}
            dd_total = int((dd_entry.get("gold") or {}).get("total") or 0)
            gold = meta_total if meta_total > 0 else dd_total
            name = str(meta_entry.get("name") or dd_entry.get("name") or norm_id).strip()
            existing = collected.get(norm_id)
            # Prefer exact 4-digit key only if present, otherwise keep 16.24 metadata entry.
            if existing is None or (raw_id == norm_id and existing[0] != norm_id):
                collected[norm_id] = (raw_id, name, gold, cat)

        # (a) All 108 complete_equipment items + (b) 7 Tier-2 boots strictly inside 16.24 item_metadata keys.
        for raw_key, meta_val in item_meta.items():
            if not isinstance(meta_val, dict):
                continue
            raw_s = str(raw_key).strip()
            cat_raw = str(meta_val.get("category") or "").strip()
            types = meta_val.get("types") or ()
            total = int(meta_val.get("total") or 0)
            if cat_raw == "complete_equipment":
                _register(raw_s, CATEGORY_COMPLETE, meta_val)
            elif "Boots" in types and total >= 900 and not raw_s.startswith("77"):
                _register(raw_s, CATEGORY_BOOTS, meta_val)

        # (c) 4 ARAM Guardian starters & (d) 3 800G GW components.
        for gid in GUARDIAN_STARTER_IDS:
            meta_val = item_meta.get(gid)
            if isinstance(meta_val, dict):
                _register(gid, CATEGORY_GUARDIAN, meta_val)
        for cid in COMPONENT_GW_800_IDS:
            meta_val = item_meta.get(cid)
            if isinstance(meta_val, dict):
                _register(cid, CATEGORY_COMPONENT, meta_val)

        catalog_items: list[CatalogItem] = []
        for norm_id, (raw_id, name, gold, cat) in collected.items():
            aliases = ITEM_SLANG_ALIASES.get(norm_id, ())
            pinyin = to_pinyin_initials(name)
            icon_path = _resolve_item_icon(base, norm_id, raw_id, extra_icon_dirs)
            catalog_items.append(
                CatalogItem(
                    item_id=norm_id,
                    name=name,
                    gold=gold,
                    category=cat,
                    category_label=CATEGORY_LABELS.get(cat, "其他"),
                    aliases=aliases,
                    pinyin=pinyin,
                    icon_path=icon_path,
                )
            )
        return cls(catalog_items)

    def get(self, item_id: str) -> CatalogItem | None:
        nid = normalize_item_id(item_id)
        return self._by_id.get(nid)

    def display_name(self, item_id: str) -> str:
        nid = normalize_item_id(item_id)
        hit = self._by_id.get(nid)
        if hit is not None:
            return hit.name
        return f"装备#{nid or str(item_id).strip()}"

    def all_items(self) -> list[CatalogItem]:
        return list(self._ordered)

    def search(
        self,
        query: str,
        *,
        category: str = "all",
        limit: int = 40,
    ) -> list[CatalogItem]:
        cat_filter = _normalize_category_filter(category)
        q_raw = str(query or "").strip().lower()
        max_n = max(1, int(limit)) if limit > 0 else len(self._ordered)

        if not q_raw:
            out = [
                it
                for it in self._ordered
                if cat_filter == "all" or it.category == cat_filter
            ]
            return out[:max_n]

        q_fold = t2s_normalize(q_raw).lower()
        q_norm_id = normalize_item_id(q_raw)
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in q_raw)
        q_py = "".join(ch for ch in q_raw if ch.isascii() and ch.isalnum()) if not has_cjk else ""

        scored: list[tuple[int, CatalogItem]] = []
        for it, name_low, name_fold, alias_forms in self._search_index:
            if cat_filter != "all" and it.category != cat_filter:
                continue

            best = 0
            # 1. Exact ID match
            if q_raw == it.item_id or q_norm_id == it.item_id:
                best = 1000
            # 2. Exact name or alias match
            elif q_raw == name_low or (q_fold and q_fold == name_fold):
                best = 920
            else:
                for a_low, a_fold in alias_forms:
                    if q_raw == a_low or (q_fold and q_fold == a_fold):
                        best = max(best, 880)
                        break

            # 3. Prefix match on name or alias
            if best < 800:
                if name_low.startswith(q_raw) or (q_fold and name_fold.startswith(q_fold)):
                    best = max(best, 780)
                else:
                    for a_low, a_fold in alias_forms:
                        if a_low.startswith(q_raw) or (q_fold and a_fold.startswith(q_fold)):
                            best = max(best, 740)
                            break

            # 4. Substring match on name or alias
            if best < 700:
                pos = name_low.find(q_raw)
                if pos < 0 and q_fold:
                    pos = name_fold.find(q_fold)
                if pos >= 0:
                    best = max(best, 640 - min(40, pos))
                else:
                    for a_low, a_fold in alias_forms:
                        apos = a_low.find(q_raw)
                        if apos < 0 and q_fold:
                            apos = a_fold.find(q_fold)
                        if apos >= 0:
                            best = max(best, 580 - min(40, apos))
                            break

            # 5. Pinyin initials match (name + aliases) for ASCII queries
            if best < 500 and q_py:
                if it.pinyin:
                    if it.pinyin == q_py:
                        best = max(best, 480)
                    elif it.pinyin.startswith(q_py):
                        best = max(best, 430)
                    else:
                        ppos = it.pinyin.find(q_py)
                        if ppos >= 0:
                            best = max(best, 340 - min(40, ppos))
                if best < 450:
                    for a_low, _ in alias_forms:
                        apy = to_pinyin_initials(a_low)
                        if not apy:
                            continue
                        if apy == q_py:
                            best = max(best, 450)
                            break
                        if apy.startswith(q_py):
                            best = max(best, 400)
                        else:
                            apos = apy.find(q_py)
                            if apos >= 0:
                                best = max(best, 310 - min(40, apos))

            # 6. Partial item_id substring
            if best == 0 and q_raw.isdigit() and q_raw in it.item_id:
                best = 200

            if best > 0:
                scored.append((best, it))

        scored.sort(
            key=lambda pair: (
                -pair[0],
                _CATEGORY_ORDER.get(pair[1].category, 99),
                -pair[1].gold,
                pair[1].item_id,
            )
        )
        return [it for _, it in scored[:max_n]]
