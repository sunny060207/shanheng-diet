/* 登录页脚本（外部文件，符合 CSP script-src 'self'） */
(() => {
  const $ = (id) => document.getElementById(id);
  const USERNAME_RE = /^[0-9A-Za-z_\u4e00-\u9fa5]{2,20}$/;
  const THEME_KEY = "diet-theme";
  const LAST_USER_KEY = "diet-last-user";
  let initialized = true;
  let mode = "login";
  let busy = false;

  /* ---------- 主题 ---------- */
  const applyTheme = (theme) => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
  };
  const preferredTheme = () => {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "dark" || saved === "light") return saved;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  };
  applyTheme(preferredTheme());
  $("themeToggle").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem(THEME_KEY, next); } catch (e) { /* 隐私模式忽略 */ }
  });

  /* ---------- 基础 ---------- */
  const setMsg = (text, kind = "") => {
    const box = $("msg");
    box.textContent = text || "";
    box.className = "msg" + (kind ? " " + kind : "");
    if (kind === "error") {
      box.classList.remove("shake");
      void box.offsetWidth;
      box.classList.add("shake");
    }
  };
  const err = (id, text) => {
    const el = $(id);
    if (el) el.textContent = text || "";
    const input = el?.closest(".field")?.querySelector("input");
    if (input) input.classList.toggle("invalid", Boolean(text));
  };
  const clearErrors = () => ["errUsername", "errPassword", "errConfirm"].forEach((id) => err(id, ""));

  const post = async (url, body) => {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
      body: JSON.stringify(body),
    });
    let data = {};
    try { data = await response.json(); } catch (e) { /* 忽略非 JSON */ }
    return { ok: response.ok, status: response.status, data };
  };

  const setBusy = (value) => {
    busy = value;
    $("submitBtn").disabled = value;
    $("spinner").hidden = !value;
    $("submitText").textContent = value
      ? (mode === "register" ? "正在注册…" : "正在登录…")
      : (mode === "register" ? "注册并进入" : "登录");
  };

  /* ---------- 模式切换 ---------- */
  const setMode = (next) => {
    mode = next === "register" ? "register" : "login";
    const register = mode === "register";
    $("title").textContent = register ? "创建本机账号" : "欢迎回来";
    $("sub").textContent = register
      ? "这台电脑第一次使用：设置一个只属于本机的账号和密码。"
      : "输入账号与密码，继续安排今天的一日三餐。";
    $("confirmWrap").hidden = !register;
    $("extrasRow").hidden = register;
    $("notice").hidden = !register;
    $("submitText").textContent = register ? "注册并进入" : "登录";
    $("password").setAttribute("autocomplete", register ? "new-password" : "current-password");
    $("altRow").hidden = false;
    $("altText").textContent = register ? "已经有账号？" : "还没有账号？";
    $("modeSwitch").textContent = register ? "去登录" : "注册新账号";
    clearErrors();
    setMsg("");
    if (register) {
      $("noticeText").textContent = "首次使用 · 账号只保存在本机，密码以加盐摘要存储，不存明文";
      $("password").focus();
    } else {
      const last = localStorage.getItem(LAST_USER_KEY) || "";
      if (last && !$("username").value) $("username").value = last;
      ($("username").value ? $("password") : $("username")).focus();
    }
  };

  /* ---------- 密码强度 ---------- */
  const strengthOf = (value) => {
    if (!value) return 0;
    let score = 0;
    if (value.length >= 8) score += 1;
    if (value.length >= 12) score += 1;
    if (/[a-zA-Z]/.test(value) && /\d/.test(value)) score += 1;
    if (/[a-z]/.test(value) && /[A-Z]/.test(value)) score += 1;
    if (/[^0-9A-Za-z]/.test(value) || /[\u4e00-\u9fa5]/.test(value)) score += 1;
    if (/^(.)\1+$/.test(value)) score = 0;
    return Math.max(1, Math.min(4, score));
  };
  const renderStrength = () => {
    const value = $("password").value;
    const score = strengthOf(value);
    const labels = ["", "偏弱", "一般", "较好", "很强"];
    $("strength").dataset.level = String(score);
    $("strengthText").textContent = value ? labels[score] : "建议 8 位以上，混合字母与数字";
  };

  /* ---------- 初始化 ---------- */
  (async () => {
    try {
      const response = await fetch("/api/session", { headers: { "X-Requested-With": "XMLHttpRequest" } });
      const session = await response.json();
      if (session.authed) { window.location.replace("/"); return; }
      initialized = Boolean(session.initialized);
      setMode(initialized ? "login" : "register");
    } catch (e) {
      setMsg("无法连接本机服务，请回到程序窗口确认它仍在运行。", "error");
      setMode("login");
    }
  })();

  /* ---------- 交互 ---------- */
  $("eyeBtn").addEventListener("click", () => {
    const input = $("password");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    const btn = $("eyeBtn");
    btn.setAttribute("aria-pressed", String(show));
    btn.setAttribute("aria-label", show ? "隐藏密码" : "显示密码");
    btn.querySelector("use").setAttribute("href", show ? "#i-eye-off" : "#i-eye");
    input.focus();
  });

  const checkCaps = (event) => {
    if (typeof event.getModifierState !== "function") return;
    $("capsHint").hidden = !event.getModifierState("CapsLock");
  };
  $("password").addEventListener("keyup", checkCaps);
  $("password").addEventListener("keydown", checkCaps);
  $("password").addEventListener("blur", () => { $("capsHint").hidden = true; });
  $("password").addEventListener("input", renderStrength);
  $("confirm").addEventListener("input", () => err("errConfirm", ""));
  $("username").addEventListener("input", () => err("errUsername", ""));
  $("password").addEventListener("input", () => err("errPassword", ""));
  $("modeSwitch").addEventListener("click", () => setMode(mode === "register" ? "login" : "register"));

  const openDialog = (id) => {
    const dialog = $(id);
    if (dialog && typeof dialog.showModal === "function") dialog.showModal();
    else if (dialog) dialog.setAttribute("open", "");
  };
  $("forgotBtn").addEventListener("click", () => openDialog("forgotDialog"));
  document.querySelectorAll("[data-close]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = $(button.dataset.close);
      if (dialog && typeof dialog.close === "function") dialog.close();
      else if (dialog) dialog.removeAttribute("open");
    });
  });
  document.querySelectorAll("dialog").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  /* ---------- 提交 ---------- */
  $("loginForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    clearErrors();
    setMsg("");
    const username = $("username").value.trim();
    const password = $("password").value;
    let bad = false;
    if (!username) { err("errUsername", "请输入账号"); bad = true; }
    else if (!USERNAME_RE.test(username)) { err("errUsername", "账号需为 2–20 位中文、字母、数字或下划线"); bad = true; }
    if (!password) { err("errPassword", "请输入密码"); bad = true; }
    else if (password.length < 6) { err("errPassword", "密码至少 6 位"); bad = true; }
    if (mode === "register") {
      if (!password || password !== $("confirm").value) {
        err("errConfirm", "两次输入的密码不一致");
        bad = true;
      }
    }
    if (bad) return;

    setBusy(true);
    try {
      const remember = mode === "login" ? $("remember").checked : false;
      const url = mode === "register" ? "/api/register" : "/api/login";
      const { ok, data } = await post(url, { username, password, remember });
      if (ok && data.ok) {
        try { localStorage.setItem(LAST_USER_KEY, username); } catch (e) { /* 忽略 */ }
        setMsg(mode === "register" ? "账号已创建，正在进入…" : "登录成功，正在进入…", "ok");
        window.location.replace("/");
        return;
      }
      setMsg(data.error || "登录失败，请重试", "error");
      if (data.error && data.error.includes("已注册")) err("errUsername", data.error);
      else if (data.error && data.error.includes("密码")) err("errPassword", data.error);
      else if (data.error && data.error.includes("账号")) err("errUsername", data.error);
    } catch (e) {
      setMsg("请求失败：" + e.message, "error");
    } finally {
      setBusy(false);
    }
  });

  renderStrength();
})();
