# -*- coding: utf-8 -*-
"""外部档案输入校验与规范化。"""
import math
import re


DISEASE_CODES = frozenset({
    "hypertension", "diabetes", "dyslipidemia", "ckd", "gout", "osteoporosis",
    "constipation", "chd", "dysphagia", "anemia", "sarcopenia", "stroke",
})

CONDITION_CODES = frozenset({
    "fever", "cold", "cough", "sore_throat", "loss_appetite", "nausea",
    "vomiting", "diarrhea", "edema", "postop", "dental_pain", "dyspepsia",
})


class ValidationError(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def _number(raw, field, label, low, high, integer=False):
    if raw is None or raw == "":
        raise ValidationError(field, f"请填写{label}")
    if isinstance(raw, bool):
        raise ValidationError(field, f"{label}格式不正确")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValidationError(field, f"{label}必须是数字") from None
    if not math.isfinite(value) or value < low or value > high:
        raise ValidationError(field, f"{label}应在 {low:g}-{high:g} 之间")
    if integer and not value.is_integer():
        raise ValidationError(field, f"{label}必须是整数")
    return int(value) if integer else value


def _optional_number(raw, field, label, low, high, integer=False):
    if raw is None or raw == "":
        return None
    return _number(raw, field, label, low, high, integer=integer)


def _normalize_allergies(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = re.split(r"[,，;；\n]+", raw)
    elif isinstance(raw, list):
        parts = raw
    else:
        raise ValidationError("allergies", "忌口食材格式不正确")

    allergies = []
    for item in parts:
        if not isinstance(item, str):
            raise ValidationError("allergies", "忌口食材格式不正确")
        value = item.strip()
        if not value:
            continue
        if len(value) > 20:
            raise ValidationError("allergies", "单个忌口食材不能超过 20 个字符")
        if value not in allergies:
            allergies.append(value)
    if len(allergies) > 20:
        raise ValidationError("allergies", "忌口食材最多填写 20 项")
    return allergies


def validate_profile(raw):
    if not isinstance(raw, dict):
        raise ValidationError("profile", "患者档案格式不正确")

    name = raw.get("name", "未命名")
    if not isinstance(name, str):
        raise ValidationError("name", "方案姓名格式不正确")
    name = name.strip() or "未命名"
    if len(name) > 30:
        raise ValidationError("name", "方案姓名不能超过 30 个字符")

    sex = raw.get("sex")
    if sex not in ("male", "female"):
        raise ValidationError("sex", "请选择有效性别")

    diseases_raw = raw.get("diseases", [])
    if not isinstance(diseases_raw, list):
        raise ValidationError("diseases", "疾病列表格式不正确")
    diseases = []
    for code in diseases_raw:
        if code not in DISEASE_CODES:
            raise ValidationError("diseases", "包含无法识别的疾病选项")
        if code not in diseases:
            diseases.append(code)

    conditions_raw = raw.get("conditions", [])
    if not isinstance(conditions_raw, list):
        raise ValidationError("conditions", "当前症状列表格式不正确")
    conditions = []
    for code in conditions_raw:
        if code not in CONDITION_CODES:
            raise ValidationError("conditions", "包含无法识别的当前症状")
        if code not in conditions:
            conditions.append(code)

    labs_raw = raw.get("labs", {})
    if labs_raw is None:
        labs_raw = {}
    if not isinstance(labs_raw, dict):
        raise ValidationError("labs", "检验值格式不正确")
    labs = {
        "egfr": _optional_number(labs_raw.get("egfr"), "labs", "eGFR", 1, 200),
        "k": _optional_number(labs_raw.get("k"), "labs", "血钾", 1.5, 8.0),
        "p": _optional_number(labs_raw.get("p"), "labs", "血磷", 0.2, 4.0),
        "temperature": _optional_number(
            labs_raw.get("temperature"), "labs", "体温", 34.0, 43.0
        ),
        "ckd_stage": _optional_number(
            labs_raw.get("ckd_stage"), "labs", "CKD 分期", 0, 5, integer=True
        ) or 0,
    }
    if labs["ckd_stage"] not in (0, 1, 2, 3, 4, 5):
        raise ValidationError("labs", "CKD 分期只能是 0-5 期")

    orders = raw.get("orders", "")
    if not isinstance(orders, str):
        raise ValidationError("orders", "医生医嘱格式不正确")
    orders = orders.strip()
    if len(orders) > 2000:
        raise ValidationError("orders", "医生医嘱不能超过 2000 个字符")

    texture_raw = raw.get("texture", 1)
    if texture_raw in (None, ""):
        texture_raw = 1
    try:
        texture = int(texture_raw)
    except (TypeError, ValueError):
        raise ValidationError("texture", "食物质地选项不正确")
    if texture not in (1, 2, 3, 4):
        raise ValidationError("texture", "食物质地只能是普通、软食、半流质或流质")

    return {
        "name": name,
        "age": _number(raw.get("age"), "age", "年龄", 40, 110),
        "sex": sex,
        "height": _number(raw.get("height"), "height", "身高", 120, 210),
        "weight": _number(raw.get("weight"), "weight", "体重", 25, 200),
        "activity": _number(raw.get("activity", 1.3), "activity", "活动量", 1.0, 1.8),
        "diseases": diseases,
        "conditions": conditions,
        "labs": labs,
        "orders": orders,
        "allergies": _normalize_allergies(raw.get("allergies", [])),
        "texture": texture,
    }
