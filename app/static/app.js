(() => {
  "use strict";

  if (location.protocol === "file:") {
    location.replace("http://127.0.0.1:8765/");
    return;
  }

  const DISEASES = {
    hypertension: "高血压", diabetes: "2型糖尿病", dyslipidemia: "高脂血症", ckd: "慢性肾病",
    gout: "高尿酸 / 痛风", osteoporosis: "骨质疏松", constipation: "便秘", chd: "冠心病 / 心衰",
    dysphagia: "吞咽 / 咀嚼困难", anemia: "贫血", sarcopenia: "肌少症", stroke: "脑卒中后",
  };
  const CONDITIONS = {
    fever: "发热", cold: "感冒 / 上感", cough: "咳嗽", sore_throat: "咽痛", loss_appetite: "食欲差",
    nausea: "恶心", vomiting: "呕吐", diarrhea: "腹泻", edema: "水肿", postop: "术后恢复期",
    dental_pain: "牙痛 / 口腔不适", dyspepsia: "胃胀 / 消化不良",
  };
  const DIET_NAMES = {
    low_salt: "低盐", low_fat: "低脂", dm_diet: "糖尿病饮食", low_protein: "低蛋白", low_k: "低钾",
    low_p: "低磷", low_purine: "低嘌呤", small_meal: "少量多餐", fluid_limit: "限制液体",
  };
  const TEXTURE_NAMES = { 1: "普通", 2: "软食", 3: "半流质", 4: "流质" };
  const MEALS = ["早餐", "上午加餐", "午餐", "下午加餐", "晚餐"];
  const THEME_KEY = "diet-theme";
  const $ = (id) => document.getElementById(id);
  const form = $("profileForm");
  const toast = $("toast");

  let currentProfile = null;
  let currentResult = null;
  let currentPlanId = null;
  let toastTimer = null;
  let working = false;
  let session = { username: "" };
  let plansCache = [];
  let historyQuery = "";
  let library = null;
  let libraryTab = "dishes";
  let libraryQuery = "";
  let libraryFilter = "全部";
  let auditCache = [];
  let auditFilter = "all";
  let confirmResolver = null;

  /* ================= 工具 ================= */
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
  const numberText = (value, digits = 0) => {
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric.toFixed(digits) : "—";
  };
  const formatDate = (value) => {
    if (!value) return "";
    const date = new Date(String(value).replace(" ", "T"));
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hour12: false,
    }).format(date);
  };
  const showToast = (message, isError = false) => {
    window.clearTimeout(toastTimer);
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.hidden = false;
    toastTimer = window.setTimeout(() => { toast.hidden = true; }, 3200);
  };
  const requestJson = async (url, options = {}) => {
    const response = await fetch(url, options);
    let payload;
    try { payload = await response.json(); } catch { throw new Error("服务返回了无法识别的响应"); }
    if (response.status === 401) {
      window.location.replace("/login");
      throw new Error("登录已失效，请重新登录");
    }
    if (!response.ok || payload.ok === false) throw new Error(payload.error || "请求处理失败");
    return payload;
  };
  const postJson = (url, payload) => requestJson(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
    body: JSON.stringify(payload),
  });

  /* ================= 主题 ================= */
  const applyTheme = (theme) => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
  };
  const initTheme = () => {
    let theme = null;
    try { theme = localStorage.getItem(THEME_KEY); } catch (e) { /* 忽略 */ }
    if (theme !== "dark" && theme !== "light") {
      theme = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
    applyTheme(theme);
  };
  $("themeToggle").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem(THEME_KEY, next); } catch (e) { /* 忽略 */ }
  });

  /* ================= 确认对话框 ================= */
  const finishConfirm = (value) => {
    const resolver = confirmResolver;
    confirmResolver = null;
    const dialog = $("confirmDialog");
    if (dialog.open) dialog.close();
    if (resolver) resolver(value);
  };
  const askConfirm = (title, text, okText = "确认") => new Promise((resolve) => {
    confirmResolver = resolve;
    $("confirmTitle").textContent = title;
    $("confirmText").textContent = text;
    $("confirmOk").textContent = okText;
    $("confirmDialog").showModal();
  });
  $("confirmOk").addEventListener("click", () => finishConfirm(true));
  $("confirmCancel").addEventListener("click", () => finishConfirm(false));
  $("confirmDialog").addEventListener("close", () => { if (confirmResolver) finishConfirm(false); });

  /* ================= 导航 ================= */
  const VIEW_META = {
    work: { title: "生成方案", eyebrow: "工作台", enter: () => loadOverview() },
    history: { title: "历史方案", eyebrow: "工作台", enter: () => loadHistory() },
    library: { title: "食材与菜品", eyebrow: "工作台", enter: () => loadLibrary() },
    ai: { title: "AI 问答", eyebrow: "工作台", enter: () => loadAiStatus() },
    audit: { title: "使用记录", eyebrow: "工作台", enter: () => loadAudit() },
    account: { title: "账号设置", eyebrow: "系统", enter: () => loadAccount() },
    help: { title: "帮助与关于", eyebrow: "系统" },
  };
  let currentView = "";

  const closeSidebar = () => {
    $("sidebar").classList.remove("open");
    $("sideBackdrop").hidden = true;
  };
  const closeUserMenu = () => {
    $("userDropdown").hidden = true;
    $("userBtn").setAttribute("aria-expanded", "false");
  };
  const showView = (name, scroll = true) => {
    if (!VIEW_META[name]) name = "work";
    currentView = name;
    document.querySelectorAll(".view").forEach((view) => { view.hidden = view.id !== "view-" + name; });
    document.querySelectorAll(".nav-item").forEach((item) => {
      item.classList.toggle("active", item.dataset.view === name);
    });
    const meta = VIEW_META[name];
    $("pageTitle").textContent = meta.title;
    $("pageEyebrow").textContent = meta.eyebrow;
    document.title = meta.title + " · 膳衡";
    closeSidebar();
    closeUserMenu();
    if (meta.enter) meta.enter();
    if (scroll) window.scrollTo({ top: 0 });
  };
  const route = () => {
    const name = (location.hash || "#/work").replace(/^#\/?/, "").split("?")[0] || "work";
    showView(name);
  };
  const go = (name) => {
    if (currentView === name) showView(name);
    else location.hash = "#/" + name;
  };
  window.addEventListener("hashchange", route);

  $("menuBtn").addEventListener("click", () => {
    const open = !$("sidebar").classList.contains("open");
    $("sidebar").classList.toggle("open", open);
    $("sideBackdrop").hidden = !open;
  });
  $("sideBackdrop").addEventListener("click", closeSidebar);
  $("userBtn").addEventListener("click", (event) => {
    event.stopPropagation();
    const dropdown = $("userDropdown");
    dropdown.hidden = !dropdown.hidden;
    $("userBtn").setAttribute("aria-expanded", String(!dropdown.hidden));
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest("#userMenu")) closeUserMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { closeUserMenu(); closeSidebar(); }
  });

  const paintUser = () => {
    const name = session.username || "本机用户";
    $("userName").textContent = name;
    $("userAvatar").textContent = name.slice(0, 1);
    $("accountName").textContent = name;
    $("accountAvatar").textContent = name.slice(0, 1);
  };

  /* ================= 生成方案：表单与结果 ================= */
  const setReportButtons = (enabled) => {
    ["reportSaveBtn", "reportPrintBtn"].forEach((id) => { $(id).disabled = !enabled; });
  };
  const setView = (view, message = "") => {
    $("emptyState").hidden = view !== "empty";
    $("loadingState").hidden = view !== "loading";
    $("errorState").hidden = view !== "error";
    $("report").hidden = view !== "report";
    if (view === "error") $("errorMessage").textContent = message;
  };
  const setWorking = (value) => {
    working = value;
    const button = $("generateBtn");
    button.disabled = value;
    const label = button.lastChild;
    if (label && label.nodeType === Node.TEXT_NODE) {
      label.textContent = value ? " 正在计算" : " 生成一日三餐";
    }
  };
  const collectProfile = () => {
    const valueOrNull = (id) => {
      const value = $(id).value.trim();
      return value === "" ? null : value;
    };
    const diseases = [...document.querySelectorAll("#diseaseBox input:checked")].map((input) => input.value);
    const conditions = [...document.querySelectorAll("#conditionBox input:checked")].map((input) => input.value);
    return {
      name: $("name").value.trim() || "未命名",
      age: $("age").value,
      sex: $("sex").value,
      height: $("height").value,
      weight: $("weight").value,
      activity: $("activity").value,
      diseases,
      conditions,
      labs: {
        temperature: valueOrNull("temperature"),
        egfr: valueOrNull("egfr"),
        k: valueOrNull("lk"),
        p: valueOrNull("lp"),
        ckd_stage: $("stage").value || 0,
      },
      orders: $("orders").value,
      allergies: $("allergies").value,
      texture: $("texture").value || 1,
    };
  };
  const applyProfile = (profile) => {
    $("name").value = profile.name || "未命名";
    $("age").value = profile.age ?? 75;
    $("sex").value = profile.sex || "male";
    $("height").value = profile.height ?? 165;
    $("weight").value = profile.weight ?? 60;
    $("activity").value = String(profile.activity ?? 1.3);
    const diseases = new Set(profile.diseases || []);
    document.querySelectorAll("#diseaseBox input").forEach((input) => { input.checked = diseases.has(input.value); });
    const conditions = new Set(profile.conditions || []);
    document.querySelectorAll("#conditionBox input").forEach((input) => { input.checked = conditions.has(input.value); });
    const labs = profile.labs || {};
    $("temperature").value = labs.temperature ?? "";
    $("egfr").value = labs.egfr ?? "";
    $("lk").value = labs.k ?? "";
    $("lp").value = labs.p ?? "";
    $("stage").value = String(labs.ckd_stage ?? 0);
    $("orders").value = profile.orders || "";
    $("texture").value = String(profile.texture ?? 1);
    const allergies = Array.isArray(profile.allergies)
      ? profile.allergies.join("、")
      : (profile.allergies || "");
    $("allergies").value = allergies;
  };
  const fillDemo = () => {
    applyProfile({
      name: "王阿姨", age: 76, sex: "female", height: 160, weight: 58, activity: 1.3,
      diseases: ["hypertension", "diabetes", "ckd", "osteoporosis"], conditions: [],
      labs: { egfr: 42, k: 5.2, p: null, ckd_stage: 3 },
      orders: "低盐低脂糖尿病饮食，优质低蛋白；二甲双胍0.5g bid 随餐；缬沙坦80mg qd 晨起；碳酸钙600mg qd 餐后；阿司匹林100mg qd 餐后",
      allergies: [],
    });
    showToast("示例档案已填入，可以生成方案");
  };

  const orderTags = (orders) => {
    const dietTags = (orders.diets || []).map((code) => (
      `<span class="tag tag-ok">${escapeHtml(DIET_NAMES[code] || code)}</span>`
    ));
    const textureTags = (orders.textures || []).map((texture) => (
      `<span class="tag tag-warn">${escapeHtml(texture)}</span>`
    ));
    const extraTags = (orders.extra || []).map((item) => (
      `<span class="tag tag-muted">${escapeHtml(item)}</span>`
    ));
    const tags = [...dietTags, ...textureTags, ...extraTags];
    return tags.length ? tags.join("") : '<span class="tag tag-muted">未识别到饮食类型</span>';
  };
  const renderOrders = (result) => {
    const orders = result.orders || {};
    const meds = orders.meds || [];
    const allergyTags = (result.profile.allergies || []).map((item) => (
      `<span class="tag tag-warn">${escapeHtml(item)}</span>`
    ));
    const conditionTags = (result.profile.conditions || []).map((code) => (
      `<span class="tag tag-warn">${escapeHtml(CONDITIONS[code] || code)}</span>`
    ));
    const medicineRows = meds.length
      ? meds.map((medicine) => `
          <tr>
            <td><strong>${escapeHtml(medicine.name)}</strong></td>
            <td>${escapeHtml(medicine.dose || "—")}</td>
            <td>${escapeHtml(medicine.freq || "—")}</td>
            <td>${escapeHtml(medicine.timing || "—")}</td>
          </tr>`).join("")
      : '<tr><td colspan="4">未识别到药物，可在医嘱中填写药名、剂量和频次。</td></tr>';
    return `
      <section class="content-section">
        <div class="section-heading">
          <h2>医生医嘱核对</h2>
          <span>${meds.length} 种药物被识别</span>
        </div>
        <dl class="order-summary">
          <dt>饮食要求</dt>
          <dd class="tag-row">${orderTags(orders)}</dd>
          <dt>当前症状</dt>
          <dd class="tag-row">${conditionTags.join("") || '<span class="tag tag-muted">未选择</span>'}</dd>
          <dt>忌口食材</dt>
          <dd class="tag-row">${allergyTags.join("") || '<span class="tag tag-muted">未填写</span>'}</dd>
        </dl>
        <div class="table-shell">
          <table>
            <thead><tr><th>药物</th><th>剂量</th><th>频次</th><th>服用时机</th></tr></thead>
            <tbody>${medicineRows}</tbody>
          </table>
        </div>
      </section>`;
  };
  const renderMeals = (plan) => {
    const cards = MEALS.map((meal) => {
      const dishes = plan.filter((dish) => dish.meal === meal);
      if (!dishes.length) {
        return `
          <article class="meal-card">
            <div class="meal-header"><strong>${meal}</strong><span>无安排</span></div>
            <p class="meal-empty">本餐没有生成菜品</p>
          </article>`;
      }
      const kcal = dishes.reduce((sum, dish) => sum + Number(dish.nut.kcal || 0), 0);
      const gl = dishes.reduce((sum, dish) => sum + Number(dish.gl || 0), 0);
      const rows = dishes.map((dish) => `
        <tr>
          <td><strong>${escapeHtml(dish.name)}</strong></td>
          <td class="num">${numberText(dish.portion, 1)} 份</td>
          <td class="num">${numberText(dish.nut.kcal)}</td>
          <td class="num">${numberText(dish.nut.protein, 1)}</td>
          <td class="num">${numberText(dish.nut.na)}</td>
          <td class="num">${numberText(dish.nut.k)}</td>
          <td class="num">${numberText(dish.nut.p)}</td>
          <td class="num">${numberText(dish.gl, 1)}</td>
        </tr>`).join("");
      return `
        <article class="meal-card">
          <div class="meal-header">
            <strong>${meal}</strong>
            <span>${escapeHtml(dishes[0].time)} · ${numberText(kcal)} kcal · GL ${numberText(gl, 1)}</span>
          </div>
          <div class="table-shell">
            <table>
              <thead>
                <tr><th>菜品</th><th class="num">份量</th><th class="num">能量</th><th class="num">蛋白</th><th class="num">钠</th><th class="num">钾</th><th class="num">磷</th><th class="num">GL</th></tr>
              </thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </article>`;
    }).join("");
    return `
      <section class="content-section">
        <div class="section-heading"><h2>一日三餐安排</h2><span>数值单位：kcal / g / mg</span></div>
        <div class="meal-grid">${cards}</div>
      </section>`;
  };
  const macroEnergyChart = (totals) => {
    const protein = Number(totals?.protein) || 0;
    const fat = Number(totals?.fat) || 0;
    const carb = Number(totals?.carb) || 0;
    const items = [
      { name: "蛋白质", grams: protein, kcal: protein * 4, dot: "dot-protein", seg: "seg-protein" },
      { name: "脂肪", grams: fat, kcal: fat * 9, dot: "dot-fat", seg: "seg-fat" },
      { name: "碳水", grams: carb, kcal: carb * 4, dot: "dot-carb", seg: "seg-carb" },
    ];
    const total = items.reduce((sum, item) => sum + item.kcal, 0);
    const radius = 42;
    const circumference = 2 * Math.PI * radius;
    let offset = 0;
    const segments = items.map((item) => {
      const length = total > 0 ? item.kcal / total * circumference : 0;
      const circle = `<circle class="donut-seg ${item.seg}" cx="60" cy="60" r="${radius}" stroke-dasharray="${length.toFixed(2)} ${(circumference - length).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}"></circle>`;
      offset += length;
      return circle;
    }).join("");
    const legend = items.map((item) => {
      const percent = total > 0 ? Math.round(item.kcal / total * 100) : 0;
      return `<div class="legend-row"><i class="legend-dot ${item.dot}"></i><span>${item.name}</span><b>${percent}%</b><small>${numberText(item.grams, 1)} g</small></div>`;
    }).join("");
    return `<div class="viz-card">
      <div class="viz-head"><h3>三大营养素供能比</h3><span>按供能计算</span></div>
      <div class="donut-wrap">
        <svg class="donut-svg" viewBox="0 0 120 120" role="img" aria-label="三大营养素供能比">
          <circle class="donut-base" cx="60" cy="60" r="${radius}"></circle>
          <g transform="rotate(-90 60 60)">${segments}</g>
          <text class="donut-value" x="60" y="57" text-anchor="middle">${Math.round(total)}</text>
          <text class="donut-label" x="60" y="72" text-anchor="middle">供能 kcal</text>
        </svg>
        <div class="macro-legend">${legend}</div>
      </div>
    </div>`;
  };
  const mealEnergyChart = (plan) => {
    const meals = ["早餐", "上午加餐", "午餐", "下午加餐", "晚餐"];
    const values = Object.fromEntries(meals.map((meal) => [meal, 0]));
    (plan || []).forEach((item) => {
      if (item && values[item.meal] !== undefined) {
        values[item.meal] += Number(item.nut?.kcal) || 0;
      }
    });
    const maxRaw = Math.max(...meals.map((meal) => values[meal]), 1);
    const yMax = Math.max(200, Math.ceil(maxRaw / 200) * 200);
    const W = 340, H = 180, left = 36, right = 12, top = 24, bottom = 30;
    const plotW = W - left - right, plotH = H - top - bottom;
    const x = (index) => left + plotW * index / (meals.length - 1);
    const y = (value) => top + plotH - (value / yMax) * plotH;
    const points = meals.map((meal, index) => `${x(index).toFixed(1)},${y(values[meal]).toFixed(1)}`);
    const line = `M${points.join(" L")}`;
    const area = `${line} L${x(meals.length - 1).toFixed(1)},${(top + plotH).toFixed(1)} L${x(0).toFixed(1)},${(top + plotH).toFixed(1)} Z`;
    const ticks = [0, yMax / 2, yMax];
    const grid = ticks.map((tick) => (
      `<line class="chart-grid" x1="${left}" y1="${y(tick).toFixed(1)}" x2="${W - right}" y2="${y(tick).toFixed(1)}"></line>` +
      `<text class="chart-axis" x="${left - 6}" y="${(y(tick) + 3).toFixed(1)}" text-anchor="end">${Math.round(tick)}</text>`
    )).join("");
    const labels = meals.map((meal, index) => (
      `<text class="chart-axis" x="${x(index).toFixed(1)}" y="${H - 9}" text-anchor="middle">${meal}</text>`
    )).join("");
    const dots = meals.map((meal, index) => {
      const anchor = index === 0 ? "start" : (index === meals.length - 1 ? "end" : "middle");
      const dx = index === 0 ? 4 : (index === meals.length - 1 ? -4 : 0);
      return `<circle class="chart-dot" cx="${x(index).toFixed(1)}" cy="${y(values[meal]).toFixed(1)}" r="3.2"></circle>` +
        `<text class="chart-value" x="${(x(index) + dx).toFixed(1)}" y="${(y(values[meal]) - 8).toFixed(1)}" text-anchor="${anchor}">${Math.round(values[meal])}</text>`;
    }).join("");
    return `<div class="viz-card">
      <div class="viz-head"><h3>各餐能量分布</h3><span>kcal · 按出餐顺序连线</span></div>
      <svg class="line-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="各餐能量分布折线图">
        ${grid}
        <path class="chart-area" d="${area}"></path>
        <path class="chart-line" d="${line}"></path>
        ${dots}
        ${labels}
      </svg>
    </div>`;
  };
  const renderNutrition = (result) => {
    const checks = result.checks || [];
    const rows = checks.map((check) => {
      const high = Number(check.hi);
      const low = Number(check.lo);
      const value = Number(check.value);
      const scale = Math.max(high * 1.15, value * 1.05, low * 1.15, 1);
      const percent = Math.min(100, Math.max(0, value / scale * 100));
      const bandLeft = Math.min(100, Math.max(0, low / scale * 100));
      const bandRight = Math.min(100, Math.max(0, high / scale * 100));
      const statusText = check.status === "ok" ? "达标" : (check.status === "high" ? "偏高" : "偏低");
      const statusClass = check.status === "ok" ? "tag-ok" : (check.status === "high" ? "tag-bad" : "tag-warn");
      const rangeText = low === 0
        ? `上限 ${numberText(high, 1)}`
        : `目标 ${numberText(low, 1)}–${numberText(high, 1)}`;
      return `
        <div class="nutrition-row">
          <div class="nutrition-label">${escapeHtml(check.label)}<small>${rangeText}</small></div>
          <div class="bar">
            <b class="bar-band" style="left:${bandLeft.toFixed(1)}%;width:${Math.max(0, bandRight - bandLeft).toFixed(1)}%"></b>
            <i class="${check.status}" style="width:${percent.toFixed(1)}%"></i>
          </div>
          <div class="nutrition-value">
            <strong>${numberText(value, 1)}</strong>
            <span class="tag ${statusClass}">${statusText}</span>
          </div>
        </div>`;
    }).join("");
    const okCount = checks.filter((check) => check.status === "ok").length;
    const okPercent = checks.length ? Math.round(okCount / checks.length * 100) : 0;
    const glycemic = result.glycemic;
    const glTag = glycemic ? ({ 低: "tag-ok", 中: "tag-warn", 高: "tag-bad" }[glycemic.level] || "tag-muted") : "";
    const glBlock = glycemic ? `
      <div class="gl-card">
        <div><span>血糖负荷 GL</span><strong>${numberText(glycemic.gl, 1)}</strong></div>
        <span class="tag ${glTag}">${escapeHtml(glycemic.level)}</span>
        <p>${escapeHtml(glycemic.note || "")}</p>
      </div>` : "";
    return `
      <section class="content-section">
        <div class="section-heading"><h2>营养素核算</h2><span>按标准配方和实际份量累计</span></div>
        <div class="nutrition-overview">
          <div class="ring" style="--pct:${okPercent}"><b>${okPercent}%</b><small>达标率</small></div>
          <div>
            <p class="overview-title">${okCount} / ${checks.length} 项指标达标</p>
            <p class="overview-note">上方看供能结构与各餐分布；下方浅绿色区为推荐范围，彩色条为实际摄入，超出范围会以红/橙色显示。</p>
          </div>
        </div>
        ${glBlock}
        <div class="viz-grid">
          ${macroEnergyChart(result.totals || {})}
          ${mealEnergyChart(result.plan || [])}
        </div>
        ${rows}
      </section>`;
  };
  const renderTimeline = (timeline) => {
    const rows = (timeline || []).map((item) => {
      const isMeal = item.type === "餐";
      return `
        <div class="timeline-item">
          <span class="timeline-dot${isMeal ? " meal" : ""}">${isMeal ? "餐" : "药"}</span>
          <div class="timeline-head">
            <b>${escapeHtml(item.time)}</b>
            <strong>${escapeHtml(item.item)}</strong>
          </div>
          ${item.detail ? `<div class="timeline-detail">${escapeHtml(item.detail)}</div>` : ""}
          ${item.note ? `<div class="timeline-note">${escapeHtml(item.note)}</div>` : ""}
        </div>`;
    }).join("");
    return `
      <section class="content-section">
        <div class="section-heading"><h2>服药与进餐时间轴</h2><span>具体用药请再次核对处方</span></div>
        <div class="timeline">${rows}</div>
      </section>`;
  };
  const renderNotes = (result) => {
    const notes = [
      ...(result.conflicts || []).map((text) => `<div class="note-item danger">${escapeHtml(text)}</div>`),
      ...(result.notes || []).map((text) => `<div class="note-item">${escapeHtml(text)}</div>`),
    ].join("");
    return `
      <section class="content-section">
        <div class="section-heading"><h2>用药与饮食提示</h2><span>${(result.notes || []).length} 条</span></div>
        <div class="note-list">${notes}</div>
      </section>`;
  };
  const renderShopping = (shopping) => {
    const rows = (shopping || []).map((item) => `
      <div class="shopping-item">
        <b>${escapeHtml(item.name)}</b>
        <span>${numberText(item.grams, 0)} g</span>
      </div>`).join("");
    return `
      <section class="content-section">
        <div class="section-heading"><h2>当日采购清单</h2><span>已按实际份量折算</span></div>
        <div class="shopping-grid">${rows || '<p class="history-empty">暂无食材</p>'}</div>
      </section>`;
  };
  const renderExplain = (result) => {
    const explain = result.explain;
    if (!explain || !explain.solver) return "";
    const solver = explain.solver;
    const statusTag = solver.optimal ? "tag-ok" : "tag-warn";
    const priority = explain.bottlenecks || [];
    const chips = priority.length
      ? priority.map((item) => `
        <span class="bottleneck-chip ${item.side === "upper" ? "upper" : "lower"}">
          <b>${escapeHtml(item.label)}</b>
          <span>${numberText(item.value, 1)} / ${numberText(item.limit, 1)}</span>
          <i>${item.side === "upper" ? "接近上限" : "接近下限"}</i>
        </span>`).join("")
      : '<span class="tag tag-muted">没有特别紧的单项约束</span>';
    return `
      <section class="content-section">
        <div class="section-heading"><h2>求解报告</h2><span>整数规划 · ${escapeHtml(solver.solver || "scipy.optimize.milp")}</span></div>
        <div class="solver-grid">
          <div class="solver-card">
            <span>求解状态</span>
            <b><span class="tag ${statusTag}">${escapeHtml(solver.status_text || "—")}</span></b>
            <small>${escapeHtml(solver.message || "")}</small>
          </div>
          <div class="solver-card">
            <span>求解用时</span>
            <b>${numberText(solver.elapsed, 2)} s</b>
            <small>时间上限 ${numberText(solver.time_limit, 0)} s · MIP gap ${(Number(solver.mip_gap || 0) * 100).toFixed(1)}%</small>
          </div>
          <div class="solver-card">
            <span>模型规模</span>
            <b>${numberText(solver.variables)} 变量</b>
            <small>${numberText(solver.constraints)} 条约束 · ${numberText(solver.candidates)} 个候选菜品</small>
          </div>
          <div class="solver-card">
            <span>食物质地</span>
            <b>${escapeHtml(result.texture_label || TEXTURE_NAMES[result.texture_level] || "普通")}</b>
            <small>${solver.texture_relaxed ? "因可选菜品不足已放宽" : "按所选质地筛选"}</small>
          </div>
        </div>
        <p class="explain-summary">${escapeHtml(explain.summary || "")}</p>
        <div class="bottleneck-row"><span class="bottleneck-title">约束瓶颈</span>${chips}</div>
      </section>`;
  };

  const renderDrugGuide = (result) => {
    const rows = result.drug_guidance || [];
    if (!rows.length) return "";
    return `
      <section class="content-section">
        <div class="section-heading"><h2>药物—饮食相互作用</h2><span>${rows.length} 种药物</span></div>
        <div class="drug-grid">
          ${rows.map((item) => `
            <article class="drug-card">
              <div class="drug-head"><strong>${escapeHtml(item.name)}</strong>${item.class ? `<span class="tag tag-muted">${escapeHtml(item.class)}</span>` : ""}</div>
              <p class="drug-timing">${escapeHtml(item.timing || "")}</p>
              <p class="drug-note">${escapeHtml(item.note || "")}</p>
            </article>`).join("")}
        </div>
      </section>`;
  };

  const renderResult = (result, savedAt = "") => {
    currentResult = result;
    const profile = result.profile;
    const diseaseCodes = (currentProfile?.diseases?.length ? currentProfile.diseases : (result.parsed?.diseases || []));
    const diseases = diseaseCodes.map((code) => DISEASES[code] || code);
    const conditions = (profile.conditions || []).map((code) => CONDITIONS[code] || code);
    const dateText = savedAt ? `保存于 ${formatDate(savedAt)}` : `生成于 ${formatDate(new Date().toISOString())}`;
    $("reportName").textContent = profile.name || currentProfile?.name || "未命名";
    $("reportMeta").textContent = [
      dateText,
      diseases.length ? diseases.join("、") : "未选择慢性病",
      conditions.length ? conditions.join("、") : "无当前症状",
      result.texture_label ? `${result.texture_label}质地` : (result.texture ? "软食适配" : "普通食物质地"),
    ].join(" · ");
    const summary = `
      <div class="summary-band">
        <div class="summary-item"><b>${numberText(profile.kcal)}</b><span>每日能量目标 kcal</span></div>
        <div class="summary-item"><b>${numberText(profile.bmi, 1)}</b><span>BMI 体质指数</span></div>
        <div class="summary-item"><b>${numberText(result.targets.protein?.[1])}</b><span>蛋白质上限 g</span></div>
        <div class="summary-item"><b>${numberText(profile.bmr)}</b><span>基础代谢 kcal</span></div>
      </div>`;
    const parsedNote = result.parsed
      ? `<p class="parsed-note">已从粘贴内容解析：${result.parsed.applied.join("；")}` +
        `${result.parsed.missing?.length ? "（未提供：" + result.parsed.missing.join("、") + "）" : ""}</p>`
      : "";
    $("reportContent").innerHTML = [
      parsedNote,
      summary,
      renderOrders(result),
      renderMeals(result.plan || []),
      renderNutrition(result),
      renderExplain(result),
      renderDrugGuide(result),
      renderTimeline(result.timeline),
      renderNotes(result),
      renderShopping(result.shopping),
      '<p class="disclaimer">本报告由约束求解程序生成，用于营养安排教学和辅助，不替代医生、药师或注册营养师的诊疗意见。食物成分采用教学参考值，正式使用前应核对授权数据与当地方案。</p>',
    ].join("");
    setView("report");
    setReportButtons(true);
  };
  const runGeneration = async () => {
    const caseText = ($("caseText")?.value || "").trim();
    if (working) return;
    if (!caseText && !form.reportValidity()) return;
    setWorking(true);
    setReportButtons(false);
    currentResult = null;
    currentPlanId = null;
    setView("loading");
    try {
      currentProfile = caseText
        ? { name: $("name").value.trim() || "粘贴录入", case_text: caseText }
        : collectProfile();
      const result = await postJson("/api/generate", currentProfile);
      renderResult(result);
      window.setTimeout(() => $("report").scrollIntoView({ behavior: "smooth", block: "start" }), 40);
      loadOverview();
    } catch (error) {
      setView("error", error.message);
    } finally {
      setWorking(false);
    }
  };
  const saveCurrent = async () => {
    if (!currentProfile || !currentResult) return;
    const buttons = [$("reportSaveBtn")];
    buttons.forEach((button) => { button.disabled = true; });
    try {
      const response = await postJson("/api/plans", { profile: currentProfile });
      currentPlanId = response.id;
      currentProfile = response.saved.profile;
      renderResult(response.saved.result, response.saved.created_at);
      showToast("方案已保存到本机");
      loadOverview();
    } catch (error) {
      showToast(error.message, true);
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  };

  /* ================= 概览 ================= */
  const loadOverview = async () => {
    try {
      const data = await requestJson("/api/overview");
      $("statPlans").textContent = numberText(data.plans);
      $("statWeek").textContent = `${numberText(data.generates_7d)} 次`;
      $("statLastGen").textContent = data.last_generate_at ? formatDate(data.last_generate_at) : "—";
      $("statLastPlan").textContent = data.last_plan ? (data.last_plan.name || "—") : "—";
      if (data.last_plan) $("statLastPlan").title = formatDate(data.last_plan.created_at);
    } catch (error) {
      /* 概览失败不影响主流程 */
    }
  };

  /* ================= 历史方案 ================= */
  const renderHistory = () => {
    const list = plansCache.filter((plan) => !historyQuery || (plan.name || "").includes(historyQuery));
    $("historyCount").textContent = plansCache.length;
    if (!list.length) {
      $("historyList").innerHTML = `<div class="empty-block"><svg class="icon"><use href="#icon-clock"></use></svg>
        <strong>${plansCache.length ? "没有匹配的方案" : "还没有保存过方案"}</strong>
        <span>${plansCache.length ? "换个关键词试试" : "在「生成方案」里生成后点「保存」，就会出现在这里"}</span></div>`;
      return;
    }
    $("historyList").innerHTML = list.map((plan) => {
      const diseases = (plan.diseases || []).map((code) => DISEASES[code] || code);
      const tags = diseases.map((name) => `<span class="tag tag-muted">${escapeHtml(name)}</span>`).join("");
      return `
        <article class="plan-card">
          <button class="plan-open" type="button" data-load-id="${Number(plan.id)}">
            <span class="plan-icon"><svg class="icon"><use href="#icon-clipboard"></use></svg></span>
            <span class="plan-main">
              <strong>${escapeHtml(plan.name || "未命名")}</strong>
              <small>${escapeHtml(formatDate(plan.created_at))}</small>
              ${tags ? `<span class="tag-row">${tags}</span>` : ""}
              ${plan.kcal ? `<em>${numberText(plan.kcal)} kcal / 日</em>` : ""}
            </span>
            <svg class="icon plan-arrow"><use href="#icon-arrow"></use></svg>
          </button>
          <button class="icon-button" type="button" data-delete-id="${Number(plan.id)}" title="删除该方案" aria-label="删除 ${escapeHtml(plan.name || "")}">
            <svg class="icon"><use href="#icon-trash"></use></svg>
          </button>
        </article>`;
    }).join("");
  };
  const loadHistory = async () => {
    try {
      const data = await requestJson("/api/plans");
      plansCache = data.plans || [];
      renderHistory();
    } catch (error) {
      $("historyList").innerHTML = `<div class="empty-block"><strong>加载失败</strong><span>${escapeHtml(error.message)}</span></div>`;
    }
  };
  const loadSaved = async (planId) => {
    setView("loading");
    go("work");
    try {
      const response = await requestJson(`/api/plans/${Number(planId)}`);
      currentPlanId = response.saved.id;
      currentProfile = response.saved.profile;
      applyProfile(currentProfile);
      renderResult(response.saved.result, response.saved.created_at);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (error) {
      setView("error", error.message);
    }
  };
  const deleteSaved = async (planId) => {
    const plan = plansCache.find((item) => Number(item.id) === Number(planId));
    const name = plan?.name || "该方案";
    const ok = await askConfirm("删除方案", `删除“${name}”？删除后无法恢复。`, "删除");
    if (!ok) return;
    try {
      await requestJson(`/api/plans/${Number(planId)}`, {
        method: "DELETE",
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      if (currentPlanId === Number(planId)) currentPlanId = null;
      plansCache = plansCache.filter((item) => Number(item.id) !== Number(planId));
      renderHistory();
      showToast("方案已删除");
      loadOverview();
    } catch (error) {
      showToast(error.message, true);
    }
  };
  $("historySearch").addEventListener("input", (event) => {
    historyQuery = event.target.value.trim();
    renderHistory();
  });
  $("historyList").addEventListener("click", (event) => {
    const loadButton = event.target.closest("[data-load-id]");
    if (loadButton) { loadSaved(loadButton.dataset.loadId); return; }
    const deleteButton = event.target.closest("[data-delete-id]");
    if (deleteButton) deleteSaved(deleteButton.dataset.deleteId);
  });

  /* ================= 食材与菜品 ================= */
  const normalizeLibrary = (data) => {
    const rawFoods = Array.isArray(data.foods)
      ? data.foods
      : Object.entries(data.foods || {}).map(([name, value]) => ({ name, ...value }));
    const dishes = (data.dishes || []).map((dish) => ({
      ...dish,
      items: (dish.items || []).map((item) => (
        Array.isArray(item) ? [String(item[0]), Number(item[1])] : [String(item.name ?? item[0]), Number(item.grams ?? item[1])]
      )),
    }));
    return { foods: rawFoods, dishes };
  };
  const renderLibrary = () => {
    if (!library) return;
    const query = libraryQuery.toLowerCase();
    const body = $("libraryBody");
    if (libraryTab === "dishes") {
      const dishes = library.dishes.filter((dish) => {
        if (libraryFilter !== "全部" && dish.cat !== libraryFilter) return false;
        if (!query) return true;
        const haystack = [dish.name, dish.note || "", ...dish.items.map((item) => item[0])].join(" ").toLowerCase();
        return haystack.includes(query);
      });
      if (!dishes.length) {
        body.innerHTML = '<div class="empty-block"><strong>没有匹配的菜品</strong><span>换个关键词或类别试试</span></div>';
        return;
      }
      body.innerHTML = `<div class="dish-grid">${dishes.map((dish) => {
        const items = dish.items.map((item) => `<span>${escapeHtml(item[0])} <b>${numberText(item[1])} g</b></span>`).join("");
        const nut = dish.nut || {};
        return `
          <article class="dish-card">
            <div class="dish-head"><strong>${escapeHtml(dish.name)}</strong>
              <span class="tag tag-muted">${escapeHtml(dish.cat)}</span>
              ${dish.texture ? `<span class="tag tag-ok">${escapeHtml(TEXTURE_NAMES[dish.texture] || "普通")}</span>` : ""}
            </div>
            ${dish.note ? `<p class="dish-note">${escapeHtml(dish.note)}</p>` : ""}
            <div class="dish-items">${items}</div>
            <div class="dish-nut">
              <span><b>${numberText(nut.kcal)}</b> kcal</span>
              <span>蛋白 <b>${numberText(nut.protein, 1)}</b></span>
              <span>钠 <b>${numberText(nut.na)}</b></span>
              <span>钾 <b>${numberText(nut.k)}</b></span>
              <span>磷 <b>${numberText(nut.p)}</b></span>
              <span>GI <b>${numberText(nut.gi)}</b></span>
              <span>GL <b>${numberText(Number(nut.gi) * Number(nut.carb) / 100, 1)}</b></span>
            </div>
          </article>`;
      }).join("")}</div>`;
    } else {
      const foods = library.foods.filter((food) => {
        if (!query) return true;
        return [food.name, food["类别"] || food.cat || ""].join(" ").toLowerCase().includes(query);
      });
      if (!foods.length) {
        body.innerHTML = '<div class="empty-block"><strong>没有匹配的食材</strong><span>换个关键词试试</span></div>';
        return;
      }
      const rows = foods.map((food) => {
        const f = (key) => numberText(food[key], 1);
        return `<tr>
          <td><strong>${escapeHtml(food.name)}</strong></td>
          <td>${escapeHtml(food["类别"] || food.cat || "—")}</td>
          <td class="num">${f("kcal")}</td>
          <td class="num">${f("蛋白")}</td>
          <td class="num">${f("脂肪")}</td>
          <td class="num">${f("碳水")}</td>
          <td class="num">${f("钠")}</td>
          <td class="num">${f("钾")}</td>
          <td class="num">${f("磷")}</td>
          <td class="num">${f("钙")}</td>
          <td class="num">${f("纤维")}</td>
          <td class="num">${f("GI")}</td>
          <td class="num">${f("嘌呤")}</td>
          <td>${Number(food["软食"] ?? food.soft) === 1 ? "软食" : "普通"}</td>
        </tr>`;
      }).join("");
      body.innerHTML = `<div class="table-shell"><table class="data-table">
        <thead><tr><th>食材</th><th>类别</th><th class="num">能量</th><th class="num">蛋白</th><th class="num">脂肪</th><th class="num">碳水</th>
        <th class="num">钠</th><th class="num">钾</th><th class="num">磷</th><th class="num">钙</th><th class="num">纤维</th><th class="num">GI</th><th class="num">嘌呤</th><th>质地</th></tr></thead>
        <tbody>${rows}</tbody></table></div>`;
    }
  };
  const loadLibrary = async () => {
    if (!library) {
      try {
        const data = await requestJson("/api/library");
        library = normalizeLibrary(data);
        $("dishCount").textContent = library.dishes.length;
        $("foodCount").textContent = library.foods.length;
        const cats = ["全部", ...new Set(library.dishes.map((dish) => dish.cat))];
        $("libraryFilters").innerHTML = cats.map((cat) => (
          `<button type="button" class="chip-btn${cat === libraryFilter ? " active" : ""}" data-cat="${escapeHtml(cat)}">${escapeHtml(cat)}</button>`
        )).join("");
      } catch (error) {
        $("libraryBody").innerHTML = `<div class="empty-block"><strong>加载失败</strong><span>${escapeHtml(error.message)}</span></div>`;
        return;
      }
    }
    $("libraryFilters").hidden = libraryTab !== "dishes";
    renderLibrary();
  };
  $("libraryTabs").addEventListener("click", (event) => {
    const button = event.target.closest("[data-tab]");
    if (!button) return;
    libraryTab = button.dataset.tab;
    $("libraryTabs").querySelectorAll("button").forEach((item) => {
      item.classList.toggle("active", item.dataset.tab === libraryTab);
    });
    $("libraryFilters").hidden = libraryTab !== "dishes";
    renderLibrary();
  });
  $("libraryFilters").addEventListener("click", (event) => {
    const button = event.target.closest("[data-cat]");
    if (!button) return;
    libraryFilter = button.dataset.cat;
    $("libraryFilters").querySelectorAll("button").forEach((item) => {
      item.classList.toggle("active", item === button);
    });
    renderLibrary();
  });
  $("librarySearch").addEventListener("input", (event) => {
    libraryQuery = event.target.value.trim();
    renderLibrary();
  });

  /* ================= 使用记录 ================= */
  const AUDIT_GROUPS = {
    auth: ["register", "login_ok", "login_fail", "logout"],
    plan: ["generate", "save", "view", "delete"],
    account: ["password", "rename"],
  };
  const renderAudit = () => {
    const entries = auditCache.filter((entry) => {
      if (auditFilter === "all") return true;
      if (auditFilter === "fail") return !entry.ok;
      return (AUDIT_GROUPS[auditFilter] || []).includes(entry.kind);
    });
    $("auditCount").textContent = auditCache.length;
    if (!entries.length) {
      $("auditBody").innerHTML = '<div class="empty-block"><strong>没有相关记录</strong><span>换个筛选条件试试</span></div>';
      return;
    }
    const rows = entries.map((entry) => `
      <tr class="${entry.ok ? "" : "row-bad"}">
        <td class="mono">${escapeHtml(entry.at)}</td>
        <td><span class="kind-badge">${escapeHtml(entry.label)}</span></td>
        <td>${escapeHtml(entry.detail || "—")}</td>
        <td>${entry.ok ? '<span class="tag tag-ok">成功</span>' : '<span class="tag tag-bad">失败</span>'}</td>
      </tr>`).join("");
    $("auditBody").innerHTML = `<div class="table-shell"><table class="data-table">
      <thead><tr><th>时间</th><th>事件</th><th>详情</th><th>结果</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
  };
  const loadAudit = async () => {
    try {
      const data = await requestJson("/api/audit?limit=200");
      auditCache = data.entries || [];
      renderAudit();
    } catch (error) {
      $("auditBody").innerHTML = `<div class="empty-block"><strong>加载失败</strong><span>${escapeHtml(error.message)}</span></div>`;
    }
  };
  $("auditFilters").addEventListener("click", (event) => {
    const button = event.target.closest("[data-filter]");
    if (!button) return;
    auditFilter = button.dataset.filter;
    $("auditFilters").querySelectorAll("button").forEach((item) => {
      item.classList.toggle("active", item === button);
    });
    renderAudit();
  });

  /* ================= AI 问答 ================= */
  let aiBusy = false;
  let aiMode = "web";
  const aiAddMessage = (role, text, sources) => {
    const wrap = document.createElement("div");
    wrap.className = "ai-msg " + role;
    const bubble = document.createElement("div");
    bubble.className = "ai-bubble";
    bubble.textContent = text;
    wrap.appendChild(bubble);
    if (Array.isArray(sources) && sources.length) {
      const src = document.createElement("div");
      src.className = "ai-sources";
      src.appendChild(document.createTextNode("参考："));
      sources.forEach((s, i) => {
        const item = document.createElement(s.url ? "a" : "span");
        item.textContent = `[${i + 1}] ${s.title || s.url}`;
        if (s.url) {
          item.href = s.url;
          item.target = "_blank";
          item.rel = "noopener noreferrer";
        }
        src.appendChild(item);
        src.appendChild(document.createTextNode("　"));
      });
      wrap.appendChild(src);
    }
    $("aiMessages").appendChild(wrap);
    $("aiMessages").scrollTop = $("aiMessages").scrollHeight;
    return wrap;
  };
  const loadAiStatus = async () => {
    try {
      const data = await requestJson("/api/ai/status");
      const statusEl = $("aiStatus");
      if (data.configured) {
        statusEl.textContent = `已配置 DeepSeek（联网 ${data.web_model || "deepseek-flash"} / 知识库 ${data.model}）`;
        statusEl.className = "ai-status ok";
      } else {
        statusEl.textContent = data.savable
          ? "未配置 API Key（当前仅知识库检索）"
          : "未配置 API Key（演示环境不可在页面保存）";
        statusEl.className = "ai-status warn";
      }
      if (data.model) $("aiModel").value = data.model;
      if (!data.savable) {
        $("aiKey").disabled = true;
        $("aiModel").disabled = true;
        $("aiKeySave").disabled = true;
        $("aiConfigHint").textContent = data.configured
          ? "公网演示版已由管理员配置 DeepSeek API Key，本页不可修改。"
          : "公网演示环境不允许在页面中保存 API Key；如需 AI 回答，请由管理员配置 DEEPSEEK_API_KEY 环境变量。";
      }
    } catch (error) {
      $("aiStatus").textContent = "读取配置失败：" + error.message;
      $("aiStatus").className = "ai-status warn";
    }
  };
  const askAi = async (question) => {
    const text = String(question || "").trim();
    if (!text || aiBusy) return;
    aiBusy = true;
    $("aiAskBtn").disabled = true;
    $("aiInput").value = "";
    aiAddMessage("user", text);
    const pending = aiAddMessage("assistant", "正在检索知识库并生成回答…");
    try {
      const data = await postJson("/api/ai/chat", { question: text, mode: aiMode });
      pending.remove();
      aiAddMessage("assistant", data.answer || "没有生成回答", data.sources || []);
    } catch (error) {
      pending.remove();
      aiAddMessage("assistant", "调用失败：" + error.message);
    } finally {
      aiBusy = false;
      $("aiAskBtn").disabled = false;
    }
  };
  $("aiAskBtn").addEventListener("click", () => askAi($("aiInput").value));
  $("aiInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      askAi($("aiInput").value);
    }
  });
  $("aiQuick").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (button) askAi(button.textContent);
  });
  $("aiMode").addEventListener("click", (event) => {
    const button = event.target.closest("[data-ai-mode]");
    if (!button) return;
    aiMode = button.dataset.aiMode === "kb" ? "kb" : "web";
    $("aiMode").querySelectorAll("button").forEach((item) => {
      item.classList.toggle("active", item === button);
    });
    $("aiInput").placeholder = aiMode === "web"
      ? "例如：高血压每天盐摄入建议是多少？"
      : "例如：血钾 5.2，能不能吃菠菜？";
  });
  $("aiKeySave").addEventListener("click", async () => {
    const msg = $("aiConfigMsg");
    msg.textContent = "";
    msg.className = "form-msg";
    const button = $("aiKeySave");
    button.disabled = true;
    try {
      const data = await postJson("/api/ai/config", {
        api_key: $("aiKey").value.trim(),
        model: $("aiModel").value.trim(),
      });
      $("aiKey").value = "";
      msg.textContent = data.configured ? "已保存，AI 回答功能可用" : "已保存（当前未填写 Key）";
      msg.className = "form-msg ok";
      await loadAiStatus();
    } catch (error) {
      msg.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  /* ================= 账号设置 ================= */
  const loadAccount = async () => {
    try {
      const data = await requestJson("/api/account");
      session.username = data.username || session.username;
      paintUser();
      $("accountSince").textContent = data.updated_at ? `最近更新于 ${formatDate(data.updated_at)}` : "";
      $("accountPlans").textContent = numberText(data.plans);
      $("accountEvents").textContent = numberText(data.events);
      $("renameName").value = data.username || "";
    } catch (error) {
      showToast(error.message, true);
    }
  };
  $("renameForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const msg = $("renameMsg");
    msg.textContent = "";
    const username = $("renameName").value.trim();
    const password = $("renamePwd").value;
    if (!/^[0-9A-Za-z_\u4e00-\u9fa5]{2,20}$/.test(username)) {
      msg.textContent = "账号需为 2–20 位中文、字母、数字或下划线";
      return;
    }
    if (!password) { msg.textContent = "请输入当前密码确认身份"; return; }
    const button = event.submitter || event.target.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const data = await postJson("/api/account/username", { password, username });
      session.username = data.username || username;
      paintUser();
      $("renamePwd").value = "";
      msg.textContent = "账号名已更新";
      msg.className = "form-msg ok";
      showToast("账号名已更新");
      loadAccount();
    } catch (error) {
      msg.textContent = error.message;
      msg.className = "form-msg";
    } finally {
      button.disabled = false;
    }
  });
  $("passwordForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const msg = $("passwordMsg");
    msg.textContent = "";
    msg.className = "form-msg";
    const oldPassword = $("oldPwd").value;
    const newPassword = $("newPwd").value;
    if (!oldPassword) { msg.textContent = "请输入当前密码"; return; }
    if (newPassword.length < 6) { msg.textContent = "新密码至少 6 位"; return; }
    if (newPassword !== $("newPwd2").value) { msg.textContent = "两次输入的新密码不一致"; return; }
    if (newPassword === oldPassword) { msg.textContent = "新密码不能与当前密码相同"; return; }
    const button = event.submitter || event.target.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await postJson("/api/account/password", { old_password: oldPassword, new_password: newPassword });
      $("oldPwd").value = "";
      $("newPwd").value = "";
      $("newPwd2").value = "";
      msg.textContent = "登录密码已更新，下次请用新密码登录";
      msg.className = "form-msg ok";
      showToast("登录密码已更新");
    } catch (error) {
      msg.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  const logout = async () => {
    try { await postJson("/api/logout", {}); } catch (error) { /* 即使失败也回登录页 */ }
    window.location.replace("/login");
  };
  $("logoutBtn").addEventListener("click", logout);
  $("logoutBtn2").addEventListener("click", logout);

  /* ================= 事件绑定 ================= */
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    runGeneration();
  });
  $("demoBtn").addEventListener("click", fillDemo);
  $("reportSaveBtn").addEventListener("click", saveCurrent);
  $("reportPrintBtn").addEventListener("click", () => window.print());

  /* ================= 启动 ================= */
  const bootstrap = async () => {
    initTheme();
    try {
      const result = await requestJson("/api/session");
      if (!result.authed) { window.location.replace("/login"); return; }
      session.username = result.username || "";
    } catch (error) {
      window.location.replace("/login");
      return;
    }
    paintUser();
    route();
  };
  bootstrap();
})();
