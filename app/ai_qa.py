# -*- coding: utf-8 -*-
"""AI 饮食问答：本地知识库检索（BM25）+ DeepSeek API 生成回答。

原则：知识库数据（食材、菜品、药物、营养目标规则）是事实依据；
大模型只负责把检索到的资料组织成通顺回答，不参与营养数值计算。
"""
import json
import math
import os
import re
import urllib.error
import urllib.request
from collections import Counter

try:
    from . import engine
except ImportError:
    import engine

DEFAULT_MODEL = "deepseek-chat"
WEB_MODEL = "deepseek-flash"
DEFAULT_BASE_URL = "https://api.deepseek.com"
CONFIG_PATH = None
_INDEX = None


def _config_file():
    return CONFIG_PATH


def load_config():
    cfg = {"api_key": "", "model": DEFAULT_MODEL, "web_model": WEB_MODEL,
           "base_url": DEFAULT_BASE_URL}
    path = _config_file()
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                cfg["api_key"] = str(raw.get("api_key") or "")
                cfg["model"] = str(raw.get("model") or DEFAULT_MODEL)
                cfg["web_model"] = str(raw.get("web_model") or WEB_MODEL)
                cfg["base_url"] = str(raw.get("base_url") or DEFAULT_BASE_URL)
        except Exception:
            pass
    env_key = os.environ.get("DEEPSEEK_API_KEY")
    if env_key:
        cfg["api_key"] = env_key
    cfg["model"] = os.environ.get("DEEPSEEK_MODEL") or cfg["model"] or DEFAULT_MODEL
    cfg["web_model"] = (os.environ.get("DEEPSEEK_WEB_MODEL")
                        or cfg["web_model"] or WEB_MODEL)
    cfg["base_url"] = os.environ.get("DEEPSEEK_BASE_URL") or cfg["base_url"] or DEFAULT_BASE_URL
    return cfg


def status():
    cfg = load_config()
    return {"configured": bool(cfg["api_key"]), "model": cfg["model"],
            "web_model": cfg["web_model"], "base_url": cfg["base_url"]}


def save_config(api_key, model=""):
    path = _config_file()
    if not path:
        raise RuntimeError("未配置 AI 配置文件路径")
    cfg = load_config()
    cfg["api_key"] = (api_key or "").strip()
    cfg["model"] = (model or "").strip() or DEFAULT_MODEL
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"api_key": cfg["api_key"], "model": cfg["model"],
                   "web_model": cfg["web_model"], "base_url": cfg["base_url"]},
                  handle, ensure_ascii=False, indent=2)


# ---------- 知识库 ----------
def _food_docs(foods):
    docs = []
    for name, f in foods.items():
        docs.append({
            "id": "food:" + name,
            "title": "食材：" + name,
            "text": (
                f"{name}（{f.get('类别', '')}）每 100 克：能量 {f['kcal']:.0f} kcal，"
                f"蛋白质 {f['蛋白']:.1f} g，脂肪 {f['脂肪']:.1f} g，碳水 {f['碳水']:.1f} g，"
                f"钠 {f['钠']:.0f} mg，钾 {f['钾']:.0f} mg，磷 {f['磷']:.0f} mg，钙 {f['钙']:.0f} mg，"
                f"膳食纤维 {f['纤维']:.1f} g，GI {f['GI']:.0f}，嘌呤 {f['嘌呤']:.0f} mg，"
                f"维生素 K {f['维K']:.0f} μg；{'适合软食' if f.get('软食') == 1 else '普通质地'}。"
            ),
        })
    return docs


def _dish_docs(dishes):
    docs = []
    for d in dishes:
        items = "、".join(f"{food} {grams:g} g" for food, grams in d["items"])
        nut = d["nut"]
        texture = engine.TEXTURE_LABELS.get(d.get("texture", 2), "软食")
        docs.append({
            "id": "dish:" + d["name"],
            "title": "菜品：" + d["name"],
            "text": (
                f"{d['name']}（{d['cat']}，{texture}）：一份配方为 {items}；"
                f"每份约 {nut['kcal']:.0f} kcal，蛋白质 {nut['protein']:.1f} g，"
                f"钠 {nut['na']:.0f} mg，钾 {nut['k']:.0f} mg，磷 {nut['p']:.0f} mg，"
                f"钙 {nut['ca']:.0f} mg，膳食纤维 {nut['fiber']:.1f} g，GI {nut['gi']:.0f}，"
                f"嘌呤 {nut['purine']:.0f} mg，维生素 K {nut['vitk']:.0f} μg。"
                f"{'适合软食。' if d.get('soft') == 1 else ''}{d.get('note', '')}"
            ),
        })
    return docs


def _texture_docs(dishes):
    docs = []
    for level in (2, 3, 4):
        label = engine.TEXTURE_LABELS.get(level, "")
        allowed = [f"{d['name']}（{d['cat']}）" for d in dishes
                   if d.get("texture", 2) >= level]
        docs.append({
            "id": f"rule:texture{level}",
            "title": f"规则：{label}可选菜品",
            "text": (f"按质地等级≥{level}（至少{label}）可选的菜品共 {len(allowed)} 道："
                     + "、".join(allowed) + "。流质可选菜品更少，荤菜不足时会自动放宽到半流质并提示。"),
        })
    return docs


def _rule_docs():
    return [
        {"id": "rule:energy-protein", "title": "规则：能量与蛋白质目标",
         "text": "能量用 Mifflin-St Jeor 公式：10×体重(kg)+6.25×身高(cm)-5×年龄+5（男）或-161（女），再乘活动系数；"
                 "BMI≥28 时乘 0.9；最低 1200 kcal。蛋白质：CKD 按 eGFR 分档：eGFR<30 为 0.6 g/kg，"
                 "30–59 为 0.7 g/kg，≥60 为 0.8 g/kg；无 eGFR 按 CKD 分期；肌少症/脑卒中后 1.0–1.2 g/kg；"
                 "痛风 0.8–1.0 g/kg；其他 0.9–1.2 g/kg。发热/感冒/术后且无 CKD 时至少保证 1.0 g/kg。"},
        {"id": "rule:sodium", "title": "规则：钠上限",
         "text": "高血压、冠心病/心衰、慢性肾病、低盐医嘱或水肿时，钠上限 1500 mg/天；其他情况 2000 mg/天。"},
        {"id": "rule:potassium", "title": "规则：钾上限",
         "text": "默认钾上限 3000 mg/天；CKD、ACEI/ARB、保钾利尿剂（螺内酯）或低钾医嘱：2500 mg；"
                 "血钾>5.0 mmol/L：2000 mg；血钾 4.5–5.0：2500 mg；血钾<4.5：3000 mg；"
                 "使用噻嗪类或袢利尿剂且无 CKD 时可放宽到 3500 mg。血钾偏高时优先选低钾主食和蔬菜，"
                 "绿叶菜可切小块焯水弃汤以减少钾。"},
        {"id": "rule:phosphorus", "title": "规则：磷上限",
         "text": "CKD、低磷医嘱或血磷>1.45 mmol/L 时，磷上限 800 mg/天；其他情况 1200 mg/天。"},
        {"id": "rule:calcium", "title": "规则：钙目标",
         "text": "骨质疏松且未服钙剂：膳食钙≥1000 mg；骨质疏松且在服钙剂：膳食钙≥500 mg（其余由补充剂提供）；"
                 "其他未服钙剂：≥700 mg；服钙剂时：≥500 mg。钙剂请餐后服，与铁剂、甲状腺素间隔 4 小时。"},
        {"id": "rule:fiber", "title": "规则：膳食纤维目标",
         "text": "CKD：膳食纤维≥18 g；糖尿病或便秘：≥25 g；其他≥15 g；腹泻或消化不良时下调到不超过 12 g。"},
        {"id": "rule:purine", "title": "规则：嘌呤上限",
         "text": "痛风或低嘌呤医嘱：嘌呤≤300 mg/天；其他情况≤600 mg/天。"},
        {"id": "rule:vitk", "title": "规则：维生素 K 与华法林",
         "text": "使用华法林时，维生素 K 目标 200–400 μg/天，并保持每天摄入大致稳定；"
                 "绿叶菜（菠菜、油菜、西兰花）不要忽多忽少。"},
        {"id": "rule:texture", "title": "规则：食物质地四级",
         "text": "质地等级：1 普通、2 软食、3 半流质、4 流质，按“至少这么软”筛选菜品。"
                 "软食按现有软食标记筛选；半流质/流质可选菜品不足时会逐级放宽并提示，固体菜品需切碎、煮软或打成糊。"},
        {"id": "rule:gl", "title": "规则：血糖负荷 GL",
         "text": "GI 为血糖生成指数；GL = GI × 可利用碳水(g) / 100。全天 GL：<100 为低，100–160 为中，"
                 ">160 为高；糖尿病建议全天 GL≤100。GL 是估算值，不能代替血糖监测。"},
        {"id": "rule:portion", "title": "规则：份量与搭配约束",
         "text": "每餐含主食、荤菜、素菜、蛋奶或加餐等餐位；每份 0.5–2.0 份；同一类菜品不同餐尽量不重样"
                 "（半流质/流质允许少量重复）；同一食材一天最多出现 2 次；"
                 "早餐、午餐、晚餐能量占比分别至少约 18%、26%、26%，加餐合计 3%–18%。"},
        {"id": "rule:safety", "title": "规则：安全边界",
         "text": "本系统是营养安排课程设计与辅助工具，不替代医生、药师或注册营养师的诊疗意见；"
                 "不能根据回答自行调整药物剂量；出现水肿、乏力、食欲骤降、黑便或意识变化等情况应及时就医。"},
    ]


def _build_docs():
    foods = engine.load_foods()
    dishes = engine.load_dishes(foods)
    docs = (_food_docs(foods) + _dish_docs(dishes) + _texture_docs(dishes)
            + _rule_docs())
    for drug in engine.DRUGS:
        docs.append({
            "id": "drug:" + drug["name"],
            "title": "药物：" + drug["name"],
            "text": (f"{drug['name']}（别名：{'、'.join(drug['alias'])}）："
                     f"建议服用时机：{drug['timing']}；饮食相关提示：{drug['note']}。"),
        })
    return docs


_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-zA-Z0-9]+")


def _tokens(text):
    text = (text or "").lower()
    tokens = _WORD_RE.findall(text)
    for seg in _CJK_RE.findall(text):
        tokens.extend(seg)
        tokens.extend(seg[i:i + 2] for i in range(len(seg) - 1))
        tokens.extend(seg[i:i + 3] for i in range(len(seg) - 2))
    return tokens


class _BM25:
    def __init__(self, docs):
        self.docs = docs
        self.tf = []
        self.lengths = []
        self.df = Counter()
        for doc in docs:
            toks = _tokens(doc["title"] + " " + doc["title"] + " " + doc["text"])
            counts = Counter(toks)
            self.tf.append(counts)
            self.lengths.append(len(toks))
            self.df.update(counts.keys())
        self.n = len(docs)
        self.avg = sum(self.lengths) / max(1, self.n)
        self.idf = {t: math.log(1 + (self.n - df + 0.5) / (df + 0.5))
                    for t, df in self.df.items()}

    def search(self, query, top_k=4):
        q = _tokens(query)
        if not q:
            return []
        k1, b = 1.5, 0.7
        scored = []
        for i, counts in enumerate(self.tf):
            score = 0.0
            for token in q:
                if token not in counts:
                    continue
                f = counts[token]
                score += self.idf[token] * f * (k1 + 1) / (
                    f + k1 * (1 - b + b * self.lengths[i] / max(1, self.avg)))
            if score > 0:
                scored.append((score, i))
        scored.sort(reverse=True)
        return [self.docs[i] for _, i in scored[:top_k]]


def _get_index():
    global _INDEX
    if _INDEX is None:
        _INDEX = _BM25(_build_docs())
    return _INDEX


def _snippet(text, limit=120):
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _post_chat(cfg, payload, timeout=45):
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    request = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["api_key"]},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw)


def _chat_completion(cfg, messages):
    data = _post_chat(cfg, {
        "model": cfg["model"],
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 700,
        "stream": False,
    })
    return data["choices"][0]["message"]["content"].strip()


def _web_answer(cfg, question):
    """调用 DeepSeek 服务端联网搜索工具，返回（回答, 来源链接）。"""
    data = _post_chat(cfg, {
        "model": cfg["web_model"],
        "thinking": {"type": "disabled"},
        "messages": [
            {"role": "system", "content": (
                "你是“膳衡·老年慢病膳食安排”系统的饮食问答助手。请使用联网搜索核实问题，"
                "优先政府、医院、营养学会、临床指南与学术来源，避免营销和不明来源。"
                "回答用中文，简洁分点（不超过 6 点、约 250 字）；不要做疾病诊断，"
                "不要给药物剂量调整建议；涉及具体菜品克数或本系统方案数值时说明以系统生成结果为准。"
                "回答末尾加一句“以上为营养参考，不替代医生或营养师。”"
            )},
            {"role": "user", "content": question},
        ],
        "tools": [{"type": "deepseek_web_search"}],
        "temperature": 0.2,
        "max_tokens": 800,
        "stream": False,
    }, timeout=60)
    message = data["choices"][0]["message"]
    answer = (message.get("content") or "").strip()
    sources = []
    seen = set()

    def add_source(url, title="", snippet=""):
        url = str(url or "").strip()
        if not url:
            return
        clean = url.split("#", 1)[0]
        if clean in seen:
            return
        seen.add(clean)
        sources.append({"id": "web:" + clean, "title": title or clean,
                        "text": snippet or "", "url": clean})

    for ann in message.get("annotations") or []:
        if ann.get("type") == "url_citation":
            citation = ann.get("url_citation") or {}
            add_source(citation.get("url"), citation.get("title"))
    if not sources:
        for step in message.get("server_tool_calls") or []:
            for call in step.get("calls") or []:
                for src in call.get("sources") or []:
                    add_source(src.get("url"), src.get("title"), src.get("snippet"))
    return answer, sources


def ask(question, mode="kb"):
    question = str(question or "").strip()
    if not question:
        return {"ok": False, "error": "请输入问题"}
    if len(question) > 1000:
        return {"ok": False, "error": "问题太长，请控制在 1000 字以内"}
    mode = "web" if str(mode or "").lower() == "web" else "kb"
    hits = _get_index().search(question, top_k=4)
    sources = [{
        "id": d["id"], "title": d["title"], "text": _snippet(d["text"], 160),
    } for d in hits]
    cfg = load_config()
    if not cfg["api_key"]:
        if sources:
            lines = "\n".join(f"[{i + 1}] {d['title']}：{d['text']}" for i, d in enumerate(hits))
            answer = ("尚未配置 DeepSeek API Key，以下是根据本地知识库检索到的资料：\n"
                      + lines + "\n\n以上为营养参考，不替代医生或营养师。")
        else:
            answer = ("尚未配置 DeepSeek API Key，本地知识库中也没有找到直接相关的资料。"
                      "请在右侧填写 DeepSeek API Key，或换一个更具体的问题。")
        return {"ok": True, "configured": False, "answer": answer,
                "sources": sources, "model": "", "mode": "kb"}

    if mode == "web":
        try:
            answer, web_sources = _web_answer(cfg, question)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "ignore")[:200]
            except Exception:
                pass
            return {"ok": False, "mode": "web",
                    "error": f"DeepSeek 联网搜索返回 {exc.code}："
                             f"{detail or '请检查 Key、模型名或联网工具权限'}",
                    "sources": []}
        except Exception as exc:
            return {"ok": False, "mode": "web",
                    "error": f"联网搜索暂时不可用：{str(exc)[:120]}", "sources": []}
        return {"ok": True, "configured": True, "answer": answer,
                "sources": web_sources, "model": cfg["web_model"], "mode": "web"}

    context = "\n\n".join(f"[{i + 1}] {d['title']}\n{d['text']}"
                          for i, d in enumerate(hits)) or "（未检索到资料）"
    messages = [
        {"role": "system", "content": (
            "你是“膳衡·老年慢病膳食安排”系统的饮食问答助手。只能根据下面提供的资料回答，"
            "不得编造资料中没有的数值、食物成分或医疗结论；资料不足时明确说“资料中没有足够信息”。"
            "回答用中文，简洁分点（不超过 6 点、约 250 字），引用资料时在句末标 [1][2]。"
            "不要给药物剂量调整建议；不要做疾病诊断。回答末尾加一句“以上为营养参考，不替代医生或营养师。”"
        )},
        {"role": "user", "content": f"问题：{question}\n\n资料：\n{context}"},
    ]
    try:
        answer = _chat_completion(cfg, messages)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        return {"ok": False, "mode": "kb",
                "error": f"DeepSeek 接口返回 {exc.code}：{detail or '请检查 API Key 和模型名'}",
                "sources": sources}
    except Exception as exc:
        return {"ok": False, "mode": "kb",
                "error": f"AI 接口暂时不可用：{str(exc)[:120]}", "sources": sources}
    return {"ok": True, "configured": True, "answer": answer,
            "sources": sources, "model": cfg["model"], "mode": "kb"}
