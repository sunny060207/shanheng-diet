# -*- coding: utf-8 -*-
"""把一段自然语言病例解析成结构化档案。

示例输入：
    76 岁男；高血压 + 2 型糖尿病 + 慢性肾病 + 骨质疏松；eGFR 42、血钾 5.2；
    伴发热、咽痛；软食；忌口：海鲜
"""
import re

DISEASE_WORDS = [
    ("hypertension", ["高血压", "血压高"]),
    ("diabetes", ["2型糖尿病", "二型糖尿病", "糖尿病"]),
    ("dyslipidemia", ["高脂血症", "高血脂", "血脂高"]),
    ("ckd", ["慢性肾病", "肾功能不全", "肾病", "ckd"]),
    ("gout", ["高尿酸", "痛风"]),
    ("osteoporosis", ["骨质疏松", "骨量减少"]),
    ("constipation", ["便秘"]),
    ("chd", ["冠心病", "心力衰竭", "心衰", "心脏病"]),
    ("dysphagia", ["吞咽困难", "吞咽障碍", "咀嚼困难", "咀嚼差", "咀嚼能力差"]),
    ("anemia", ["贫血"]),
    ("sarcopenia", ["肌少症", "肌肉减少"]),
    ("stroke", ["脑卒中", "中风", "卒中后", "脑梗"]),
]

CONDITION_WORDS = [
    ("fever", ["发热", "发烧", "低热", "高热"]),
    ("cold", ["感冒", "上感", "上呼吸道感染"]),
    ("cough", ["咳嗽"]),
    ("sore_throat", ["咽痛", "嗓子痛", "喉咙痛", "咽喉痛"]),
    ("loss_appetite", ["食欲差", "食欲不振", "不想吃", "纳差"]),
    ("nausea", ["恶心"]),
    ("vomiting", ["呕吐"]),
    ("diarrhea", ["腹泻", "拉肚子"]),
    ("edema", ["水肿", "浮肿"]),
    ("postop", ["术后", "手术以后", "手术后"]),
    ("dental_pain", ["牙痛", "牙齿痛"]),
    ("dyspepsia", ["消化不良", "胃胀", "腹胀"]),
]

TEXTURES = ["糊状", "半流质", "流食", "软食", "普食"]

DEFAULT_HEIGHT = 165.0
DEFAULT_WEIGHT = 58.0


def _split_list(raw):
    parts = re.split(r"[、,，+/和及\s]+", raw)
    return [p.strip() for p in parts if p.strip()]


def parse_case_text(text):
    """返回 (profile, applied, missing)：profile 为可直接交给 validate_profile 的 dict。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("粘贴内容为空")

    low = text.lower()
    applied = []
    missing = []

    age = re.search(r"(\d{2,3})\s*(?:岁|周岁)", text)
    age = int(age.group(1)) if age else None
    if age:
        applied.append(f"年龄 {age} 岁")
    else:
        missing.append("年龄")

    if re.search(r"(?<![\u4e00-\u9fa5])女|女性|女士", text):
        sex = "female"
        applied.append("性别 女")
    elif "男" in text:
        sex = "male"
        applied.append("性别 男")
    else:
        sex = "female"
        missing.append("性别")

    height = re.search(r"(\d{3}(?:\.\d)?)\s*(?:cm|厘米|公分)", low)
    height = float(height.group(1)) if height else None
    weight = re.search(r"(\d{2,3}(?:\.\d)?)\s*(?:kg|公斤|千克)", low)
    weight = float(weight.group(1)) if weight else None
    if height:
        applied.append(f"身高 {height:g} cm")
    else:
        height = DEFAULT_HEIGHT
        missing.append("身高（已按 165 cm 估算）")
    if weight:
        applied.append(f"体重 {weight:g} kg")
    else:
        weight = DEFAULT_WEIGHT
        missing.append("体重（已按 58 kg 估算）")

    diseases = []
    for code, words in DISEASE_WORDS:
        if any(w in low for w in words):
            diseases.append(code)
    if diseases:
        applied.append("疾病 " + "、".join(
            dict((c, w[0]) for c, w in DISEASE_WORDS)[c] for c in diseases))

    conditions = []
    for code, words in CONDITION_WORDS:
        if any(w in low for w in words):
            conditions.append(code)
    if conditions:
        applied.append("当前症状 " + "、".join(
            dict((c, w[0]) for c, w in CONDITION_WORDS)[c] for c in conditions))

    labs = {}
    m = re.search(r"egfr\s*[:：=]?\s*(\d+(?:\.\d+)?)", low)
    if m:
        labs["egfr"] = float(m.group(1))
        applied.append(f"eGFR {labs['egfr']:g}")
    m = re.search(r"血钾\s*[:：=]?\s*([\d.]+)", text)
    if m:
        labs["k"] = float(m.group(1))
        applied.append(f"血钾 {labs['k']:g}")
    m = re.search(r"血磷\s*[:：=]?\s*([\d.]+)", text)
    if m:
        labs["p"] = float(m.group(1))
        applied.append(f"血磷 {labs['p']:g}")
    m = re.search(r"体温\s*[:：=]?\s*([\d.]+)", text)
    if m:
        labs["temperature"] = float(m.group(1))
        applied.append(f"体温 {labs['temperature']:g} ℃")

    allergies = []
    m = re.search(r"(?:忌口|过敏)\s*[:：]?\s*([^；;。\n]+)", text)
    if m:
        allergies = [x for x in _split_list(m.group(1)) if len(x) <= 20][:20]
        if allergies:
            applied.append("忌口 " + "、".join(allergies))

    textures = [t for t in TEXTURES if t in text]
    if textures:
        applied.append("食物质地 " + "、".join(textures))

    activity = 1.2 if ("卧床" in text or "卧床不起" in text) else 1.3

    profile = {
        "name": "粘贴录入",
        "age": age if age else 75,
        "sex": sex,
        "height": height,
        "weight": weight,
        "activity": activity,
        "diseases": diseases,
        "conditions": conditions,
        "labs": labs,
        "allergies": allergies,
        "orders": text,          # 原文整体交给医嘱解析，未识别的词会被忽略
    }
    if not age:
        missing.append("年龄（已按 75 岁估算）")
    return profile, applied, missing
