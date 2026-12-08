/* TWSE Pro TEJ add-on. Loaded after all_stocks.js; no TEJ secret is exposed. */
(() => {
  "use strict";

  const API_BASE = String(window.TWSE_PUBLIC_CONFIG?.apiBaseUrl || "").replace(/\/$/, "");
  const state = {
    initialized: false,
    status: null,
    table: "",
    metadata: null,
    query: null,
    cursor: "",
    lastRows: null,
    snapshot: null,
    candles: [],
    chart: null,
    candleSeries: null,
    lockedTime: null,
    backtestChart: null,
    expandedDatasets: new Set(),
    snapshotRequestSeq: 0
  };

  const $ = id => document.getElementById(id);
  const setText = (id, value) => { if ($(id)) $(id).textContent = value == null || value === "" ? "—" : String(value); };
  const fmt = (value, digits=2) => {
    const n = Number(value);
    return Number.isFinite(n) ? n.toLocaleString("zh-TW", {maximumFractionDigits:digits}) : "—";
  };
  const token = () => sessionStorage.getItem("TWSE_GOOGLE_ID_TOKEN") || "";
  const isGoogleLoggedIn = () => Boolean(token() && Number(sessionStorage.getItem("TWSE_GOOGLE_EXP") || 0) > Date.now()/1000);

  function message(id, value, error=false) {
    const node = $(id);
    if (!node) return;
    node.textContent = value || "";
    node.classList.toggle("text-red-300", !!error);
    node.classList.toggle("text-slate-400", !error);
  }

  function guard() {
    if (isGoogleLoggedIn()) return true;
    $("tej-access-warning")?.classList.remove("hidden");
    message("tej-access-warning", "請先使用網站右上角的 Google 登入。登入後，系統會再確認你的帳號是否已獲得 TEJ 授權。", true);
    return false;
  }

  async function apiGet(path) {
    if (!API_BASE) throw new Error("api-config.js 尚未設定 Render API 網址。");
    const response = await fetch(API_BASE + path, {
      method: "GET",
      cache: "no-store",
      headers: token() ? {Authorization: "Bearer " + token()} : {}
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || ("API HTTP " + response.status));
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  async function apiAi(prompt, systemPrompt) {
    if (!API_BASE) throw new Error("api-config.js 尚未設定 Render API 網址。");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 115000);
    try {
      const response = await fetch(API_BASE + "/api/ai/generate", {
        method: "POST",
        cache: "no-store",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          "Authorization": "Bearer " + token()
        },
        body: JSON.stringify({prompt, systemPrompt})
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.error || ("AI HTTP " + response.status));
      if (!payload.result || typeof payload.result !== "object") throw new Error("AI 回傳格式不正確。");
      return payload.result;
    } catch (error) {
      if (error.name === "AbortError") throw new Error("AI 分析逾時。可稍後再試，並確認 Render 服務已喚醒。");
      throw error;
    } finally {
      clearTimeout(timeout);
    }
  }

  const PAGE_HTML = `
    <div class="space-y-5">
      <section class="glass-panel rounded-2xl p-4 sm:p-5 border border-cyan-500/30 space-y-4">
        <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <span class="w-2.5 h-6 rounded-full bg-cyan-400"></span>
              <h2 class="text-lg sm:text-xl font-black text-white">TEJ 專業金融研究平台</h2>
              <span id="tej-status-pill" class="px-2.5 py-1 rounded-full bg-slate-800 text-slate-300 border border-slate-700 text-[11px] font-bold">尚未檢查</span>
            </div>
            <p class="text-xs text-slate-400 mt-1">TEJ 歷史行情、資料表搜尋、財務與法人資料探索、價格因子、策略回測及 AI 研究。</p>
          </div>
          <button id="tej-refresh-status" class="px-4 py-2 rounded-xl bg-cyan-700 hover:bg-cyan-600 text-white text-xs font-bold">測試 TEJ 連線</button>
        </div>
        <div id="tej-status-message" class="text-xs text-slate-400">等待檢查 Render 的 TEJ_API_KEY。</div>
        <div id="tej-access-warning" class="hidden rounded-xl border border-amber-500/40 bg-amber-500/10 text-amber-200 text-xs p-3"></div>
        <div class="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div class="rounded-xl bg-slate-900/80 border border-slate-800 p-3"><div class="text-[11px] text-slate-400">授權資料表</div><div id="tej-table-count" class="text-xl font-black text-cyan-300 mt-1">—</div></div>
          <div class="rounded-xl bg-slate-900/80 border border-slate-800 p-3"><div class="text-[11px] text-slate-400">今日 API 呼叫</div><div id="tej-usage-calls" class="text-lg font-black text-indigo-300 mt-1">—</div></div>
          <div class="rounded-xl bg-slate-900/80 border border-slate-800 p-3"><div class="text-[11px] text-slate-400">今日資料筆數</div><div id="tej-usage-rows" class="text-lg font-black text-emerald-300 mt-1">—</div></div>
          <div class="rounded-xl bg-slate-900/80 border border-slate-800 p-3"><div class="text-[11px] text-slate-400">Key 有效期限</div><div id="tej-expiry" class="text-sm font-bold text-amber-300 mt-2">—</div></div>
        </div>
        <div>
          <div class="text-xs font-bold text-slate-300 mb-2">目前 Key 可使用的資料表（點選可查看欄位）</div>
          <div id="tej-available-tables" class="flex flex-wrap gap-1.5"><span class="text-xs text-slate-500">尚未載入</span></div>
        </div>
      </section>

      <div class="flex flex-wrap gap-2">
        <button data-tej-tab="research" class="px-3.5 py-2 rounded-xl bg-indigo-600 text-white text-xs font-bold">個股歷史 K 線 / 估值</button>
        <button data-tej-tab="explorer" class="px-3.5 py-2 rounded-xl bg-slate-900 text-slate-300 border border-slate-800 text-xs font-bold">財務 / 法人資料探索</button>
        <button data-tej-tab="factors" class="px-3.5 py-2 rounded-xl bg-slate-900 text-slate-300 border border-slate-800 text-xs font-bold">因子選股</button>
        <button data-tej-tab="backtest" class="px-3.5 py-2 rounded-xl bg-slate-900 text-slate-300 border border-slate-800 text-xs font-bold">策略回測</button>
      </div>

      <section data-tej-panel="research" class="space-y-4">
        <div class="glass-panel rounded-2xl p-4 sm:p-5 space-y-3 border border-emerald-500/25">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 class="text-base font-bold text-white">TEJ 個股財報與籌碼總覽</h3>
              <p class="text-[11px] text-slate-400 mt-1">直接讀取你提供的 TRAIL 七張資料表；未授權或缺漏資料會明確標示。</p>
            </div>
            <button id="tej-sync-current-stock" type="button" class="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold text-cyan-200">帶入 TWSE 目前個股</button>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-4 gap-2 items-end">
            <div class="sm:col-span-1">
              <label class="block text-[11px] text-slate-400 mb-1">股票代號</label>
              <input id="tej-stock-code" value="2330" maxlength="6" inputmode="numeric" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-white text-sm font-mono">
            </div>
            <div>
              <label class="block text-[11px] text-slate-400 mb-1">財報回溯</label>
              <select id="tej-years" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-white text-xs"><option value="3">3 年</option><option value="5" selected>5 年</option><option value="10">10 年</option></select>
            </div>
            <div>
              <label class="block text-[11px] text-slate-400 mb-1">歷史 K 線</label>
              <select id="tej-stock-range" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-white text-xs"><option value="1M">1 個月</option><option value="3M">3 個月</option><option value="6M">6 個月</option><option value="1Y" selected>1 年</option><option value="3Y">3 年</option><option value="5Y">5 年</option></select>
            </div>
            <div class="flex flex-wrap gap-2">
              <button id="tej-load-stock" type="button" class="flex-1 px-3 py-2 rounded-lg bg-emerald-700 hover:bg-emerald-600 text-white text-xs font-bold">載入財報／籌碼</button>
              <button id="tej-load-candles" type="button" class="flex-1 px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-bold">載入 TEJ K 線</button>
            </div>
          </div>
          <p id="tej-stock-status" class="text-xs text-slate-400">尚未載入個股 TEJ 資料。載入後，已取得的資料會加入此股 Gemini AI 研究上下文。</p>
          <div id="tej-stock-snapshot" class="space-y-3"><p class="text-xs text-slate-500">尚無資料。按「載入財報／籌碼」開始查詢。</p></div>
        </div>
        <div class="glass-panel rounded-2xl p-4 sm:p-5 space-y-3">
          <div class="flex flex-col sm:flex-row sm:items-end gap-3">
            <div class="text-xs text-slate-400 flex-1">TEJ 歷史日 K 與估值指標<br><span id="tej-candle-code" class="font-mono text-cyan-300">2330</span></div>
          </div>
          <div class="rounded-xl bg-[#0b1220] border border-slate-800 p-3 space-y-2">
            <div id="tej-candle-readout" class="text-xs font-mono text-slate-200">滑鼠移動查看 OHLC；單擊固定定位</div>
            <div id="tej-chart" class="w-full" style="height:410px"></div>
            <div class="flex flex-wrap justify-between gap-2 text-[11px]">
              <span id="tej-candle-message" class="text-slate-400">尚未載入資料</span>
              <span id="tej-candle-source" class="text-slate-500">TEJ TRAIL/TAPRCD · 歷史日資料</span>
              <span id="tej-candle-count" class="text-slate-500">—</span>
            </div>
            <p class="text-[10px] text-slate-500">TEJ 日資料不是盤中逐筆即時報價。單擊 K 棒固定十字定位，再點一次或按 Esc 解除。</p>
          </div>
        </div>

        <div class="glass-panel rounded-2xl p-4 sm:p-5 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-base font-bold text-white">TEJ 本益比相對估值 / AI 研究</h3>
            <span class="text-[10px] text-amber-300">假設模型，不是官方目標價</span>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[11px] text-slate-400">TEJ 最新收盤</div><div id="tej-value-price" class="text-lg font-black text-white mt-1">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[11px] text-slate-400">本益比</div><div id="tej-value-pe" class="text-lg font-black text-cyan-300 mt-1">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[11px] text-slate-400">股價淨值比</div><div id="tej-value-pb" class="text-lg font-black text-indigo-300 mt-1">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[11px] text-slate-400">殖利率</div><div id="tej-value-yield" class="text-lg font-black text-emerald-300 mt-1">—</div></div>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 items-end">
            <div><label class="block text-[11px] text-slate-400 mb-1">目標本益比（自行假設）</label><input id="tej-target-pe" type="number" min="1" max="100" step="0.5" value="20" class="w-full bg-slate-950 border border-slate-700 rounded-xl px-3 py-2 text-white"></div>
            <div><div class="text-[11px] text-slate-400">反推隱含 EPS</div><div id="tej-value-eps" class="text-lg font-bold text-slate-200 mt-1">—</div></div>
            <div><div class="text-[11px] text-slate-400">試算合理價</div><div id="tej-value-fair" class="text-lg font-black text-amber-300 mt-1">—</div></div>
            <div><div class="text-[11px] text-slate-400">相對現價空間</div><div id="tej-value-gap" class="text-lg font-bold text-cyan-300 mt-1">—</div></div>
          </div>
          <p class="text-[10px] text-slate-500">試算方式：收盤價 ÷ TEJ 本益比 × 自訂目標本益比。此為簡化相對估值，不是財報 EPS 預測。</p>
          <div class="flex flex-wrap items-center gap-3">
            <button id="tej-ai-valuation-btn" class="px-4 py-2 rounded-xl bg-gradient-to-r from-indigo-600 to-cyan-600 text-white text-xs font-bold">Gemini AI 合理價研究</button>
            <span id="tej-ai-valuation-message" class="text-xs text-slate-400">載入有效 TEJ 本益比後可執行。</span>
          </div>
          <div id="tej-ai-valuation-result" class="space-y-2 text-xs text-slate-200"></div>
        </div>
      </section>

      <section data-tej-panel="explorer" class="hidden space-y-4">
        <div class="glass-panel rounded-2xl p-4 sm:p-5 space-y-3">
          <h3 class="text-base font-bold text-white">TEJ 財務 / 三大法人資料表搜尋</h3>
          <div class="flex flex-col sm:flex-row gap-2">
            <input id="tej-search-input" placeholder="搜尋：財務、法人、外資、投信、EPS、股利、營收…" class="flex-1 bg-slate-950 border border-slate-700 rounded-xl px-3 py-2.5 text-white text-sm">
            <button id="tej-search-btn" class="px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-bold">搜尋資料表</button>
          </div>
          <div class="flex flex-wrap gap-1.5">
            <button data-tej-query="財務" class="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px]">財務</button>
            <button data-tej-query="法人" class="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px]">法人</button>
            <button data-tej-query="外資" class="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px]">外資</button>
            <button data-tej-query="投信" class="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px]">投信</button>
            <button data-tej-query="營收" class="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px]">營收</button>
            <button data-tej-query="每股盈餘" class="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px]">EPS</button>
            <button data-tej-query="股利" class="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px]">股利</button>
          </div>
          <div id="tej-search-message" class="text-xs text-slate-400"></div>
          <div id="tej-search-results" class="space-y-2"></div>
        </div>

        <div class="glass-panel rounded-2xl p-4 sm:p-5 space-y-3">
          <div>
            <h3 class="text-sm font-bold text-white mb-2">你提供的 TRAIL 核心資料表</h3>
            <div class="flex flex-wrap gap-2">
              <button data-tej-table="TRAIL/TAPRCD" class="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 text-cyan-200 text-[11px]">TAPRCD｜股價</button>
              <button data-tej-table="TRAIL/TAQFII" class="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 text-cyan-200 text-[11px]">TAQFII｜外資</button>
              <button data-tej-table="TRAIL/TATINST1" class="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 text-cyan-200 text-[11px]">TATINST1｜三大法人</button>
              <button data-tej-table="TRAIL/TAGIN" class="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 text-cyan-200 text-[11px]">TAGIN｜融資融券</button>
              <button data-tej-table="TRAIL/TASALE" class="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 text-cyan-200 text-[11px]">TASALE｜月營收</button>
              <button data-tej-table="TRAIL/TAIACC" class="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 text-cyan-200 text-[11px]">TAIACC｜會計科目</button>
              <button data-tej-table="TRAIL/TAIM1A" class="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 text-cyan-200 text-[11px]">TAIM1A｜財報數值</button>
            </div>
            <p class="text-[10px] text-slate-500 mt-2">按鈕是否可用，以目前 TEJ API Key 的授權清單為準。</p>
          </div>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div><h3 id="tej-selected-table-name" class="font-bold text-white">尚未選擇資料表</h3><p id="tej-selected-table-desc" class="text-[11px] text-slate-400 mt-1">先搜尋並選擇你的 API Key 已授權資料表</p></div>
            <span id="tej-selected-table" class="font-mono text-xs text-cyan-300">—</span>
          </div>
          <div id="tej-metadata-message" class="text-xs text-slate-400"></div>
          <div class="overflow-x-auto max-h-64">
            <table class="min-w-full text-left"><thead><tr class="text-[10px] text-cyan-300"><th class="px-2 py-2">欄位代碼</th><th class="px-2 py-2">中文名稱</th><th class="px-2 py-2">型態</th><th class="px-2 py-2">單位</th><th class="px-2 py-2">說明</th></tr></thead><tbody id="tej-metadata-columns"></tbody></table>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-5 gap-2 pt-3 border-t border-slate-800">
            <div class="col-span-2 sm:col-span-1"><label class="block text-[10px] text-slate-400 mb-1">資料表</label><input id="tej-query-table" placeholder="TRAIL/TAPRCD" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-white text-xs font-mono"></div>
            <div><label class="block text-[10px] text-slate-400 mb-1">股票代號（coid）</label><input id="tej-query-code" placeholder="2330" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-white text-xs"></div>
            <div><label class="block text-[10px] text-slate-400 mb-1">起始日期</label><input id="tej-query-start" type="date" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-white text-xs"></div>
            <div><label class="block text-[10px] text-slate-400 mb-1">結束日期</label><input id="tej-query-end" type="date" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-white text-xs"></div>
            <div><label class="block text-[10px] text-slate-400 mb-1">每頁筆數</label><input id="tej-query-limit" type="number" min="1" max="10000" value="300" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-2 text-white text-xs"></div>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button id="tej-query-btn" class="px-4 py-2 rounded-xl bg-cyan-700 text-white text-xs font-bold">查詢資料</button>
            <button id="tej-next-page" disabled class="px-4 py-2 rounded-xl bg-slate-800 text-slate-400 text-xs font-bold disabled:opacity-40">下一頁</button>
            <button id="tej-ai-table-btn" disabled class="px-4 py-2 rounded-xl bg-indigo-700 text-white text-xs font-bold disabled:opacity-40">AI 分析這批資料</button>
            <span id="tej-query-message" class="text-xs text-slate-400"></span>
            <span class="ml-auto text-[11px] text-slate-500">筆數 <b id="tej-data-count">—</b></span>
          </div>
          <div id="tej-data-preview" class="overflow-x-auto"></div>
          <div id="tej-ai-table-result" class="text-xs text-slate-200 space-y-2"></div>
        </div>
      </section>

      <section data-tej-panel="factors" class="hidden space-y-4">
        <div class="glass-panel rounded-2xl p-4 sm:p-5 space-y-3">
          <h3 class="text-base font-bold text-white">TEJ 價格因子選股</h3>
          <p class="text-xs text-slate-400">以 TEJ 歷史日 K 計算動能、均線偏離與波動率。最多 10 檔，避免大量消耗 API 額度。</p>
          <label class="block text-xs text-slate-400">股票代號（逗號分隔）</label>
          <input id="tej-factor-codes" value="2330,2308,2454,2317,3017,0050" class="w-full bg-slate-950 border border-slate-700 rounded-xl px-3 py-2.5 text-white text-sm font-mono">
          <div class="flex flex-col sm:flex-row gap-2">
            <select id="tej-factor-type" class="bg-slate-950 border border-slate-700 rounded-xl px-3 py-2 text-white text-xs">
              <option value="mom20">20 日動能（高至低）</option><option value="mom60">60 日動能（高至低）</option><option value="ma20">收盤價 / MA20 偏離</option><option value="vol20">20 日年化波動率（低至高）</option>
            </select>
            <button id="tej-factor-btn" class="px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-bold">執行因子排名</button>
          </div>
          <div id="tej-factor-message" class="text-xs text-slate-400"></div>
          <div class="overflow-x-auto"><table class="min-w-full text-left"><thead><tr class="text-[11px] text-cyan-300"><th class="px-3 py-2">排名</th><th class="px-3 py-2">代號</th><th class="px-3 py-2">最新收盤</th><th id="tej-factor-name" class="px-3 py-2">因子值</th><th class="px-3 py-2">資料日期</th></tr></thead><tbody id="tej-factor-results"></tbody></table></div>
          <p class="text-[10px] text-amber-300">目前是價格型因子；財務品質與法人因子需先選擇已授權資料表及確認欄位。</p>
        </div>
      </section>

      <section data-tej-panel="backtest" class="hidden space-y-4">
        <div class="glass-panel rounded-2xl p-4 sm:p-5 space-y-3">
          <h3 class="text-base font-bold text-white">TEJ 均線交叉策略回測</h3>
          <div class="grid grid-cols-2 sm:grid-cols-5 gap-2">
            <div><label class="block text-[11px] text-slate-400 mb-1">股票代號</label><input id="tej-backtest-code" value="2330" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-white text-xs"></div>
            <div><label class="block text-[11px] text-slate-400 mb-1">回測期間</label><select id="tej-backtest-range" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-white text-xs"><option value="1Y">1 年</option><option value="3Y" selected>3 年</option><option value="5Y">5 年</option></select></div>
            <div><label class="block text-[11px] text-slate-400 mb-1">短均線</label><input id="tej-ma-short" type="number" value="20" min="2" max="60" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-white text-xs"></div>
            <div><label class="block text-[11px] text-slate-400 mb-1">長均線</label><input id="tej-ma-long" type="number" value="60" min="3" max="250" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-white text-xs"></div>
            <div><label class="block text-[11px] text-slate-400 mb-1">初始資金</label><input id="tej-backtest-capital" type="number" value="100000" min="1000" class="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-2 text-white text-xs"></div>
          </div>
          <button id="tej-backtest-btn" class="px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-bold">執行回測</button>
          <div id="tej-backtest-message" class="text-xs text-slate-400"></div>
          <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[10px] text-slate-400">策略報酬</div><div id="tej-backtest-return" class="text-lg font-black text-cyan-300">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[10px] text-slate-400">期末資產</div><div id="tej-backtest-final" class="text-sm font-bold text-white">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[10px] text-slate-400">最大回撤</div><div id="tej-backtest-dd" class="text-lg font-black text-rose-300">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[10px] text-slate-400">已平倉交易</div><div id="tej-backtest-trades" class="text-lg font-black text-white">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[10px] text-slate-400">勝率</div><div id="tej-backtest-winrate" class="text-lg font-black text-emerald-300">—</div></div>
            <div class="rounded-xl bg-slate-900 p-3"><div class="text-[10px] text-slate-400">買進持有報酬</div><div id="tej-backtest-buyhold" class="text-lg font-black text-amber-300">—</div></div>
          </div>
          <div class="rounded-xl bg-slate-950 border border-slate-800 p-3"><div style="height:300px"><canvas id="tej-backtest-chart"></canvas></div></div>
          <div class="overflow-x-auto"><table class="min-w-full text-left"><thead><tr class="text-[10px] text-cyan-300"><th class="px-2 py-2">進場日期</th><th class="px-2 py-2">進場價</th><th class="px-2 py-2">出場日期</th><th class="px-2 py-2">出場價</th><th class="px-2 py-2">報酬</th></tr></thead><tbody id="tej-backtest-trades-body"></tbody></table></div>
          <p class="text-[10px] text-amber-300">全倉做多、收盤價均線交叉；未計手續費、交易稅、滑價、股利及借券成本。未平倉部位以最後收盤價估值。</p>
        </div>
      </section>
    </div>`;

  function injectUi() {
    const strategy = $("page-strategy");
    const strategyTab = $("nav-tab-strategy");
    if (!strategy || !strategyTab) return false;

    if (!$("nav-tab-tej")) {
      const button = document.createElement("button");
      button.id = "nav-tab-tej";
      button.type = "button";
      button.className = "nav-tab-btn px-3.5 py-2 rounded-xl text-xs sm:text-sm font-bold text-slate-300 hover:bg-slate-800/80 border border-slate-800 transition whitespace-nowrap flex items-center gap-2";
      button.innerHTML = '<i class="fa-solid fa-database text-cyan-400"></i><span>5. TEJ 專業研究</span>';
      button.addEventListener("click", () => window.switchPage("tej"));
      strategyTab.after(button);
    }

    if (!$("page-tej")) {
      const page = document.createElement("div");
      page.id = "page-tej";
      page.className = "hidden space-y-5";
      page.innerHTML = PAGE_HTML;
      strategy.after(page);
    }

    wrapSwitchPage();
    bindEvents();
    wrapAiContext();
    wrapSignOut();
    const aiButton = $("btn-stock-ai-diag");
    if (aiButton && !$("btn-open-tej-research")) {
      const button = document.createElement("button");
      button.id = "btn-open-tej-research";
      button.type = "button";
      button.className = "px-3 py-1 rounded-xl bg-emerald-700 hover:bg-emerald-600 text-white text-xs font-bold transition flex items-center gap-1.5 shadow";
      button.innerHTML = '<i class="fa-solid fa-database"></i><span>TEJ 財報／籌碼</span>';
      button.addEventListener("click", () => {
        syncCurrentStock(true);
        window.switchPage("tej");
        loadStockSnapshot();
      });
      aiButton.after(button);
    }
    return true;
  }

  function wrapSwitchPage() {
    if (window.switchPage?._tejWrapped) return;
    const original = window.switchPage;
    if (typeof original !== "function") return;

    const wrapped = function(name) {
      const page = $("page-tej");
      const tab = $("nav-tab-tej");
      if (name === "tej") {
        document.querySelectorAll("main > [id^='page-']").forEach(node => {
          node.classList.toggle("hidden", node.id !== "page-tej");
        });
        document.querySelectorAll(".nav-tab-btn").forEach(node => {
          const active = node.id === "nav-tab-tej";
          node.className = active
            ? "nav-tab-btn tab-active px-3.5 py-2 rounded-xl text-xs sm:text-sm font-bold border border-transparent transition whitespace-nowrap flex items-center gap-2"
            : "nav-tab-btn px-3.5 py-2 rounded-xl text-xs sm:text-sm font-bold text-slate-300 hover:bg-slate-800/80 border border-slate-800 transition whitespace-nowrap flex items-center gap-2";
        });
        if (!state.initialized) init();
        return;
      }
      if (page) page.classList.add("hidden");
      const result = original.apply(this, arguments);
      // The original navigator only knows pages 1-4. Explicitly clear TEJ's
      // active style when navigating back to any of those pages.
      if (tab) {
        tab.classList.remove("tab-active");
        tab.className = "nav-tab-btn px-3.5 py-2 rounded-xl text-xs sm:text-sm font-bold text-slate-300 hover:bg-slate-800/80 border border-slate-800 transition whitespace-nowrap flex items-center gap-2";
      }
      return result;
    };
    wrapped._tejWrapped = true;
    window.switchPage = wrapped;
  }

  function switchPanel(name) {
    document.querySelectorAll("[data-tej-panel]").forEach(panel => {
      panel.classList.toggle("hidden", panel.getAttribute("data-tej-panel") !== name);
    });
    document.querySelectorAll("[data-tej-tab]").forEach(button => {
      const active = button.getAttribute("data-tej-tab") === name;
      button.classList.toggle("bg-indigo-600", active);
      button.classList.toggle("text-white", active);
      button.classList.toggle("text-slate-300", !active);
      button.classList.toggle("bg-slate-900", !active);
    });
    if (name === "research" && state.chart) setTimeout(resizeChart, 50);
  }

  function bindEvents() {
    document.querySelectorAll("[data-tej-tab]").forEach(button => {
      button.addEventListener("click", () => switchPanel(button.getAttribute("data-tej-tab")));
    });
    $("tej-refresh-status")?.addEventListener("click", () => refreshStatus());
    $("tej-search-btn")?.addEventListener("click", () => searchTables());
    $("tej-search-input")?.addEventListener("keydown", event => { if (event.key === "Enter") searchTables(); });
    document.querySelectorAll("[data-tej-query]").forEach(button => {
      button.addEventListener("click", () => {
        $("tej-search-input").value = button.getAttribute("data-tej-query");
        searchTables();
      });
    });
    $("tej-query-btn")?.addEventListener("click", () => queryData(false));
    $("tej-next-page")?.addEventListener("click", () => queryData(true));
    $("tej-ai-table-btn")?.addEventListener("click", () => analyzeTableData());
    $("tej-load-candles")?.addEventListener("click", () => loadCandles());
    $("tej-load-stock")?.addEventListener("click", () => loadStockSnapshot());
    $("tej-sync-current-stock")?.addEventListener("click", () => syncCurrentStock(true));
    document.querySelectorAll("[data-tej-table]").forEach(button => {
      button.addEventListener("click", () => openCoreTable(button.getAttribute("data-tej-table")));
    });
    $("tej-ai-valuation-btn")?.addEventListener("click", () => runAiValuation());
    $("tej-target-pe")?.addEventListener("input", () => {
      if (state.valuation?.snapshot) renderValuation(state.valuation.snapshot);
    });
    $("tej-factor-btn")?.addEventListener("click", () => runFactorScreen());
    $("tej-backtest-btn")?.addEventListener("click", () => runBacktest());
    const detailCode = $("detail-code");
    if (detailCode && window.MutationObserver && !state.stockObserver) {
      state.stockObserver = new MutationObserver(() => {
        const code = getCurrentStockCode();
        if (!code) return;
        $("tej-stock-code").value = code;
        $("tej-backtest-code").value = code;
        setText("tej-candle-code", code);
        if (state.snapshot && state.snapshot.code !== code) {
          state.snapshot = null;
          $("tej-stock-snapshot").textContent = "目前 TWSE 個股已切換，請重新載入 TEJ 資料。";
          message("tej-stock-status", `目前已切換至 ${code}；請重新載入，避免把上一檔股票的資料用在這檔股票上。`);
        }
      });
      state.stockObserver.observe(detailCode, {childList: true, characterData: true, subtree: true});
    }
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && state.lockedTime) {
        state.lockedTime = null;
        if (state.chart) state.chart.clearCrosshairPosition();
        setText("tej-candle-pin", "已解除固定定位");
      }
    });
  }

  async function init() {
    if (state.initialized) {
      if (isGoogleLoggedIn() && !state.status) refreshStatus();
      return;
    }
    state.initialized = true;
    if (isGoogleLoggedIn()) refreshStatus();
    else {
      $("tej-access-warning")?.classList.remove("hidden");
      message("tej-access-warning", "請先使用網站右上角的 Google 登入；登入後會自動檢查 TEJ 使用授權。", true);
    }
  }

  async function refreshStatus() {
    if (!guard()) return;
    setText("tej-status-pill", "正在連線…");
    message("tej-status-message", "正在驗證 Render 的 TEJ_API_KEY 與授權資料表…");
    try {
      const data = await apiGet("/api/tej/status");
      state.status = data;
      setText("tej-status-pill", data.valid ? "TEJ 已連線" : "已連線，但沒有可用資料表");
      setText("tej-table-count", data.tableCount || 0);
      const usage = data.usage || {};
      setText("tej-usage-calls", fmt(usage.dailyCallsUsed, 0) + " / " + fmt(usage.dailyCallLimit, 0));
      setText("tej-usage-rows", fmt(usage.dailyRowsUsed, 0) + " / " + fmt(usage.dailyRowLimit, 0));
      setText("tej-expiry", data.account?.endDate || "依 TEJ 帳戶方案");
      $("tej-access-warning")?.classList.add("hidden");
      renderAvailableTables(data.tables || []);
      message("tej-status-message", "TEJ API Key 驗證完成。可查詢資料表以你的 Key 實際授權為準。");
    } catch (error) {
      setText("tej-status-pill", "TEJ 尚未連線");
      message("tej-status-message", error.message, true);
      $("tej-access-warning")?.classList.remove("hidden");
      message("tej-access-warning", error.message, true);
      renderAvailableTables([]);
    }
  }

  function renderAvailableTables(tables) {
    const box = $("tej-available-tables");
    if (!box) return;
    box.replaceChildren();
    if (!tables.length) {
      const empty = document.createElement("span");
      empty.className = "text-xs text-slate-500";
      empty.textContent = "尚未取得可用資料表";
      box.append(empty);
      return;
    }
    tables.slice(0, 80).forEach(item => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "px-2.5 py-1 rounded-lg border border-slate-700 bg-slate-900 hover:border-cyan-400 text-cyan-200 text-[11px] font-mono";
      button.textContent = item.tableId;
      button.addEventListener("click", () => {
        $("tej-query-table").value = item.tableId;
        selectTable(item.tableId);
        switchPanel("explorer");
      });
      box.append(button);
    });
    if (tables.length > 80) {
      const more = document.createElement("span");
      more.className = "text-[11px] text-slate-500";
      more.textContent = "另有 " + (tables.length - 80) + " 張";
      box.append(more);
    }
    const authorized = new Set(tables.map(item => item.tableId));
    document.querySelectorAll("[data-tej-table]").forEach(button => {
      const ok = authorized.has(button.getAttribute("data-tej-table"));
      button.disabled = !ok;
      button.classList.toggle("opacity-40", !ok);
      button.classList.toggle("cursor-not-allowed", !ok);
      button.title = ok ? "目前 API Key 已授權" : "目前 API Key 未授權此資料表";
    });
  }

  async function searchTables() {
    if (!guard()) return;
    const keyword = String($("tej-search-input")?.value || "").trim();
    if (!keyword) {
      message("tej-search-message", "請輸入搜尋關鍵字。", true);
      return;
    }
    message("tej-search-message", "正在搜尋 TEJ 資料表…");
    try {
      const data = await apiGet("/api/tej/search?q=" + encodeURIComponent(keyword));
      renderSearchResults(data.results || []);
      message("tej-search-message", "搜尋完成：" + (data.results || []).length + " 張資料表。");
    } catch (error) {
      message("tej-search-message", error.message, true);
    }
  }

  function renderSearchResults(results) {
    const box = $("tej-search-results");
    if (!box) return;
    box.replaceChildren();
    if (!results.length) {
      const empty = document.createElement("p");
      empty.className = "text-xs text-slate-400 py-3";
      empty.textContent = "沒有找到符合條件的資料表，或目前 API Key 未開通該類資料。";
      box.append(empty);
      return;
    }
    results.forEach(item => {
      const card = document.createElement("div");
      card.className = "rounded-xl border border-slate-700 bg-slate-900/70 p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2";
      const info = document.createElement("div");
      info.className = "min-w-0";
      const title = document.createElement("div");
      title.className = "font-bold text-white text-sm";
      title.textContent = item.tableId + "  " + (item.tableName || "");
      const desc = document.createElement("p");
      desc.className = "text-[11px] text-slate-400 mt-1";
      desc.textContent = item.tableDesc || "TEJ 資料表";
      info.append(title, desc);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "shrink-0 px-3 py-1.5 rounded-lg text-xs font-bold " +
        (item.authorized ? "bg-indigo-600 hover:bg-indigo-500 text-white" : "bg-slate-800 text-slate-500 cursor-not-allowed");
      button.textContent = item.authorized ? "查看欄位與查詢" : "目前未授權";
      button.disabled = !item.authorized;
      if (item.authorized) button.addEventListener("click", () => {
        $("tej-query-table").value = item.tableId;
        selectTable(item.tableId);
      });
      card.append(info, button);
      box.append(card);
    });
  }

  async function selectTable(tableId) {
    if (!guard()) return;
    state.table = tableId;
    state.cursor = "";
    setText("tej-selected-table", tableId);
    $("tej-query-table").value = tableId;
    if (tableId === "TRAIL/TAIACC") {
      $("tej-query-code").value = "";
      $("tej-query-start").value = "";
      $("tej-query-end").value = "";
    } else {
      const code = getCurrentStockCode();
      if (code) $("tej-query-code").value = code;
    }
    message("tej-metadata-message", "正在讀取資料表欄位…");
    try {
      const data = await apiGet("/api/tej/metadata?table=" + encodeURIComponent(tableId));
      state.metadata = data.metadata || {};
      setText("tej-selected-table-name", state.metadata.name || tableId);
      setText("tej-selected-table-desc", state.metadata.description || "TEJ 資料表欄位資訊");
      renderMetadataColumns(state.metadata.columns || []);
      message("tej-metadata-message", "欄位讀取完成。查詢時會檢查資料表實際存在的欄位。");
    } catch (error) {
      message("tej-metadata-message", error.message, true);
    }
  }

  function renderMetadataColumns(columns) {
    const body = $("tej-metadata-columns");
    if (!body) return;
    body.replaceChildren();
    columns.slice(0, 100).forEach(column => {
      const tr = document.createElement("tr");
      ["name", "cname", "type", "unit", "description"].forEach(key => {
        const td = document.createElement("td");
        td.className = "px-2 py-2 border-b border-slate-800 text-[11px] text-slate-300 align-top";
        td.textContent = column[key] == null ? "" : String(column[key]);
        tr.append(td);
      });
      body.append(tr);
    });
  }

  function buildQueryParams(cursor) {
    const table = String($("tej-query-table")?.value || state.table || "").trim();
    if (!table) throw new Error("請先選擇已授權的 TEJ 資料表。");
    const params = new URLSearchParams();
    params.set("table", table);
    params.set("limit", String(Math.max(1, Math.min(10000, Number($("tej-query-limit")?.value) || 300))));
    const code = String($("tej-query-code")?.value || "").trim();
    const start = String($("tej-query-start")?.value || "").trim();
    const end = String($("tej-query-end")?.value || "").trim();
    if (code) params.set("code", code);
    if (start) params.set("start", start);
    if (end) params.set("end", end);
    if (cursor) params.set("cursor", cursor);
    return params;
  }

  async function queryData(nextPage) {
    if (!guard()) return;
    let params;
    try {
      params = nextPage && state.query ? new URLSearchParams(state.query) : buildQueryParams("");
    } catch (error) {
      message("tej-query-message", error.message, true);
      return;
    }
    if (nextPage && state.cursor) params.set("cursor", state.cursor);
    else if (!nextPage) state.query = params.toString();

    message("tej-query-message", "正在向 TEJ 查詢資料…");
    try {
      const data = await apiGet("/api/tej/data?" + params.toString());
      state.cursor = data.nextCursorId || "";
      state.lastRows = data;
      setText("tej-data-count", data.count || 0);
      renderDataRows(data);
      $("tej-next-page").disabled = !state.cursor;
      $("tej-ai-table-btn").disabled = !(data.rows || []).length;
      message("tej-query-message", "查詢完成：" + (data.count || 0) + " 筆；資料來源 TEJ API。");
    } catch (error) {
      message("tej-query-message", error.message, true);
    }
  }

  function renderDataRows(data) {
    const box = $("tej-data-preview");
    if (!box) return;
    box.replaceChildren();
    const rows = data.rows || [];
    const columns = data.columns || [];
    let names = columns.map(item => typeof item === "string" ? item : item.name).filter(Boolean);
    if (!names.length && rows.length) names = Object.keys(rows[0]);
    if (!rows.length) {
      const empty = document.createElement("p");
      empty.className = "text-xs text-slate-400 py-3";
      empty.textContent = "查詢成功，但這組條件沒有回傳資料。";
      box.append(empty);
      return;
    }
    const wrap = document.createElement("div");
    wrap.className = "overflow-x-auto";
    const table = document.createElement("table");
    table.className = "min-w-full text-left text-[11px]";
    const thead = document.createElement("thead");
    const head = document.createElement("tr");
    names.slice(0, 16).forEach(name => {
      const th = document.createElement("th");
      th.className = "px-2 py-2 text-cyan-300 border-b border-slate-700 whitespace-nowrap";
      const meta = columns.find(item => typeof item === "object" && item.name === name);
      th.textContent = meta?.cname ? `${meta.cname} (${name})` : name;
      head.append(th);
    });
    thead.append(head);
    const tbody = document.createElement("tbody");
    rows.slice(0, 100).forEach(row => {
      const tr = document.createElement("tr");
      names.slice(0, 16).forEach(name => {
        const td = document.createElement("td");
        td.className = "px-2 py-2 text-slate-300 border-b border-slate-800 whitespace-nowrap";
        td.textContent = row[name] == null ? "—" : String(row[name]);
        tr.append(td);
      });
      tbody.append(tr);
    });
    table.append(thead, tbody);
    wrap.append(table);
    box.append(wrap);
  }

  async function analyzeTableData() {
    if (!guard() || !state.lastRows?.rows?.length) return;
    const sourceColumns = (state.lastRows.columns || []).slice(0, 12);
    const columns = sourceColumns.map(item => typeof item === "string"
      ? {name: item, cname: item}
      : {name: item.name, cname: item.cname || item.name, unit: item.unit || "-"});
    const names = columns.map(item => item.name).filter(Boolean);
    const rows = (state.lastRows.rows || []).slice(0, 8).map(row =>
      Object.fromEntries(names.map(name => [name, row[name]])));
    const sample = {
      table: state.lastRows.table,
      tableName: state.lastRows.tableName,
      columns,
      filters: state.lastRows.filters,
      rows
    };
    const resultBox = $("tej-ai-table-result");
    resultBox.textContent = "Gemini 正在分析這批 TEJ 資料…";
    const system = "你是台灣股票資料研究助理。只根據提供的 TEJ 表格與數值分析，不可捏造欄位、數字或結論。先說明資料表與資料範圍，再列出可觀察訊號、風險、缺少資料。若欄位不清楚，請明確說明。請用繁體中文回傳 JSON：{\"summary\":\"摘要\",\"signals\":[\"訊號\"],\"risks\":[\"風險\"],\"dataGaps\":[\"資料限制\"]}";
    try {
      const result = await apiAi("請分析以下 TEJ 資料：" + JSON.stringify(sample), system);
      resultBox.replaceChildren();
      [result.summary, ...(result.signals || []).map(x => "觀察：" + x),
       ...(result.risks || []).map(x => "風險：" + x),
       ...(result.dataGaps || []).map(x => "限制：" + x)].filter(Boolean).forEach(value => {
        const p = document.createElement("p");
        p.className = "text-slate-200 leading-relaxed";
        p.textContent = value;
        resultBox.append(p);
      });
    } catch (error) {
      resultBox.textContent = "AI 分析失敗：" + error.message;
    }
  }

  function getCurrentStockCode() {
    const value = String($("detail-code")?.textContent || "").trim();
    return /^\d{4,6}$/.test(value) ? value : "";
  }

  function syncCurrentStock(showMessage) {
    const code = getCurrentStockCode();
    if (!code) {
      if (showMessage) message("tej-stock-status", "目前 TWSE 個股代號尚未讀取，請手動輸入股票代號。", true);
      return "";
    }
    $("tej-stock-code").value = code;
    $("tej-backtest-code").value = code;
    setText("tej-candle-code", code);
    if (showMessage) message("tej-stock-status", `已帶入 TWSE 目前選取個股 ${code}。按「載入財報／籌碼」讀取 TEJ。`);
    return code;
  }

  function renderStockSnapshot(snapshot) {
    const box = $("tej-stock-snapshot");
    if (!box) return;
    box.replaceChildren();
    const labels = {
      prices: "歷史股價／估值",
      foreign: "外資持股",
      institutional: "三大法人",
      margin: "融資融券／借券",
      revenue: "月營收",
      financial_values: "財報會計科目",
      account_dictionary: "會計科目字典"
    };
    const order = ["prices", "revenue", "financial_values", "foreign", "institutional", "margin", "account_dictionary"];
    const statusPill = (dataset) => {
      if (dataset.status === "ok") return `已取得 ${Number(dataset.count || dataset.rows?.length || 0).toLocaleString("zh-TW")} 筆`;
      if (dataset.status === "not_authorized") return "未授權";
      return "讀取失敗";
    };
    const summary = document.createElement("div");
    summary.className = "grid grid-cols-2 sm:grid-cols-4 gap-2";
    const summaryItems = [
      ["資料代號", snapshot.code],
      ["最新資料日", snapshot.asOf || "—"],
      ["資料庫", snapshot.database || "TRAIL"],
      ["更新時間", snapshot.updatedAt || "—"]
    ];
    summaryItems.forEach(([label, value]) => {
      const card = document.createElement("div");
      card.className = "rounded-lg bg-slate-900/80 border border-slate-800 p-2.5";
      const caption = document.createElement("div");
      caption.className = "text-[10px] text-slate-500";
      caption.textContent = label;
      const content = document.createElement("div");
      content.className = "text-xs font-bold text-slate-200 mt-1 break-all";
      content.textContent = String(value);
      card.append(caption, content);
      summary.append(card);
    });
    box.append(summary);

    const datasets = snapshot.datasets || {};
    order.forEach(key => {
      const dataset = datasets[key];
      if (!dataset) return;
      const card = document.createElement("details");
      card.className = "rounded-xl border border-slate-800 bg-slate-900/60 p-3";
      card.open = ["prices", "revenue", "financial_values"].includes(key);
      const summaryNode = document.createElement("summary");
      summaryNode.className = "cursor-pointer flex flex-wrap items-center justify-between gap-2 text-xs font-bold text-white";
      const title = document.createElement("span");
      title.textContent = `${labels[key] || dataset.label || key}｜${dataset.table || ""}`;
      const status = document.createElement("span");
      status.className = dataset.status === "ok" ? "text-emerald-300" : "text-amber-300";
      status.textContent = statusPill(dataset);
      summaryNode.append(title, status);
      card.append(summaryNode);
      if (dataset.error) {
        const error = document.createElement("p");
        error.className = "text-[11px] text-amber-300 mt-2";
        error.textContent = dataset.error;
        card.append(error);
      }
      const rows = dataset.rows || [];
      if (rows.length) {
        let columns = (dataset.columns || []).map(item => typeof item === "string" ? {name: item} : item).filter(item => item?.name);
        if (key === "financial_values") {
          columns = [
            {name: "mdate", cname: "財報年月"},
            {name: "accountName", cname: "會計科目"},
            {name: "acc_value", cname: "數值"},
            {name: "accountUnit", cname: "單位"}
          ];
        }
        if (!columns.length) columns = Object.keys(rows[0]).slice(0, 6).map(name => ({name}));
        const wrap = document.createElement("div");
        wrap.className = "overflow-x-auto mt-2";
        const table = document.createElement("table");
        table.className = "min-w-full text-left text-[10px]";
        const thead = document.createElement("thead");
        const head = document.createElement("tr");
        columns.slice(0, 8).forEach(column => {
          const th = document.createElement("th");
          th.className = "px-2 py-2 text-cyan-300 border-b border-slate-700 whitespace-nowrap";
          th.textContent = column.cname ? `${column.cname} (${column.name})` : column.name;
          head.append(th);
        });
        thead.append(head);
        const tbody = document.createElement("tbody");
        const defaultLimit = key === "financial_values" ? 60 : 30;
        const showAll = state.expandedDatasets.has(key);
        const visibleRows = showAll ? rows : rows.slice(0, defaultLimit);
        visibleRows.forEach(row => {
          const tr = document.createElement("tr");
          columns.slice(0, 8).forEach(column => {
            const td = document.createElement("td");
            td.className = "px-2 py-2 border-b border-slate-800 text-slate-200 whitespace-nowrap";
            const value = row[column.name];
            td.textContent = value == null || value === "" ? "—" : String(value).slice(0, 80);
            tr.append(td);
          });
          tbody.append(tr);
        });
        table.append(thead, tbody);
        wrap.append(table);
        card.append(wrap);
        if (rows.length > defaultLimit) {
          const controls = document.createElement("div");
          controls.className = "flex flex-wrap items-center justify-between gap-2 mt-2";
          const note = document.createElement("p");
          note.className = "text-[10px] text-slate-500";
          note.textContent = showAll ? `目前顯示 ${visibleRows.length} / ${rows.length} 筆。` : `目前顯示最新 ${visibleRows.length} 筆；此表已取得 ${rows.length} 筆。`;
          const more = document.createElement("button");
          more.type = "button";
          more.className = "px-3 py-1.5 rounded-lg bg-slate-800 border border-slate-700 text-cyan-200 text-[11px]";
          more.textContent = showAll ? "收合資料" : `顯示全部 ${rows.length} 筆`;
          more.addEventListener("click", () => {
            if (showAll) state.expandedDatasets.delete(key); else state.expandedDatasets.add(key);
            renderStockSnapshot(state.snapshot);
          });
          controls.append(note, more);
          card.append(controls);
        }
      }
      box.append(card);
    });
  }

  async function loadStockSnapshot() {
    if (!guard()) return;
    const code = String($("tej-stock-code")?.value || getCurrentStockCode()).trim();
    const years = $("tej-years")?.value || "5";
    if (!/^\d{4,6}$/.test(code)) {
      message("tej-stock-status", "請輸入 4～6 碼股票代號。", true);
      return;
    }
    const requestSeq = ++state.snapshotRequestSeq;
    message("tej-stock-status", `正在讀取 ${code} 的 TEJ 七張核心資料表…`);
    const button = $("tej-load-stock");
    if (button) { button.disabled = true; button.textContent = "資料同步中…"; }
    try {
      const data = await apiGet(`/api/tej/stock?code=${encodeURIComponent(code)}&years=${encodeURIComponent(years)}`);
      if (requestSeq !== state.snapshotRequestSeq || code !== String($("tej-stock-code")?.value || "").trim()) return;
      state.snapshot = data;
      state.expandedDatasets.clear();
      state.snapshotCode = code;
      renderStockSnapshot(data);
      const datasets = data.datasets || {};
      const ok = Object.values(datasets).filter(item => item.status === "ok").length;
      const missing = Object.values(datasets).length - ok;
      message("tej-stock-status", `完成 ${code} TEJ 同步：${ok}/7 張資料表可讀取；${missing} 張未授權或讀取失敗。最新資料日：${data.asOf || "—"}。已取得資料會提供給 Gemini 個股分析。`);
    } catch (error) {
      if (requestSeq !== state.snapshotRequestSeq) return;
      state.snapshot = null;
      $("tej-stock-snapshot").textContent = "";
      message("tej-stock-status", "TEJ 個股資料載入失敗：" + error.message, true);
    } finally {
      if (requestSeq === state.snapshotRequestSeq && button) { button.disabled = false; button.textContent = "載入財報／籌碼"; }
    }
  }

  function openCoreTable(tableId) {
    if (!guard()) return;
    const allowed = new Set((state.status?.tables || []).map(item => item.tableId));
    if (!allowed.has(tableId)) {
      message("tej-metadata-message", `目前 TEJ API Key 未授權 ${tableId}。`, true);
      return;
    }
    $("tej-query-table").value = tableId;
    if (tableId !== "TRAIL/TAIACC") {
      const code = getCurrentStockCode() || String($("tej-stock-code")?.value || "").trim();
      if (code) $("tej-query-code").value = code;
    }
    selectTable(tableId);
    switchPanel("explorer");
  }

  function wrapSignOut() {
    const original = window.signOutGoogleUser;
    if (typeof original !== "function" || original._tejWrapped) return;
    const wrapped = function () {
      state.snapshot = null;
      state.status = null;
      state.lastRows = null;
      state.cursor = "";
      if (state.chart) { state.chart.remove(); state.chart = null; }
      if (state.backtestChart) { state.backtestChart.destroy(); state.backtestChart = null; }
      if ($("tej-stock-snapshot")) $("tej-stock-snapshot").textContent = "管理員已登出；TEJ 個股資料已清除。";
      if ($("tej-data-preview")) $("tej-data-preview").textContent = "";
      if ($("tej-ai-table-result")) $("tej-ai-table-result").textContent = "";
      setText("tej-status-pill", "尚未檢查");
      setText("tej-table-count", "—");
      setText("tej-usage-calls", "—");
      setText("tej-usage-rows", "—");
      setText("tej-expiry", "—");
      return original.apply(this, arguments);
    };
    wrapped._tejWrapped = true;
    window.signOutGoogleUser = wrapped;
  }

  function wrapAiContext() {
    const original = window.buildAiMarketContext;
    if (typeof original !== "function" || original._tejWrapped) return;
    const wrapped = function () {
      const currentCode = getCurrentStockCode();
      const base = typeof window.getRealMarketAiContext === "function"
        ? window.getRealMarketAiContext(currentCode)
        : original.apply(this, arguments);
      const rows = Array.isArray(base) ? base.map(item => ({...item})) : [];
      const snapshot = state.snapshot;
      if (!snapshot?.aiContext || !snapshot.code || snapshot.code !== currentCode) return rows;
      let item = rows.find(row => String(row.code) === snapshot.code);
      if (!item) {
        item = {code: snapshot.code, name: $("detail-name")?.textContent?.trim() || snapshot.code};
        rows.push(item);
      }
      item.tejResearch = snapshot.aiContext;
      item.tejSource = "TEJ REST API / TRAIL";
      return rows;
    };
    wrapped._tejWrapped = true;
    window.buildAiMarketContext = wrapped;
  }

  function displayCandle(candle, pinned) {
    if (!candle) return;
    setText("tej-candle-readout",
      candle.time + "  開 " + fmt(candle.open) + "  高 " + fmt(candle.high) +
      "  低 " + fmt(candle.low) + "  收 " + fmt(candle.close) +
      "  量 " + fmt(candle.volume, 0) + (pinned ? "  [已固定]" : ""));
    setText("tej-candle-pin", pinned ? "已固定此 K 棒；再點一次或按 Esc 解除" : "移動滑鼠查看；單擊固定定位");
  }

  function resizeChart() {
    const node = $("tej-chart");
    if (state.chart && node) state.chart.applyOptions({width: node.clientWidth || 800});
  }

  function drawChart(candles) {
    const node = $("tej-chart");
    if (!node || !window.LightweightCharts) throw new Error("Lightweight Charts 尚未載入。");
    if (state.chart) {
      state.chart.remove();
      state.chart = null;
      state.candleSeries = null;
    }
    const chart = LightweightCharts.createChart(node, {
      width: node.clientWidth || 800,
      height: 410,
      layout: {background: {color: "#0b1220"}, textColor: "#94a3b8"},
      grid: {vertLines: {color: "#1e293b"}, horzLines: {color: "#1e293b"}},
      rightPriceScale: {borderColor: "#334155"},
      timeScale: {borderColor: "#334155", timeVisible: false, secondsVisible: false},
      crosshair: {mode: LightweightCharts.CrosshairMode.Magnet}
    });
    const series = chart.addSeries(LightweightCharts.CandlestickSeries, {
      upColor: "#ef4444", downColor: "#10b981",
      wickUpColor: "#ef4444", wickDownColor: "#10b981",
      borderVisible: false, priceLineVisible: true
    });
    series.setData(candles);
    chart.timeScale().fitContent();
    state.chart = chart;
    state.candleSeries = series;
    state.candles = candles;
    state.lockedTime = null;
    const byTime = new Map(candles.map(item => [String(item.time), item]));

    chart.subscribeCrosshairMove(param => {
      if (state.lockedTime || !param?.time) return;
      const key = typeof param.time === "string" ? param.time : "";
      const candle = byTime.get(key);
      if (candle) displayCandle(candle, false);
    });
    chart.subscribeClick(param => {
      if (!param?.time) return;
      const key = typeof param.time === "string" ? param.time : "";
      const candle = byTime.get(key);
      if (!candle) return;
      if (state.lockedTime === key) {
        state.lockedTime = null;
        chart.clearCrosshairPosition();
        displayCandle(candle, false);
      } else {
        state.lockedTime = key;
        chart.setCrosshairPosition(candle.close, candle.time, series);
        displayCandle(candle, true);
      }
    });
    if (!state.resizeBound) {
      window.addEventListener("resize", resizeChart);
      state.resizeBound = true;
    }
    if (candles.length) displayCandle(candles[candles.length - 1], false);
  }

  function renderValuation(snapshot) {
    const price = Number(snapshot?.price);
    const pe = Number(snapshot?.pe);
    setText("tej-value-price", price > 0 ? fmt(price) : "—");
    setText("tej-value-pe", pe > 0 ? fmt(pe) + " 倍" : "—");
    setText("tej-value-pb", snapshot?.pb != null ? fmt(snapshot.pb) + " 倍" : "—");
    setText("tej-value-yield", snapshot?.dividendYield != null ? fmt(snapshot.dividendYield) + "%" : "—");
    const targetPe = Number($("tej-target-pe")?.value || 20);
    const eps = price > 0 && pe > 0 ? price / pe : NaN;
    const fair = Number.isFinite(eps) ? eps * targetPe : NaN;
    setText("tej-value-eps", Number.isFinite(eps) ? fmt(eps) : "—");
    setText("tej-value-fair", Number.isFinite(fair) ? fmt(fair) : "—");
    setText("tej-value-gap", Number.isFinite(fair) && price > 0 ? fmt((fair / price - 1) * 100) + "%" : "—");
    state.valuation = {snapshot, eps, targetPe, fairValue: fair};
  }

  async function loadCandles() {
    if (!guard()) return;
    const code = String($("tej-stock-code")?.value || getCurrentStockCode() || "2330").trim();
    const range = $("tej-stock-range")?.value || "1Y";
    setText("tej-candle-code", code);
    if (!/^\d{4,6}$/.test(code)) {
      message("tej-candle-message", "請輸入 4～6 碼股票代號。", true);
      return;
    }
    message("tej-candle-message", "正在載入 TEJ 歷史日 K…");
    try {
      const data = await apiGet("/api/tej/candles?code=" + encodeURIComponent(code) + "&range=" + encodeURIComponent(range));
      drawChart(data.candles || []);
      setText("tej-candle-source", (data.source || "TEJ API") + "｜資料日期 " + (data.asOf || "—") + "｜非盤中即時報價");
      setText("tej-candle-count", (data.candles || []).length + " 根");
      renderValuation(data.valuation || null);
      state.lastCode = code;
      state.lastCandleData = data;
      message("tej-candle-message", "歷史 K 線載入完成。資料日期以 TEJ 回傳為準。");
    } catch (error) {
      message("tej-candle-message", error.message, true);
      setText("tej-candle-source", "無可用資料");
    }
  }

  async function runAiValuation() {
    if (!guard()) return;
    if (!state.valuation || !Number.isFinite(state.valuation.fairValue)) {
      message("tej-ai-valuation-message", "請先載入 TEJ K 線，並確認本益比有效。", true);
      return;
    }
    const snapshot = state.valuation.snapshot;
    const data = {
      code: state.lastCode,
      source: "TEJ TRAIL/TAPRCD",
      dataDate: snapshot.date,
      currentPrice: snapshot.price,
      tejPE: snapshot.pe,
      tejPB: snapshot.pb,
      dividendYield: snapshot.dividendYield,
      impliedEPS: state.valuation.eps,
      userTargetPE: state.valuation.targetPe,
      simplePEFairValue: state.valuation.fairValue
    };
    const resultBox = $("tej-ai-valuation-result");
    resultBox.textContent = "Gemini 正在根據 TEJ 已取得的數據評估…";
    message("tej-ai-valuation-message", "正在分析；不會把缺失資料補成數字。");
    const system = "你是台灣股票研究助理。只能依據輸入的 TEJ 資料討論估值，不得捏造財報、EPS、法人籌碼或即時價格。清楚標示資料日期與來源，指出以本益比反推 EPS 的限制，並說明這不是投資建議。只回傳 JSON：{\"summary\":\"繁體中文摘要\",\"bearCase\":\"保守情境\",\"baseCase\":\"基準情境\",\"bullCase\":\"樂觀情境\",\"keyRisks\":[\"風險\"],\"missingData\":[\"待補資料\"]}";
    try {
      const result = await apiAi("請分析以下 TEJ 資料：" + JSON.stringify(data), system);
      resultBox.replaceChildren();
      [result.summary, result.bearCase, result.baseCase, result.bullCase].filter(Boolean).forEach(value => {
        const p = document.createElement("p");
        p.className = "text-slate-200 leading-relaxed";
        p.textContent = value;
        resultBox.append(p);
      });
      const risks = document.createElement("p");
      risks.className = "text-amber-300 text-[11px]";
      risks.textContent = "風險：" + (result.keyRisks || []).join("；");
      resultBox.append(risks);
      const missing = document.createElement("p");
      missing.className = "text-slate-400 text-[11px]";
      missing.textContent = "待補資料：" + (result.missingData || []).join("；");
      resultBox.append(missing);
      message("tej-ai-valuation-message", "AI 分析完成；請檢查假設與資料日期。");
    } catch (error) {
      message("tej-ai-valuation-message", error.message, true);
    }
  }

  function mean(values) {
    return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : NaN;
  }
  function sd(values) {
    if (values.length < 2) return NaN;
    const avg = mean(values);
    return Math.sqrt(mean(values.map(value => (value - avg) ** 2)));
  }
  function factorValue(candles, factor) {
    const closes = candles.map(item => Number(item.close)).filter(value => value > 0);
    if (closes.length < 25) return null;
    const last = closes[closes.length - 1];
    if (factor === "mom20" && closes.length >= 21) return last / closes[closes.length - 21] - 1;
    if (factor === "mom60" && closes.length >= 61) return last / closes[closes.length - 61] - 1;
    if (factor === "ma20") return last / mean(closes.slice(-20)) - 1;
    if (factor === "vol20") {
      const returns = [];
      for (let i = Math.max(1, closes.length - 20); i < closes.length; i++) returns.push(closes[i] / closes[i - 1] - 1);
      return sd(returns) * Math.sqrt(252);
    }
    return null;
  }

  async function runFactorScreen() {
    if (!guard()) return;
    const raw = String($("tej-factor-codes")?.value || "").trim();
    const codes = [...new Set(raw.split(/[,\s，]+/).map(value => value.trim()).filter(value => /^\d{4,6}$/.test(value)))];
    if (!codes.length || codes.length > 10) {
      message("tej-factor-message", "請輸入 1～10 檔股票代號，以逗號分隔。", true);
      return;
    }
    const factor = $("tej-factor-type")?.value || "mom20";
    const rows = [];
    message("tej-factor-message", "開始讀取 TEJ 歷史資料；每次最多 10 檔。");
    for (let i = 0; i < codes.length; i += 2) {
      const batch = codes.slice(i, i + 2);
      const results = await Promise.all(batch.map(async code => {
        try {
          const data = await apiGet("/api/tej/candles?code=" + encodeURIComponent(code) + "&range=1Y");
          const candles = data.candles || [];
          const value = factorValue(candles, factor);
          return value == null ? {code, error: "資料不足"} :
            {code, value, price: candles[candles.length - 1].close, date: data.asOf};
        } catch (error) {
          return {code, error: error.message};
        }
      }));
      rows.push(...results);
      message("tej-factor-message", "已完成 " + Math.min(i + 2, codes.length) + " / " + codes.length + " 檔。");
    }
    rows.sort((a, b) => {
      if (a.value == null) return 1;
      if (b.value == null) return -1;
      return factor === "vol20" ? a.value - b.value : b.value - a.value;
    });
    renderFactorRows(rows, factor);
    message("tej-factor-message", "完成。此頁目前計算價格型因子，不把未取得的財報或法人資料當成因子。");
  }

  function renderFactorRows(rows, factor) {
    const body = $("tej-factor-results");
    body.replaceChildren();
    rows.forEach((row, index) => {
      const tr = document.createElement("tr");
      [index + 1, row.code, row.price == null ? "—" : fmt(row.price),
        row.value == null ? (row.error || "資料不足") : fmt(row.value * 100) + "%",
        row.date || "—"].forEach(value => {
        const td = document.createElement("td");
        td.className = "px-3 py-2 border-b border-slate-800 text-xs text-slate-200";
        td.textContent = String(value);
        tr.append(td);
      });
      body.append(tr);
    });
    setText("tej-factor-name", ({
      mom20: "20 日動能", mom60: "60 日動能", ma20: "MA20 偏離", vol20: "20 日年化波動率"
    })[factor] || factor);
  }

  function movingAverage(values, period, endIndex) {
    if (endIndex + 1 < period) return NaN;
    let sum = 0;
    for (let i = endIndex - period + 1; i <= endIndex; i++) sum += values[i];
    return sum / period;
  }

  async function runBacktest() {
    if (!guard()) return;
    const code = String($("tej-backtest-code")?.value || "2330").trim();
    const range = $("tej-backtest-range")?.value || "3Y";
    const shortPeriod = Math.max(2, Math.min(60, Number($("tej-ma-short")?.value) || 20));
    const longPeriod = Math.max(shortPeriod + 1, Math.min(250, Number($("tej-ma-long")?.value) || 60));
    const capital = Math.max(1000, Number($("tej-backtest-capital")?.value) || 100000);
    if (!/^\d{4,6}$/.test(code)) {
      message("tej-backtest-message", "請輸入有效股票代號。", true);
      return;
    }
    message("tej-backtest-message", "正在下載 TEJ 歷史日 K 並計算均線交叉策略…");
    try {
      const data = await apiGet("/api/tej/candles?code=" + encodeURIComponent(code) + "&range=" + range);
      const candles = data.candles || [];
      const closes = candles.map(item => Number(item.close));
      if (closes.length <= longPeriod + 2) throw new Error("可用 K 線筆數不足，請縮短均線或選擇較長期間。");

      let equity = capital, peak = capital, maxDrawdown = 0, inPosition = false, entryPrice = 0;
      const trades = [], curve = [];
      for (let i = 0; i < closes.length; i++) {
        if (i >= longPeriod) {
          const fastPrev = movingAverage(closes, shortPeriod, i - 1);
          const slowPrev = movingAverage(closes, longPeriod, i - 1);
          const fastNow = movingAverage(closes, shortPeriod, i);
          const slowNow = movingAverage(closes, longPeriod, i);
          if (!inPosition && fastPrev <= slowPrev && fastNow > slowNow) {
            inPosition = true;
            entryPrice = closes[i];
            trades.push({entry: candles[i].time, entryPrice, exit: "", exitPrice: null, return: null});
          } else if (inPosition && fastPrev >= slowPrev && fastNow < slowNow) {
            const tradeReturn = closes[i] / entryPrice - 1;
            equity *= 1 + tradeReturn;
            const last = trades[trades.length - 1];
            last.exit = candles[i].time;
            last.exitPrice = closes[i];
            last.return = tradeReturn;
            inPosition = false;
            entryPrice = 0;
          }
        }
        const marked = inPosition ? equity * closes[i] / entryPrice : equity;
        peak = Math.max(peak, marked);
        maxDrawdown = Math.max(maxDrawdown, peak > 0 ? (peak - marked) / peak : 0);
        curve.push({time: candles[i].time, value: marked});
      }
      const finalValue = inPosition ? equity * closes[closes.length - 1] / entryPrice : equity;
      const strategyReturn = finalValue / capital - 1;
      const buyHoldReturn = closes[closes.length - 1] / closes[0] - 1;
      const closed = trades.filter(trade => trade.return != null);
      const wins = closed.filter(trade => trade.return > 0).length;

      setText("tej-backtest-return", fmt(strategyReturn * 100) + "%");
      setText("tej-backtest-final", "NT$ " + fmt(finalValue, 0));
      setText("tej-backtest-dd", fmt(maxDrawdown * 100) + "%");
      setText("tej-backtest-trades", closed.length);
      setText("tej-backtest-winrate", closed.length ? fmt(wins / closed.length * 100, 1) + "%" : "—");
      setText("tej-backtest-buyhold", fmt(buyHoldReturn * 100) + "%");
      renderBacktestChart(curve);
      renderTrades(trades);
      message("tej-backtest-message", "回測完成，資料截至 " + (data.asOf || "—") + "。未計手續費、交易稅、滑價與股利。");
    } catch (error) {
      message("tej-backtest-message", error.message, true);
    }
  }

  function renderBacktestChart(curve) {
    const canvas = $("tej-backtest-chart");
    if (!canvas || !window.Chart) return;
    if (state.backtestChart) state.backtestChart.destroy();
    state.backtestChart = new Chart(canvas.getContext("2d"), {
      type: "line",
      data: {
        labels: curve.map(item => item.time),
        datasets: [{
          label: "策略淨值（TWD）",
          data: curve.map(item => item.value),
          borderColor: "#38bdf8",
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.12
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {legend: {labels: {color: "#cbd5e1"}}},
        scales: {
          x: {ticks: {color: "#64748b", maxTicksLimit: 8}, grid: {color: "#1e293b"}},
          y: {ticks: {color: "#64748b"}, grid: {color: "#1e293b"}}
        }
      }
    });
  }

  function renderTrades(trades) {
    const body = $("tej-backtest-trades-body");
    body.replaceChildren();
    trades.slice(-30).reverse().forEach(trade => {
      const tr = document.createElement("tr");
      [trade.entry, fmt(trade.entryPrice), trade.exit || "尚未平倉",
       trade.exitPrice == null ? "—" : fmt(trade.exitPrice),
       trade.return == null ? "—" : fmt(trade.return * 100) + "%"].forEach(value => {
        const td = document.createElement("td");
        td.className = "px-2 py-2 border-b border-slate-800 text-[11px] text-slate-300";
        td.textContent = String(value);
        tr.append(td);
      });
      body.append(tr);
    });
  }

  function start() {
    if (!injectUi()) {
      setTimeout(start, 100);
      return;
    }
    syncCurrentStock(false);
    wrapAiContext();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, {once: true});
  } else {
    start();
  }

  window.TWSEProTEJ = {
    refreshStatus,
    searchTables,
    selectTable,
    queryData,
    loadStockSnapshot,
    loadCandles,
    runFactorScreen,
    runBacktest,
    getSnapshot: () => state.snapshot
  };
})();
