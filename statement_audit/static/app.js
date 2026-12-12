(function () {
  const $ = (id) => document.getElementById(id);
  let document0 = null;

  function setStatus(kind, text) {
    const box = $("status");
    if (!box) return;
    box.className = "status" + (kind ? " " + kind : "");
    box.textContent = text;
  }

  async function postJson(url, body) {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    const payload = await response.json().catch(() => ({ detail: "响应不是 JSON" }));
    if (!response.ok) {
      const detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
      throw new Error(`HTTP ${response.status}：${detail}`);
    }
    return payload;
  }

  function readCase() {
    try {
      return JSON.parse($("case-json").value);
    } catch (error) {
      throw new Error("案例 JSON 解析失败：" + error.message);
    }
  }

  function renderAudit(doc) {
    $("result").hidden = false;
    $("summary").textContent = doc.review.summary;
    $("narrative").textContent = doc.narrative || "（本次未生成处置建议正文）";
    const metrics = $("metrics");
    metrics.innerHTML = "";
    const pairs = [
      [doc.review.selected_count + " / " + doc.review.candidate_count, "选中 / 候选红旗"],
      [doc.plan.tool_call_count, "工具调用"],
      [doc.plan.step_count, "规划步数"],
    ];
    pairs.forEach(([value, label]) => {
      const cell = document.createElement("div");
      cell.className = "card";
      const metric = document.createElement("div");
      metric.className = "metric";
      metric.textContent = value;
      const caption = document.createElement("div");
      caption.className = "metric-label";
      caption.textContent = label;
      cell.appendChild(metric);
      cell.appendChild(caption);
      metrics.appendChild(cell);
    });

    const items = $("items");
    items.innerHTML = "";
    doc.review.items.forEach((item) => {
      const row = document.createElement("li");
      row.style.marginBottom = "12px";
      const title = document.createElement("strong");
      title.textContent = `${item.flag_id} · ${item.title}（影响 ${item.impact}/5，${item.severity}）`;
      const why = document.createElement("p");
      const explain = (doc.model_output.explanations || []).find((e) => e.flag_id === item.flag_id);
      why.textContent = explain ? `${item.rationale} 为什么：${explain.why} 尚不确定：${explain.uncertainty}` : item.rationale;
      const action = document.createElement("p");
      action.className = "section-note";
      action.textContent = "复核动作：" + item.action;
      row.appendChild(title);
      row.appendChild(why);
      row.appendChild(action);
      items.appendChild(row);
    });

    const trace = $("trace");
    trace.innerHTML = "";
    (doc.plan.trace || []).forEach((step) => {
      const row = document.createElement("li");
      row.className = step.ok ? "ok" : "fail";
      const head = document.createElement("div");
      head.textContent = step.action === "tool"
        ? `第 ${step.step} 步 调用 ${step.tool} · ${step.ok ? "成功" : "失败"}`
        : `第 ${step.step} 步 依据工具返回值收敛`;
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = step.action === "tool" ? JSON.stringify(step.args) : step.reason;
      row.appendChild(head);
      row.appendChild(meta);
      trace.appendChild(row);
    });

    $("btn-confirm").hidden = false;
    $("link-detail").hidden = true;
  }

  async function runIntake() {
    try {
      setStatus("", "正在复算硬事实…");
      $("result").hidden = true;
      const doc = readCase();
      const intake = await postJson("/api/intake", doc);
      $("intake-result").hidden = false;
      $("intake-text").textContent =
        `案例 ${intake.case_id} · 报告期 ${intake.hard_facts.reporting_period} · 币种 ${intake.hard_facts.currency} · ` +
        `候选红旗 ${intake.hard_facts.candidate_count} 条 · 证据 ${intake.hard_facts.evidence.length} 行 · 检查 ${intake.hard_facts.checks.length} 项。`;
      setStatus("ok", "硬事实已复算，尚未调用模型。");
    } catch (error) {
      setStatus("error", error.message);
    }
  }

  async function runAudit() {
    try {
      $("btn-confirm").hidden = true;
      $("link-detail").hidden = true;
      setStatus("", "正在让模型判断、解释、生成并规划…");
      const doc = readCase();
      document0 = null;
      const audit = await postJson("/api/audit", doc);
      document0 = audit;
      renderAudit(audit);
      setStatus("ok", "四能力复核已通过校验，尚未保存。请核对后确认。");
    } catch (error) {
      setStatus("error", error.message);
    }
  }

  async function confirmAudit() {
    if (!document0) return;
    try {
      setStatus("", "正在确认并保存…");
      const saved = await postJson("/api/confirm", { review: document0 });
      $("btn-confirm").hidden = true;
      const link = $("link-detail");
      link.href = "/app/cases/" + saved.id;
      link.hidden = false;
      setStatus("ok", saved.created ? "已保存为正式复核单。" : "该版本已确认过，返回同一份正式复核单。");
    } catch (error) {
      setStatus("error", error.message);
    }
  }

  function bind() {
    if ($("btn-intake")) $("btn-intake").addEventListener("click", runIntake);
    if ($("btn-audit")) $("btn-audit").addEventListener("click", runAudit);
    if ($("btn-confirm")) $("btn-confirm").addEventListener("click", confirmAudit);
  }

  document.addEventListener("DOMContentLoaded", bind);
})();
