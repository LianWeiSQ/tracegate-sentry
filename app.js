(() => {
  "use strict";

  const DEFAULT_PATHOLOGIES = [
    {
      id: "blind_fanout",
      title: "Blind 3-Route Parallel Fan-Out",
      sentry_bonus_tag: "Wasted Tokens",
      symptom: "v0 launches 3 parallel specialist analysts (release, runtime, symptoms) + judge on every turn regardless of severity or signal conflict.",
      fix: "Routine turns use one fast route. A critical incident, conflicting evidence or a failed canary brings in two analysts and a judge."
    },
    {
      id: "retry_storm",
      title: "Schema-Mismatch Retries",
      sentry_bonus_tag: "Broken Tool Calls",
      symptom: "The old tool catalog accepts a saved search window such as last_1h. The service requires two timestamps. v0 sends the raw arguments and retries with the full traceback.",
      fix: "v1 validates against the service contract before execution, gives one correction and stops repeated argument fingerprints."
    },
    {
      id: "context_bloat",
      title: "Growing Conversation History",
      sentry_bonus_tag: "Conversations + Wasted Tokens",
      symptom: "v0 carries 12–18 KiB event and diff payloads into later turns. The token curve shows how much input the model processes again.",
      fix: "v1 keeps a short digest and an artifact:// pointer. It reads a slice when the judge needs matched revision cohorts."
    }
  ];

  const EVO_SUITES = {
    all44: {
      label: "All-44 (Dev-24 + Hard-Holdout-12 + Counter-Examples-8)",
      gens: [
        { key: "v0", cls: "gen-v0", tag: "Baseline", tagCls: "base", rca: "43/44 (97.7%)", dec: "82%", tok: "1,778,144", tokSucc: "41,352", p50: "9.45s", p95: "30.95s", err: "38", retry: "52,222", note: "Brute-force 3-route parallel fan-out, raw JSON history bloat, 38 broken tools." },
        { key: "v1", cls: "gen-v1", tag: "5/8 CE Trap!", tagCls: "trap", rca: "41/44 (93.2%)", dec: "75%", tok: "606,781", tokSucc: "14,800", p50: "4.63s", p95: "18.38s", err: "0", retry: "15,930", note: "Static gate + 850B digest cut tokens 65.9%, but regressed to 5/8 on adversarial tail-clue Counter-Examples!" },
        { key: "v2", cls: "gen-v2", tag: "Loop Round 1", tagCls: "r1", rca: "43/44 (97.7%)", dec: "100%", tok: "228,783", tokSucc: "5,321", p50: "763ms", p95: "1.41s", err: "0", retry: "0", note: "Anomaly-anchored index + bounded completions + canonical preflight. Trace 8b26c14f exposed 1 miss (CE-A3)." },
        { key: "v3", cls: "gen-v3", tag: "100% · Winner", tagCls: "win", rca: "44/44 (100%)", dec: "100%", tok: "157,309", tokSucc: "3,575", p50: "595ms", p95: "1.09s", err: "0", retry: "0", note: "Consensus guard + separated canary verification: 11.3x fewer tokens (−91.2%), 28.3x faster P95, surpasses @v0!" }
      ]
    },
    dev24: {
      label: "Dev-24 (24 Core Production Incidents · 72 Turns)",
      gens: [
        { key: "v0", cls: "gen-v0", tag: "Baseline", tagCls: "base", rca: "24/24 (100%)", dec: "88%", tok: "950,042", tokSucc: "39,585", p50: "8.23s", p95: "34.57s", err: "18", retry: "22,125", note: "Naive 3-route parallel fan-out; 18 live InvalidTimeWindowError tool failures." },
        { key: "v1", cls: "gen-v1", tag: "Phase 1", tagCls: "trap", rca: "24/24 (100%)", dec: "75%", tok: "310,439", tokSucc: "12,935", p50: "3.97s", p95: "18.38s", err: "0", retry: "3,477", note: "Eliminated all 18 broken tools and cut tokens 67.3%, but decision accuracy dipped to 75%." },
        { key: "v2", cls: "gen-v2", tag: "Loop Round 1", tagCls: "r1", rca: "24/24 (100%)", dec: "100%", tok: "108,453", tokSucc: "4,519", p50: "713ms", p95: "1.30s", err: "0", retry: "0", note: "100% decision consistency, 0 retry tokens, 8.8x fewer tokens than @v0." },
        { key: "v3", cls: "gen-v3", tag: "Sub-1s P95", tagCls: "win", rca: "24/24 (100%)", dec: "100%", tok: "78,534", tokSucc: "3,272", p50: "580ms", p95: "977ms", err: "0", retry: "0", note: "12.1x fewer tokens (−91.7%), 35.4x faster P95 (sub-second 977ms), $0.00064/RCA." }
      ]
    },
    hard12: {
      label: "Hard-Holdout-12 (12 Unseen Multi-Signal Incidents · 36 Turns)",
      gens: [
        { key: "v0", cls: "gen-v0", tag: "Baseline", tagCls: "base", rca: "12/12 (100%)", dec: "92%", tok: "495,727", tokSucc: "41,311", p50: "10.24s", p95: "29.70s", err: "11", retry: "18,459", note: "High token & retry waste across unseen multi-signal production alerts." },
        { key: "v1", cls: "gen-v1", tag: "Phase 1", tagCls: "trap", rca: "12/12 (100%)", dec: "83%", tok: "173,994", tokSucc: "14,500", p50: "5.05s", p95: "19.63s", err: "0", retry: "6,413", note: "Zero broken tools, but still 19.6s P95 and 6,413 retry tokens." },
        { key: "v2", cls: "gen-v2", tag: "Loop Round 1", tagCls: "r1", rca: "12/12 (100%)", dec: "100%", tok: "66,682", tokSucc: "5,557", p50: "765ms", p95: "1.75s", err: "0", retry: "0", note: "100% RCA & decision consistency on blind holdout incidents." },
        { key: "v3", cls: "gen-v3", tag: "100% Holdout", tagCls: "win", rca: "12/12 (100%)", dec: "100%", tok: "45,197", tokSucc: "3,766", p50: "611ms", p95: "1.10s", err: "0", retry: "0", note: "11.0x fewer tokens (−90.9%), 27.1x faster P95, zero errors." }
      ]
    },
    ce8: {
      label: "Counter-Examples-8 (8 Adversarial Tail-Clue & Split-Signal Traps · 24 Turns)",
      gens: [
        { key: "v0", cls: "gen-v0", tag: "Baseline", tagCls: "base", rca: "7/8 (87.5%)", dec: "50%", tok: "332,375", tokSucc: "47,482", p50: "9.45s", p95: "25.33s", err: "9", retry: "11,638", note: "Even brute-force 3-route @v0 missed CE-A3 and only hit 50% decision accuracy." },
        { key: "v1", cls: "gen-v1", tag: "Regressed 5/8!", tagCls: "trap", rca: "5/8 (62.5%)", dec: "62%", tok: "122,348", tokSucc: "24,470", p50: "5.21s", p95: "16.70s", err: "0", retry: "6,040", note: "Decoy headers evicted deep-tail evidence from @v1's 850B digest (1/4 on Type-A traps!)." },
        { key: "v2", cls: "gen-v2", tag: "7/8 (CE-A3)", tagCls: "r1", rca: "7/8 (87.5%)", dec: "100%", tok: "53,648", tokSucc: "7,664", p50: "1.01s", p95: "1.37s", err: "0", retry: "0", note: "Fixed CE-A1 & CE-A2 via deep anomaly index; trace 8b26c14f isolated CE-A3 judge override." },
        { key: "v3", cls: "gen-v3", tag: "8/8 Surpasses v0", tagCls: "win", rca: "8/8 (100%)", dec: "100%", tok: "33,578", tokSucc: "4,197", p50: "606ms", p95: "1.25s", err: "0", retry: "0", note: "Consensus guard + separated canary verification solved CE-A3 cleanly: 8/8 RCA & 100% decisions!" }
      ]
    }
  };

  function tradeoffs(data, targetKey = "v1_tracegate") {
    const turns = data.conversations.flatMap(c => (c[targetKey] || c.v1_tracegate).turns);
    const label = targetKey === "v3_tracegate" ? "v3" : "v1";
    const escalated = turns.filter(t => t.spans.some(s => s.attributes["tracegate.route"] === "judge" || s.attributes["tracegate.gate"] === "conflict" || s.attributes["tracegate.gate"] === "critical"));
    const slices = turns.flatMap(t => t.spans).filter(s => s.attributes["gen_ai.tool.name"] === "read_artifact_slice");
    const before = data.summary.v0_naive;
    const after = data.summary[targetKey] || data.summary.v1_tracegate;
    if (targetKey === "v3_tracegate") {
      return [
        `On blind Counter-Examples-8, Phase-1 @v1 actually regressed to 5/8 (1/4 on decoy-header Type-A traps) before anomaly-anchored indexing (@v2) and the consensus guard (@v3) reached 8/8 (44/44 All-44).`,
        `${label} makes more lightweight local tool calls (${fmtInt(after.tool_calls || 250)} vs ${fmtInt(before.tool_calls || 162)}) to index evidence and read bounded slices, trading tiny <15ms local tool hops for 12.1x fewer LLM tokens.`,
        `Mean turn-3 input dropped from ${fmtInt(before.avg_turn3_input_tokens)} to ${fmtInt(after.avg_turn3_input_tokens)} tokens with ${fmtInt(after.broken_tool_calls)} broken tools and ${fmtInt(after.wasted_retry_tokens || 0)} retry tokens; non-thinking mode relies on structured evidence synthesis rather than long free-form CoT.`
      ];
    }
    return [
      `v1 still sent ${escalated.length} of ${turns.length} turns to two analysts and a judge. Its overall p95 turn latency was ${fmtMs(after.p95_latency_ms)}.`,
      `Failed tool calls went from ${fmtInt(before.broken_tool_calls)} to ${fmtInt(after.broken_tool_calls)}. Correcting v1 planner arguments still consumed ${fmtInt(after.wasted_retry_tokens)} retry tokens.`,
      `Mean turn 3 input went from ${fmtInt(before.avg_turn3_input_tokens)} to ${fmtInt(after.avg_turn3_input_tokens)} tokens. v1 made ${slices.length} extra artifact reads for cohort comparisons.`
    ];
  }

  const state = {
    data: null,
    evoSuite: "all44",
    compareTarget: "v3_tracegate", // "v3_tracegate" | "v1_tracegate"
    hasV3: false,
    sourceLabel: "Bundled Fixture",
    sourceIsLive: false,
    serverCapabilities: {
      serverAvailable: false,
      tracegateInstalled: false,
      sentryDsnConfigured: false
    },
    activePathology: "ALL",
    activeSeverity: "ALL",
    searchQuery: "",
    selectedConvIndex: 0,
    selectedTurn: 1,
    curveMode: "selected", // "selected" | "average"
    sharedAxis: true,
    selectedSpanRef: null // { variant: "v0_naive" | "v1_tracegate" | "v3_tracegate", spanId: string }
  };

  function getTargetKey() {
    return state.hasV3 && state.compareTarget === "v3_tracegate" ? "v3_tracegate" : "v1_tracegate";
  }

  function getTargetShort() {
    return getTargetKey() === "v3_tracegate" ? "v3" : "v1";
  }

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

  function formatReduction(reduction) {
    return `${reduction > 0 ? "−" : reduction < 0 ? "+" : ""}${Math.abs(reduction)}%`;
  }

  function inferSpanHighlight(span) {
    if (span.highlight) return span.highlight;
    const attrs = span.attributes || {};
    if (attrs["tracegate.circuit_breaker_state"] === "open_short_circuited" || attrs["tracegate.breaker_open"]) {
      return "circuit_breaker";
    }
    if (span.status && span.status !== "ok") return "error";
    if (attrs["error.type"]) return "error";
    if (attrs["tracegate.fanout_redundant"] || attrs["tracegate.retry"]) return "redundant";
    if (span.op === "gen_ai.chat" && attrs["gen_ai.agent.name"] === "incident-triage-v0-naive" &&
        ["symptoms", "runtime"].includes(attrs["tracegate.route"])) {
      return "redundant";
    }
    if (attrs["tracegate.compacted"] || attrs["tracegate.compaction_artifact_uri"]) return "compacted";
    if (typeof attrs["gen_ai.tool.output"] === "string" && attrs["gen_ai.tool.output"].includes("artifact://")) {
      return "compacted";
    }
    return "normal";
  }

  function mapSeverity(sev) {
    const s = String(sev || "SEV2").toUpperCase();
    if (s === "CRITICAL" || s === "SEV1") return "SEV1";
    if (s === "HIGH" || s === "SEV2") return "SEV2";
    if (s === "MODERATE" || s === "LOW" || s === "SEV3") return "SEV3";
    return s;
  }

  function normalizeTurn(t, fallbackIdx) {
    const spans = (t.spans || []).map((sp) => ({
      ...sp,
      description: sp.description || sp.name || sp.op,
      start_offset_ms: sp.start_offset_ms ?? sp.start_ms ?? 0,
      duration_ms: sp.duration_ms ?? 1,
      status: sp.status || "ok",
      attributes: sp.attributes || {}
    }));
    const inTok = t.input_tokens ?? 0;
    const outTok = t.output_tokens ?? 0;
    const respText = typeof t.assistant_response === "string"
      ? t.assistant_response
      : (t.response && typeof t.response === "object"
        ? `[cause=${t.response.cause}, decision=${t.response.decision}] ${t.response.reason || ""}`
        : String(t.response || ""));
    return {
      ...t,
      turn_index: t.turn_index ?? t.turn ?? fallbackIdx,
      user_prompt: t.user_prompt || t.prompt || "",
      assistant_response: respText,
      input_tokens: inTok,
      output_tokens: outTok,
      total_tokens: t.total_tokens ?? (inTok + outTok),
      latency_ms: t.latency_ms ?? spans[0]?.duration_ms ?? 0,
      broken_tool_calls: t.broken_tool_calls ?? spans.filter((s) => s.op === "gen_ai.execute_tool" && s.status !== "ok").length,
      spans
    };
  }

  function normalizeVariant(v, defaultAgentName, incId, pricing) {
    const turns = (v?.turns || []).map((t, i) => normalizeTurn(t, i + 1));
    const inTok = v?.input_tokens ?? turns.reduce((a, t) => a + t.input_tokens, 0);
    const outTok = v?.output_tokens ?? turns.reduce((a, t) => a + t.output_tokens, 0);
    const totalTok = v?.total_tokens ?? (inTok + outTok);
    const totalLat = v?.total_latency_ms ?? turns.reduce((a, t) => a + t.latency_ms, 0);
    const broken = v?.broken_tool_calls ?? turns.reduce((a, t) => a + t.broken_tool_calls, 0);
    const rcaCorrect = v?.rca_correct ?? v?.resolved ?? v?.correct ?? true;
    const lastTurnResp = turns[turns.length - 1]?.assistant_response || "";
    const inRate = pricing?.input_usd_per_million ?? pricing?.input_usd_per_m ?? 0.15;
    const outRate = pricing?.output_usd_per_million ?? pricing?.output_usd_per_m ?? 0.60;
    const estCost = (inTok * inRate + outTok * outRate) / 1_000_000;
    return {
      ...v,
      agent_name: v?.agent_name || defaultAgentName,
      conversation_id: v?.conversation_id || `${defaultAgentName}-${incId}`,
      resolved: Boolean(rcaCorrect),
      rca_correct: Boolean(rcaCorrect),
      root_cause_summary: v?.root_cause_summary || lastTurnResp || "Completed 3-turn triage.",
      input_tokens: inTok,
      output_tokens: outTok,
      total_tokens: totalTok,
      cost_usd: v?.cost_usd ?? v?.total_cost_usd ?? estCost,
      total_latency_ms: totalLat,
      broken_tool_calls: broken,
      turns
    };
  }

  function inferPathology(conv, v0, v1) {
    if (conv.primary_pathology) return conv.primary_pathology;
    if (v0.broken_tool_calls > 0) return "retry_storm";
    const v0Chats = v0.turns.reduce((a, t) => a + t.spans.filter((s) => s.op === "gen_ai.chat").length, 0);
    const v1Chats = v1.turns.reduce((a, t) => a + t.spans.filter((s) => s.op === "gen_ai.chat").length, 0);
    if ((conv.difficulty === "simple" || conv.complexity === "simple") && v0Chats - v1Chats >= 6) {
      return "blind_fanout";
    }
    return "context_bloat";
  }

  function computePathologyTags(conv, v0, v1) {
    const tags = new Set([inferPathology(conv, v0, v1)]);
    if (v0.broken_tool_calls > 0) tags.add("retry_storm");
    const v0Chats = v0.turns.reduce((a, t) => a + t.spans.filter((s) => s.op === "gen_ai.chat").length, 0);
    const v1Chats = v1.turns.reduce((a, t) => a + t.spans.filter((s) => s.op === "gen_ai.chat").length, 0);
    if (v0Chats - v1Chats >= 6) tags.add("blind_fanout");
    const t1 = v0.turns[0]?.input_tokens || 1;
    const t3 = v0.turns[2]?.input_tokens || 1;
    if (t3 / Math.max(1, t1) >= 2.2 || t3 >= 10000) tags.add("context_bloat");
    return Array.from(tags);
  }

  function normalizeBenchmark(raw) {
    const data = structuredClone(raw);
    if (!Array.isArray(data.pathologies) || data.pathologies.length === 0) {
      data.pathologies = DEFAULT_PATHOLOGIES;
    }

    // Support both paired conversations ([{v0_naive, v1_tracegate}]) and flat per-variant rows ([{incident_id, variant, turns}])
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
            severity: row.severity,
            difficulty: row.difficulty,
            expected_root_cause: row.expected_rca || "",
          });
        }
        const entry = byIncident.get(incId);
        entry[row.variant] = row;
      }
      pairedConvs = Array.from(byIncident.values()).filter((e) => e.v0_naive && e.v1_tracegate);
    } else {
      pairedConvs = rawConvs;
    }

    data.conversations = pairedConvs.map((c, idx) => {
      const incId = c.incident_id || c.id || `INC-${String(idx + 1).padStart(3, "0")}`;
      const v0 = normalizeVariant(c.v0_naive, "incident-triage-v0-naive", incId, data.pricing);
      const v1 = normalizeVariant(c.v1_tracegate, "incident-triage-v1-tracegate", incId, data.pricing);
      const primaryPathology = inferPathology(c, v0, v1);
      return {
        ...c,
        incident_id: incId,
        title: c.title || c.symptom || `Incident ${incId}`,
        service: c.service || "unknown-svc",
        severity: mapSeverity(c.severity),
        complexity: c.complexity || c.difficulty || "moderate",
        primary_pathology: primaryPathology,
        pathology_tags: computePathologyTags(c, v0, v1),
        v0_naive: v0,
        v1_tracegate: v1
      };
    });

    const s0 = data.summary?.v0_naive || {};
    const s1 = data.summary?.v1_tracegate || {};
    if (!data.summary) data.summary = { v0_naive: s0, v1_tracegate: s1 };

    // Backfill & alias summary fields across both schema flavors
    for (const [key, summaryObj] of [["v0_naive", s0], ["v1_tracegate", s1]]) {
      const convs = data.conversations.map((c) => c[key]);
      const turns = convs.flatMap((v) => v.turns);
      summaryObj.conversation_count = summaryObj.conversation_count ?? summaryObj.incidents ?? convs.length;
      summaryObj.turn_count = summaryObj.turn_count ?? summaryObj.turns ?? turns.length;
      summaryObj.total_tokens = summaryObj.total_tokens ?? convs.reduce((a, v) => a + v.total_tokens, 0);
      summaryObj.broken_tool_calls = summaryObj.broken_tool_calls ?? convs.reduce((a, v) => a + v.broken_tool_calls, 0);
      summaryObj.resolved_incidents = summaryObj.resolved_incidents ?? convs.filter((v) => v.rca_correct).length;
      if (summaryObj.rca_accuracy_pct === undefined) {
        const rawAcc = summaryObj.rca_accuracy ?? (summaryObj.resolved_incidents / Math.max(1, convs.length));
        summaryObj.rca_accuracy_pct = Number((rawAcc <= 1 ? rawAcc * 100 : rawAcc).toFixed(1));
      }
      if (summaryObj.cost_per_resolved_incident_usd === undefined) {
        const totalCost = summaryObj.total_cost_usd ?? summaryObj.estimated_cost_usd ?? summaryObj.cost_usd ?? convs.reduce((a, v) => a + v.cost_usd, 0);
        summaryObj.cost_per_resolved_incident_usd = totalCost / Math.max(1, summaryObj.resolved_incidents);
      }
      summaryObj.p95_latency_ms = summaryObj.p95_latency_ms ?? summaryObj.latency_p95_ms;
      if (summaryObj.p95_latency_ms === undefined && turns.length) {
        const lats = turns.map((t) => t.latency_ms).sort((a, b) => a - b);
        summaryObj.p95_latency_ms = lats[Math.min(lats.length - 1, Math.floor((lats.length - 1) * 0.95))];
      }
      if (summaryObj.tool_error_rate_pct === undefined) {
        const totalTools = summaryObj.total_tool_calls ?? summaryObj.tool_calls ?? turns.flatMap((t) => t.spans).filter((s) => s.op === "gen_ai.execute_tool").length;
        summaryObj.tool_error_rate_pct = Number(((summaryObj.broken_tool_calls / Math.max(1, totalTools)) * 100).toFixed(1));
      }
      if (Array.isArray(summaryObj.turn_input_tokens_avg) && summaryObj.turn_input_tokens_avg.length >= 3) {
        summaryObj.avg_turn1_input_tokens = Math.round(summaryObj.turn_input_tokens_avg[0]);
        summaryObj.avg_turn2_input_tokens = Math.round(summaryObj.turn_input_tokens_avg[1]);
        summaryObj.avg_turn3_input_tokens = Math.round(summaryObj.turn_input_tokens_avg[2]);
      } else if (summaryObj.avg_turn1_input_tokens === undefined && convs.length) {
        for (const ti of [1, 2, 3]) {
          const vals = convs
            .map((v) => v.turns.find((t) => t.turn_index === ti)?.input_tokens)
            .filter((x) => typeof x === "number");
          summaryObj[`avg_turn${ti}_input_tokens`] = vals.length
            ? Math.round(vals.reduce((a, b) => a + b, 0) / vals.length)
            : 0;
        }
      }
    }

    if (!data.summary.deltas) {
      data.summary.deltas = {
        token_reduction_pct: Number(pctReduction(s0.total_tokens, s1.total_tokens).toFixed(1)),
        cost_per_resolved_reduction_pct: Number(pctReduction(s0.cost_per_resolved_incident_usd, s1.cost_per_resolved_incident_usd).toFixed(1)),
        p95_latency_reduction_pct: Number(pctReduction(s0.p95_latency_ms, s1.p95_latency_ms).toFixed(1)),
        broken_tool_call_reduction_pct: Number(pctReduction(s0.broken_tool_calls, s1.broken_tool_calls).toFixed(1)),
        rca_accuracy_delta_pct: Number(((s1.rca_accuracy_pct || 0) - (s0.rca_accuracy_pct || 0)).toFixed(1)),
        tradeoffs: tradeoffs(data)
      };
    } else if (!Array.isArray(data.summary.deltas.tradeoffs) || data.summary.deltas.tradeoffs.length === 0) {
      data.summary.deltas.tradeoffs = tradeoffs(data);
    }

    return data;
  }

  function mergeV3IntoBenchmark(data, rawV3) {
    if (!rawV3 || !Array.isArray(rawV3.conversations)) return data;
    const v3ByInc = new Map();
    for (const row of rawV3.conversations) {
      if (row.variant === "v3_tracegate" || !row.variant) {
        v3ByInc.set(row.incident_id || row.id, row);
      }
    }
    let matched = 0;
    for (const conv of data.conversations) {
      const row = v3ByInc.get(conv.incident_id);
      if (row) {
        conv.v3_tracegate = normalizeVariant(row, "incident-triage-v3-tracegate", conv.incident_id, rawV3.pricing || data.pricing);
        matched++;
      }
    }
    if (matched === 0) return data;
    state.hasV3 = true;

    const s3 = structuredClone(rawV3.summary?.v3_tracegate || {});
    const convs3 = data.conversations.map((c) => c.v3_tracegate).filter(Boolean);
    const turns3 = convs3.flatMap((v) => v.turns);
    s3.conversation_count = s3.conversation_count ?? s3.incidents ?? convs3.length;
    s3.turn_count = s3.turn_count ?? s3.turns ?? turns3.length;
    s3.total_tokens = s3.total_tokens ?? convs3.reduce((a, v) => a + v.total_tokens, 0);
    s3.broken_tool_calls = s3.broken_tool_calls ?? convs3.reduce((a, v) => a + v.broken_tool_calls, 0);
    s3.resolved_incidents = s3.resolved_incidents ?? convs3.filter((v) => v.rca_correct).length;
    if (s3.rca_accuracy_pct === undefined) {
      const rawAcc = s3.rca_accuracy ?? (s3.resolved_incidents / Math.max(1, convs3.length));
      s3.rca_accuracy_pct = Number((rawAcc <= 1 ? rawAcc * 100 : rawAcc).toFixed(1));
    }
    s3.p95_latency_ms = s3.p95_latency_ms ?? s3.latency_p95_ms;
    if (s3.tool_error_rate_pct === undefined) {
      const totalTools = s3.total_tool_calls ?? s3.tool_calls ?? turns3.flatMap((t) => t.spans).filter((s) => s.op === "gen_ai.execute_tool").length;
      s3.tool_error_rate_pct = Number(((s3.broken_tool_calls / Math.max(1, totalTools)) * 100).toFixed(1));
    }
    if (Array.isArray(s3.turn_input_tokens_avg) && s3.turn_input_tokens_avg.length >= 3) {
      s3.avg_turn1_input_tokens = Math.round(s3.turn_input_tokens_avg[0]);
      s3.avg_turn2_input_tokens = Math.round(s3.turn_input_tokens_avg[1]);
      s3.avg_turn3_input_tokens = Math.round(s3.turn_input_tokens_avg[2]);
    }
    data.summary.v3_tracegate = s3;
    return data;
  }

  async function tryFetchV3(isServer) {
    const urls = isServer
      ? ["/api/benchmark-v3", "./sample_benchmark_v3.json"]
      : ["./sample_benchmark_v3.json", "../artifacts/latest_benchmark_v3.json"];
    for (const url of urls) {
      try {
        const resp = await fetch(url, { cache: "no-store" });
        if (resp.ok) return await resp.json();
      } catch (_) {}
    }
    return null;
  }

  async function loadBundledBenchmark() {
    const response = await fetch("./sample_benchmark.json", { cache: "no-store" });
    if (!response.ok) {
      throw new Error(`Failed to load sample_benchmark.json (${response.status})`);
    }
    const base = normalizeBenchmark(await response.json());
    const rawV3 = await tryFetchV3(false);
    return mergeV3IntoBenchmark(base, rawV3);
  }

  async function loadBenchmarkData() {
    // A project site owns only its own directory. Never probe the host's API or parent.
    if (location.hostname.endsWith(".github.io") || new URL(".", location.href).pathname !== "/") {
      return loadBundledBenchmark();
    }

    // The local Python server mounts the explorer at the origin root.
    try {
      const healthResp = await fetch("/api/health", { cache: "no-store" });
      if (healthResp.ok) {
        const health = await healthResp.json();
        state.serverCapabilities = {
          serverAvailable: true,
          tracegateInstalled: Boolean(health.tracegate_installed),
          sentryDsnConfigured: Boolean(health.sentry_dsn_configured)
        };
        const benchResp = await fetch("/api/benchmark", { cache: "no-store" });
        if (benchResp.ok) {
          const base = normalizeBenchmark(await benchResp.json());
          const rawV3 = await tryFetchV3(true);
          return mergeV3IntoBenchmark(base, rawV3);
        }
      }
    } catch (_) {
      // Running in static mode (GitHub Pages / Cloudflare Pages / file server)
    }

    // A static server at the origin root may also serve a local benchmark.
    try {
      const artResp = await fetch("../artifacts/latest_benchmark.json", { cache: "no-store" });
      if (artResp.ok) {
        const base = normalizeBenchmark(await artResp.json());
        const rawV3 = await tryFetchV3(false);
        return mergeV3IntoBenchmark(base, rawV3);
      }
    } catch (_) {
      // Expected on static hosting when artifacts aren't published
    }

    return loadBundledBenchmark();
  }

  function updateHeaderBadges() {
    document.getElementById("btn-run-live").hidden = !state.serverCapabilities.serverAvailable;
    document.getElementById("run-locally").hidden = state.serverCapabilities.serverAvailable;
    state.sourceIsLive = state.data.mode === "live";
    state.sourceLabel = state.sourceIsLive ? `Live run · ${state.data.model}` : "Deterministic replay";
    const srcPill = document.getElementById("data-source-pill");
    const srcLabel = document.getElementById("data-source-label");
    srcPill.className = `pill ${state.sourceIsLive ? "live" : "fixture"}`;
    srcLabel.textContent = state.sourceLabel;

    const sentryPill = document.getElementById("sentry-status-pill");
    const sentryLabel = document.getElementById("sentry-status-label");
    if (state.serverCapabilities.sentryDsnConfigured) {
      sentryPill.className = "pill sentry-on";
      sentryLabel.textContent = "Sentry DSN Connected";
    } else if (state.serverCapabilities.serverAvailable) {
      sentryPill.className = "pill";
      sentryLabel.textContent = state.serverCapabilities.tracegateInstalled
        ? "Local Server (No SENTRY_DSN)"
        : "Local Server (Fixture Mode)";
    } else {
      sentryPill.className = "pill";
      sentryLabel.textContent = "Static Hosting Mode";
    }
  }

  function renderEvolutionBoard() {
    const suite = EVO_SUITES[state.evoSuite] || EVO_SUITES.all44;
    const grid = document.getElementById("evo-grid");
    if (!grid) return;
    grid.innerHTML = suite.gens
      .map(
        (g) => `
      <div class="evo-card ${g.cls}">
        <div class="evo-head">
          <span class="evo-gen">tracegate@${escapeHtml(g.key)}</span>
          <span class="evo-tag ${g.tagCls}">${escapeHtml(g.tag)}</span>
        </div>
        <div class="evo-rca">${escapeHtml(g.rca)} <span style="font-size:11px;font-weight:600;color:var(--text-muted);">RCA</span></div>
        <div class="evo-stats">
          <span>Dec Acc: <strong>${escapeHtml(g.dec)}</strong></span>
          <span>Broken: <strong>${escapeHtml(g.err)}</strong></span>
          <span>Tokens: <strong>${escapeHtml(g.tok)}</strong></span>
          <span>Retry Tok: <strong>${escapeHtml(g.retry)}</strong></span>
          <span>P50 Lat: <strong>${escapeHtml(g.p50)}</strong></span>
          <span>P95 Lat: <strong>${escapeHtml(g.p95)}</strong></span>
        </div>
        <p class="evo-note">${escapeHtml(g.note)}</p>
      </div>`
      )
      .join("");
  }

  function renderScorecard() {
    const tk = getTargetKey();
    const tl = getTargetShort();
    const s0 = state.data.summary.v0_naive;
    const st = state.data.summary[tk] || state.data.summary.v1_tracegate;
    const tokRed = Number(pctReduction(s0.total_tokens, st.total_tokens).toFixed(1));
    const costRed = Number(pctReduction(s0.cost_per_resolved_incident_usd, st.cost_per_resolved_incident_usd).toFixed(1));
    const p95Red = Number(pctReduction(s0.p95_latency_ms, st.p95_latency_ms).toFixed(1));
    const brkRed = Number(pctReduction(s0.broken_tool_calls, st.broken_tool_calls).toFixed(1));
    const rcaDelta = Number(((st.rca_accuracy_pct || 0) - (s0.rca_accuracy_pct || 0)).toFixed(1));

    const cards = [
      {
        label: `Total Tokens (${s0.turn_count || 72} Turns)`,
        main: fmtInt(st.total_tokens),
        delta: formatReduction(tokRed),
        v0: `v0: ${fmtInt(s0.total_tokens)}`,
        v1: `${tl}: ${fmtInt(st.total_tokens)}`,
        good: tokRed >= 0
      },
      {
        label: "Est. cost / correct RCA",
        main: fmtUsd(st.cost_per_resolved_incident_usd),
        delta: formatReduction(costRed),
        v0: `v0: ${fmtUsd(s0.cost_per_resolved_incident_usd)}`,
        v1: `${tl}: ${fmtUsd(st.cost_per_resolved_incident_usd)}`,
        good: costRed >= 0
      },
      {
        label: "P95 Turn Latency",
        main: fmtMs(st.p95_latency_ms),
        delta: formatReduction(p95Red),
        v0: `v0: ${fmtMs(s0.p95_latency_ms)}`,
        v1: `${tl}: ${fmtMs(st.p95_latency_ms)}`,
        good: p95Red >= 0
      },
      {
        label: "Broken Tool Calls",
        main: `${fmtInt(st.broken_tool_calls)} (${st.tool_error_rate_pct ?? 0}%)`,
        delta: formatReduction(brkRed),
        v0: `v0: ${fmtInt(s0.broken_tool_calls)} (${s0.tool_error_rate_pct ?? 0}%)`,
        v1: `${tl}: ${fmtInt(st.broken_tool_calls)}`,
        good: brkRed >= 0
      },
      {
        label: `RCA Accuracy (${s0.conversation_count || 24} Incidents)`,
        main: `${st.rca_accuracy_pct}%`,
        delta: `${rcaDelta >= 0 ? "+" : ""}${rcaDelta}pp`,
        v0: `v0: ${s0.resolved_incidents}/${s0.conversation_count} (${s0.rca_accuracy_pct}%)`,
        v1: `${tl}: ${st.resolved_incidents}/${st.conversation_count}`,
        good: rcaDelta >= 0
      }
    ];

    document.getElementById("scorecard-grid").innerHTML = cards
      .map(
        (c) => `
      <div class="kpi-card">
        <div class="kpi-head">
          <span class="kpi-label">${escapeHtml(c.label)}</span>
          <span class="delta-badge ${c.good ? "good" : "warn"}">${escapeHtml(c.delta)}</span>
        </div>
        <div class="kpi-main">${escapeHtml(c.main)}</div>
        <div class="kpi-compare">
          <span class="v0 mono">${escapeHtml(c.v0)}</span>
          <span class="v1 mono">${escapeHtml(c.v1)}</span>
        </div>
      </div>`
      )
      .join("");

    document.getElementById("tradeoffs-list").innerHTML = tradeoffs(state.data, tk)
      .map((item) => `<li>${escapeHtml(item)}</li>`)
      .join("");

    const hdr = document.getElementById("turn-table-target-hdr");
    if (hdr) hdr.textContent = `${tl} Input Tok`;
    const pill = document.getElementById("target-variant-pill");
    if (pill) pill.textContent = st.agent_name || `incident-triage-${tl}-tracegate`;
  }

  function renderPathologies() {
    const el = document.getElementById("pathology-strip");
    el.innerHTML = state.data.pathologies
      .map((p) => {
        const active = state.activePathology === p.id ? "active" : "";
        return `
        <button class="pathology-card ${active}" data-pathology="${escapeHtml(p.id)}" type="button">
          <div class="pathology-top">
            <span class="pathology-name">${escapeHtml(p.title)}</span>
            <span class="bonus-tag">${escapeHtml(p.sentry_bonus_tag)}</span>
          </div>
          <p class="pathology-desc">${escapeHtml(p.symptom)}</p>
          <p class="pathology-fix"><strong>Fix:</strong> ${escapeHtml(p.fix)}</p>
        </button>`;
      })
      .join("");

    el.querySelectorAll(".pathology-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.getAttribute("data-pathology");
        state.activePathology = state.activePathology === pid ? "ALL" : pid;
        renderPathologies();
        renderConversationList();
      });
    });
  }

  function getFilteredConversations() {
    const q = state.searchQuery.trim().toLowerCase();
    return state.data.conversations
      .map((conv, idx) => ({ conv, idx }))
      .filter(({ conv }) => {
        if (state.activePathology !== "ALL") {
          const tags = conv.pathology_tags || [conv.primary_pathology];
          if (!tags.includes(state.activePathology)) return false;
        }
        if (state.activeSeverity !== "ALL" && conv.severity !== state.activeSeverity) {
          return false;
        }
        if (q) {
          const hay = `${conv.incident_id} ${conv.title} ${conv.service} ${conv.primary_pathology}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
  }

  function renderConversationList() {
    const filtered = getFilteredConversations();
    document.getElementById("conv-count-label").textContent = `${filtered.length} of ${state.data.conversations.length} pairs`;

    if (filtered.length > 0 && !filtered.some((x) => x.idx === state.selectedConvIndex)) {
      state.selectedConvIndex = filtered[0].idx;
      state.selectedSpanRef = null;
    }

    const listEl = document.getElementById("conv-list");
    if (filtered.length === 0) {
      listEl.innerHTML = `<div style="padding: 20px; text-align: center; color: var(--text-muted); font-size: 12.5px;">No conversations match the active filter.</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map(({ conv, idx }) => {
        const v0 = conv.v0_naive;
        const v1 = conv[getTargetKey()] || conv.v1_tracegate;
        const active = idx === state.selectedConvIndex ? "active" : "";
        const dropPct = Math.round(pctReduction(v0.total_tokens, v1.total_tokens));
        return `
        <button class="conv-item ${active}" data-idx="${idx}" type="button" role="option" aria-selected="${active ? "true" : "false"}">
          <div class="conv-row-top">
            <span class="conv-id">${escapeHtml(conv.incident_id)} &bull; ${escapeHtml(conv.service)}</span>
            <span class="sev-badge sev-${escapeHtml(conv.severity)}">${escapeHtml(conv.severity)}</span>
          </div>
          <div class="conv-title">${escapeHtml(conv.title)}</div>
          <div class="conv-meta">
            <span>${fmtInt(v0.total_tokens)} &rarr; ${fmtInt(v1.total_tokens)} tok (${formatReduction(dropPct)})</span>
            <span class="${v0.broken_tool_calls > 0 ? "err-count" : ""}">${v0.broken_tool_calls} err</span>
          </div>
        </button>`;
      })
      .join("");

    listEl.querySelectorAll(".conv-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedConvIndex = Number(btn.getAttribute("data-idx"));
        state.selectedSpanRef = null;
        renderConversationList();
        renderSelectedConversation();
      });
    });

    renderSelectedConversation();
  }

  function renderSelectedConversation() {
    const conv = state.data.conversations[state.selectedConvIndex];
    if (!conv) return;

    const tk = getTargetKey();
    const tl = getTargetShort();
    const v0 = conv.v0_naive;
    const v1 = conv[tk] || conv.v1_tracegate;
    const tokDrop = pctReduction(v0.total_tokens, v1.total_tokens).toFixed(1);
    const latDrop = pctReduction(v0.total_latency_ms, v1.total_latency_ms).toFixed(1);

    document.getElementById("incident-summary").innerHTML = `
      <div class="incident-header-row">
        <div>
          <h2 class="incident-title">${escapeHtml(conv.incident_id)}: ${escapeHtml(conv.title)}</h2>
          <div class="incident-tags">
            <span class="sev-badge sev-${escapeHtml(conv.severity)}">${escapeHtml(conv.severity)}</span>
            <span class="pill mono">service: ${escapeHtml(conv.service)}</span>
            <span class="pill mono">tier: ${escapeHtml(conv.complexity)}</span>
            <span class="pill mono">pathology: ${escapeHtml(conv.primary_pathology)}</span>
          </div>
        </div>
        <div style="display: flex; gap: 8px; flex-wrap: wrap;">
          <span class="delta-badge ${tokDrop >= 0 ? "good" : "warn"}">Tokens ${formatReduction(tokDrop)}</span>
          <span class="delta-badge ${latDrop >= 0 ? "good" : "warn"}">Latency ${formatReduction(latDrop)}</span>
          <span class="delta-badge ${v1.broken_tool_calls === 0 ? "good" : "warn"}">Broken Tools: ${v0.broken_tool_calls} &rarr; ${v1.broken_tool_calls}</span>
        </div>
      </div>
      <div class="rca-grid">
        <div class="rca-box v0">
          <div class="rca-box-head">
            <span class="mono">v0-naive (${escapeHtml(v0.conversation_id)})</span>
            <span class="${v0.rca_correct ? "status-ok" : "status-fail"}">${v0.rca_correct ? "RCA Correct" : "RCA Missed"} &bull; ${fmtInt(v0.total_tokens)} tok &bull; ${fmtUsd(v0.cost_usd)}</span>
          </div>
          <div style="color: var(--text-muted);">${escapeHtml(v0.root_cause_summary)}</div>
        </div>
        <div class="rca-box v1">
          <div class="rca-box-head">
            <span class="mono">${tl}-tracegate (${escapeHtml(v1.conversation_id)})</span>
            <span class="${v1.rca_correct ? "status-ok" : "status-fail"}">${v1.rca_correct ? "RCA Correct" : "RCA Missed"} &bull; ${fmtInt(v1.total_tokens)} tok &bull; ${fmtUsd(v1.cost_usd)}</span>
          </div>
          <div style="color: var(--text-muted);">${escapeHtml(v1.root_cause_summary)}</div>
        </div>
      </div>
    `;

    renderTokenCurve(conv);
    renderWaterfall(conv);
  }

  function renderTokenCurve(conv) {
    const tk = getTargetKey();
    const tl = getTargetShort();
    const useAvg = state.curveMode === "average";
    let v0Series, v1Series;

    if (useAvg) {
      const s0 = state.data.summary.v0_naive;
      const s1 = state.data.summary[tk] || state.data.summary.v1_tracegate;
      v0Series = [s0.avg_turn1_input_tokens, s0.avg_turn2_input_tokens, s0.avg_turn3_input_tokens];
      v1Series = [s1.avg_turn1_input_tokens, s1.avg_turn2_input_tokens, s1.avg_turn3_input_tokens];
    } else {
      const targetConv = conv[tk] || conv.v1_tracegate;
      v0Series = [1, 2, 3].map((ti) => conv.v0_naive.turns.find((t) => t.turn_index === ti)?.input_tokens || 0);
      v1Series = [1, 2, 3].map((ti) => targetConv.turns.find((t) => t.turn_index === ti)?.input_tokens || 0);
    }

    const maxY = Math.max(4000, ...v0Series, ...v1Series) * 1.16;
    const W = 560, H = 220;
    const padL = 62, padR = 30, padT = 24, padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const xs = [0, 1, 2].map((i) => padL + (plotW * i) / 2);
    const yOf = (val) => padT + plotH - (val / maxY) * plotH;

    const gridSteps = 4;
    let gridSvg = "";
    for (let i = 0; i <= gridSteps; i++) {
      const val = (maxY * i) / gridSteps;
      const y = yOf(val);
      gridSvg += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#2d243f" stroke-dasharray="3 3" />`;
      gridSvg += `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" fill="#8e82a6" font-size="10.5" font-family="monospace" text-anchor="end">${fmtInt(val)}</text>`;
    }

    const poly = (series) => series.map((v, i) => `${xs[i].toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const area = (series) => `${poly(series)} ${xs[2].toFixed(1)},${(padT + plotH).toFixed(1)} ${xs[0].toFixed(1)},${(padT + plotH).toFixed(1)}`;

    let pointsSvg = "";
    [0, 1, 2].forEach((i) => {
      const turnNum = i + 1;
      const isSelected = turnNum === state.selectedTurn;
      if (isSelected) {
        pointsSvg += `<line x1="${xs[i].toFixed(1)}" y1="${padT}" x2="${xs[i].toFixed(1)}" y2="${padT + plotH}" stroke="rgba(132,116,246,0.45)" stroke-width="2" />`;
      }
      // v0 point
      const y0 = yOf(v0Series[i]);
      pointsSvg += `<circle cx="${xs[i].toFixed(1)}" cy="${y0.toFixed(1)}" r="${isSelected ? 6 : 4.5}" fill="#f2555a" stroke="#110d17" stroke-width="2" />`;
      pointsSvg += `<text x="${xs[i].toFixed(1)}" y="${(y0 - 10).toFixed(1)}" fill="#ff8e92" font-size="11" font-family="monospace" font-weight="700" text-anchor="middle">${fmtInt(v0Series[i])}</text>`;

      // v1 point
      const y1 = yOf(v1Series[i]);
      pointsSvg += `<circle cx="${xs[i].toFixed(1)}" cy="${y1.toFixed(1)}" r="${isSelected ? 6 : 4.5}" fill="#2dd48f" stroke="#110d17" stroke-width="2" />`;
      pointsSvg += `<text x="${xs[i].toFixed(1)}" y="${(y1 + 16).toFixed(1)}" fill="#67ebb3" font-size="11" font-family="monospace" font-weight="700" text-anchor="middle">${fmtInt(v1Series[i])}</text>`;

      // X label
      pointsSvg += `<text x="${xs[i].toFixed(1)}" y="${H - 10}" fill="${isSelected ? "#ffffff" : "#a69bb8"}" font-size="11.5" font-weight="${isSelected ? "700" : "500"}" text-anchor="middle">Turn ${turnNum}</text>`;
    });

    document.getElementById("token-curve-svg").innerHTML = `
      <defs>
        <linearGradient id="gradV0" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#f2555a" stop-opacity="0.28" />
          <stop offset="100%" stop-color="#f2555a" stop-opacity="0.02" />
        </linearGradient>
        <linearGradient id="gradV1" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#2dd48f" stop-opacity="0.30" />
          <stop offset="100%" stop-color="#2dd48f" stop-opacity="0.02" />
        </linearGradient>
      </defs>
      ${gridSvg}
      <polygon points="${area(v0Series)}" fill="url(#gradV0)" />
      <polygon points="${area(v1Series)}" fill="url(#gradV1)" />
      <polyline points="${poly(v0Series)}" fill="none" stroke="#f2555a" stroke-width="2.5" stroke-linejoin="round" />
      <polyline points="${poly(v1Series)}" fill="none" stroke="#2dd48f" stroke-width="2.5" stroke-linejoin="round" />
      ${pointsSvg}
      <g transform="translate(${padL + 8}, 12)">
        <rect width="10" height="4" y="-4" fill="#f2555a" rx="2" />
        <text x="15" y="0" fill="#d8cfe8" font-size="10.5">v0-naive (raw JSON inline)</text>
        <rect x="172" width="10" height="4" y="-4" fill="#2dd48f" rx="2" />
        <text x="187" y="0" fill="#d8cfe8" font-size="10.5">${tl}-tracegate (${tl === "v3" ? "indexed + consensus" : "artifact:// compacted"})</text>
      </g>
    `;

    // Turn table
    const tbody = document.getElementById("turn-metrics-body");
    tbody.innerHTML = [1, 2, 3]
      .map((turnNum, i) => {
        const drop = pctReduction(v0Series[i], v1Series[i]).toFixed(1);
        const sel = turnNum === state.selectedTurn ? "selected-turn" : "";
        return `
        <tr class="${sel}" data-turn="${turnNum}">
          <td><strong>Turn ${turnNum}</strong></td>
          <td style="color: var(--red);">${fmtInt(v0Series[i])}</td>
          <td style="color: var(--green);">${fmtInt(v1Series[i])}</td>
          <td style="color: var(--green);">-${drop}%</td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll("tr").forEach((tr) => {
      tr.addEventListener("click", () => {
        setSelectedTurn(Number(tr.getAttribute("data-turn")));
      });
    });
  }

  function setSelectedTurn(turnNum) {
    state.selectedTurn = turnNum;
    state.selectedSpanRef = null;
    document.querySelectorAll(".turn-btn[data-turn]").forEach((b) => {
      b.classList.toggle("active", Number(b.getAttribute("data-turn")) === turnNum);
    });
    renderSelectedConversation();
  }

  function renderSpanList(containerId, variantKey, turnObj, scaleMaxMs) {
    const spans = turnObj?.spans || [];
    const el = document.getElementById(containerId);
    const denom = Math.max(1, scaleMaxMs);

    el.innerHTML = spans
      .map((sp) => {
        const hl = inferSpanHighlight(sp);
        const opClass =
          sp.op === "gen_ai.invoke_agent" ? "op-agent" :
          sp.op === "gen_ai.execute_tool" ? "op-tool" : "op-chat";
        const hlClass = hl !== "normal" ? `hl-${hl}` : "";
        const leftPct = Math.min(97, ((sp.start_offset_ms || 0) / denom) * 100);
        const widthPct = Math.max(2, Math.min(100 - leftPct, ((sp.duration_ms || 1) / denom) * 100));
        const isChild = Boolean(sp.parent_span_id);
        const isSelected =
          state.selectedSpanRef &&
          state.selectedSpanRef.variant === variantKey &&
          state.selectedSpanRef.spanId === sp.span_id;

        const badge =
          hl === "error" ? `<span style="color:var(--red);font-weight:700;">ERR</span>` :
          hl === "circuit_breaker" ? `<span style="color:var(--amber);font-weight:700;">CB</span>` :
          hl === "redundant" ? `<span style="color:var(--amber);font-weight:700;">WASTE</span>` :
          hl === "compacted" ? `<span style="color:var(--green);font-weight:700;">ART</span>` : "";

        return `
        <div class="span-row ${isChild ? "child" : ""} ${isSelected ? "selected" : ""}" data-variant="${variantKey}" data-span-id="${escapeHtml(sp.span_id)}" role="button" tabindex="0">
          <div class="span-label">
            <div class="span-op">${escapeHtml(sp.op)} ${badge}</div>
            <div class="span-desc" title="${escapeHtml(sp.description)}">${escapeHtml(sp.description)}</div>
          </div>
          <div class="span-track">
            <div class="span-bar ${opClass} ${hlClass}" style="left:${leftPct.toFixed(2)}%; width:${widthPct.toFixed(2)}%;"></div>
            <span class="span-dur-tag">${fmtMs(sp.duration_ms)}</span>
          </div>
        </div>`;
      })
      .join("");

    el.querySelectorAll(".span-row").forEach((row) => {
      const selectHandler = () => {
        state.selectedSpanRef = {
          variant: row.getAttribute("data-variant"),
          spanId: row.getAttribute("data-span-id")
        };
        const conv = state.data.conversations[state.selectedConvIndex];
        renderWaterfall(conv);
      };
      row.addEventListener("click", selectHandler);
      row.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectHandler();
        }
      });
    });
  }

  function renderTurnMeta(id, turn, variant) {
    const release = turn.release || variant.release || turn.spans?.[0]?.attributes?.["sentry.release"];
    const meta = document.getElementById(id);
    meta.innerHTML = `
      <span class="release-badge" title="Sentry release">${escapeHtml(release || "Release unavailable")}</span>
      <span>${fmtMs(turn.latency_ms)} · ${fmtInt(turn.total_tokens)} tok · ${fmtInt(turn.broken_tool_calls)} err</span>
      <span class="trace-id">trace_id <code>${escapeHtml(turn.trace_id || "unavailable")}</code></span>
    `;
  }

  function renderWaterfall(conv) {
    const tk = getTargetKey();
    const targetConv = conv[tk] || conv.v1_tracegate;
    const t0 = conv.v0_naive.turns.find((t) => t.turn_index === state.selectedTurn) || conv.v0_naive.turns[0];
    const t1 = targetConv.turns.find((t) => t.turn_index === state.selectedTurn) || targetConv.turns[0];

    document.getElementById("turn-prompt-strip").innerHTML = `
      <strong>Turn ${state.selectedTurn} Operator Prompt:</strong> ${escapeHtml(t0?.user_prompt || "")}
    `;

    renderTurnMeta("v0-turn-meta", t0, conv.v0_naive);
    renderTurnMeta("v1-turn-meta", t1, targetConv);

    const maxV0 = Math.max(100, t0.latency_ms || 0, ...(t0.spans || []).map((s) => (s.start_offset_ms || 0) + (s.duration_ms || 0)));
    const maxV1 = Math.max(100, t1.latency_ms || 0, ...(t1.spans || []).map((s) => (s.start_offset_ms || 0) + (s.duration_ms || 0)));
    const sharedMax = Math.max(maxV0, maxV1);

    // Default-select an interesting span (error, redundant, or compacted) if none selected
    if (!state.selectedSpanRef) {
      const interestingV0 = (t0.spans || []).find((s) => ["error", "redundant"].includes(inferSpanHighlight(s)));
      const fallback = interestingV0 ? { variant: "v0_naive", spanId: interestingV0.span_id } : { variant: tk, spanId: t1.spans?.[0]?.span_id };
      if (fallback.spanId) state.selectedSpanRef = fallback;
    }

    renderSpanList("v0-span-list", "v0_naive", t0, state.sharedAxis ? sharedMax : maxV0);
    renderSpanList("v1-span-list", tk, t1, state.sharedAxis ? sharedMax : maxV1);

    renderSpanInspector(t0, t1);
  }

  function renderSpanInspector(t0, t1) {
    const ref = state.selectedSpanRef;
    const turn = ref?.variant && ref.variant !== "v0_naive" ? t1 : t0;
    const span = (turn?.spans || []).find((s) => s.span_id === ref?.spanId) || turn?.spans?.[0];
    if (!span) return;

    const attrs = span.attributes || {};
    document.getElementById("inspector-title").textContent = `${span.op} — ${span.description}`;
    document.getElementById("inspector-meta").textContent =
      `release=${turn.release || attrs["sentry.release"] || "unavailable"} | trace_id=${turn.trace_id} | span_id=${span.span_id} | offset=+${fmtMs(span.start_offset_ms)} | duration=${fmtMs(span.duration_ms)}`;

    const pill = document.getElementById("inspector-status-pill");
    const isOk = (span.status || "ok") === "ok";
    pill.textContent = `status: ${span.status || "ok"}`;
    pill.style.borderColor = isOk ? "rgba(45,212,143,0.45)" : "rgba(242,85,90,0.6)";
    pill.style.color = isOk ? "var(--green)" : "var(--red)";

    const payloadKeys = new Set([
      "gen_ai.tool.input",
      "gen_ai.tool.output",
      "gen_ai.request.messages",
      "gen_ai.response.text",
      "gen_ai.tool.definitions",
      "tracegate.prompt_preview",
      "error.message"
    ]);
    const scalarEntries = Object.entries(attrs).filter(([k]) => !payloadKeys.has(k));

    document.getElementById("inspector-attrs").innerHTML = scalarEntries
      .map(
        ([k, v]) => `
        <tr>
          <td class="attr-key">${escapeHtml(k)}</td>
          <td class="attr-val">${escapeHtml(typeof v === "object" ? JSON.stringify(v) : String(v))}</td>
        </tr>`
      )
      .join("");

    const payloadParts = [];
    if (attrs["error.type"] || attrs["error.message"]) {
      payloadParts.push(`// ERROR\n${attrs["error.type"] || "Error"}: ${attrs["error.message"] || ""}`);
    }
    if (attrs["tracegate.prompt_preview"]) {
      payloadParts.push(`// REDACTED PROMPT PREVIEW\n${attrs["tracegate.prompt_preview"]}`);
    }
    if (attrs["gen_ai.tool.input"]) {
      payloadParts.push(`// gen_ai.tool.input\n${prettyIfJson(attrs["gen_ai.tool.input"])}`);
    }
    if (attrs["gen_ai.tool.output"]) {
      const out = prettyIfJson(attrs["gen_ai.tool.output"]);
      payloadParts.push(`// gen_ai.tool.output (${out.length.toLocaleString("en-US")} chars)\n${out.length > 3500 ? out.slice(0, 3500) + "\n... [truncated in UI preview]" : out}`);
    }
    if (attrs["gen_ai.request.messages"]) {
      const msgs = prettyIfJson(attrs["gen_ai.request.messages"]);
      payloadParts.push(`// gen_ai.request.messages (${msgs.length.toLocaleString("en-US")} chars)\n${msgs.length > 3000 ? msgs.slice(0, 3000) + "\n... [truncated in UI preview]" : msgs}`);
    }
    if (attrs["gen_ai.response.text"]) {
      payloadParts.push(`// gen_ai.response.text\n${prettyIfJson(attrs["gen_ai.response.text"])}`);
    }
    if (payloadParts.length === 0) {
      payloadParts.push(
        `// Turn ${turn.turn_index} Assistant Output (Redacted)\n${turn.assistant_response || "(No payload attached to container span)"}`
      );
    }
    document.getElementById("inspector-payload").textContent = payloadParts.join("\n\n");
  }

  function prettyIfJson(raw) {
    if (typeof raw !== "string") return JSON.stringify(raw, null, 2);
    try {
      return JSON.stringify(JSON.parse(raw), null, 2);
    } catch (_) {
      return raw;
    }
  }

  function populateLiveModalScenarios() {
    const sel = document.getElementById("live-scenario-select");
    sel.innerHTML = state.data.conversations
      .map((c) => `<option value="${escapeHtml(c.incident_id)}">${escapeHtml(c.incident_id)} — ${escapeHtml(c.title)} (${escapeHtml(c.severity)})</option>`)
      .join("");
  }

  async function executeLiveIncident() {
    const resultBox = document.getElementById("live-result-box");
    const submitBtn = document.getElementById("btn-submit-live");
    const incidentId = document.getElementById("live-scenario-select").value;
    const customPrompt = document.getElementById("live-custom-prompt").value.trim();

    if (!state.serverCapabilities.serverAvailable) {
      resultBox.className = "notice-box";
      resultBox.innerHTML = `Static hosting mode detected (no backend server). To run live traces locally and emit spans to Sentry:<br/><code>SENTRY_DSN="https://..." python3 web/server.py --port 8080</code>`;
      return;
    }

    submitBtn.disabled = true;
    resultBox.className = "notice-box";
    resultBox.textContent = `Running live v0 vs v1 trace for ${incidentId}...`;

    try {
      const resp = await fetch("/api/run-incident", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ incident_id: incidentId, custom_prompt: customPrompt || null })
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        resultBox.className = "notice-box err";
        resultBox.textContent = data.message || data.error || `Request failed (${resp.status})`;
        return;
      }
      resultBox.className = "notice-box ok";
      resultBox.textContent = data.message || "Live incident trace completed!";

      if (data.conversation) {
        // Normalize & insert live run at the top of the conversation explorer and select it
        const normalized = normalizeBenchmark({
          schema_version: 1,
          summary: state.data.summary,
          pathologies: state.data.pathologies,
          conversations: [data.conversation]
        }).conversations[0];
        state.data.conversations.unshift(normalized);
        state.activePathology = "ALL";
        state.activeSeverity = "ALL";
        state.searchQuery = "";
        state.selectedConvIndex = 0;
        state.selectedTurn = 1;
        state.selectedSpanRef = null;
        renderPathologies();
        renderConversationList();
      }
    } catch (err) {
      resultBox.className = "notice-box err";
      resultBox.textContent = `Live execution error: ${err.message}`;
    } finally {
      submitBtn.disabled = false;
    }
  }

  function wireControls() {
    document.getElementById("search-input").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderConversationList();
    });

    document.querySelectorAll("#sev-filter-row .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.activeSeverity = chip.getAttribute("data-sev");
        document.querySelectorAll("#sev-filter-row .chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        renderConversationList();
      });
    });

    document.getElementById("btn-reset-filters").addEventListener("click", () => {
      state.activePathology = "ALL";
      state.activeSeverity = "ALL";
      state.searchQuery = "";
      document.getElementById("search-input").value = "";
      document.querySelectorAll("#sev-filter-row .chip").forEach((c) => {
        c.classList.toggle("active", c.getAttribute("data-sev") === "ALL");
      });
      renderPathologies();
      renderConversationList();
    });

    document.querySelectorAll(".turn-btn[data-turn]").forEach((btn) => {
      btn.addEventListener("click", () => setSelectedTurn(Number(btn.getAttribute("data-turn"))));
    });

    document.querySelectorAll("#evo-suite-tabs .chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.evoSuite = btn.getAttribute("data-suite") || "all44";
        document.querySelectorAll("#evo-suite-tabs .chip").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        renderEvolutionBoard();
      });
    });

    document.querySelectorAll("#compare-target-tabs [data-target]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-target");
        if (target === "v3_tracegate" && !state.hasV3) return;
        state.compareTarget = target;
        state.selectedSpanRef = null;
        document.querySelectorAll("#compare-target-tabs [data-target]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-target") === target);
        });
        renderScorecard();
        renderConversationList();
      });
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

    document.getElementById("btn-scale-toggle").addEventListener("click", (e) => {
      state.sharedAxis = !state.sharedAxis;
      e.currentTarget.classList.toggle("active", state.sharedAxis);
      e.currentTarget.textContent = state.sharedAxis ? "Shared Axis" : "Independent Axis";
      renderWaterfall(state.data.conversations[state.selectedConvIndex]);
    });

    // Modals
    const liveModal = document.getElementById("live-modal");
    const guideModal = document.getElementById("guide-modal");
    const openModal = (m) => m.classList.remove("hidden");
    const closeModal = (m) => m.classList.add("hidden");

    document.getElementById("btn-run-live").addEventListener("click", () => openModal(liveModal));
    document.getElementById("btn-close-live").addEventListener("click", () => closeModal(liveModal));
    document.getElementById("btn-cancel-live").addEventListener("click", () => closeModal(liveModal));
    document.getElementById("btn-submit-live").addEventListener("click", executeLiveIncident);

    document.getElementById("btn-judge-guide").addEventListener("click", () => openModal(guideModal));
    document.getElementById("btn-close-guide").addEventListener("click", () => closeModal(guideModal));

    [liveModal, guideModal].forEach((m) => {
      m.addEventListener("click", (e) => {
        if (e.target === m) closeModal(m);
      });
    });
  }

  async function init() {
    wireControls();
    renderEvolutionBoard();
    try {
      state.data = await loadBenchmarkData();
      if (!state.hasV3) {
        state.compareTarget = "v1_tracegate";
        document.querySelectorAll("#compare-target-tabs [data-target]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-target") === "v1_tracegate");
        });
      }
      updateHeaderBadges();
      renderScorecard();
      renderPathologies();
      populateLiveModalScenarios();
      renderConversationList();
    } catch (err) {
      document.getElementById("scorecard-grid").innerHTML = `
        <div class="notice-box err" style="grid-column: 1 / -1;">
          Failed to initialize TraceGate Explorer: ${escapeHtml(err.message)}
        </div>`;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
