(function () {
  const $ = (id) => document.getElementById(id);

  function message(kind, text) {
    const box = $("settings-msg");
    if (!box) return;
    box.hidden = false;
    box.className = "status " + kind;
    box.textContent = text;
  }

  async function call(url, options) {
    const response = await fetch(url, options || {});
    const payload = await response.json().catch(() => ({ detail: "响应不是 JSON" }));
    if (!response.ok) {
      const detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
      throw new Error(`HTTP ${response.status}：${detail}`);
    }
    return payload;
  }

  async function save() {
    try {
      const body = { base_url: $("base-url").value.trim(), model: $("model-name").value.trim() };
      const key = $("api-key").value;
      if (key) body.api_key = key;
      const saved = await call("/api/settings/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      $("api-key").value = "";
      message("ok", `已保存配置：${saved.model} · Key ${saved.api_key_masked}。尚未验证连接。`);
    } catch (error) {
      message("error", error.message);
    }
  }

  async function test() {
    try {
      message("", "正在测试连接…");
      const probe = await call("/api/settings/ai/test", { method: "POST" });
      message("ok", `连接成功：${probe.model} @ ${probe.host}。响应 ${JSON.stringify(probe.reply).slice(0, 120)}`);
    } catch (error) {
      message("error", error.message);
    }
  }

  async function clearKey() {
    try {
      const state = await call("/api/settings/ai/key", { method: "DELETE" });
      message("ok", `已删除 Key，配置保留。当前 Key 状态：${state.api_key_masked}`);
    } catch (error) {
      message("error", error.message);
    }
  }

  async function remove() {
    try {
      await call("/api/settings/ai", { method: "DELETE" });
      message("ok", "已移除本机模型配置；若环境变量仍配置，会回落到环境变量。");
    } catch (error) {
      message("error", error.message);
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    if ($("btn-save")) $("btn-save").addEventListener("click", save);
    if ($("btn-test")) $("btn-test").addEventListener("click", test);
    if ($("btn-clear-key")) $("btn-clear-key").addEventListener("click", clearKey);
    if ($("btn-delete")) $("btn-delete").addEventListener("click", remove);
  });
})();
