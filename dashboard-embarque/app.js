/* Dashboard de Embarque — lê a planilha no navegador e monta o painel. */
(() => {
  "use strict";

  // ---------- utilidades ----------
  const $ = (id) => document.getElementById(id);
  const norm = (s) =>
    String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toUpperCase().replace(/\s+/g, " ").trim();
  const isNum = (v) => typeof v === "number" && isFinite(v);
  const num = (v) => (isNum(v) ? v : 0);
  const fmtInt = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 0 });
  const fmt1 = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 1 });
  const fmtPct = new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 });
  const fmtN = (v) => (Math.abs(v) >= 100 ? fmtInt.format(v) : fmt1.format(v));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const fixDate = (d) => new Date(d.getTime() + 12 * 3600e3); // evita deslocamento de fuso
  const fmtDate = (d) => fixDate(d).toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
  const fmtDateLong = (d) => fixDate(d).toLocaleDateString("pt-BR", { day: "2-digit", month: "long", year: "numeric" });
  const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const faixa = (p) => (p >= 0.85 ? "good" : p >= 0.65 ? "warn" : "bad");
  const MESES = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"];
  const GRUPOS = new Set(["BATIDO", "PALETIZADO"]);

  const sheetRows = (ws) => XLSX.utils.sheet_to_json(ws, { header: 1, raw: true, defval: null, blankrows: true });

  // ---------- parsers específicos ----------

  // Aba "TAXA DE EMBARQUE": tabela de veículos do dia
  function parseEmbarque(wb) {
    for (const name of wb.SheetNames) {
      const rows = sheetRows(wb.Sheets[name]);
      for (let r = 0; r < Math.min(rows.length, 40); r++) {
        const h = (rows[r] || []).map(norm);
        if (!(h.includes("PLACA") && h.includes("PERCENTUAL") && h.some((x) => x.startsWith("VEICULO")))) continue;
        const col = (pred) => h.findIndex(pred);
        const C = {
          data: col((x) => x.startsWith("DATA")),
          tipo: col((x) => x === "TIPO"),
          veic: col((x) => x.startsWith("VEICULO")),
          rom: col((x) => x.startsWith("ROMANEIO")),
          local: col((x) => x.startsWith("LOCAL")),
          placa: col((x) => x === "PLACA"),
          vol: col((x) => x.startsWith("VOLUME")),
          ent: col((x) => x.startsWith("ENTREGA")),
          peso: col((x) => x.startsWith("PESO")),
          cap: col((x) => x.startsWith("CAPACIDADE")),
          pal: col((x) => x.includes("PALLET")),
          pct: col((x) => x.startsWith("PERCENTUAL")),
          obs: col((x) => x === "OBS"),
        };
        let title = "";
        for (let i = 0; i < r; i++) for (const c of rows[i] || []) if (norm(c).startsWith("EMBARQUE DO DIA")) title = String(c).trim();
        const g = (row, k) => (C[k] >= 0 ? row[C[k]] : null);
        const items = [];
        let lastTipo = "";
        for (let i = r + 1; i < rows.length; i++) {
          const row = rows[i] || [];
          const tipo = norm(g(row, "tipo")) || lastTipo;
          const first = norm(row.find((v) => v != null));
          if (tipo.includes("TOTAL") || first === "TOTAL") continue;
          if (g(row, "placa") == null || !isNum(g(row, "pct"))) continue;
          lastTipo = tipo;
          items.push({
            data: g(row, "data") instanceof Date ? g(row, "data") : null,
            tipo,
            veic: norm(g(row, "veic")),
            rom: String(g(row, "rom") ?? ""),
            local: String(g(row, "local") ?? ""),
            placa: String(g(row, "placa") ?? ""),
            vol: num(g(row, "vol")),
            ent: num(g(row, "ent")),
            peso: num(g(row, "peso")),
            cap: num(g(row, "cap")),
            pal: num(g(row, "pal")),
            pct: g(row, "pct"),
            obs: String(g(row, "obs") ?? ""),
          });
        }
        if (items.length) return { sheet: name, title, items };
      }
    }
    return null;
  }

  // Aba "DASHBOARD": totais e médias por mês
  function parseMensal(wb) {
    for (const name of wb.SheetNames) {
      const rows = sheetRows(wb.Sheets[name]);
      for (let r = 0; r < Math.min(rows.length, 30); r++) {
        const h = (rows[r] || []).map(norm);
        const iv = h.reduce((a, x, i) => (x === "VEICULO" ? [...a, i] : a), []);
        if (iv.length < 1 || !h.includes("ENTREGAS")) continue;
        const after = (start, key) => h.findIndex((x, i) => i >= start && x.startsWith(key));
        const blocks = iv.map((s) => ({ veic: s, vol: after(s, "VOL"), ent: after(s, "ENTREGAS") }));
        const months = [];
        for (let i = r + 1; i < rows.length; i++) {
          const row = rows[i] || [];
          const lbl = row.map(norm).find((x) => MESES.includes(x.slice(0, 3)));
          if (!lbl) continue;
          const b0 = blocks[0], b1 = blocks[1];
          if (!isNum(row[b0.veic])) continue;
          months.push({
            mes: lbl.slice(0, 3),
            veic: row[b0.veic], vol: num(row[b0.vol]), ent: num(row[b0.ent]),
            mVeic: b1 ? num(row[b1.veic]) : null, mVol: b1 ? num(row[b1.vol]) : null, mEnt: b1 ? num(row[b1.ent]) : null,
          });
        }
        if (months.length) return { sheet: name, months };
      }
    }
    return null;
  }

  // Aba "CONSOLIDADO": por mês x grupo (BATIDO/PALETIZADO) x métrica
  function parseConsolidado(wb) {
    for (const name of wb.SheetNames) {
      const rows = sheetRows(wb.Sheets[name]);
      for (let r = 0; r < Math.min(rows.length, 30); r++) {
        const row = (rows[r] || []).map(norm);
        const monthCols = row.reduce((a, x, i) => (MESES.includes(x.slice(0, 3)) && x.length > 3 ? [...a, i] : a), []);
        if (monthCols.length < 2) continue;
        const sub = (rows[r + 1] || []).map(norm);
        const res = { sheet: name, months: [], metrics: [] };
        const metricKey = (x) => (x.includes("VEICULO") ? "Veículos" : x.includes("VOLUME") ? "Volume" : x.includes("PESO") ? "Peso" : x.includes("ENTREGA") ? "Entregas" : null);
        for (let k = 0; k < monthCols.length; k++) {
          const start = monthCols[k], end = k + 1 < monthCols.length ? monthCols[k + 1] : start + 4;
          const cols = {};
          for (let c = start; c < end; c++) { const m = metricKey(sub[c]); if (m) cols[m] = c; }
          res.months.push({ mes: row[start].slice(0, 3), cols, groups: {} });
        }
        res.metrics = Object.keys(res.months[0].cols);
        let group = null;
        for (let i = r + 2; i < rows.length; i++) {
          const lbl = norm((rows[i] || []).find((v) => typeof v === "string"));
          if (!lbl) { if (group) break; continue; }
          if (lbl.startsWith("TOTAL")) break;
          if (GRUPOS.has(lbl)) {
            group = lbl;
            for (const m of res.months) {
              m.groups[group] = {};
              for (const [met, c] of Object.entries(m.cols)) m.groups[group][met] = num(rows[i][c]);
            }
          }
        }
        if (Object.keys(res.months[0].groups).length) {
          res.months = res.months.filter((m) => Object.values(m.groups).some((g) => Object.values(g).some((v) => v)));
          return res;
        }
      }
    }
    return null;
  }

  // Aba "DIARIO": tabelas dinâmicas com datas nas colunas
  function parseDiario(wb) {
    for (const name of wb.SheetNames) {
      const rows = sheetRows(wb.Sheets[name]);
      const blocks = [];
      for (let r = 1; r < rows.length; r++) {
        const row = rows[r] || [];
        const li = row.findIndex((v) => norm(v) === "ROTULOS DE LINHA");
        if (li < 0) continue;
        const dateCols = row.reduce((a, v, i) => (v instanceof Date ? [...a, i] : a), []);
        if (!dateCols.length) continue;
        const prev = rows[r - 1] || [];
        const raw = norm(prev[li]).replace(/^_/, "");
        const label = raw.includes("VEICULO") ? "Veículos" : raw.includes("VOL") ? "Volume" : raw.includes("PESO") ? "Peso" : raw.includes("ENTREGA") ? "Entregas" : raw || "Valor";
        const dates = dateCols.map((c) => row[c]);
        const groups = {};
        let total = null;
        for (let i = r + 1; i < rows.length; i++) {
          const rr = rows[i] || [];
          const lbl = norm(rr[li]);
          if (!lbl) break;
          const vals = dateCols.map((c) => num(rr[c]));
          if (lbl.startsWith("TOTAL")) { total = vals; break; }
          if (GRUPOS.has(lbl)) groups[lbl] = vals;
        }
        if (total) blocks.push({ label, dates, groups, total });
      }
      if (blocks.length) return { sheet: name, blocks };
    }
    return null;
  }

  // ---------- gráficos ----------
  const charts = {};
  function chart(id, cfg) {
    charts[id]?.destroy();
    const text = cssVar("--muted"), grid = cssVar("--grid");
    Chart.defaults.color = text;
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    const o = (cfg.options ??= {});
    o.responsive = true;
    o.maintainAspectRatio = false;
    o.plugins ??= {};
    o.plugins.legend ??= { display: false };
    for (const ax of Object.values(o.scales || {})) {
      ax.grid ??= { color: grid };
      ax.border = { display: false };
    }
    charts[id] = new Chart($(id), cfg);
  }

  // ---------- render: embarque do dia ----------
  let EMB = null;
  function renderDia() {
    const it = EMB.items;
    const date = it.find((x) => x.data)?.data;
    $("dia-title").textContent = EMB.title || (date ? `Embarque do dia ${fmtDateLong(date)}` : "Embarque do dia");
    const sum = (k, arr = it) => arr.reduce((a, x) => a + x[k], 0);
    const tipos = [...new Set(it.map((x) => x.tipo))];
    const ocupTipo = tipos.map((t) => {
      const a = it.filter((x) => x.tipo === t);
      const cap = sum("cap", a);
      return { t, n: a.length, ocup: cap ? a.reduce((s, x) => s + x.pct * x.cap, 0) / cap : 0 };
    });
    const media = it.reduce((a, x) => a + x.pct, 0) / it.length;
    const nBad = it.filter((x) => x.pct < 0.65).length;
    const nGood = it.filter((x) => x.pct >= 0.85).length;

    const kpis = [
      ["Veículos", fmtInt.format(it.length), tipos.map((t) => `${it.filter((x) => x.tipo === t).length} ${t.toLowerCase()}`).join(" · ")],
      ["Volume", fmtInt.format(sum("vol")), "volumes expedidos"],
      ["Entregas", fmtInt.format(sum("ent")), ""],
      ["Peso", fmtInt.format(sum("peso")) + " kg", ""],
      ["Ocupação média", fmtPct.format(media), "média simples por veículo"],
      ["Abaixo de 65%", fmtInt.format(nBad), `${nGood} veículo(s) com ≥ 85%`],
    ];
    $("dia-kpis").innerHTML = kpis.map(([l, v, d]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${esc(d)}</div></div>`).join("");

    chart("c-dia-tipo", {
      type: "bar",
      data: {
        labels: ocupTipo.map((o) => `${o.t} (${o.n})`),
        datasets: [{ data: ocupTipo.map((o) => o.ocup * 100), backgroundColor: ocupTipo.map((o) => cssVar("--" + faixa(o.ocup))), borderRadius: 4, maxBarThickness: 48 }],
      },
      options: {
        indexAxis: "y",
        scales: { x: { min: 0, max: Math.max(100, ...ocupTipo.map((o) => o.ocup * 100)), ticks: { callback: (v) => v + "%" } }, y: { grid: { display: false } } },
        plugins: { tooltip: { callbacks: { label: (c) => `Ocupação: ${fmt1.format(c.raw)}% (capacidade total)` } } },
      },
    });

    const modelos = [...new Set(it.map((x) => x.veic))].sort((a, b) => it.filter((x) => x.veic === b).length - it.filter((x) => x.veic === a).length);
    const pal = [cssVar("--s1"), cssVar("--s2"), cssVar("--warn"), cssVar("--muted")];
    chart("c-dia-modelo", {
      type: "bar",
      data: {
        labels: modelos,
        datasets: tipos.map((t, i) => ({ label: t, data: modelos.map((m) => it.filter((x) => x.veic === m && x.tipo === t).length), backgroundColor: pal[i % pal.length], borderRadius: 3, maxBarThickness: 44 })),
      },
      options: {
        scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, ticks: { precision: 0 } } },
        plugins: { legend: { display: tipos.length > 1, position: "bottom", labels: { boxWidth: 10, boxHeight: 10 } } },
      },
    });

    const sorted = [...it].sort((a, b) => b.pct - a.pct);
    $("ch-ocup").style.height = Math.max(240, sorted.length * 22 + 40) + "px";
    chart("c-dia-ocup", {
      type: "bar",
      data: {
        labels: sorted.map((x) => `${x.placa} · ${x.local.length > 28 ? x.local.slice(0, 27) + "…" : x.local}`),
        datasets: [{ data: sorted.map((x) => x.pct * 100), backgroundColor: sorted.map((x) => cssVar("--" + faixa(x.pct))), borderRadius: 3, barPercentage: 0.8 }],
      },
      options: {
        indexAxis: "y",
        scales: {
          x: { min: 0, suggestedMax: 100, position: "top", ticks: { callback: (v) => v + "%" } },
          y: { grid: { display: false }, ticks: { autoSkip: false, font: { size: 11 } } },
        },
        plugins: {
          tooltip: {
            callbacks: {
              title: (c) => { const x = sorted[c[0].dataIndex]; return `${x.placa} — ${x.veic} (${x.tipo})`; },
              label: (c) => {
                const x = sorted[c.dataIndex];
                return [`Destino: ${x.local}`, `Ocupação: ${fmtPct.format(x.pct)}`, `Volume: ${fmtInt.format(x.vol)} · Peso: ${fmtInt.format(x.peso)} kg`, `Entregas: ${x.ent}`];
              },
            },
          },
        },
      },
    });

    const sel = $("f-tipo");
    sel.innerHTML = `<option value="">Todos os tipos</option>` + tipos.map((t) => `<option>${esc(t)}</option>`).join("");
    renderTabelaDia();
  }

  const DIA_COLS = [
    ["tipo", "Tipo"], ["veic", "Veículo"], ["placa", "Placa"], ["local", "Destino"], ["rom", "Romaneio"],
    ["vol", "Volume", 1], ["ent", "Entregas", 1], ["peso", "Peso (kg)", 1], ["cap", "Capacidade", 1], ["pal", "Pallets", 1], ["pct", "Ocupação", 1],
  ];
  let diaSort = { k: "pct", dir: -1 };
  function renderTabelaDia() {
    const t = $("f-tipo").value, q = norm($("f-busca").value);
    let rows = EMB.items.filter((x) => (!t || x.tipo === t) && (!q || norm(`${x.placa} ${x.local} ${x.rom} ${x.veic}`).includes(q)));
    const { k, dir } = diaSort;
    rows = rows.sort((a, b) => (typeof a[k] === "number" ? (a[k] - b[k]) * dir : String(a[k]).localeCompare(String(b[k]), "pt-BR") * dir));
    const head = DIA_COLS.map(([key, l, n]) => `<th data-k="${key}" class="${n ? "n" : ""}">${l}${key === k ? (dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("");
    const body = rows.map((x) => "<tr>" + DIA_COLS.map(([key, , n]) => {
      if (key === "pct") return `<td class="n"><span class="pill ${faixa(x.pct)}">${fmtPct.format(x.pct)}</span></td>`;
      return `<td class="${n ? "n" : ""}">${n ? fmtInt.format(x[key]) : esc(x[key])}</td>`;
    }).join("") + "</tr>").join("");
    const tot = (key) => rows.reduce((a, x) => a + x[key], 0);
    const foot = rows.length ? `<tr><td colspan="5"><strong>${rows.length} veículo(s)</strong></td><td class="n"><strong>${fmtInt.format(tot("vol"))}</strong></td><td class="n"><strong>${fmtInt.format(tot("ent"))}</strong></td><td class="n"><strong>${fmtInt.format(tot("peso"))}</strong></td><td></td><td class="n"><strong>${fmtInt.format(tot("pal"))}</strong></td><td></td></tr>` : `<tr><td colspan="11">Nenhum registro.</td></tr>`;
    $("t-dia").innerHTML = `<thead><tr>${head}</tr></thead><tbody>${body}${foot}</tbody>`;
  }
  $("t-dia").addEventListener("click", (e) => {
    const k = e.target.closest("th")?.dataset.k;
    if (!k) return;
    diaSort = diaSort.k === k ? { k, dir: -diaSort.dir } : { k, dir: typeof EMB.items[0][k] === "number" ? -1 : 1 };
    renderTabelaDia();
  });
  $("f-tipo").addEventListener("change", renderTabelaDia);
  $("f-busca").addEventListener("input", renderTabelaDia);

  // ---------- render: mensal ----------
  let MES = null, CONS = null;
  function renderMes() {
    const ms = MES ? MES.months : [];
    if (MES) {
      const last = ms[ms.length - 1], prev = ms[ms.length - 2];
      const tot = (k) => ms.reduce((a, m) => a + m[k], 0);
      const delta = (k) => (prev && prev[k] ? `${last[k] >= prev[k] ? "▲" : "▼"} ${fmtPct.format(Math.abs(last[k] / prev[k] - 1))} vs ${prev.mes} (média/dia)` : "");
      $("mes-kpis").innerHTML = [
        ["Veículos no ano", fmtInt.format(tot("veic")), `${last.mes}: ${fmtInt.format(last.veic)} · ${fmt1.format(last.mVeic ?? 0)}/dia`],
        ["Volume no ano", fmtInt.format(tot("vol")), `${last.mes}: ${fmtInt.format(last.vol)}`],
        ["Entregas no ano", fmtInt.format(tot("ent")), `${last.mes}: ${fmtInt.format(last.ent)}`],
        [`Média diária de veículos (${last.mes})`, fmt1.format(last.mVeic ?? 0), delta("mVeic")],
      ].map(([l, v, d]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${esc(d)}</div></div>`).join("");

      const defs = [["veic", "mVeic", "Veículos"], ["vol", "mVol", "Volume expedido"], ["ent", "mEnt", "Entregas"]];
      $("mes-cards").innerHTML = defs.map(([k, , l]) => `<div class="card"><h3>${l} por mês</h3><div class="ch sm"><canvas id="c-mes-${k}"></canvas></div></div>`).join("");
      for (const [k, mk, l] of defs) {
        chart(`c-mes-${k}`, {
          type: "bar",
          data: {
            labels: ms.map((m) => m.mes),
            datasets: [
              { type: "bar", label: "Total", data: ms.map((m) => m[k]), backgroundColor: cssVar("--s1"), borderRadius: 3, yAxisID: "y" },
              ...(ms[0][mk] != null ? [{ type: "line", label: "Média/dia", data: ms.map((m) => m[mk]), borderColor: cssVar("--warn"), backgroundColor: cssVar("--warn"), pointRadius: 3, tension: 0.3, yAxisID: "y1" }] : []),
            ],
          },
          options: {
            scales: {
              x: { grid: { display: false } },
              y: { beginAtZero: true, ticks: { callback: (v) => fmtN(v) } },
              y1: { position: "right", beginAtZero: true, grid: { display: false }, ticks: { callback: (v) => fmtN(v) } },
            },
            plugins: {
              legend: { display: true, position: "bottom", labels: { boxWidth: 10, boxHeight: 10 } },
              tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtN(c.raw)}` } },
            },
          },
        });
      }
    }
    $("mes-tipo-card").hidden = !CONS;
    if (CONS) {
      const sel = $("f-mes-met");
      if (!sel.options.length) sel.innerHTML = CONS.metrics.map((m) => `<option>${m}</option>`).join("");
      if (!CONS.metrics.includes(sel.value)) sel.value = CONS.metrics.includes("Volume") ? "Volume" : CONS.metrics[0];
      const met = sel.value;
      const gs = [...GRUPOS].filter((g) => CONS.months.some((m) => m.groups[g]));
      const cols = [cssVar("--s1"), cssVar("--s2")];
      chart("c-mes-tipo", {
        type: "bar",
        data: {
          labels: CONS.months.map((m) => m.mes),
          datasets: gs.map((g, i) => ({ label: g, data: CONS.months.map((m) => m.groups[g]?.[met] ?? 0), backgroundColor: cols[i], borderRadius: 3, maxBarThickness: 56 })),
        },
        options: {
          scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, beginAtZero: true, ticks: { callback: (v) => fmtN(v) } } },
          plugins: {
            legend: { display: true, position: "bottom", labels: { boxWidth: 10, boxHeight: 10 } },
            tooltip: { mode: "index", callbacks: { label: (c) => `${c.dataset.label}: ${fmtN(c.raw)}`, footer: (cs) => `Total: ${fmtN(cs.reduce((a, c) => a + c.raw, 0))}` } },
          },
        },
      });
    }
  }
  $("f-mes-met").addEventListener("change", renderMes);

  // ---------- render: diário ----------
  let DIA = null;
  function renderDiario() {
    const sel = $("f-diario-met");
    if (!sel.options.length) sel.innerHTML = DIA.blocks.map((b, i) => `<option value="${i}">${b.label}</option>`).join("");
    const b = DIA.blocks[+sel.value || 0];
    $("diario-kpis").innerHTML = DIA.blocks.map((bl) => {
      const tot = bl.total.reduce((a, v) => a + v, 0);
      const best = bl.total.indexOf(Math.max(...bl.total));
      return `<div class="kpi"><div class="l">${bl.label} — média/dia</div><div class="v">${fmtN(tot / bl.total.length)}</div><div class="d">Melhor dia: ${fmtDate(bl.dates[best])} (${fmtN(bl.total[best])})</div></div>`;
    }).join("");
    $("diario-h").textContent = `${b.label} por dia (${b.dates.length} dias úteis)`;
    const gs = Object.keys(b.groups);
    const cols = [cssVar("--s1"), cssVar("--s2")];
    const avg = b.total.reduce((a, v) => a + v, 0) / b.total.length;
    chart("c-diario", {
      type: "bar",
      data: {
        labels: b.dates.map(fmtDate),
        datasets: [
          ...(gs.length
            ? gs.map((g, i) => ({ label: g, data: b.groups[g], backgroundColor: cols[i % 2], borderRadius: 3, stack: "s" }))
            : [{ label: b.label, data: b.total, backgroundColor: cols[0], borderRadius: 3, stack: "s" }]),
          { type: "line", label: "Média", data: b.total.map(() => avg), borderColor: cssVar("--muted"), borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0 },
        ],
      },
      options: {
        scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, beginAtZero: true, ticks: { callback: (v) => fmtN(v) } } },
        plugins: {
          legend: { display: true, position: "bottom", labels: { boxWidth: 10, boxHeight: 10 } },
          tooltip: { mode: "index", callbacks: { label: (c) => `${c.dataset.label}: ${fmtN(c.raw)}`, footer: (cs) => `Total do dia: ${fmtN(b.total[cs[0].dataIndex])}` } },
        },
      },
    });
  }
  $("f-diario-met").addEventListener("change", renderDiario);

  // ---------- explorar (qualquer planilha) ----------
  let WB = null, EXP = null;
  function tableFromSheet(ws) {
    const rows = sheetRows(ws);
    let best = -1, bestScore = 0;
    for (let r = 0; r < Math.min(rows.length, 40); r++) {
      const row = rows[r] || [];
      const strs = row.filter((v) => typeof v === "string" && v.trim()).length;
      const next = rows[r + 1] || [];
      const filled = next.filter((v) => v != null && v !== "").length;
      const score = strs >= 2 && filled >= 2 ? strs : 0;
      if (score > bestScore) { bestScore = score; best = r; }
    }
    if (best < 0) return null;
    const hdr = rows[best].map((v, i) => (v == null || v === "" ? null : String(v).trim() || `Coluna ${i + 1}`));
    const data = [];
    for (let r = best + 1; r < rows.length; r++) {
      const row = rows[r] || [];
      if (!row.some((v) => v != null && v !== "")) { if (data.length > 3) break; continue; }
      if (row.some((v) => norm(v).startsWith("TOTAL"))) continue;
      data.push(row);
    }
    const cols = hdr.map((h, i) => {
      if (h == null) return null;
      const vals = data.map((r) => r[i]).filter((v) => v != null && v !== "");
      if (!vals.length) return null;
      const numeric = vals.filter(isNum).length / vals.length > 0.8;
      return { i, name: h, numeric };
    }).filter(Boolean);
    return { cols, data };
  }
  function setupExplorar() {
    const sel = $("x-sheet");
    sel.innerHTML = WB.SheetNames.map((n) => `<option>${esc(n)}</option>`).join("");
    if (EMB) sel.value = EMB.sheet;
    loadExpSheet();
  }
  function loadExpSheet() {
    EXP = tableFromSheet(WB.Sheets[$("x-sheet").value]);
    const dims = EXP ? EXP.cols : [], mets = EXP ? EXP.cols.filter((c) => c.numeric) : [];
    $("x-dim").innerHTML = dims.map((c) => `<option value="${c.i}">${esc(c.name)}</option>`).join("");
    $("x-met").innerHTML = `<option value="-1">(linhas)</option>` + mets.map((c) => `<option value="${c.i}">${esc(c.name)}</option>`).join("");
    const firstText = dims.find((c) => !c.numeric && EXP.data.some((r) => typeof r[c.i] === "string"));
    if (firstText) $("x-dim").value = firstText.i;
    if (mets.length) $("x-met").value = mets[0].i;
    renderExplorar();
  }
  function renderExplorar() {
    if (!EXP || !EXP.cols.length) {
      $("x-hint").textContent = "Não foi possível identificar uma tabela nesta aba.";
      charts["c-exp"]?.destroy();
      $("t-exp").innerHTML = "";
      return;
    }
    const di = +$("x-dim").value, mi = +$("x-met").value;
    const agg = mi < 0 ? "count" : $("x-agg").value;
    const map = new Map();
    for (const r of EXP.data) {
      let k = r[di];
      if (k == null || k === "") continue;
      k = k instanceof Date ? fmtDate(k) : String(k);
      const e = map.get(k) || { s: 0, n: 0 };
      if (mi < 0) e.n++; else if (isNum(r[mi])) { e.s += r[mi]; e.n++; }
      map.set(k, e);
    }
    let items = [...map].map(([k, e]) => [k, agg === "count" ? e.n : agg === "avg" ? (e.n ? e.s / e.n : 0) : e.s]);
    items.sort((a, b) => b[1] - a[1]);
    const shown = items.slice(0, 25);
    const dimName = EXP.cols.find((c) => c.i === di)?.name ?? "";
    const metName = mi < 0 ? "Linhas" : `${$("x-agg").selectedOptions[0].text} de ${EXP.cols.find((c) => c.i === mi)?.name}`;
    $("x-hint").textContent = `${EXP.data.length} linhas · ${items.length} grupos${items.length > 25 ? " (gráfico mostra os 25 maiores)" : ""}`;
    chart("c-exp", {
      type: "bar",
      data: { labels: shown.map((x) => (x[0].length > 24 ? x[0].slice(0, 23) + "…" : x[0])), datasets: [{ label: metName, data: shown.map((x) => x[1]), backgroundColor: cssVar("--s1"), borderRadius: 3 }] },
      options: { scales: { x: { grid: { display: false }, ticks: { autoSkip: false, maxRotation: 60 } }, y: { beginAtZero: true, ticks: { callback: (v) => fmtN(v) } } }, plugins: { tooltip: { callbacks: { title: (c) => shown[c[0].dataIndex][0], label: (c) => `${metName}: ${fmtN(c.raw)}` } } } },
    });
    $("t-exp").innerHTML = `<thead><tr><th>${esc(dimName)}</th><th class="n">${esc(metName)}</th></tr></thead><tbody>` +
      items.map(([k, v]) => `<tr><td>${esc(k)}</td><td class="n">${fmtN(v)}</td></tr>`).join("") + "</tbody>";
  }
  $("x-sheet").addEventListener("change", loadExpSheet);
  ["x-dim", "x-met", "x-agg"].forEach((id) => $(id).addEventListener("change", renderExplorar));

  // ---------- abas e carregamento ----------
  const PANELS = [
    ["p-dia", "Embarque do dia", () => EMB, renderDia],
    ["p-mes", "Mensal", () => MES || CONS, renderMes],
    ["p-diario", "Diário", () => DIA, renderDiario],
    ["p-exp", "Explorar planilha", () => WB, null],
  ];
  let active = null;
  function show(id) {
    active = id;
    for (const [pid, , , fn] of PANELS) {
      $(pid).hidden = pid !== id;
      if (pid === id && fn) fn();
    }
    if (id === "p-exp") renderExplorar();
    for (const b of $("tabs").children) b.setAttribute("aria-selected", b.dataset.p === id);
  }
  $("tabs").addEventListener("click", (e) => { const p = e.target.closest("button")?.dataset.p; if (p) show(p); });

  async function handleFile(file) {
    $("err").hidden = true;
    try {
      const buf = await file.arrayBuffer();
      WB = XLSX.read(buf, { type: "array", cellDates: true });
      EMB = parseEmbarque(WB); MES = parseMensal(WB); CONS = parseConsolidado(WB); DIA = parseDiario(WB);
      $("f-mes-met").innerHTML = ""; $("f-diario-met").innerHTML = "";
      const avail = PANELS.filter(([, , has]) => has());
      $("tabs").innerHTML = avail.map(([p, l]) => `<button role="tab" data-p="${p}">${l}</button>`).join("");
      $("subtitle").textContent = `${file.name} · ${WB.SheetNames.length} aba(s)`;
      $("upload").hidden = true; $("dash").hidden = false; $("btn-new").hidden = false;
      setupExplorar();
      show(avail[0][0]);
    } catch (e) {
      console.error(e);
      $("err").textContent = "Não foi possível ler o arquivo: " + (e.message || e);
      $("err").hidden = false;
    }
  }

  const drop = $("drop");
  $("file").addEventListener("change", (e) => e.target.files[0] && handleFile(e.target.files[0]));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => e.dataTransfer.files[0] && handleFile(e.dataTransfer.files[0]));
  $("btn-new").addEventListener("click", () => {
    $("file").value = "";
    $("upload").hidden = false; $("dash").hidden = true; $("btn-new").hidden = true;
    $("subtitle").textContent = "Envie a planilha (.xlsx, .xls ou .csv) para gerar o painel";
  });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => active && show(active));
})();
