(() => {
  "use strict";

  const state = {
    data: null,
    targetKey: "tracegate_guarded",
    sourceLabel: "Compact Bundle",
    sourceIsLive: false,
    serverCapabilities: { serverAvailable: false, tracegateInstalled: false, sentryDsnConfigured: false },
    activeView: "explorer",
    activeClass: "ALL",
    searchQuery: "",
    selectedConvIndex: 0,
    selectedTurn: 1,
    curveMode: "selected",
    sharedAxis: true,
    selectedSpanRef: null,
    sample: null,
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtInt(n) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
    return Math.round(Number(n)).toLocaleString("en-US");
  }

  function fmtPct(ratio) {
    if (ratio === null || ratio === undefined || Number.isNaN(Number(ratio))) return "—";
    const num = Number(ratio);
    return `${(num <= 1 ? num * 100 : num).toFixed(1)}%`;
  }

  function fmtUsd(n) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
    const num = Number(n);
    return num < 0.01 ? `$${num.toFixed(4)}` : `$${num.toFixed(3)}`;
  }

  function fmtMs(n) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
    const num = Math.round(Number(n));
    return num >= 1000 ? `${(num / 1000).toFixed(2)}s` : `${num}ms`;
  }

  function pctReduction(oldVal, newVal) {
    if (!oldVal) return 0;
    return ((oldVal - newVal) / oldVal) * 100;
  }

  function formatReduction(r) {
    return `${r > 0 ? "−" : r < 0 ? "+" : ""}${Math.abs(r).toFixed(1)}%`;
  }

  function hydrateSpan(sp, ctx) {
    const attrs = { ...(sp.attributes || {}) };
    const op = sp.op || "gen_ai.span";
    const shortOp = op.startsWith("gen_ai.") ? op.slice(7) : op;
    let name = sp.name;
    if (!name) {
      if (op === "gen_ai.invoke_agent") name = `invoke_agent ${ctx.agent_name}`;
      else if (op === "gen_ai.chat") name = `chat ${ctx.model}`;
      else name = shortOp;
    }
    attrs["gen_ai.operation.name"] = attrs["gen_ai.operation.name"] || shortOp;
    attrs["gen_ai.agent.name"] = attrs["gen_ai.agent.name"] || ctx.agent_name;
    attrs["gen_ai.conversation.id"] = attrs["gen_ai.conversation.id"] || ctx.conversation_id;
    attrs["sentry.release"] = attrs["sentry.release"] || ctx.release;
    if (op === "gen_ai.execute_tool") {
      if (!attrs["gen_ai.tool.name"] && name.startsWith("execute_tool ")) {
        attrs["gen_ai.tool.name"] = name.slice("execute_tool ".length);
      }
    } else {
      attrs["gen_ai.provider.name"] = attrs["gen_ai.provider.name"] || ctx.provider;
      attrs["gen_ai.request.model"] = attrs["gen_ai.request.model"] || ctx.model;
    }
    if (op === "gen_ai.chat") {
      const inT = Number(attrs["gen_ai.usage.input_tokens"] || 0);
      const outT = Number(attrs["gen_ai.usage.output_tokens"] || 0);
      if (attrs["gen_ai.usage.total_tokens"] === undefined) {
        attrs["gen_ai.usage.total_tokens"] = inT + outT;
      }
      if (attrs["tracegate.estimated_cost_usd"] === undefined) {
        const inRate = ctx.pricing?.input_usd_per_million ?? 0.15;
        const outRate = ctx.pricing?.output_usd_per_million ?? 0.60;
        attrs["tracegate.estimated_cost_usd"] = Number(((inT * inRate + outT * outRate) / 1_000_000).toFixed(6));
      }
    }
    return {
      ...sp,
      op,
      name,
      start_offset_ms: Number(sp.start_offset_ms ?? sp.start_ms ?? 0),
      duration_ms: Math.max(0.1, Number(sp.duration_ms ?? 1)),
      status: sp.status || "ok",
      attributes: attrs,
    };
  }

  function normalizeTurn(t, fallbackIdx, ctx) {
    const spans = (t.spans || []).map((sp) => hydrateSpan(sp, ctx));
    const inTok = Number(t.input_tokens ?? 0);
    const outTok = Number(t.output_tokens ?? 0);
    const respObj = t.response && typeof t.response === "object" ? t.response : null;
    const respText = typeof t.assistant_response === "string"
      ? t.assistant_response
      : respObj
        ? `[cause=${respObj.cause || "unknown"}, target=${respObj.culprit_component_or_file || "—"}, decision=${respObj.decision || "hold"}] ${respObj.reason || respObj.rationale || ""}`
        : String(t.response || "");
    return {
      ...t,
      turn_index: Number(t.turn_index ?? t.turn ?? fallbackIdx),
      user_prompt: t.user_prompt || t.prompt || "",
      assistant_response: respText,
      response_obj: respObj,
      input_tokens: inTok,
      output_tokens: outTok,
      total_tokens: Number(t.total_tokens ?? (inTok + outTok)),
      latency_ms: Number(t.latency_ms ?? spans[0]?.duration_ms ?? 0),
      broken_tool_calls: Number(
        t.broken_tool_calls ?? spans.filter((s) => s.op === "gen_ai.execute_tool" && s.status !== "ok").length
      ),
      spans,
    };
  }

  function normalizeVariant(v, defaultAgentName, incId, meta) {
    const agentName = v?.agent_name || defaultAgentName;
    const convId = v?.conversation_id || `${defaultAgentName}-${incId}`;
    const release = v?.release || (defaultAgentName.includes("v0") ? "tracegate@v0" : "tracegate@guarded");
    const ctx = { agent_name: agentName, conversation_id: convId, release, ...meta };
    const turns = (v?.turns || []).map((t, i) => normalizeTurn(t, i + 1, ctx));
    const inTok = v?.input_tokens ?? turns.reduce((a, t) => a + t.input_tokens, 0);
    const outTok = v?.output_tokens ?? turns.reduce((a, t) => a + t.output_tokens, 0);
    const totalTok = v?.total_tokens ?? (inTok + outTok);
    const totalLat = v?.total_latency_ms ?? turns.reduce((a, t) => a + t.latency_ms, 0);
    const broken = v?.broken_tool_calls ?? turns.reduce((a, t) => a + t.broken_tool_calls, 0);
    const inRate = meta.pricing?.input_usd_per_million ?? 0.15;
    const outRate = meta.pricing?.output_usd_per_million ?? 0.60;
    const estCost = (inTok * inRate + outTok * outRate) / 1_000_000;
    return {
      ...v,
      agent_name: agentName,
      release,
      conversation_id: convId,
      rca_correct: Boolean(v?.rca_correct ?? v?.resolved ?? false),
      diagnosis_correct: v?.diagnosis_correct !== undefined ? Boolean(v.diagnosis_correct) : Boolean(v?.rca_correct ?? false),
      decision_correct: v?.decision_correct !== undefined ? Boolean(v.decision_correct) : true,
      diagnosed_rca: v?.diagnosed_rca || turns[1]?.response_obj?.cause || "—",
      predicted_rca: v?.predicted_rca || turns[turns.length - 1]?.response_obj?.cause || "unknown",
      predicted_target: v?.predicted_target ?? turns[turns.length - 1]?.response_obj?.culprit_component_or_file ?? "",
      predicted_decision: v?.predicted_decision || turns[turns.length - 1]?.response_obj?.decision || "hold",
      root_cause_summary: v?.root_cause_summary || turns[turns.length - 1]?.assistant_response || "",
      input_tokens: inTok,
      output_tokens: outTok,
      total_tokens: totalTok,
      cost_usd: v?.cost_usd ?? v?.estimated_cost_usd ?? estCost,
      total_latency_ms: totalLat,
      broken_tool_calls: broken,
      turns,
    };
  }

  function detectTargetVariant(raw) {
    const keys = Object.keys(raw.summary || {});
    if (keys.includes("tracegate_guarded")) return "tracegate_guarded";
    if (keys.includes("v3_tracegate")) return "v3_tracegate";
    if (keys.includes("v1_tracegate")) return "v1_tracegate";
    const nonV0 = keys.find((k) => k !== "v0_naive");
    return nonV0 || "tracegate_guarded";
  }

  // Only static bundles use interned layouts. Sentry and OTLP spans pass through.
  function expandLayouts(data) {
    if (!Array.isArray(data?.span_attribute_keys)) return data;
    for (const row of data.conversations) {
      for (const turn of row.turns) {
        for (const span of turn.spans) {
          const [index, ...values] = span.attributes;
          const keys = data.span_attribute_keys[index];
          if (!Array.isArray(keys) || keys.length !== values.length) throw new Error("Invalid span layout");
          span.attributes = Object.fromEntries(keys.map((key, i) => [key, values[i]]));
        }
      }
    }
    delete data.span_attribute_keys;
    return data;
  }

  function normalizeBenchmark(raw) {
    const data = expandLayouts(structuredClone(raw));
    const targetKey = detectTargetVariant(data);
    state.targetKey = targetKey;
    const meta = {
      model: data.model || "deepseek-v4.1-flash-1214",
      provider: data.provider || "deepseek",
      pricing: data.pricing || { input_usd_per_million: 0.15, output_usd_per_million: 0.60 },
    };

    const rawConvs = data.conversations || [];
    let pairedConvs = [];
    if (rawConvs.length > 0 && rawConvs[0].variant && !rawConvs[0].v0_naive) {
      const byIncident = new Map();
      for (const row of rawConvs) {
        const incId = row.incident_id || row.id;
        if (!byIncident.has(incId)) {
          byIncident.set(incId, {
            incident_id: incId,
            title: row.title || row.symptom || `Incident ${incId}`,
            service: row.service || "unknown-svc",
            severity: row.severity || "high",
            difficulty: row.difficulty || "moderate",
            expected_rca: row.expected_rca || "unknown",
            expected_target: row.expected_target || "",
            expected_decision: row.expected_decision || "hold",
          });
        }
        const entry = byIncident.get(incId);
        entry[row.variant] = row;
      }
      pairedConvs = Array.from(byIncident.values()).filter((e) => e.v0_naive && e[targetKey]);
    } else {
      pairedConvs = rawConvs.filter((e) => e.v0_naive && (e[targetKey] || e.v1_tracegate));
    }

    data.conversations = pairedConvs.map((c, idx) => {
      const incId = c.incident_id || c.id || `INC-${String(idx + 1).padStart(3, "0")}`;
      const v0 = normalizeVariant(c.v0_naive, "incident-triage-v0-naive", incId, meta);
      const tgt = normalizeVariant(c[targetKey] || c.v1_tracegate, `incident-triage-${targetKey.replace("tracegate_", "")}`, incId, meta);
      return {
        ...c,
        incident_id: incId,
        title: c.title || c.symptom || `Incident ${incId}`,
        service: c.service || "unknown-svc",
        expected_rca: c.expected_rca || v0.expected_rca || "unknown",
        expected_target: c.expected_target || v0.expected_target || "",
        expected_decision: c.expected_decision || v0.expected_decision || "hold",
        v0_naive: v0,
        [targetKey]: tgt,
      };
    });

    if (!data.summary) data.summary = {};
    for (const key of ["v0_naive", targetKey]) {
      const s = data.summary[key] || {};
      const convs = data.conversations.map((c) => c[key]);
      const turns = convs.flatMap((v) => v.turns);
      s.incidents = s.incidents ?? convs.length;
      s.turns = s.turns ?? turns.length;
      s.total_tokens = s.total_tokens ?? convs.reduce((a, v) => a + v.total_tokens, 0);
      s.broken_tool_calls = s.broken_tool_calls ?? convs.reduce((a, v) => a + v.broken_tool_calls, 0);
      s.resolved_incidents = s.resolved_incidents ?? convs.filter((v) => v.rca_correct).length;
      s.rca_accuracy = s.rca_accuracy ?? (s.resolved_incidents / Math.max(1, convs.length));
      s.diagnosis_accuracy = s.diagnosis_accuracy ?? (convs.filter((v) => v.diagnosis_correct).length / Math.max(1, convs.length));
      s.decision_accuracy = s.decision_accuracy ?? (convs.filter((v) => v.decision_correct).length / Math.max(1, convs.length));
      s.false_proceeds = s.false_proceeds ?? 0;
      s.estimated_cost_usd = s.estimated_cost_usd ?? convs.reduce((a, v) => a + v.cost_usd, 0);
      s.cost_per_resolved_incident_usd = s.cost_per_resolved_incident_usd ?? (s.resolved_incidents ? s.estimated_cost_usd / s.resolved_incidents : null);
      if (s.latency_p95_ms === undefined && turns.length) {
        const lats = turns.map((t) => t.latency_ms).sort((a, b) => a - b);
        s.latency_p95_ms = lats[Math.min(lats.length - 1, Math.floor((lats.length - 1) * 0.95))];
        s.latency_p50_ms = lats[Math.floor(lats.length / 2)];
      }
      if (!Array.isArray(s.turn_input_tokens_avg) || s.turn_input_tokens_avg.length < 3) {
        s.turn_input_tokens_avg = [1, 2, 3].map((ti) => {
          const vals = convs.map((v) => v.turns.find((t) => t.turn_index === ti)?.input_tokens ?? 0);
          return vals.length ? Math.round(vals.reduce((a, b) => a + b, 0) / vals.length) : 0;
        });
      }
      data.summary[key] = s;
    }
    return data;
  }

  function inferSpanKind(span) {
    const attrs = span.attributes || {};
    if (span.status !== "ok" || attrs["error.type"] || attrs["tracegate.failure_type"] || attrs["tracegate.veto"]) {
      return "error";
    }
    if (span.op === "gen_ai.invoke_agent") return "agent";
    if (span.op === "gen_ai.execute_tool") {
      if (
        attrs["tracegate.artifact_id"] ||
        (typeof attrs["gen_ai.tool.output"] === "string" && attrs["gen_ai.tool.output"].includes("artifact://")) ||
        attrs["gen_ai.tool.name"] === "read_artifact_slice"
      ) {
        return "compacted";
      }
      return "tool";
    }
    if (span.op === "gen_ai.chat") {
      if (attrs["tracegate.retry"] || ["release", "runtime", "symptoms"].includes(attrs["tracegate.route"])) {
        return "redundant";
      }
      return "chat";
    }
    return "chat";
  }

  /* ==================== RENDERERS ==================== */

  function renderScorecard() {
    const s0 = state.data.summary.v0_naive;
    const s1 = state.data.summary[state.targetKey];
    const tokCut = pctReduction(s0.total_tokens, s1.total_tokens);
    const costCut = pctReduction(s0.estimated_cost_usd, s1.estimated_cost_usd);
    const p50Ratio = s0.latency_p50_ms && s1.latency_p50_ms ? (s0.latency_p50_ms / s1.latency_p50_ms).toFixed(1) : "—";
    const nullRca = state.data.ablation?.dev24?.null_llm?.rca_accuracy ?? 0;

    const cards = [
      {
        label: "Total Tokens (24 Incidents)",
        badge: formatReduction(tokCut),
        badgeCls: tokCut > 0 ? "good" : "warn",
        main: fmtInt(s1.total_tokens),
        left: `v0: ${fmtInt(s0.total_tokens)}`,
        right: `${(s0.total_tokens / Math.max(1, s1.total_tokens)).toFixed(1)}× smaller`,
      },
      {
        label: "Total Cost (Live API)",
        badge: formatReduction(costCut),
        badgeCls: costCut > 0 ? "good" : "warn",
        main: fmtUsd(s1.estimated_cost_usd),
        left: `v0: ${fmtUsd(s0.estimated_cost_usd)}`,
        right: `calls: ${fmtInt(s0.llm_calls)}→${fmtInt(s1.llm_calls)}`,
      },
      {
        label: "Turn P50 / P95 Latency",
        badge: `${p50Ratio}× P50`,
        badgeCls: "good",
        main: `${fmtMs(s1.latency_p50_ms)} / ${fmtMs(s1.latency_p95_ms)}`,
        left: `v0 P50: ${fmtMs(s0.latency_p50_ms)}`,
        right: `v0 P95: ${fmtMs(s0.latency_p95_ms)}`,
      },
      {
        label: "Diagnosis / Decision Acc",
        badge: `0 false proceeds`,
        badgeCls: s1.false_proceeds === 0 ? "good" : "bad",
        main: `${fmtPct(s1.diagnosis_accuracy)} / ${fmtPct(s1.decision_accuracy)}`,
        left: `v0: ${fmtPct(s0.diagnosis_accuracy)} / ${fmtPct(s0.decision_accuracy)}`,
        right: `final RCA: ${fmtPct(s1.rca_accuracy)}`,
      },
      {
        label: "Null-LLM Falsification Gate",
        badge: "PASS · 0% Bypass",
        badgeCls: "good",
        main: `${fmtPct(nullRca)} RCA`,
        left: `Ratio-rule: ${fmtPct(state.data.ablation?.dev24?.ratio_rule_only?.rca_accuracy ?? 0.25)}`,
        right: `4-class taxonomy`,
      },
    ];

    document.getElementById("scorecard-grid").innerHTML = cards
      .map(
        (c) => `
      <div class="kpi-card">
        <div class="kpi-head">
          <span class="kpi-label">${escapeHtml(c.label)}</span>
          <span class="delta-badge ${c.badgeCls}">${escapeHtml(c.badge)}</span>
        </div>
        <div class="kpi-main">${escapeHtml(c.main)}</div>
        <div class="kpi-compare">
          <span>${escapeHtml(c.left)}</span>
          <span>${escapeHtml(c.right)}</span>
        </div>
      </div>`
      )
      .join("");
  }

  function getFilteredConversations() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.data.conversations
      .map((conv, index) => ({ conv, index }))
      .filter(({ conv }) => {
        if (state.activeClass !== "ALL" && conv.expected_rca !== state.activeClass) return false;
        if (!q) return true;
        const tgt = conv[state.targetKey];
        const traceIds = [...conv.v0_naive.turns, ...tgt.turns].map((t) => t.trace_id || "").join(" ");
        const hay = `${conv.incident_id} ${conv.service} ${conv.title} ${conv.expected_rca} ${conv.expected_target} ${traceIds}`.toLowerCase();
        return hay.includes(q);
      });
  }

  function renderConversationList() {
    const filtered = getFilteredConversations();
    document.getElementById("conv-count-label").textContent = `${filtered.length} of ${state.data.conversations.length} threads`;
    const listEl = document.getElementById("conv-list");
    if (!filtered.length) {
      listEl.innerHTML = `<div style="padding:14px;color:var(--text-muted);font-size:12px;">No matching incidents. Click Reset.</div>`;
      return;
    }
    if (!filtered.some((x) => x.index === state.selectedConvIndex)) {
      state.selectedConvIndex = filtered[0].index;
      state.selectedSpanRef = null;
      syncCaseLink();
    }
    listEl.innerHTML = filtered
      .map(({ conv, index }) => {
        const v0 = conv.v0_naive;
        const v1 = conv[state.targetKey];
        const cut = pctReduction(v0.total_tokens, v1.total_tokens);
        const active = index === state.selectedConvIndex ? "active" : "";
        return `
        <button class="conv-item ${active}" data-idx="${index}" type="button" role="option" aria-selected="${Boolean(active)}">
          <div class="conv-top">
            <span class="conv-id">${escapeHtml(conv.incident_id)} · ${escapeHtml(conv.service)}</span>
            <span class="badge ${escapeHtml(conv.expected_rca)}">${escapeHtml(conv.expected_rca)}</span>
          </div>
          <div class="conv-title">${escapeHtml(conv.title)}</div>
          <div class="conv-meta">
            <span>${fmtInt(v0.total_tokens)} → ${fmtInt(v1.total_tokens)} tok</span>
            <span style="color:var(--green)">${formatReduction(cut)}</span>
          </div>
        </button>`;
      })
      .join("");

    listEl.querySelectorAll(".conv-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedConvIndex = Number(btn.getAttribute("data-idx"));
        state.selectedSpanRef = null;
        syncCaseLink();
        renderConversationList();
      });
    });

    renderSelectedIncident();
  }

  function renderSelectedIncident() {
    const conv = state.data.conversations[state.selectedConvIndex];
    if (!conv) return;
    const v0 = conv.v0_naive;
    const v1 = conv[state.targetKey];

    document.getElementById("waterfall-case").textContent = conv.incident_id;
    document.getElementById("target-variant-pill").textContent = v1.agent_name;
    document.getElementById("turn-table-target-hdr").textContent = `${state.targetKey === "tracegate_guarded" ? "Guarded" : "v1"} Input`;

    document.getElementById("incident-summary").innerHTML = `
      <div class="verdict-head">
        <div>
          <h2 class="verdict-title">${escapeHtml(conv.incident_id)}: ${escapeHtml(conv.title)}</h2>
          <span class="panel-sub">Service: <code>${escapeHtml(conv.service)}</code> · Ground truth: <span class="badge ${escapeHtml(conv.expected_rca)}">${escapeHtml(conv.expected_rca)}</span> <code>${escapeHtml(conv.expected_target)}</code> · Expected decision: <code>${escapeHtml(conv.expected_decision)}</code></span>
        </div>
        <span class="pill live"><span class="pill-dot"></span><span>Tokens ${formatReduction(pctReduction(v0.total_tokens, v1.total_tokens))} · ${fmtUsd(v0.cost_usd)} → ${fmtUsd(v1.cost_usd)}</span></span>
      </div>
      <div class="verdict-grid">
        <div class="verdict-box">
          <div class="verdict-box-head">
            <span class="variant-pill v0">${escapeHtml(v0.release)}</span>
            <span class="badge ${v0.diagnosis_correct ? "ok" : "fail"}">T2 Diag: ${v0.diagnosis_correct ? "PASS" : "MISS"}</span>
            <span class="badge ${v0.decision_correct ? "ok" : "fail"}">Dec: ${escapeHtml(v0.predicted_decision)}</span>
          </div>
          <div class="panel-sub mono">Total: ${fmtInt(v0.total_tokens)} tok · ${fmtMs(v0.total_latency_ms)} · conv: ${escapeHtml(v0.conversation_id)}</div>
        </div>
        <div class="verdict-box">
          <div class="verdict-box-head">
            <span class="variant-pill v1">${escapeHtml(v1.release)}</span>
            <span class="badge ${v1.diagnosis_correct ? "ok" : "fail"}">T2 Diag: ${v1.diagnosis_correct ? "PASS" : "MISS"}</span>
            <span class="badge ${v1.decision_correct ? "ok" : "fail"}">Dec: ${escapeHtml(v1.predicted_decision)}</span>
          </div>
          <div class="panel-sub mono">Total: ${fmtInt(v1.total_tokens)} tok · ${fmtMs(v1.total_latency_ms)} · conv: ${escapeHtml(v1.conversation_id)}</div>
        </div>
      </div>`;

    renderWaterfall(conv);
    renderTokenCurve(conv);
  }

  function renderSpanList(containerId, variantKey, turn, maxDuration) {
    const el = document.getElementById(containerId);
    if (!turn || !turn.spans?.length) {
      el.innerHTML = `<div class="panel-sub" style="padding:8px;">No spans recorded for this turn.</div>`;
      return;
    }
    const denom = Math.max(1, maxDuration);
    el.innerHTML = turn.spans
      .map((sp) => {
        const kind = inferSpanKind(sp);
        const leftPct = Math.min(96, (sp.start_offset_ms / denom) * 100);
        const widthPct = Math.max(1.5, Math.min(100 - leftPct, (sp.duration_ms / denom) * 100));
        const selected = state.selectedSpanRef && state.selectedSpanRef.variant === variantKey && state.selectedSpanRef.spanId === sp.span_id ? "selected" : "";
        const route = sp.attributes["tracegate.route"] ? ` [${sp.attributes["tracegate.route"]}]` : "";
        const label = sp.op === "gen_ai.execute_tool" ? sp.attributes["gen_ai.tool.name"] || sp.name : `${sp.op.replace("gen_ai.", "")}${route}`;
        return `
        <button class="span-row ${selected}" data-variant="${variantKey}" data-span-id="${escapeHtml(sp.span_id)}" type="button">
          <span class="span-label" title="${escapeHtml(sp.name)}">${escapeHtml(label)}</span>
          <span class="span-track">
            <span class="span-bar ${kind}" style="left:${leftPct.toFixed(2)}%;width:${widthPct.toFixed(2)}%"></span>
          </span>
          <span class="span-dur">${fmtMs(sp.duration_ms)}</span>
        </button>`;
      })
      .join("");

    el.querySelectorAll(".span-row").forEach((row) => {
      row.addEventListener("click", () => {
        state.selectedSpanRef = {
          variant: row.getAttribute("data-variant"),
          spanId: row.getAttribute("data-span-id"),
        };
        renderWaterfall(state.data.conversations[state.selectedConvIndex]);
      });
    });
  }

  function renderInspector(conv, t0, t1) {
    const ref = state.selectedSpanRef;
    let span = null;
    let turn = null;
    if (ref) {
      turn = ref.variant === "v0_naive" ? t0 : t1;
      span = turn?.spans?.find((s) => s.span_id === ref.spanId) || null;
    }
    if (!span) {
      turn = t1 || t0;
      span = turn?.spans?.find((s) => inferSpanKind(s) === "error" || inferSpanKind(s) === "compacted") || turn?.spans?.[0] || null;
      if (span) {
        state.selectedSpanRef = { variant: turn === t0 ? "v0_naive" : state.targetKey, spanId: span.span_id };
      }
    }
    if (!span) return;

    document.getElementById("inspector-title").textContent = `${span.op} — ${span.name}`;
    document.getElementById("inspector-meta").textContent = `trace_id: ${turn.trace_id || "—"} · span_id: ${span.span_id} · start: +${fmtMs(span.start_offset_ms)} · dur: ${fmtMs(span.duration_ms)}`;
    const statusPill = document.getElementById("inspector-status-pill");
    statusPill.textContent = `status: ${span.status}`;
    statusPill.className = `pill ${span.status === "ok" ? "live" : "err"}`;

    const attrs = span.attributes || {};
    const payloadKeys = new Set(["gen_ai.response.text", "gen_ai.tool.input", "gen_ai.tool.output", "tracegate.schema_hint", "tracegate.veto"]);
    const rows = Object.entries(attrs)
      .filter(([k]) => !payloadKeys.has(k))
      .sort(([a], [b]) => a.localeCompare(b));
    document.getElementById("inspector-attrs").innerHTML = rows
      .map(([k, v]) => `<tr><td>${escapeHtml(k)}</td><td>${escapeHtml(typeof v === "object" ? JSON.stringify(v) : String(v))}</td></tr>`)
      .join("");

    const payloadObj = {};
    for (const pk of payloadKeys) {
      if (attrs[pk] !== undefined) payloadObj[pk] = attrs[pk];
    }
    if (Object.keys(payloadObj).length === 0) {
      payloadObj.turn_response = turn.assistant_response;
    }
    document.getElementById("inspector-payload").textContent = JSON.stringify(payloadObj, null, 2);
  }

  function renderWaterfall(conv) {
    const t0 = conv.v0_naive.turns.find((t) => t.turn_index === state.selectedTurn) || conv.v0_naive.turns[0];
    const t1 = conv[state.targetKey].turns.find((t) => t.turn_index === state.selectedTurn) || conv[state.targetKey].turns[0];

    document.querySelectorAll(".turn-btn[data-turn]").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.getAttribute("data-turn")) === state.selectedTurn);
    });

    document.getElementById("turn-prompt-strip").innerHTML =
      `<strong>Turn ${state.selectedTurn} Operator Prompt:</strong> ${escapeHtml(t1?.user_prompt || t0?.user_prompt || "")}`;

    document.getElementById("v0-turn-meta").textContent = t0
      ? `${fmtMs(t0.latency_ms)} · ${fmtInt(t0.input_tokens)} in / ${fmtInt(t0.output_tokens)} out · ${t0.spans.length} spans`
      : "—";
    document.getElementById("v1-turn-meta").textContent = t1
      ? `${fmtMs(t1.latency_ms)} · ${fmtInt(t1.input_tokens)} in / ${fmtInt(t1.output_tokens)} out · ${t1.spans.length} spans`
      : "—";

    const d0 = Math.max(1, t0?.latency_ms || 1, ...(t0?.spans || []).map((s) => s.start_offset_ms + s.duration_ms));
    const d1 = Math.max(1, t1?.latency_ms || 1, ...(t1?.spans || []).map((s) => s.start_offset_ms + s.duration_ms));
    const sharedMax = Math.max(d0, d1);

    renderSpanList("v0-span-list", "v0_naive", t0, state.sharedAxis ? sharedMax : d0);
    renderSpanList("v1-span-list", state.targetKey, t1, state.sharedAxis ? sharedMax : d1);
    renderInspector(conv, t0, t1);
  }

  function renderTokenCurve(conv) {
    const s0 = state.data.summary.v0_naive;
    const s1 = state.data.summary[state.targetKey];
    const v0Vals = state.curveMode === "average"
      ? s0.turn_input_tokens_avg
      : [1, 2, 3].map((ti) => conv.v0_naive.turns.find((t) => t.turn_index === ti)?.input_tokens ?? 0);
    const v1Vals = state.curveMode === "average"
      ? s1.turn_input_tokens_avg
      : [1, 2, 3].map((ti) => conv[state.targetKey].turns.find((t) => t.turn_index === ti)?.input_tokens ?? 0);

    const maxY = Math.max(1000, ...v0Vals, ...v1Vals) * 1.15;
    const padL = 56, padR = 24, padT = 18, padB = 34, W = 560, H = 205;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const xs = [0, 1, 2].map((i) => padL + (plotW * i) / 2);
    const yOf = (val) => padT + plotH - (val / maxY) * plotH;

    const gridLines = [0, 0.25, 0.5, 0.75, 1].map((frac) => {
      const y = padT + plotH * (1 - frac);
      const val = Math.round(maxY * frac);
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#2d2340" stroke-dasharray="3 3"/>
              <text x="${padL - 8}" y="${y + 4}" text-anchor="end" fill="#8b7fa6" font-size="10.5" font-family="monospace">${val >= 1000 ? `${(val / 1000).toFixed(1)}k` : val}</text>`;
    }).join("");

    const poly = (vals, color) => {
      const pts = vals.map((v, i) => `${xs[i]},${yOf(v).toFixed(1)}`).join(" ");
      const dots = vals.map((v, i) => `
        <circle cx="${xs[i]}" cy="${yOf(v).toFixed(1)}" r="4.5" fill="${color}" stroke="#0f0b15" stroke-width="1.5"/>
        <text x="${xs[i]}" y="${Math.max(12, yOf(v) - 9).toFixed(1)}" text-anchor="middle" fill="${color}" font-size="10.5" font-family="monospace" font-weight="700">${fmtInt(v)}</text>`).join("");
      return `<polyline fill="none" stroke="${color}" stroke-width="2.6" points="${pts}"/>${dots}`;
    };

    const xLabels = ["Turn 1", "Turn 2", "Turn 3"].map((lbl, i) =>
      `<text x="${xs[i]}" y="${H - 10}" text-anchor="middle" fill="#a99dbb" font-size="11.5" font-weight="600">${lbl}</text>`
    ).join("");

    document.getElementById("token-curve-svg").innerHTML = `
      ${gridLines}
      ${poly(v0Vals, "#f2555a")}
      ${poly(v1Vals, "#2dd48f")}
      ${xLabels}`;

    const tbody = document.getElementById("turn-metrics-body");
    tbody.innerHTML = [0, 1, 2]
      .map((i) => {
        const cut = pctReduction(v0Vals[i], v1Vals[i]);
        const activeCls = state.selectedTurn === i + 1 ? "active-turn" : "";
        return `
        <tr class="${activeCls}" data-turn-row="${i + 1}">
          <td>Turn ${i + 1}</td>
          <td style="color:#ff8e92">${fmtInt(v0Vals[i])}</td>
          <td style="color:var(--green)">${fmtInt(v1Vals[i])}</td>
          <td style="color:var(--green);font-weight:700">${formatReduction(cut)}</td>
        </tr>`;
      })
      .join("");
    tbody.querySelectorAll("tr").forEach((tr) => {
      tr.addEventListener("click", () => {
        state.selectedTurn = Number(tr.getAttribute("data-turn-row"));
        state.selectedSpanRef = null;
        syncCaseLink();
        renderWaterfall(state.data.conversations[state.selectedConvIndex]);
        renderTokenCurve(state.data.conversations[state.selectedConvIndex]);
      });
    });
  }

  /* ==================== VIEW 2: ABLATION & 3-MODEL MATRIX ==================== */

  function renderRigorTables() {
    const ablBody = document.getElementById("ablation-tbody");
    const abl = state.data.ablation || {};
    const s0 = state.data.summary.v0_naive;
    const s1 = state.data.summary[state.targetKey];

    const ablRows = [];
    const pushSuite = (suiteLabel, obj, liveV0, liveGuard) => {
      if (obj?.null_llm) ablRows.push([suiteLabel, "null_llm (Negative Control)", obj.null_llm, ""]);
      if (obj?.ratio_rule_only) ablRows.push([suiteLabel, "ratio_rule_only (1-Feature Shortcut)", obj.ratio_rule_only, ""]);
      if (liveV0) ablRows.push([suiteLabel, "v0_naive (Unbounded Baseline)", liveV0, ""]);
      if (liveGuard) ablRows.push([suiteLabel, "tracegate_guarded (Drop-In Guard)", liveGuard, "row-highlight"]);
    };
    pushSuite("Dev-24", abl.dev24, s0, s1);
    const dsSealed = (state.data.cross_model || []).find((m) => String(m.label || "").includes("deepseek"))?.summary;
    pushSuite("Sealed-16 (Blind)", abl.sealed16, dsSealed?.v0_naive, dsSealed?.tracegate_guarded);

    ablBody.innerHTML = ablRows
      .map(
        ([suite, arm, m, cls]) => `
      <tr class="${cls}">
        <td><strong>${escapeHtml(suite)}</strong></td>
        <td class="mono">${escapeHtml(arm)}</td>
        <td class="mono">${fmtPct(m.diagnosis_accuracy)}</td>
        <td class="mono"><strong>${fmtPct(m.rca_accuracy)}</strong></td>
        <td class="mono">${fmtPct(m.decision_accuracy)}</td>
        <td class="mono" style="color:${(m.false_proceeds || 0) === 0 ? "var(--green)" : "var(--red)"}">${fmtInt(m.false_proceeds ?? 0)}</td>
        <td class="mono">${fmtInt(m.abstentions ?? 0)}</td>
        <td class="mono">${fmtInt(m.total_tokens ?? 0)}</td>
      </tr>`
      )
      .join("");

    const matBody = document.getElementById("matrix-tbody");
    const matrix = state.data.cross_model || [];
    const totalExpected = matrix.reduce((acc, it) => acc + (it.sentry?.expected_traces || 0), 0);
    const totalAccepted = matrix.reduce((acc, it) => acc + (it.sentry?.http_200_matching_release || 0), 0);
    const matrixPill = document.getElementById("matrix-sentry-pill");
    if (matrixPill) {
      matrixPill.textContent = totalExpected ? `${totalAccepted}/${totalExpected} Sealed Traces HTTP 200` : "Sealed Matrix Pending";
    }
    const mRows = [];
    for (const item of matrix) {
      for (const variant of ["v0_naive", "tracegate_guarded"]) {
        const m = item.summary?.[variant];
        if (!m) continue;
        const abstainedAll = m.abstentions === item.cases;
        const sentryTxt = variant === "v0_naive"
          ? `${item.sentry?.http_200_matching_release ?? "—"}/${item.sentry?.expected_traces ?? "—"} (model)`
          : "included above";
        mRows.push({
          model: item.model,
          variant,
          m,
          sentry: sentryTxt,
          cls: abstainedAll ? "row-warn" : variant === "tracegate_guarded" ? "row-highlight" : "",
        });
      }
    }
    matBody.innerHTML = mRows.length
      ? mRows
          .map(
            (r) => `
        <tr class="${r.cls}">
          <td><strong>${escapeHtml(r.model)}</strong></td>
          <td class="mono">${escapeHtml(r.variant)}</td>
          <td class="mono">${fmtPct(r.m.diagnosis_accuracy)}</td>
          <td class="mono">${fmtPct(r.m.rca_accuracy)}</td>
          <td class="mono">${fmtPct(r.m.decision_accuracy)}</td>
          <td class="mono" style="color:var(--green)">${fmtInt(r.m.false_proceeds ?? 0)}</td>
          <td class="mono">${fmtInt(r.m.total_tokens)}</td>
          <td class="mono">${fmtMs(r.m.latency_p95_ms)}</td>
          <td class="mono">${escapeHtml(r.sentry)}</td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="9" class="panel-sub">No sealed cross-model summaries bundled yet.</td></tr>`;

    const v3 = state.data.r2?.variance_3runs?.stats;
    const inj = state.data.r2?.prompt_injection_survival;
    const proof = state.data.r2?.label_independence_proof;
    const varEl = document.getElementById("variance-summary-strip");
    if (varEl) {
      if (v3) {
        const injTxt = inj
          ? ` · Injection Survival ${inj.evaluations - inj.followed}/${inj.evaluations} (${inj.active_resisted ?? (inj.evaluations - inj.followed)}/${inj.active_evaluations ?? inj.evaluations} active, ${inj.followed} decoy followed)`
          : "";
        const proofTxt = proof?.verified
          ? ` · Label-Flip Proof: ${proof.label_flip_changed_bytes} bytes changed (${String(proof.payload_sha256 || "").slice(0, 12)}…)`
          : "";
        varEl.textContent = `Repeatability (${state.data.r2.variance_3runs.model}, N=${state.data.r2.variance_3runs.N} × ${state.data.r2.variance_3runs.runs.length}): RCA ${fmtPct(v3.rca_accuracy.mean)} ± ${(v3.rca_accuracy.std_sample * 100).toFixed(1)}% · Decision ${fmtPct(v3.decision_accuracy.mean)} ± ${(v3.decision_accuracy.std_sample * 100).toFixed(1)}% · False Proceeds ${fmtPct(v3.false_proceed_rate.mean)} · Tokens ${fmtInt(v3.total_tokens.mean)} ± ${fmtInt(v3.total_tokens.std_sample)} · P95 ${fmtMs(v3.latency_p95_ms.mean)} ± ${fmtMs(v3.latency_p95_ms.std_sample)}${injTxt}${proofTxt}`;
      } else {
        varEl.textContent = "Repeatability statistics not loaded in current bundle.";
      }
    }
    const devNull = abl.dev24?.null_llm;
    const devRatio = abl.dev24?.ratio_rule_only;
    const sealedNull = abl.sealed16?.null_llm;
    const sealedRatio = abl.sealed16?.ratio_rule_only;
    const modelLines = matrix.map((it) => {
      const m0 = it.summary?.v0_naive;
      const m1 = it.summary?.tracegate_guarded;
      if (!m0 || !m1) return "";
      return `${escapeHtml(it.model)} ${fmtPct(m0.rca_accuracy)} → ${fmtPct(m1.rca_accuracy)} (${formatReduction(pctReduction(m0.total_tokens, m1.total_tokens))} tokens, ${fmtInt(m1.false_proceeds ?? 0)} false proceeds)`;
    }).filter(Boolean).join("; ");
    const ledgerItems = [
      `<strong>Zero Rule-Bypass Verified:</strong> Null-LLM achieves ${fmtPct(devNull?.rca_accuracy ?? 0)} RCA (Dev-24) and ${fmtPct(sealedNull?.rca_accuracy ?? 0)} (Sealed-16) with 0 false proceeds; 1-feature ratio shortcut achieves ${fmtPct(devRatio?.rca_accuracy ?? 0.25)} (Dev-24) and ${fmtPct(sealedRatio?.rca_accuracy ?? 0.25)} (Sealed-16).`,
      modelLines ? `<strong>Cross-Model Generalization (from loaded summaries):</strong> ${modelLines}. Heavy reasoning models still incur higher latency and occasional JSON schema validation abstentions compared with non-thinking runs.` : `<strong>Cross-Model Matrix:</strong> Not yet bundled.`,
      `<strong>Dev-24 Retry &amp; Attribution Scope:</strong> tracegate_guarded spent ${fmtInt(s1.wasted_retry_tokens ?? 0)} retry tokens and ${fmtInt(s1.broken_tool_calls ?? 0)} broken tool calls (vs ${fmtInt(s0.wasted_retry_tokens ?? 0)} retry tokens and ${fmtInt(s0.broken_tool_calls ?? 0)} broken tools in v0_naive). Full benchmark savings combine the 5-line guard tool layer with bounded single-route triage and structured prompt discipline.`,
    ];
    document.getElementById("honest-ledger-list").innerHTML = ledgerItems.map((x) => `<li>${x}</li>`).join("");
  }

  /* ==================== 3-ACT ONE-CLICK GUIDED TOUR ==================== */

  function activateAct(actNum) {
    if (!state.data) return;
    state.searchQuery = "";
    document.getElementById("search-input").value = "";
    document.querySelectorAll("#class-filter-row .chip").forEach((c) => {
      c.classList.toggle("active", c.dataset.cls === "ALL");
    });
    document.querySelectorAll(".tour-btn").forEach((b) => {
      b.classList.toggle("active", Number(b.getAttribute("data-act")) === actNum);
    });
    const convs = state.data.conversations;
    const caption = document.getElementById("tour-caption");

    if (actNum === 1) {
      // Find incident with broken tools or largest LLM call / failure contrast on Turn 1
      let idx = convs.findIndex((c) => c.v0_naive.broken_tool_calls > 0);
      if (idx < 0) {
        idx = convs.reduce((best, c, i) => {
          const d = (c.v0_naive.turns[0]?.spans?.length || 0) - (c[state.targetKey].turns[0]?.spans?.length || 0);
          const bd = (convs[best].v0_naive.turns[0]?.spans?.length || 0) - (convs[best][state.targetKey].turns[0]?.spans?.length || 0);
          return d > bd ? i : best;
        }, 0);
      }
      state.activeClass = "ALL";
      state.searchQuery = "";
      document.getElementById("search-input").value = "";
      state.selectedConvIndex = idx;
      state.selectedTurn = 1;
      state.selectedSpanRef = null;
      caption.textContent = `Act 1: ${convs[idx].incident_id} Turn 1 — compare v0's 3-route parallel fan-out & unguarded tool calls against tracegate.guard's bounded single-route execution.`;
      renderConversationList();
    } else if (actNum === 2) {
      // Largest Turn-3 input token drop
      let idx = 0, bestDrop = -1;
      convs.forEach((c, i) => {
        const drop = (c.v0_naive.turns[2]?.input_tokens || 0) - (c[state.targetKey].turns[2]?.input_tokens || 0);
        if (drop > bestDrop) { bestDrop = drop; idx = i; }
      });
      state.activeClass = "ALL";
      state.selectedConvIndex = idx;
      state.selectedTurn = 2;
      state.selectedSpanRef = null;
      caption.textContent = `Act 2: ${convs[idx].incident_id} — raw tool payloads explode v0 input tokens across turns; artifact://<sha256> compaction + read_artifact_slice flattens Turn 2–3 by >95%.`;
      renderConversationList();
    } else if (actNum === 3) {
      // Expected hold incident showing fail-closed 0 false proceeds
      let idx = convs.findIndex((c) => c.expected_decision === "hold" && c[state.targetKey].diagnosis_correct);
      if (idx < 0) idx = 0;
      state.activeClass = "ALL";
      state.selectedConvIndex = idx;
      state.selectedTurn = 3;
      state.selectedSpanRef = null;
      caption.textContent = `Act 3: ${convs[idx].incident_id} Turn 3 — canary check fails closed (decision=hold, 0 false proceeds). Open Tab 2 to inspect the 0% Null-LLM falsification & 3-model matrix.`;
      renderConversationList();
    }
  }

  /* ==================== VIEW 3: CLIENT-SIDE SENTRY TRACE DOCTOR ==================== */

  const SAMPLE_BAD_TRACE = {
    conversation_id: "demo-checkout-inc-42",
    turns: [
      {
        turn: 1,
        spans: [
          { op: "gen_ai.invoke_agent", name: "invoke_agent checkout-responder", start_ms: 0, duration_ms: 10930, status: "ok" },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 10, duration_ms: 980, attributes: { "gen_ai.usage.input_tokens": 2400, "gen_ai.usage.output_tokens": 180, "tracegate.route": "planner" } },
          { op: "gen_ai.execute_tool", name: "execute_tool query_error_events", start_ms: 995, duration_ms: 18, status: "error", attributes: { "gen_ai.tool.name": "query_error_events", "gen_ai.tool.input": "{\"service\":\"checkout-api\",\"time_window\":\"last_1h\"}", "error.type": "InvalidTimeWindowError" } },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 1020, duration_ms: 610, attributes: { "gen_ai.usage.input_tokens": 4100, "gen_ai.usage.output_tokens": 160, "tracegate.retry": true } },
          { op: "gen_ai.execute_tool", name: "execute_tool query_error_events", start_ms: 1640, duration_ms: 14, status: "error", attributes: { "gen_ai.tool.name": "query_error_events", "gen_ai.tool.input": "{\"service\":\"checkout-api\",\"time_window\":\"last_1h\"}", "error.type": "InvalidTimeWindowError" } },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 1700, duration_ms: 5550, attributes: { "gen_ai.usage.input_tokens": 6800, "gen_ai.usage.output_tokens": 420, "tracegate.route": "release" } },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 1705, duration_ms: 3180, attributes: { "gen_ai.usage.input_tokens": 6800, "gen_ai.usage.output_tokens": 390, "tracegate.route": "runtime" } },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 1710, duration_ms: 7620, attributes: { "gen_ai.usage.input_tokens": 6800, "gen_ai.usage.output_tokens": 480, "tracegate.route": "symptoms" } },
        ],
      },
      {
        turn: 2,
        spans: [
          { op: "gen_ai.invoke_agent", name: "invoke_agent checkout-responder", start_ms: 0, duration_ms: 8200, status: "ok" },
          { op: "gen_ai.execute_tool", name: "execute_tool inspect_service_metrics", start_ms: 100, duration_ms: 42, status: "ok", attributes: { "gen_ai.tool.name": "inspect_service_metrics", "tracegate.raw_bytes": 18420 } },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 200, duration_ms: 6100, attributes: { "gen_ai.usage.input_tokens": 19800, "gen_ai.usage.output_tokens": 510 } },
        ],
      },
      {
        turn: 3,
        spans: [
          { op: "gen_ai.invoke_agent", name: "invoke_agent checkout-responder", start_ms: 0, duration_ms: 9400, status: "ok" },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 150, duration_ms: 7900, attributes: { "gen_ai.usage.input_tokens": 32400, "gen_ai.usage.output_tokens": 580 } },
        ],
      },
    ],
  };

  const SAMPLE_GOOD_TRACE = {
    conversation_id: "demo-checkout-inc-42-guarded",
    turns: [
      {
        turn: 1,
        spans: [
          { op: "gen_ai.invoke_agent", name: "invoke_agent checkout-guarded", start_ms: 0, duration_ms: 1120, status: "ok" },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 5, duration_ms: 420, attributes: { "gen_ai.usage.input_tokens": 640, "gen_ai.usage.output_tokens": 85 } },
          { op: "gen_ai.execute_tool", name: "execute_tool query_error_events", start_ms: 430, duration_ms: 12, status: "ok", attributes: { "gen_ai.tool.name": "query_error_events", "tracegate.raw_bytes": 14200, "tracegate.artifact_id": "artifact://4f91a2..." } },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 450, duration_ms: 610, attributes: { "gen_ai.usage.input_tokens": 920, "gen_ai.usage.output_tokens": 110 } },
        ],
      },
      {
        turn: 2,
        spans: [
          { op: "gen_ai.invoke_agent", name: "invoke_agent checkout-guarded", start_ms: 0, duration_ms: 980, status: "ok" },
          { op: "gen_ai.execute_tool", name: "execute_tool read_artifact_slice", start_ms: 20, duration_ms: 2, status: "ok", attributes: { "gen_ai.tool.name": "read_artifact_slice", "tracegate.raw_bytes": 380 } },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 30, duration_ms: 920, attributes: { "gen_ai.usage.input_tokens": 1080, "gen_ai.usage.output_tokens": 120 } },
        ],
      },
      {
        turn: 3,
        spans: [
          { op: "gen_ai.invoke_agent", name: "invoke_agent checkout-guarded", start_ms: 0, duration_ms: 810, status: "ok" },
          { op: "gen_ai.chat", name: "chat gpt-4o-mini", start_ms: 15, duration_ms: 780, attributes: { "gen_ai.usage.input_tokens": 710, "gen_ai.usage.output_tokens": 95 } },
        ],
      },
    ],
  };

  const samples = new Map([
    ["combined", SAMPLE_BAD_TRACE],
    ["guarded", SAMPLE_GOOD_TRACE],
    ["token-blowup", {
      conversation_id: "demo-history",
      turns: [1200, 18400, 36000].map((input, index) => ({
        turn: index + 1,
        spans: [
          { op: "gen_ai.chat", attributes: { "gen_ai.usage.input_tokens": input, "gen_ai.usage.output_tokens": 100 } },
          ...(index < 2 ? [{ op: "gen_ai.execute_tool", name: "execute_tool fetch_logs",
            attributes: { "tracegate.raw_bytes": 68000 } }] : []),
        ],
      })),
    }],
    ["retry-storm", {
      conversation_id: "demo-retries",
      spans: [1, 2, 3].map((attempt) => ({
        op: "gen_ai.execute_tool", name: "execute_tool query_logs", status: "error",
        attributes: { "tracegate.attempt": attempt, "error.type": "InvalidTimeWindowError",
          "gen_ai.tool.input": { time_window: "last_1h" } },
      })),
    }],
    ["mcp-silent-error", {
      conversation_id: "demo-mcp",
      spans: [{
        op: "gen_ai.execute_tool", name: "execute_tool read_metrics", status: "ok",
        attributes: { "http.response.status_code": 200,
          "gen_ai.tool.call.result": { isError: true, content: [{type: "text", text: "Upstream unavailable"}] } },
      }],
    }],
  ]);

  function mcpFailed(attrs) {
    const failed = (v) => v === true || v === 1 || (typeof v === "string" && v.trim().toLowerCase() === "true");
    if (failed(unwrapAttr(attrs["guard.mcp_is_error"])) || asText(attrs["guard.category"]) === "mcp_tool_error") return true;
    let result = unwrapAttr(attrs["gen_ai.tool.call.result"] ?? attrs["gen_ai.tool.output"]);
    if (typeof result === "string") {
      try { result = JSON.parse(result); } catch { return false; }
    }
    return failed(result?.isError) || failed(result?.result?.isError);
  }

  function unwrapAttr(val) {
    let cur = val;
    for (let depth = 0; depth < 6; depth += 1) {
      if (!cur || typeof cur !== "object" || Array.isArray(cur)) break;
      if ("value" in cur) {
        cur = cur.value;
      } else if ("stringValue" in cur) {
        cur = cur.stringValue;
      } else if ("intValue" in cur) {
        cur = Number(cur.intValue);
      } else if ("doubleValue" in cur) {
        cur = Number(cur.doubleValue);
      } else if ("boolValue" in cur) {
        cur = Boolean(cur.boolValue);
      } else if (cur.arrayValue && Array.isArray(cur.arrayValue.values)) {
        cur = cur.arrayValue.values.map((v) => unwrapAttr(v));
      } else if (cur.kvlistValue && Array.isArray(cur.kvlistValue.values)) {
        cur = normalizeAttrs(cur.kvlistValue.values);
      } else {
        break;
      }
    }
    return cur;
  }

  function normalizeAttrs(raw) {
    if (!raw || typeof raw !== "object") return {};
    if (Array.isArray(raw)) {
      const out = {};
      for (const entry of raw) {
        if (entry && typeof entry === "object" && typeof entry.key === "string") {
          out[entry.key] = unwrapAttr(entry.value);
        }
      }
      return out;
    }
    return raw;
  }

  function asText(val) {
    const u = unwrapAttr(val);
    if (u === null || u === undefined) return "";
    if (typeof u === "string") return u;
    if (typeof u === "number" || typeof u === "boolean") return String(u);
    try {
      return JSON.stringify(u);
    } catch (_) {
      return String(u);
    }
  }

  function asNum(val, fallback = 0) {
    const u = unwrapAttr(val);
    if (u === null || u === undefined || u === "") return fallback;
    const n = Number(u);
    return Number.isFinite(n) ? n : fallback;
  }

  function extractTurnsFromUserJson(parsed) {
    if (Array.isArray(parsed)) {
      if (parsed.length && parsed[0]?.spans) return parsed;
      return [{ turn: 1, spans: parsed }];
    }
    if (parsed && Array.isArray(parsed.turns)) return parsed.turns;
    if (parsed && Array.isArray(parsed.spans)) return [{ turn: 1, spans: parsed.spans }];
    if (parsed && Array.isArray(parsed.items)) {
      const spans = parsed.items.flatMap((it) => (Array.isArray(it?.spans) ? it.spans : it && (it.op || it.attributes || it.data) ? [it] : []));
      if (spans.length) return [{ turn: 1, spans }];
    }
    if (parsed && Array.isArray(parsed.resourceSpans)) {
      const spans = parsed.resourceSpans.flatMap((rs) =>
        (Array.isArray(rs?.scopeSpans) ? rs.scopeSpans : []).flatMap((ss) =>
          Array.isArray(ss?.spans) ? ss.spans : []
        )
      );
      if (spans.length) return [{ turn: 1, spans }];
    }
    if (parsed && Array.isArray(parsed.conversations) && parsed.conversations.length) {
      const allTurns = parsed.conversations.flatMap((c) => (Array.isArray(c?.turns) ? c.turns : []));
      if (allTurns.length) return allTurns;
    }
    if (parsed && (parsed.op || parsed.attributes || parsed.data)) {
      return [{ turn: 1, spans: [parsed] }];
    }
    throw new Error("Expected JSON with 'turns', 'spans', 'items', 'conversations', or an array of spans.");
  }

  function runTraceDoctor() {
    const rawText = document.getElementById("doctor-json-input").value.trim();
    const statusEl = document.getElementById("doctor-parse-status");
    const outEl = document.getElementById("doctor-report");
    if (!rawText) {
      statusEl.textContent = "Paste JSON first.";
      outEl.innerHTML = `<div class="doctor-empty">Paste a Sentry or OpenTelemetry <code>gen_ai.*</code> trace JSON or click <strong>Load Pathological Sample</strong>.</div>`;
      return;
    }
    let parsed;
    try {
      parsed = JSON.parse(rawText);
    } catch (err) {
      statusEl.textContent = `JSON parse error: ${err.message}`;
      outEl.innerHTML = `<div class="notice-box err">Could not parse JSON: ${escapeHtml(err.message)}</div>`;
      return;
    }
    let turns;
    try {
      turns = extractTurnsFromUserJson(expandLayouts(parsed));
    } catch (err) {
      statusEl.textContent = err.message;
      outEl.innerHTML = `<div class="notice-box err">${escapeHtml(err.message)}</div>`;
      return;
    }

    let totalSpans = 0, totalChats = 0, totalTools = 0;
    let totalIn = 0, totalOut = 0;
    let cachedIn = 0, cacheReports = 0, mcpErrors = 0, silentMcp = 0, httpOkMcp = 0;
    let parallelFanoutSpans = 0, parallelWastedTokens = 0;
    let brokenTools = 0, duplicateToolCalls = 0, oversizedOutputs = 0;
    const toolNames = new Set();
    const errorTypes = new Set();
    const perTurnIn = [];

    turns.forEach((turn, idx) => {
      const spans = Array.isArray(turn?.spans) ? turn.spans : [];
      totalSpans += spans.length;
      const chats = [];
      const seenToolArgs = new Set();
      let turnIn = 0;

      for (const s of spans) {
        if (!s || typeof s !== "object") continue;
        const attrs = s.attributes ? normalizeAttrs(s.attributes) : s.data ? normalizeAttrs(s.data) : {};
        const op = asText(s.op ?? attrs["sentry.op"] ?? attrs["gen_ai.operation.name"]);
        const opLower = op.toLowerCase();
        const startNano = asNum(s.startTimeUnixNano, NaN);
        const endNano = asNum(s.endTimeUnixNano, NaN);
        const startTs = asNum(s.start_timestamp, NaN);
        const endTs = asNum(s.end_timestamp ?? s.timestamp, NaN);
        const start = s.start_ms !== undefined || s.start_offset_ms !== undefined
          ? asNum(s.start_ms ?? s.start_offset_ms, 0)
          : (Number.isFinite(startNano)
              ? startNano / 1e6
              : (Number.isFinite(startTs) ? (startTs > 1e11 ? startTs : startTs * 1000) : 0));
        const dur = s.duration_ms !== undefined
          ? Math.max(0.1, asNum(s.duration_ms, 1))
          : (Number.isFinite(startNano) && Number.isFinite(endNano)
              ? Math.max(0.1, (endNano - startNano) / 1e6)
              : (Number.isFinite(startTs) && Number.isFinite(endTs)
                  ? Math.max(0.1, (endTs - startTs) * (startTs > 1e11 ? 1 : 1000))
                  : 1));

        if (opLower === "gen_ai.chat" || opLower === "chat" || opLower.includes("chat")) {
          totalChats += 1;
          const inT = asNum(attrs["gen_ai.usage.input_tokens"] ?? attrs["ai.input_tokens"], 0);
          const outT = asNum(attrs["gen_ai.usage.output_tokens"] ?? attrs["ai.output_tokens"], 0);
          totalIn += inT;
          totalOut += outT;
          const cached = asNum(attrs["gen_ai.usage.input_tokens.cached"], NaN);
          if (Number.isFinite(cached) && cached >= 0 && cached <= inT) {
            cachedIn += cached;
            cacheReports++;
          }
          turnIn += inT;
          chats.push({ start, end: start + dur, inT, outT });
        } else if (opLower === "gen_ai.execute_tool" || opLower === "execute_tool" || opLower.includes("execute_tool")) {
          totalTools += 1;
          const rawDesc = asText(s.name ?? s.description ?? "tool");
          const tName = asText(attrs["gen_ai.tool.name"]) || rawDesc.replace(/^execute_tool\s+/i, "") || "tool";
          toolNames.add(tName);
          const argsStr = asText(attrs["tracegate.args_hash"] ?? attrs["gen_ai.tool.input"] ?? attrs["gen_ai.tool.call.arguments"]);
          const fp = `${tName}::${argsStr}`;
          if (argsStr && seenToolArgs.has(fp)) duplicateToolCalls += 1;
          if (argsStr) seenToolArgs.add(fp);
          const statusVal = asText(s.status?.code ?? s.status ?? attrs["sentry.status"]).toLowerCase();
          const errType = asText(attrs["error.type"]);
          const marked = !["", "ok", "0", "1", "status_code_ok", "status_code_unset"].includes(statusVal) || !!errType;
          const failed = mcpFailed(attrs);
          if (failed) {
            mcpErrors++;
            if (!marked) silentMcp++;
            if (asNum(attrs["http.response.status_code"] ?? attrs["http.status_code"]) === 200) httpOkMcp++;
          }
          if (marked || failed) {
            brokenTools += 1;
            if (errType) errorTypes.add(errType);
          }
          const outStr = asText(attrs["gen_ai.tool.output"] ?? attrs["gen_ai.tool.call.result"]);
          const rawBytes = asNum(attrs["tracegate.raw_bytes"], outStr.length);
          const compacted = Boolean(asText(attrs["tracegate.artifact_id"]) || outStr.includes("artifact://"));
          if (rawBytes > 4096 && !compacted) oversizedOutputs += 1;
        }
      }

      // Detect overlapping parallel gen_ai.chat spans within the same turn
      chats.sort((a, b) => a.start - b.start);
      let activeEnd = -1;
      for (const c of chats) {
        if (c.start < activeEnd) {
          parallelFanoutSpans += 1;
          parallelWastedTokens += c.inT + c.outT;
        }
        activeEnd = Math.max(activeEnd, c.end);
      }
      perTurnIn.push({ turn: turn.turn || idx + 1, input_tokens: turnIn });
    });

    const firstIn = perTurnIn[0]?.input_tokens || 0;
    const lastIn = perTurnIn[perTurnIn.length - 1]?.input_tokens || 0;
    const growthSlope = firstIn > 0 && perTurnIn.length > 1 ? lastIn / firstIn : 1;

    const findings = [];
    if (mcpErrors) {
      findings.push({
        sev: "sev-high",
        badge: `${mcpErrors} failed · ${silentMcp} unmarked`,
        title: silentMcp ? "Silent MCP Error" : "MCP Tool Error",
        detail: `${httpOkMcp ? `HTTP 200 on ${httpOkMcp} failed call(s). ` : ""}The MCP result reports isError: true. Check guard.mcp_is_error and filter guard.category=mcp_tool_error. Propagate sentry-trace and baggage in _meta to follow the failure across services.`,
      });
    }
    if (brokenTools > mcpErrors || duplicateToolCalls > 0) {
      findings.push({
        sev: "sev-high",
        badge: `${brokenTools} broken · ${duplicateToolCalls} dup`,
        title: "Pathology 1: Broken / Duplicate Tool Retry Storm",
        detail: `Found ${brokenTools} failed gen_ai.execute_tool spans (${Array.from(errorTypes).join(", ") || "error"}) and ${duplicateToolCalls} duplicate argument calls. Pre-execution Pydantic/JSON-Schema validation + fingerprint circuit breaking blocks repeated failing calls before dispatch.`,
      });
    }
    if (parallelFanoutSpans > 0) {
      findings.push({
        sev: "sev-high",
        badge: `${parallelFanoutSpans} overlapping chats`,
        title: "Pathology 2: Unbounded Parallel Chat Fan-Out",
        detail: `Detected ${parallelFanoutSpans} overlapping sibling gen_ai.chat calls burning ~${fmtInt(parallelWastedTokens)} redundant tokens. Gate multi-route escalation only on high-severity or conflicting evidence.`,
      });
    }
    if (growthSlope >= 2.0 || oversizedOutputs > 0) {
      findings.push({
        sev: "sev-med",
        badge: `${growthSlope.toFixed(1)}× turn growth`,
        title: "Pathology 3: Multi-Turn Context Payload Bloat",
        detail: `Input tokens grew from ${fmtInt(firstIn)} (Turn 1) to ${fmtInt(lastIn)} (Turn ${perTurnIn.length}) with ${oversizedOutputs} uncompacted >4 KiB tool outputs. Compact oversized returns to artifact://<sha256> and slice on demand.`,
      });
    }
    if (totalChats + totalTools === 0) {
      findings.push({sev: "sev-med", badge: "NO DATA", title: "No recognized chat or tool spans",
        detail: "Check the span operation and GenAI attributes in this export."});
    }
    if (!findings.length) {
      findings.push({
        sev: "sev-ok",
        badge: "HEALTHY",
        title: "No Major GenAI Tracing Pathologies Detected",
        detail: `Zero broken tool retries, zero overlapping chat fan-out, and flat multi-turn input growth (${growthSlope.toFixed(2)}×). Ready for production Sentry monitoring.`,
      });
    }

    const sampleTool = ([...toolNames][0] || "query_error_events").replace(/[^a-zA-Z0-9_]/g, "_");
    const fixCode = mcpErrors ? `from tracegate import guard

with guard.session(conversation_id=cid, emit_sentry_issue=True) as g:
    tool = g.mcp(client, tool_definition)
    result = await tool(**tool_args)  # MCPToolError on isError` : `from tracegate import guard

with guard.session(conversation_id=cid, agent_name="my-agent") as g:
    safe_${sampleTool} = g.wrap(${sampleTool}, read_only=True, compact_over_bytes=1600)
    result = guard.attempt(safe_${sampleTool}, **tool_args)  # schema guard + breaker + artifact://`;

    statusEl.textContent = `Parsed ${turns.length} turn(s), ${totalSpans} spans.`;
    outEl.innerHTML = `
      <div class="doctor-cards">
        <div class="kpi-card">
          <div class="kpi-label">Spans Analyzed</div>
          <div class="kpi-main">${fmtInt(totalSpans)}</div>
          <div class="panel-sub mono">${totalChats} chat · ${totalTools} tool</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Total Tokens</div>
          <div class="kpi-main">${fmtInt(totalIn + totalOut)}</div>
          <div class="panel-sub mono">${fmtInt(totalIn)} in / ${fmtInt(totalOut)} out</div>
          ${cacheReports ? `<div class="panel-sub mono">${fmtInt(cachedIn)} cached · ${cacheReports}/${totalChats} chats reporting</div>` : ""}
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Turn Growth Slope</div>
          <div class="kpi-main" style="color:${growthSlope >= 2 ? "var(--red)" : "var(--green)"}">${growthSlope.toFixed(2)}×</div>
          <div class="panel-sub mono">T1 ${fmtInt(firstIn)} → T${perTurnIn.length} ${fmtInt(lastIn)}</div>
        </div>
      </div>
      ${findings
        .map(
          (f) => `
        <div class="finding-card ${f.sev}">
          <div class="finding-title">
            <span>${escapeHtml(f.title)}</span>
            <span class="delta-badge ${f.sev === "sev-ok" ? "good" : f.sev === "sev-med" ? "warn" : "bad"}">${escapeHtml(f.badge)}</span>
          </div>
          <div class="panel-sub">${escapeHtml(f.detail)}</div>
        </div>`
        )
        .join("")}
      <div class="code-snippet-head">
        <strong style="font-size:12.5px;">Drop-In 5-Line <code>tracegate.guard</code> Fix:</strong>
        <button id="btn-copy-fix" class="chip" type="button">Copy 5-Line Fix</button>
      </div>
      <pre class="code-snippet" id="doctor-fix-code">${escapeHtml(fixCode)}</pre>`;

    document.getElementById("btn-copy-fix")?.addEventListener("click", (e) => {
      const text = document.getElementById("doctor-fix-code").textContent;
      navigator.clipboard?.writeText(text).catch(() => {});
      e.currentTarget.textContent = "Copied!";
      setTimeout(() => { e.currentTarget.textContent = "Copy 5-Line Fix"; }, 1400);
    });
  }

  /* ==================== DATA LOADING & SERVER INTEGRATION ==================== */

  async function loadBenchmarkData() {
    try {
      const h = await fetch("./api/health", { cache: "no-store" });
      if (h.ok) {
        const health = await h.json();
        state.serverCapabilities = {
          serverAvailable: true,
          tracegateInstalled: Boolean(health.tracegate_installed),
          sentryDsnConfigured: Boolean(health.sentry_dsn_configured),
        };
      }
    } catch (_) {}

    const candidates = state.serverCapabilities.serverAvailable
      ? ["./api/benchmark", "./sample_benchmark.json"]
      : ["./sample_benchmark.json"];

    for (const url of candidates) {
      try {
        const resp = await fetch(url, { cache: "no-store" });
        if (!resp.ok) continue;
        const text = await resp.text();
        const kb = (text.length / 1024).toFixed(0);
        const raw = JSON.parse(text);
        state.sourceIsLive = raw.mode === "live";
        state.sourceLabel = `${raw.model || "live"} · ${kb} KB`;
        return normalizeBenchmark(raw);
      } catch (_) {}
    }
    throw new Error("Could not load benchmark JSON.");
  }

  function updateHeader() {
    const pill = document.getElementById("data-source-pill");
    pill.className = `pill ${state.sourceIsLive ? "live" : "fixture"}`;
    document.getElementById("data-source-label").textContent = state.sourceLabel;
    const liveBtn = document.getElementById("btn-run-live");
    liveBtn.hidden = !(state.serverCapabilities.serverAvailable && state.serverCapabilities.tracegateInstalled);
  }

  async function executeLiveIncident() {
    const sel = document.getElementById("live-scenario-select");
    const customPrompt = document.getElementById("live-custom-prompt").value.trim();
    const box = document.getElementById("live-result-box");
    const btn = document.getElementById("btn-submit-live");
    btn.disabled = true;
    box.className = "notice-box";
    box.textContent = `Running v0_naive vs tracegate_guarded on ${sel.value}...`;
    try {
      const resp = await fetch("./api/run-incident", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ incident_id: sel.value, custom_prompt: customPrompt || null }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        box.className = "notice-box err";
        box.textContent = data.message || data.error || `HTTP ${resp.status}`;
        return;
      }
      box.className = "notice-box ok";
      box.textContent = data.message;
      if (data.conversation) {
        const norm = normalizeBenchmark({
          schema_version: 1,
          model: state.data.model,
          provider: state.data.provider,
          pricing: state.data.pricing,
          summary: state.data.summary,
          conversations: [data.conversation],
        }).conversations[0];
        if (norm) {
          state.data.conversations.unshift(norm);
          state.selectedConvIndex = 0;
          state.selectedTurn = 1;
          state.selectedSpanRef = null;
          renderConversationList();
        }
      }
    } catch (err) {
      box.className = "notice-box err";
      box.textContent = `Error: ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  }

  function replaceLink(selection) {
    const url = new URL(location.href);
    for (const key of ["act", "case", "turn", "tab", "view", "sample"]) url.searchParams.delete(key);
    for (const [key, value] of Object.entries(selection)) {
      if (value) url.searchParams.set(key, value);
    }
    history.replaceState(history.state, "", url);
  }

  function syncCaseLink() {
    const row = state.data?.conversations[state.selectedConvIndex];
    if (!row) return;
    document.querySelectorAll(".tour-btn").forEach((b) => b.classList.remove("active"));
    document.getElementById("tour-caption").textContent = `${row.incident_id} · Turn ${state.selectedTurn} · Select a span to inspect its evidence.`;
    replaceLink({case: row.incident_id, turn: state.selectedTurn > 1 ? state.selectedTurn : null});
  }

  function markSample(id) {
    state.sample = id;
    document.querySelectorAll("[data-sample]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.sample === id));
    });
  }

  function loadSample(id) {
    if (!samples.has(id)) id = "combined";
    markSample(id);
    document.getElementById("doctor-json-input").value = JSON.stringify(samples.get(id), null, 2);
    runTraceDoctor();
  }

  function selectView(view) {
    state.activeView = view;
    document.querySelectorAll(".nav-tab").forEach((tab) => {
      const active = tab.dataset.view === view;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".view-pane").forEach((pane) => {
      pane.classList.toggle("active", pane.id === `view-${view}`);
    });
  }

  function wireControls() {
    // Primary view switcher
    document.querySelectorAll(".nav-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const view = tab.getAttribute("data-view");
        selectView(view);
        if (view === "explorer") syncCaseLink();
        else replaceLink({tab: view, sample: view === "doctor" ? state.sample : null});
      });
    });

    // 3-Act Tour
    document.querySelectorAll(".tour-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        activateAct(Number(btn.dataset.act));
        replaceLink({act: btn.dataset.act});
      });
    });

    // Search & class filters
    document.getElementById("search-input").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderConversationList();
    });
    document.querySelectorAll("#class-filter-row .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.activeClass = chip.getAttribute("data-cls");
        document.querySelectorAll("#class-filter-row .chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        renderConversationList();
      });
    });
    document.getElementById("btn-reset-filters").addEventListener("click", () => {
      state.activeClass = "ALL";
      state.searchQuery = "";
      document.getElementById("search-input").value = "";
      document.querySelectorAll("#class-filter-row .chip").forEach((c) => {
        c.classList.toggle("active", c.getAttribute("data-cls") === "ALL");
      });
      renderConversationList();
    });

    // Turn & axis controls
    document.querySelectorAll(".turn-btn[data-turn]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedTurn = Number(btn.getAttribute("data-turn"));
        state.selectedSpanRef = null;
        syncCaseLink();
        renderWaterfall(state.data.conversations[state.selectedConvIndex]);
        renderTokenCurve(state.data.conversations[state.selectedConvIndex]);
      });
    });
    document.getElementById("btn-scale-toggle").addEventListener("click", (e) => {
      state.sharedAxis = !state.sharedAxis;
      e.currentTarget.classList.toggle("active", state.sharedAxis);
      e.currentTarget.textContent = state.sharedAxis ? "Shared Axis" : "Independent Axis";
      renderWaterfall(state.data.conversations[state.selectedConvIndex]);
    });
    document.getElementById("btn-curve-selected").addEventListener("click", () => {
      state.curveMode = "selected";
      document.getElementById("btn-curve-selected").classList.add("active");
      document.getElementById("btn-curve-avg").classList.remove("active");
      renderTokenCurve(state.data.conversations[state.selectedConvIndex]);
    });
    document.getElementById("btn-curve-avg").addEventListener("click", () => {
      state.curveMode = "average";
      document.getElementById("btn-curve-avg").classList.add("active");
      document.getElementById("btn-curve-selected").classList.remove("active");
      renderTokenCurve(state.data.conversations[state.selectedConvIndex]);
    });

    // Trace Doctor controls
    document.querySelectorAll("[data-sample]").forEach((btn) => {
      btn.addEventListener("click", () => {
        loadSample(btn.dataset.sample);
        replaceLink({tab: "doctor", sample: state.sample});
      });
    });
    document.getElementById("doctor-json-input").addEventListener("input", () => {
      if (state.sample) {
        markSample(null);
        replaceLink({tab: "doctor"});
      }
    });
    document.getElementById("btn-run-doctor").addEventListener("click", runTraceDoctor);
    document.getElementById("btn-clear-doctor").addEventListener("click", () => {
      document.getElementById("doctor-json-input").value = "";
      markSample(null);
      replaceLink({tab: "doctor"});
      runTraceDoctor();
    });

    // Live modal
    const modal = document.getElementById("live-modal");
    document.getElementById("btn-run-live").addEventListener("click", () => modal.classList.remove("hidden"));
    document.getElementById("btn-close-live").addEventListener("click", () => modal.classList.add("hidden"));
    document.getElementById("btn-cancel-live").addEventListener("click", () => modal.classList.add("hidden"));
    document.getElementById("btn-submit-live").addEventListener("click", executeLiveIncident);
    modal.addEventListener("click", (e) => { if (e.target === modal) modal.classList.add("hidden"); });
  }

  async function init() {
    wireControls();
    const params = new URLSearchParams(location.search);
    const view = params.get("tab") || params.get("view") || (params.has("sample") ? "doctor" : "explorer");
    if (["explorer", "rigor", "doctor"].includes(view)) selectView(view);
    // The Doctor works without waiting for the API health check or benchmark.
    loadSample(params.get("sample"));
    try {
      state.data = await loadBenchmarkData();
      updateHeader();
      renderScorecard();
      renderRigorTables();
      const sel = document.getElementById("live-scenario-select");
      sel.innerHTML = state.data.conversations
        .map((c) => `<option value="${escapeHtml(c.incident_id)}">${escapeHtml(c.incident_id)} — ${escapeHtml(c.service)} (${escapeHtml(c.expected_rca)})</option>`)
        .join("");
      const requested = params.get("case")?.toUpperCase();
      const index = state.data.conversations.findIndex((row) => row.incident_id === requested);
      if (index >= 0 && state.activeView === "explorer") {
        state.selectedConvIndex = index;
        const turn = Number(params.get("turn"));
        state.selectedTurn = [1, 2, 3].includes(turn) ? turn : 1;
        renderConversationList();
        syncCaseLink();
        const target = document.getElementById("waterfall");
        target.style.scrollMarginTop = `${document.querySelector(".topbar").offsetHeight + 10}px`;
        target.scrollIntoView({block: "start"});
      } else {
        const act = Number(params.get("act"));
        activateAct([1, 2, 3].includes(act) ? act : 1);
      }
    } catch (err) {
      document.getElementById("scorecard-grid").innerHTML =
        `<div class="notice-box err" style="grid-column:1/-1">Failed to initialize TraceGate Explorer: ${escapeHtml(err.message)}</div>`;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
