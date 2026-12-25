# -*- coding: utf-8 -*-
"""老年慢病一日三餐安排引擎
输入：老人档案 + 疾病 + 检验值 + 医生医嘱文本
输出：一日三餐+加餐、营养素核算、服药时间轴、提示与冲突说明

核心求解：线性整数规划（scipy.optimize.milp / HiGHS）
"""
import os, re, csv, math, time
import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds

try:
    from .validation import ValidationError, validate_profile
except ImportError:
    from validation import ValidationError, validate_profile

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "数据")

NUT_KEYS = ["kcal", "protein", "fat", "carb", "na", "k", "p", "ca", "fiber", "gi", "purine", "vitk"]
NUT_CN = {"kcal": "能量(kcal)", "protein": "蛋白质(g)", "fat": "脂肪(g)", "carb": "碳水(g)",
          "na": "钠(mg)", "k": "钾(mg)", "p": "磷(mg)", "ca": "钙(mg)",
          "fiber": "膳食纤维(g)", "gi": "血糖生成指数", "purine": "嘌呤(mg)", "vitk": "维生素K(μg)"}

# 食物质地分级：1 普通，2 软食，3 半流质，4 流质。
# 数值越大越细软；按“至少这么软”筛选。
TEXTURE_LABELS = {1: "普通", 2: "软食", 3: "半流质", 4: "流质"}
TEXTURE_WORD_LEVEL = {"普食": 1, "普通": 1, "软食": 2, "糊状": 3, "半流质": 3, "流食": 4, "流质": 4, "管饲": 4}

# ---------- 疾病 → 目标调整 ----------
DISEASES = {
    "hypertension": "高血压", "diabetes": "2型糖尿病", "dyslipidemia": "高脂血症",
    "ckd": "慢性肾病", "gout": "高尿酸/痛风", "osteoporosis": "骨质疏松",
    "constipation": "便秘", "chd": "冠心病/心衰", "dysphagia": "吞咽困难/咀嚼差",
    "anemia": "贫血", "sarcopenia": "肌少症", "stroke": "脑卒中后",
}

# 当前不适与急性问题，可与慢性病任意组合
CONDITIONS = {
    "fever": "发热", "cold": "感冒/上感", "cough": "咳嗽", "sore_throat": "咽痛",
    "loss_appetite": "食欲差", "nausea": "恶心", "vomiting": "呕吐", "diarrhea": "腹泻",
    "edema": "水肿", "postop": "术后恢复期", "dental_pain": "牙痛/口腔不适",
    "dyspepsia": "胃胀/消化不良",
}

# 药物库：名称、别名、服用时机、饮食相关提示
DRUGS = [
    {"name": "华法林", "alias": ["华法林", "华法令"], "timing": "固定时间，每日一次",
     "note": "维生素K摄入需保持稳定，绿叶菜不宜忽多忽少", "tag": "warfarin"},
    {"name": "左甲状腺素", "alias": ["左甲状腺素", "优甲乐", "雷替斯"], "timing": "晨起空腹，早餐前30-60分钟",
     "note": "与钙剂、铁剂、豆浆牛奶间隔4小时以上", "tag": "levothyroxine"},
    {"name": "二甲双胍", "alias": ["二甲双胍", "格华止"], "timing": "随餐或餐后即服",
     "note": "减少胃肠反应，随第一口饭或餐后服", "tag": "metformin"},
    {"name": "阿卡波糖", "alias": ["阿卡波糖", "拜唐苹"], "timing": "随第一口饭嚼服",
     "note": "必须与主食同服才有效", "tag": "acarbose"},
    {"name": "阿司匹林", "alias": ["阿司匹林", "拜阿司匹灵"], "timing": "餐后服",
     "note": "肠溶片餐后服可减少胃刺激", "tag": "aspirin"},
    {"name": "他汀", "alias": ["阿托伐他汀", "瑞舒伐他汀", "辛伐他汀", "他汀"], "timing": "睡前服",
     "note": "避免大量西柚汁", "tag": "statin"},
    {"name": "阿仑膦酸钠", "alias": ["阿仑膦酸钠", "福善美"], "timing": "晨起空腹，200ml温水，服后直立30分钟",
     "note": "服后30分钟内不进食、不躺卧", "tag": "bisphosphonate"},
    {"name": "钙剂", "alias": ["碳酸钙", "钙尔奇", "葡萄糖酸钙"], "timing": "餐后服",
     "note": "与铁剂、甲状腺素间隔服用，避免与菠菜同餐", "tag": "calcium"},
    {"name": "铁剂", "alias": ["琥珀酸亚铁", "硫酸亚铁", "铁剂"], "timing": "餐前或两餐之间",
     "note": "避免与牛奶、浓茶、钙剂同服", "tag": "iron"},
    {"name": "地高辛", "alias": ["地高辛"], "timing": "固定时间",
     "note": "高纤维饮食可能影响吸收，宜与餐间隔", "tag": "digoxin"},
    {"name": "ACEI/ARB类", "alias": ["依那普利", "缬沙坦", "氯沙坦", "贝那普利", "培哚普利"], "timing": "晨起固定时间",
     "note": "升高血钾，需限制高钾食物", "tag": "acei"},
    {"name": "螺内酯", "alias": ["螺内酯", "安体舒通"], "timing": "晨起", "note": "保钾利尿剂，警惕高钾", "tag": "acei"},
    {"name": "噻嗪类利尿剂", "alias": ["氢氯噻嗪", "吲达帕胺"], "timing": "晨起（避免夜间排尿）",
     "note": "可能低钾，适量富钾食物", "tag": "diuretic"},
    {"name": "袢利尿剂", "alias": ["呋塞米", "托拉塞米"], "timing": "晨起（避免夜间排尿）",
     "note": "可能低钾，注意补水和电解质", "tag": "diuretic"},
    {"name": "格列美脲", "alias": ["格列美脲", "格列齐特", "格列吡嗪"], "timing": "早餐前",
     "note": "有低血糖风险，需按时进餐，随身备糖", "tag": "sulfonylurea"},
    {"name": "胰岛素", "alias": ["胰岛素", "诺和灵", "门冬胰岛素"], "timing": "按医嘱，多与餐前注射",
     "note": "注射后必须按时进餐，防低血糖", "tag": "insulin"},
    {"name": "奥美拉唑", "alias": ["奥美拉唑", "泮托拉唑", "雷贝拉唑"], "timing": "晨起空腹",
     "note": "餐前30分钟服用", "tag": "ppi"},
]

TEXTURE_RULES = [("鼻饲", "管饲"), ("糊状", "糊状"), ("半流", "半流质"), ("流食", "流质"), ("软食", "软食")]

DIET_KEYWORDS = {
    "low_salt": ["低盐", "低钠", "限盐", "少盐", "淡食"],
    "low_fat": ["低脂", "少油", "低胆固醇"],
    "dm_diet": ["糖尿病饮食", "控糖饮食", "低糖"],
    "low_protein": ["低蛋白", "优质低蛋白", "限蛋白"],
    "low_k": ["低钾", "限钾"],
    "low_p": ["低磷", "限磷"],
    "low_purine": ["低嘌呤", "痛风饮食"],
    "small_meal": ["少量多餐", "少食多餐"],
    "fluid_limit": ["限水", "限制液体"],
}

CONDITION_KEYWORDS = {
    "fever": ["发热", "发烧", "高热"],
    "cold": ["感冒", "上呼吸道感染", "上感"],
    "cough": ["咳嗽"],
    "sore_throat": ["咽痛", "嗓子疼", "咽喉痛"],
    "loss_appetite": ["食欲差", "不想吃", "进食少"],
    "nausea": ["恶心"],
    "vomiting": ["呕吐"],
    "diarrhea": ["腹泻", "拉肚子"],
    "edema": ["水肿", "浮肿"],
    "postop": ["术后", "术后恢复"],
    "dental_pain": ["牙痛", "口腔溃疡", "口腔不适"],
    "dyspepsia": ["胃胀", "消化不良"],
}


def load_foods():
    foods = {}
    with open(os.path.join(DATA, "foods.csv"), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            foods[r["名称"]] = {k: float(r[k]) for k in ["kcal", "蛋白", "脂肪", "碳水", "钠", "钾", "磷", "钙", "纤维", "GI", "嘌呤", "维K"]}
            foods[r["名称"]]["软食"] = int(r["软食"])
            foods[r["名称"]]["类别"] = r["类别"]
    return foods


def load_dishes(foods):
    """返回 dish: {name, cat, soft, items:[(food, g)], nut:{...}}"""
    dishes = []
    with open(os.path.join(DATA, "dishes.csv"), encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            items, nut = [], {k: 0.0 for k in NUT_KEYS}
            ok = True
            for part in r["配方"].split(";"):
                if not part.strip():
                    continue
                name, g = part.split(":")
                name, g = name.strip(), float(g)
                if name not in foods:
                    ok = False
                    break
                items.append((name, g))
                fd = foods[name]
                m = g / 100.0
                nut["kcal"] += fd["kcal"] * m
                nut["protein"] += fd["蛋白"] * m
                nut["fat"] += fd["脂肪"] * m
                nut["carb"] += fd["碳水"] * m
                nut["na"] += fd["钠"] * m
                nut["k"] += fd["钾"] * m
                nut["p"] += fd["磷"] * m
                nut["ca"] += fd["钙"] * m
                nut["fiber"] += fd["纤维"] * m
                nut["purine"] += fd["嘌呤"] * m
                nut["vitk"] += fd["维K"] * m
                nut["gi"] += fd["GI"] * fd["碳水"] * m
            if not ok:
                continue
            nut["gi"] = nut["gi"] / nut["carb"] if nut["carb"] > 0.5 else 0
            texture = int(r.get("质地等级") or (2 if r["软食"] == "1" else 1))
            dishes.append({"name": r["名称"], "cat": r["类别"], "soft": int(r["软食"]),
                           "texture": texture, "items": items, "nut": nut,
                           "note": r["口味说明"]})
    return dishes


# ---------- 医嘱解析 ----------
def parse_orders(text):
    """从医生医嘱/处方文本中抽取饮食医嘱、药物、质地要求"""
    text = text or ""
    diets, meds, textures, extra, conditions = [], [], [], [], []
    for key, kws in DIET_KEYWORDS.items():
        for kw in kws:
            if kw in text:
                diets.append(key)
                break
    for kw, label in TEXTURE_RULES:
        if kw in text:
            textures.append(label)
            break
    for code, keywords in CONDITION_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            conditions.append(code)
    for d in DRUGS:
        for a in d["alias"]:
            if a in text:
                seg = text[max(0, text.find(a) - 6): text.find(a) + 40]
                dose = re.search(r"(\d+(?:\.\d+)?\s*(?:mg|g|μg|ug|片|粒|ml|mL|IU))", seg)
                freq = ""
                for f_kw, f_cn in [("qd", "每日1次"), ("bid", "每日2次"), ("tid", "每日3次"),
                                   ("qn", "每晚1次"), ("qod", "隔日1次")]:
                    if re.search(rf"\b{f_kw}\b", text, re.I):
                        if f_kw in seg.lower():
                            freq = f_cn
                            break
                for f_cn in ["每日一次", "每日1次", "一天一次", "每日两次", "每日2次", "一天两次",
                             "每日三次", "每日3次", "每晚", "隔日"]:
                    if f_cn in seg:
                        freq = f_cn
                        break
                meds.append({"name": a, "class": d["name"], "dose": dose.group(1) if dose else "",
                             "freq": freq, "timing": d["timing"], "note": d["note"], "tag": d["tag"]})
                break
    for kw in ["戒烟", "戒酒", "限酒", "多饮水", "适量运动", "监测血压", "监测血糖", "复查"]:
        if kw in text:
            extra.append(kw)
    # 去重
    seen, uniq = set(), []
    for m in meds:
        if m["name"] not in seen:
            seen.add(m["name"])
            uniq.append(m)
    return {
        "diets": list(dict.fromkeys(diets)),
        "meds": uniq,
        "textures": textures,
        "extra": extra,
        "conditions": conditions,
    }


# ---------- 目标计算 ----------
def compute_targets(p, diseases, labs, orders, conditions):
    """p: age,sex,height,weight,activity ; 返回目标上下限"""
    A, S, H, W = float(p.get("age", 75)), p.get("sex", "male"), float(p.get("height", 165)), float(p.get("weight", 60))
    act = float(p.get("activity", 1.3))
    bmr = 10 * W + 6.25 * H - 5 * A + (5 if S == "male" else -161)
    kcal = bmr * act
    bmi = W / (H / 100) ** 2
    if bmi >= 28:
        kcal *= 0.9
    if "sarcopenia" in diseases or "stroke" in diseases:
        kcal = max(kcal, bmr * 1.3)   # 防营养不良
    kcal = max(kcal, 1200)

    # 蛋白：优先用 eGFR 定档，其次按疾病
    ckd_stage = int(labs.get("ckd_stage", 0) or 0)
    egfr = labs.get("egfr")
    if "ckd" in diseases:
        if egfr:
            per_kg = 0.6 if float(egfr) < 30 else (0.7 if float(egfr) < 60 else 0.8)
        else:
            per_kg = 0.6 if ckd_stage >= 4 else 0.7
        pro_lo, pro_hi = per_kg * W, (per_kg + 0.1) * W
    elif "sarcopenia" in diseases:
        pro_lo, pro_hi = 1.0 * W, 1.2 * W
    elif "gout" in diseases:
        pro_lo, pro_hi = 0.8 * W, 1.0 * W
    else:
        pro_lo, pro_hi = 0.9 * W, 1.2 * W
    if (
        {"fever", "cold", "postop"} & set(conditions)
        and "ckd" not in diseases
        and "low_protein" not in orders["diets"]
    ):
        pro_lo = max(pro_lo, min(pro_hi, 1.0 * W))

    # 钠
    na = 1500 if (
        ({"hypertension", "chd", "ckd"} & set(diseases))
        or "low_salt" in orders["diets"]
        or "edema" in conditions
    ) else 2000
    # 钾：按疾病/药物/检验值分档
    k = 3000
    if "ckd" in diseases or any(m["tag"] == "acei" for m in orders["meds"]) or "low_k" in orders["diets"]:
        k = 2500
    sk = labs.get("k")
    if sk:
        sk = float(sk)
        k = 2000 if sk > 5.0 else (2500 if sk >= 4.5 else 3000)
    if any(m["tag"] == "diuretic" for m in orders["meds"]) and "ckd" not in diseases:
        k = 3500
    # 磷
    p_max = 800 if ("ckd" in diseases or "low_p" in orders["diets"]) else 1200
    sp = labs.get("p")
    if sp and float(sp) > 1.45:
        p_max = 800
    # 钙：在服钙剂时，膳食只承担一部分，其余由补充剂提供
    on_calcium = any(m["tag"] == "calcium" for m in orders["meds"])
    if "osteoporosis" in diseases:
        ca_min = 500 if on_calcium else 1000
    else:
        ca_min = 500 if on_calcium else 700
    # 纤维：CKD 限钾时蔬菜受限，纤维目标需下调到现实区间
    if "ckd" in diseases:
        fiber_min = 18
    elif {"diabetes", "constipation"} & set(diseases):
        fiber_min = 25
    else:
        fiber_min = 15
    if {"diarrhea", "dyspepsia"} & set(conditions):
        fiber_min = min(fiber_min, 12)
    # 嘌呤
    purine_max = 300 if ("gout" in diseases or "low_purine" in orders["diets"]) else 600
    # 维K（华法林需稳定）
    vitk = (200, 400) if any(m["tag"] == "warfarin" for m in orders["meds"]) else None

    t = {
        "kcal": (kcal * 0.9, kcal * 1.1),
        "protein": (pro_lo, pro_hi),
        "na": (0, na), "k": (0, k), "p": (0, p_max), "purine": (0, purine_max),
        "ca": (ca_min, 2000), "fiber": (fiber_min, 60),
    }
    if vitk:
        t["vitk"] = vitk
    return {"targets": t, "kcal": kcal, "bmi": round(bmi, 1), "bmr": round(bmr), "weight": W}


# ---------- 求解 ----------
SLOTS = [
    ("早餐", "主食"), ("早餐", "蛋奶"), ("午餐", "主食"), ("午餐", "荤菜"), ("午餐", "素菜"),
    ("晚餐", "主食"), ("晚餐", "荤菜"), ("晚餐", "素菜"), ("上午加餐", "加餐"), ("下午加餐", "加餐"),
]
SLOT_TIME = {"早餐": "07:30", "上午加餐": "10:00", "午餐": "12:00", "下午加餐": "15:30", "晚餐": "18:00"}


class CandidateUnavailable(Exception):
    """忌口或食物形态导致某个餐位无候选菜品。"""


def _dish_is_excluded(dish, exclusions):
    searchable = [dish["name"]] + [name for name, _ in dish["items"]]
    for keyword in exclusions:
        if any(keyword in name or name in keyword for name in searchable):
            return True
    return False


def build_candidates(dishes, diseases, orders, texture_level, exclusions, hard_exclude=()):
    """按质地档位筛选候选菜品（1 普通=不限，2 软食，3 半流质，4 流质），返回候选与放宽提示。"""
    cands, warnings = [], []
    for mi, (meal, cat) in enumerate(SLOTS):
        if cat == "加餐":
            pool = [d for d in dishes if d["cat"] in ("加餐", "蛋奶")]
        else:
            pool = [d for d in dishes if d["cat"] == cat]
        if texture_level == 2:
            pool = [d for d in pool if d["soft"] == 1] or pool
        elif texture_level >= 3:
            chosen = None
            for lv in range(texture_level, 1, -1):
                cand_lv = [d for d in pool if d.get("texture", 2) >= lv]
                if cand_lv:
                    chosen = cand_lv
                    if lv < texture_level:
                        warnings.append(
                            f"{meal}的“{cat}”缺少{TEXTURE_LABELS[texture_level]}菜品，已按"
                            f"{TEXTURE_LABELS[lv]}提供，请切碎、煮软或打成糊。")
                    break
            if chosen is None:
                chosen = [d for d in pool if d["soft"] == 1] or pool
                warnings.append(
                    f"{meal}的“{cat}”缺少{TEXTURE_LABELS[texture_level]}菜品，已按软食提供，"
                    "请切碎、煮软或打成糊。")
            pool = chosen
        if cat == "主食" and ("diabetes" in diseases or "dm_diet" in orders["diets"]):
            pool = [d for d in pool if d["nut"]["gi"] <= 70] or pool
        if "gout" in diseases or "low_purine" in orders["diets"]:
            pool = [d for d in pool if d["nut"]["purine"] <= 90] or pool
        if exclusions:
            pool = [d for d in pool if not _dish_is_excluded(d, exclusions)]
        if hard_exclude:
            kept = [d for d in pool if d["name"] not in hard_exclude]
            if kept:
                pool = kept
            else:
                warnings.append(
                    f"{meal}的“{cat}”菜品在最近一天已用过且没有替代，本次允许重复以保持可行。")
        if not pool:
            raise CandidateUnavailable(f"{meal}的“{cat}”在忌口或食物形态限制下没有可选菜品")
        cands.append(pool)
    return cands, warnings


def solve_day(dishes, targets, diseases, orders, texture_level, exclusions=(), recent=None):
    t0 = time.time()
    recent = recent or {}
    hard = set(recent.get("hard") or [])
    recent_counts = recent.get("soft") or {}
    cands, texture_warnings = build_candidates(
        dishes, diseases, orders, texture_level, exclusions, hard_exclude=hard)

    # 变量布局：每个 slot 的 (z, n) 对
    idx, var = [], 0
    for mi, pool in enumerate(cands):
        pairs = []
        for d in pool:
            pairs.append((var, var + 1))   # z, n
            var += 2
        idx.append(pairs)
    n_var = var
    # 辅助变量：软约束偏差
    soft = []
    for key in ["kcal_lo", "kcal_hi", "pro_lo", "ca_lo", "fiber_lo", "vitk_lo", "vitk_hi"]:
        soft.append((key, n_var)); n_var += 1

    lb = np.zeros(n_var); ub = np.full(n_var, np.inf)
    integrality = np.zeros(n_var)
    for mi, pairs in enumerate(idx):
        for (zi, ni) in pairs:
            ub[zi] = 1; integrality[zi] = 1
            ub[ni] = 4; integrality[ni] = 1

    A, bl, bu = [], [], []
    # 每个 slot 选且仅选一道
    for mi, pairs in enumerate(idx):
        row = np.zeros(n_var)
        for (zi, ni) in pairs:
            row[zi] = 1
        A.append(row); bl.append(1); bu.append(1)
    # 若选中至少要吃 0.5 份；份数上限 2.0 份
    for mi, pairs in enumerate(idx):
        for (zi, ni) in pairs:
            row = np.zeros(n_var); row[ni] = 1; row[zi] = -4
            A.append(row); bl.append(-np.inf); bu.append(0)
            row = np.zeros(n_var); row[ni] = 1; row[zi] = -1
            A.append(row); bl.append(0); bu.append(np.inf)
    # 不重样：同类不同餐（半流质/流质可选菜品少，允许少量重复）
    repeat_limit = 1 if texture_level < 3 else (2 if texture_level == 3 else 3)
    for cat, ms in [("主食", [0, 2, 5]), ("荤菜", [3, 6]), ("素菜", [4, 7]), ("加餐", [8, 9])]:
        pool = cands[ms[0]]
        for d in pool:
            name = d["name"]
            row = np.zeros(n_var); hit = False
            for mi in ms:
                for d2, (zi, ni) in zip(cands[mi], idx[mi]):
                    if d2["name"] == name:
                        row[zi] = 1; hit = True
            if hit:
                A.append(row); bl.append(-np.inf); bu.append(repeat_limit)

    # 营养素行
    def nut_row(key):
        row = np.zeros(n_var)
        for mi, (meal, cat) in enumerate(SLOTS):
            for d, (zi, ni) in zip(cands[mi], idx[mi]):
                row[ni] += d["nut"][key] * 0.5
        return row

    TN = {k: nut_row(k) for k in NUT_KEYS}
    # 分餐能量配比：早 20%+，午/晚各 28%+，加餐 3%-18%
    meal_slots = {"早餐": [0, 1], "午餐": [2, 3, 4], "晚餐": [5, 6, 7], "加餐": [8, 9]}
    lo_kcal = targets["kcal"][0]
    for meal, ms in meal_slots.items():
        row = np.zeros(n_var)
        for mi in ms:
            for d, (zi, ni) in zip(cands[mi], idx[mi]):
                row[ni] += d["nut"]["kcal"] * 0.5
        l, u = {"早餐": (0.18 * lo_kcal, np.inf), "午餐": (0.26 * lo_kcal, np.inf),
                "晚餐": (0.26 * lo_kcal, np.inf)}.get(meal, (0.03 * lo_kcal, 0.18 * lo_kcal))
        A.append(row); bl.append(l); bu.append(u)
    # 同一食材一天最多出现两次，避免一天吃两份粉丝这种荒唐搭配
    ing = {}
    for mi, (meal, cat) in enumerate(SLOTS):
        for d, (zi, ni) in zip(cands[mi], idx[mi]):
            for f, _ in d["items"]:
                ing.setdefault(f, []).append(zi)
    for f, zs in ing.items():
        if len(zs) >= 3:
            row = np.zeros(n_var)
            for zi in zs:
                row[zi] = 1
            A.append(row); bl.append(-np.inf); bu.append(2)
    # 硬约束
    for key in ["na", "k", "p", "purine"]:
        A.append(TN[key]); bl.append(0); bu.append(targets[key][1])
    A.append(TN["protein"]); bl.append(0); bu.append(targets["protein"][1])

    # 软约束：能量
    lo, hi = targets["kcal"]
    row = TN["kcal"].copy(); row[dict(soft)["kcal_lo"]] = 1
    A.append(row); bl.append(lo); bu.append(np.inf)
    row = TN["kcal"].copy(); row[dict(soft)["kcal_hi"]] = -1
    A.append(row); bl.append(-np.inf); bu.append(hi)
    # 蛋白下限
    row = TN["protein"].copy(); row[dict(soft)["pro_lo"]] = 1
    A.append(row); bl.append(targets["protein"][0]); bu.append(np.inf)
    # 钙、纤维下限
    row = TN["ca"].copy(); row[dict(soft)["ca_lo"]] = 1
    A.append(row); bl.append(targets["ca"][0]); bu.append(np.inf)
    row = TN["fiber"].copy(); row[dict(soft)["fiber_lo"]] = 1
    A.append(row); bl.append(targets["fiber"][0]); bu.append(np.inf)
    # 维K 区间（华法林）
    if "vitk" in targets:
        vlo, vhi = targets["vitk"]
        row = TN["vitk"].copy(); row[dict(soft)["vitk_lo"]] = 1
        A.append(row); bl.append(vlo); bu.append(np.inf)
        row = TN["vitk"].copy(); row[dict(soft)["vitk_hi"]] = -1
        A.append(row); bl.append(-np.inf); bu.append(vhi)

    # 目标函数
    W = {"kcal_lo": 3.0, "kcal_hi": 3.0, "pro_lo": 2.0, "ca_lo": 0.6, "fiber_lo": 0.5,
         "vitk_lo": 0.2, "vitk_hi": 0.2}
    c = np.zeros(n_var)
    for key, vi in soft:
        c[vi] = W[key]
    # 早餐主食偏好：粥、面点优于干饭
    pref = {"小米粥": -0.35, "全麦馒头": -0.3, "藕粉羹": -0.2, "杂粮饭": 0.25, "米饭": 0.3, "粉丝汤": 0.15}
    for d, (zi, ni) in zip(cands[0], idx[0]):
        c[zi] += pref.get(d["name"], 0)
    # 偏好 1 份（避免大份量），轻微
    for mi, pairs in enumerate(idx):
        for (zi, ni) in pairs:
            c[ni] = 0.02
    # 跨天重复惩罚：近 7 天已出现过的菜品尽量不再选；重复次数越多惩罚越高
    if recent_counts:
        for mi, pairs in enumerate(idx):
            for d, (zi, ni) in zip(cands[mi], idx[mi]):
                count = int(recent_counts.get(d["name"], 0) or 0)
                if count:
                    c[zi] += 40.0 * min(count, 3)

    res = milp(c=c, constraints=LinearConstraint(np.array(A), np.array(bl), np.array(bu)),
               integrality=integrality, bounds=Bounds(lb, ub),
               options={"time_limit": 5, "mip_rel_gap": 0.03})
    status_text = {0: "最优解", 1: "达到时间上限（当前可行解）",
                   2: "不可行", 3: "无界", 4: "其他问题"}.get(int(res.status), "未知状态")
    meta = {
        "solver": "scipy.optimize.milp (HiGHS)",
        "status": int(res.status),
        "status_text": status_text,
        "optimal": int(res.status) == 0,
        "message": str(res.message),
        "time_limit": 5,
        "mip_gap": round(float(getattr(res, "mip_gap", 0.0) or 0.0), 4),
        "nodes": int(getattr(res, "mip_node_count", 0) or 0),
        "objective": round(float(res.fun), 4) if getattr(res, "fun", None) is not None else None,
        "variables": int(n_var),
        "constraints": int(len(A)),
        "candidates": int(sum(len(pool) for pool in cands)),
        "elapsed": round(time.time() - t0, 2),
        "texture_level": int(texture_level),
        "texture_warnings": texture_warnings,
        "history_hard": len(hard),
        "history_soft": len(recent_counts),
    }
    if res.x is None:
        return None, meta
    x = res.x
    plan = []
    for mi, (meal, cat) in enumerate(SLOTS):
        for d, (zi, ni) in zip(cands[mi], idx[mi]):
            if x[zi] > 0.5:
                portions = x[ni] * 0.5
                nut = {k: round(d["nut"][k] * portions, 1) for k in NUT_KEYS}
                plan.append({"meal": meal, "slot": cat, "time": SLOT_TIME[meal],
                             "name": d["name"], "portion": round(portions, 1),
                             "nut": nut,
                             "gl": round(d["nut"]["gi"] * d["nut"]["carb"] * portions / 100.0, 1),
                             "soft": d["soft"], "texture": d.get("texture", 2),
                             "items": d["items"]})
    return plan, meta


def summarize(plan, targets):
    tot = {k: sum(p["nut"][k] for p in plan) for k in NUT_KEYS}
    # GI 用碳水加权重算
    carb = sum(p["nut"]["carb"] for p in plan if p["nut"]["gi"] > 0)
    tot["gi"] = round(sum(p["nut"]["gi"] * p["nut"]["carb"] for p in plan if p["nut"]["gi"] > 0) / carb, 1) if carb else 0
    tot["gl"] = round(sum(p.get("gl", 0.0) for p in plan), 1)
    checks = []
    for k, (lo, hi) in targets.items():
        v = tot.get(k, 0)
        status = "ok"
        if v > hi * 1.02:
            status = "high"
        elif v < lo * 0.98:
            status = "low"
        binding = False
        if status == "ok":
            if lo > 0 and v <= lo * 1.08:
                binding = True
            elif hi > 0 and v >= hi * 0.92:
                binding = True
        checks.append({"key": k, "label": NUT_CN[k], "value": round(v, 1),
                       "lo": round(lo, 1), "hi": round(hi, 1), "status": status,
                       "binding": binding, "ratio": round(v / hi, 3) if hi else 0})
    return tot, checks


def build_shopping(plan):
    shopping = {}
    for dish in plan:
        portions = dish["portion"]
        for food, grams in dish["items"]:
            shopping[food] = shopping.get(food, 0.0) + grams * portions
    return [
        {"name": name, "grams": round(grams, 1)}
        for name, grams in sorted(shopping.items(), key=lambda row: (-row[1], row[0]))
    ]


def build_timeline(orders, plan):
    tl = []
    meal_times = {"早餐": "07:30", "上午加餐": "10:00", "午餐": "12:00", "下午加餐": "15:30", "晚餐": "18:00"}
    for m in orders["meds"]:
        t = m["timing"]
        if "晨起" in t or "早餐前" in t:
            tm = "06:30" if "30" in t or "60" in t else "07:00"
        elif "随餐" in t or "第一口" in t:
            tm = "07:30"
        elif "餐后" in t:
            tm = "08:00"
        elif "睡前" in t:
            tm = "21:30"
        elif "餐前" in t:
            tm = "07:00"
        else:
            tm = "08:00"
        tl.append({"time": tm, "type": "药", "item": m["name"], "detail": f"{m['dose']} {m['freq']} · {t}", "note": m["note"]})
    for meal, tm in meal_times.items():
        names = [f"{p['name']}({p['portion']}份)" for p in plan if p["meal"] == meal]
        if names:
            tl.append({"time": tm, "type": "餐", "item": meal, "detail": "、".join(names), "note": ""})
    tl.sort(key=lambda r: r["time"])
    return tl


def generate(profile, recent=None):
    try:
        profile = validate_profile(profile)
    except ValidationError as exc:
        return {"ok": False, "invalid": True, "field": exc.field, "error": str(exc)}

    foods = load_foods()
    dishes = load_dishes(foods)
    diseases = profile.get("diseases", [])
    labs = profile.get("labs", {}) or {}
    orders = parse_orders(profile.get("orders", ""))
    conditions = list(dict.fromkeys(profile.get("conditions", []) + orders.get("conditions", [])))
    profile["conditions"] = conditions
    tinfo = compute_targets(profile, diseases, labs, orders, conditions)
    targets = tinfo["targets"]
    easy_digest = {
        "sore_throat", "dental_pain", "dyspepsia", "nausea",
        "vomiting", "diarrhea", "postop", "loss_appetite",
    }
    texture_level = int(profile.get("texture", 1) or 1)
    if "dysphagia" in diseases or bool(easy_digest & set(conditions)):
        texture_level = max(texture_level, 2)
    for word in orders["textures"]:
        texture_level = max(texture_level, TEXTURE_WORD_LEVEL.get(word, 1))
    texture_level = min(4, max(1, texture_level))
    texture_soft = texture_level >= 2

    notes, conflicts = [], []
    try:
        plan, meta = solve_day(dishes, targets, diseases, orders, texture_level,
                               profile["allergies"], recent=recent)
    except CandidateUnavailable as exc:
        return {"ok": False, "invalid": True, "field": "allergies", "error": str(exc)}
    if plan is None:
        relaxed = dict(targets)
        relaxed["purine"] = (0, 800 if "ckd" in diseases else 1000)
        relaxed["p"] = (0, 1200)
        try:
            plan, meta = solve_day(dishes, relaxed, diseases, orders, texture_level,
                                   profile["allergies"], recent=recent)
            if plan is not None:
                meta["relaxed"] = True
                conflicts.append("在当前约束下无可行解：已放宽嘌呤与磷的上限后重试")
        except CandidateUnavailable as exc:
            return {"ok": False, "invalid": True, "field": "allergies", "error": str(exc)}
    if plan is None and texture_level > 1:
        # 半流质/流质可选菜品少，营养约束下可能无解；逐档放宽到能找到可行解为止
        for fallback_level in range(texture_level - 1, 0, -1):
            try:
                plan, meta = solve_day(dishes, targets, diseases, orders, fallback_level,
                                       profile["allergies"], recent=recent)
            except CandidateUnavailable:
                continue
            if plan is not None:
                conflicts.append(
                    f"{TEXTURE_LABELS[texture_level]}质地可选菜品不足，已放宽为"
                    f"{TEXTURE_LABELS[fallback_level]}质地（固体食物请切碎煮软）。")
                texture_level = fallback_level
                meta["texture_relaxed"] = True
                break
        texture_soft = texture_level >= 2
    if plan is None and (recent or {}).get("hard"):
        # 极端情况下，避开昨天菜品可能导致无解；允许重复但保留近 7 天的软避让
        fallback = generate(profile, recent={"hard": [], "soft": (recent or {}).get("soft") or {}})
        if fallback.get("ok"):
            fallback.setdefault("notes", []).append(
                "为避开最近一天菜品，候选池不足；本次已允许部分重复以生成可行方案。")
        return fallback
    if plan is None:
        return {"ok": False, "error": "约束过于严格（多病共存下钠/钾/磷/能量互相冲突），请调整疾病或放宽医嘱",
                "orders": orders, "targets": targets}

    tot, checks = summarize(plan, targets)
    recent_names = set(((recent or {}).get("soft") or {}).keys())
    if recent_names:
        repeated = []
        for item in plan:
            if item["name"] in recent_names and item["name"] not in repeated:
                repeated.append(item["name"])
        if repeated:
            notes.append("已优先避开最近 7 天已保存方案中的菜品；受候选或约束限制，本次仍有重复："
                         + "、".join(repeated) + "。")
        else:
            notes.append("已自动避开最近 7 天已保存方案中的菜品。")

    # 提示
    if texture_soft:
        if texture_level >= 3:
            notes.append(
                f"已按{TEXTURE_LABELS[texture_level]}质地筛选：以粥、羹、汤、奶、豆浆等细软食物为主；"
                "固体菜品需切碎、煮烂或打成糊，进食时坐直并细嚼慢咽。")
        else:
            notes.append("已结合吞咽能力或当前症状筛选软食菜品；食物可切碎、煮软或打成糊，进食时坐直并细嚼慢咽。")
    for warning in dict.fromkeys(meta.get("texture_warnings", [])):
        notes.append(warning)
    for m in orders["meds"]:
        if m["tag"] == "warfarin":
            notes.append(f"【{m['name']}】绿叶菜（菠菜/油菜/西兰花）每日摄入量已控制在 {targets.get('vitk', (0,0))[0]:.0f}-{targets.get('vitk', (0,0))[1]:.0f} μg 之间，请保持每天差不多，不要忽多忽少。")
        if m["tag"] == "levothyroxine":
            notes.append(f"【{m['name']}】晨起空腹服用，30-60 分钟后再吃早餐；当天早餐避免牛奶/豆浆/钙片同时段。")
        if m["tag"] == "acei":
            notes.append(f"【{m['name']}】可能升高血钾，本方案已把钾限制在 {targets['k'][1]:.0f} mg 以内。")
        if m["tag"] == "metformin":
            notes.append(f"【{m['name']}】随第一口饭或餐后服，减少胃肠不适；避免空腹饮酒，长期服用可咨询医生是否监测维生素B12。")
        if m["tag"] == "statin":
            notes.append(f"【{m['name']}】按医嘱时间服用，避免大量西柚（葡萄柚）汁，以免影响部分他汀的代谢。")
        if m["tag"] == "aspirin":
            notes.append(f"【{m['name']}】肠溶片请餐后整片服，减少胃刺激；如出现黑便、持续胃痛或呕血请及时就医。")
        if m["tag"] == "diuretic":
            notes.append(f"【{m['name']}】可能引起低钾或脱水：本方案钾上限已按 {targets['k'][1]:.0f} mg 调整；如乏力、心悸、肌肉痉挛请复查电解质。")
        if m["tag"] == "ppi":
            notes.append(f"【{m['name']}】晨起餐前 30 分钟服；长期使用需按医嘱评估，必要时监测血镁和维生素B12。")
        if m["tag"] == "bisphosphonate":
            notes.append(f"【{m['name']}】晨起空腹用 200 ml 温水送服，服后保持直立 30 分钟；与钙剂、牛奶、铁剂分开服用。")
        if m["tag"] == "digoxin":
            notes.append(f"【{m['name']}】固定时间服；高纤维饮食可能影响吸收，尽量与餐间隔；出现恶心、黄视或心律明显变化请及时就医。")
        if m["tag"] == "acarbose":
            notes.append(f"【{m['name']}】必须随第一口饭嚼服；若发生低血糖，需用葡萄糖纠正（蔗糖起效慢）。")
        if m["tag"] == "sulfonylurea" or m["tag"] == "insulin":
            notes.append(f"【{m['name']}】有低血糖风险：必须按时进餐，随身携带糖块；出现心慌出冷汗立即测血糖。")
    if any(m["tag"] == "calcium" for m in orders["meds"]):
        total_ca = tot['ca'] + 240
        verdict = "达到骨质疏松推荐量" if total_ca >= 1000 else "仍低于骨质疏松推荐的 1000 mg，建议与医生讨论钙剂加量或补充维生素D"
        notes.append(f"膳食钙 {tot['ca']:.0f} mg + 钙剂（约 240 mg 元素钙）≈ {total_ca:.0f} mg，{verdict}。钙剂请餐后服，与铁剂、甲状腺素间隔 4 小时。")
    if targets["k"][1] <= 2000:
        notes.append(f"血钾偏高（{labs.get('k','未提供')} mmol/L），钾上限已压到 {targets['k'][1]:.0f} mg：主食与蔬菜优先选低钾品种（粉丝、大白菜、黄瓜、冬瓜），绿叶菜相应减量；蔬菜可先切小块焯水弃汤以减少钾。")
    if {"fever", "cold"} & set(conditions):
        temperature = labs.get("temperature")
        temp_text = f"当前体温 {float(temperature):.1f}℃。" if temperature else ""
        if temperature and float(temperature) >= 39:
            notes.append(f"{temp_text}属于高热，请尽快联系医生；本菜单只作为一般饮食参考。")
        else:
            notes.append(f"{temp_text}发热或感冒期间建议少量多次饮水，保证米粥、汤面等易消化食物和适量蛋白。")
        if (
            {"chd", "ckd"} & set(diseases)
            or "edema" in conditions
            or "fluid_limit" in orders["diets"]
        ):
            notes.append("同时存在心衰、肾病、水肿或医生要求限水时，不要自行大量喝水，按医生给出的每日液体上限执行。")
        else:
            notes.append("无医生限水要求时，全天可少量多次饮水约 1500-2000 ml；出汗、发热时根据口渴和尿色调整。")
    if {"cough", "sore_throat", "dental_pain"} & set(conditions):
        notes.append("咳嗽、咽痛或口腔不适时优先温软、少刺激食物，避免干硬、过烫和辛辣食物；本方案已尽量选择软食。")
    if {"nausea", "vomiting", "diarrhea"} & set(conditions):
        notes.append("恶心、呕吐或腹泻时先少量多次口服补液，再逐步恢复清淡软食。若无法进水、尿量明显减少、头晕或症状持续，应及时就医。")
    if "loss_appetite" in conditions:
        notes.append("食欲差时不必一次吃完，可把同一餐分成 2-3 次，优先吃够蛋白质和主食，避免只喝稀汤。")
    if "edema" in conditions:
        notes.append(f"已按水肿情况把钠限制在 {targets['na'][1]:.0f} mg 以内，同时监测体重、尿量和下肢水肿变化。")
    if "postop" in conditions:
        notes.append("术后恢复期优先保证蛋白质和能量，但必须服从外科医生对饮水、禁食、质地和活动的具体医嘱。")
    high = [c for c in checks if c["status"] != "ok"]
    if high:
        for c in high:
            if c["status"] == "high":
                notes.append(f"{c['label']} 达 {c['value']}，高于目标上限 {c['hi']}，建议减少对应食物或咨询营养师。")
            else:
                notes.append(f"{c['label']} 仅 {c['value']}，低于目标下限 {c['lo']}，可适当增加。")
    gl = float(tot.get("gl", 0.0))
    gl_limit = 100 if "diabetes" in diseases else 160
    gl_level = "低" if gl < 100 else ("中" if gl < 160 else "高")
    glycemic = {
        "gl": round(gl, 1),
        "level": gl_level,
        "limit": gl_limit,
        "diabetes": "diabetes" in diseases,
        "note": "血糖负荷 GL = GI × 碳水 / 100；" + (
            f"糖尿病建议全天控制在 {gl_limit} 以内。" if "diabetes" in diseases
            else "一般人群 <100 为低、100–160 为中、>160 为高。"),
    }
    if "diabetes" in diseases and gl > gl_limit:
        notes.append(f"全天血糖负荷 GL 约 {gl:.0f}（{gl_level}），高于糖尿病建议的 {gl_limit}，可适当减少主食份量或优先低GI主食。")

    bottlenecks = []
    for c in checks:
        if not c.get("binding"):
            continue
        side = "lower" if (c["lo"] > 0 and c["value"] <= c["lo"] * 1.08) else "upper"
        limit = c["lo"] if side == "lower" else c["hi"]
        bottlenecks.append({
            "key": c["key"], "label": c["label"], "value": c["value"],
            "limit": limit, "side": side,
            "text": f"{c['label']} {c['value']}（接近{'下限' if side == 'lower' else '上限'} {limit}）",
        })
    solver_summary = (
        f"HiGHS 在 {meta['elapsed']} 秒内求得{meta['status_text']}"
        f"（MIP gap {meta['mip_gap']:.1%}，{meta['variables']} 个变量 / {meta['constraints']} 条约束，"
        f"候选菜品池 {meta['candidates']} 个）。"
    )
    if bottlenecks:
        solver_summary += " 约束最紧的指标：" + "、".join(b["text"] for b in bottlenecks[:4]) + "。"
    if meta.get("relaxed"):
        solver_summary += " 首次未找到可行解，已放宽嘌呤/磷上限后重试。"
    if meta.get("texture_warnings"):
        solver_summary += " 部分餐位因半流质/流质可选菜品不足已适度放宽质地。"
    explain = {"solver": meta, "bottlenecks": bottlenecks, "summary": solver_summary}
    drug_guidance = [
        {"name": m["name"], "class": m.get("class", ""), "timing": m["timing"],
         "note": m["note"]}
        for m in orders["meds"]
    ]

    notes.append("本方案为营养辅助建议，不能替代医生和营养师的诊疗意见；出现水肿、乏力、食欲骤降请及时就医。")

    return {
        "ok": True, "orders": orders, "targets": {k: list(v) for k, v in targets.items()},
        "profile": {
            "name": profile["name"],
            "kcal": round(tinfo["kcal"]),
            "bmi": tinfo["bmi"],
            "bmr": tinfo["bmr"],
            "allergies": profile["allergies"],
            "conditions": conditions,
            "temperature": labs.get("temperature"),
            "texture": texture_level,
        },
        "plan": plan, "totals": {k: round(v, 1) for k, v in tot.items()},
        "shopping": build_shopping(plan),
        "checks": checks, "timeline": build_timeline(orders, plan),
        "notes": notes, "conflicts": conflicts,
        "texture": texture_soft, "texture_level": texture_level,
        "texture_label": TEXTURE_LABELS[texture_level],
        "glycemic": glycemic, "explain": explain, "drug_guidance": drug_guidance,
    }


if __name__ == "__main__":
    demo = {"age": 76, "sex": "male", "height": 168, "weight": 58, "activity": 1.3,
            "diseases": ["hypertension", "diabetes", "ckd", "osteoporosis"],
            "labs": {"ckd_stage": 3},
            "orders": "低盐低脂糖尿病饮食，优质低蛋白；二甲双胍0.5g bid 随餐；缬沙坦80mg qd；碳酸钙600mg qd 餐后"}
    r = generate(demo)
    print("目标:", r["targets"])
    print("\n餐次安排:")
    for p in r["plan"]:
        print(f"  {p['meal']:6s} {p['name']:12s} {p['portion']}份  {p['nut']['kcal']:.0f}kcal 蛋白{p['nut']['protein']:.1f}g 钠{p['nut']['na']:.0f} 钾{p['nut']['k']:.0f}")
    print("\n核算:")
    for c in r["checks"]:
        print(f"  {c['label']:14s} {c['value']:8.1f}  目标[{c['lo']},{c['hi']}]  {c['status']}")
