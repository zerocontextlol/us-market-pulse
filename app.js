(() => {
  'use strict';

  const state = {
    report: null,
    history: [],
    activeTab: 'setups',
    selectedCategory: 'all',
    selectedNewsCategory: 'all',
    searchQuery: '',
  };

  const els = {
    marketSessionBadge: document.getElementById('marketSessionBadge'),
    marketSessionText: document.getElementById('marketSessionText'),
    engineBadge: document.getElementById('engineBadge'),
    refreshBtn: document.getElementById('refreshBtn'),
    seedBanner: document.getElementById('seedBanner'),
    alertStrip: document.getElementById('alertStrip'),
    alertStripList: document.getElementById('alertStripList'),
    updatedAtText: document.getElementById('updatedAtText'),
    etTimeText: document.getElementById('etTimeText'),
    analysisHeadline: document.getElementById('analysisHeadline'),
    sentimentPill: document.getElementById('sentimentPill'),
    sentimentLabel: document.getElementById('sentimentLabel'),
    analysisSummary: document.getElementById('analysisSummary'),
    keyDriversList: document.getElementById('keyDriversList'),
    sectorHighlightsList: document.getElementById('sectorHighlightsList'),
    riskWatchText: document.getElementById('riskWatchText'),
    kpiGrid: document.getElementById('kpiGrid'),
    setupsGrid: document.getElementById('setupsGrid'),
    categoryFilterBar: document.getElementById('categoryFilterBar'),
    tickerSearch: document.getElementById('tickerSearch'),
    quotesGrid: document.getElementById('quotesGrid'),
    newsFilterBar: document.getElementById('newsFilterBar'),
    newsList: document.getElementById('newsList'),
    historyList: document.getElementById('historyList'),
  };

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtPct(num) {
    const n = Number(num);
    if (!Number.isFinite(n)) return '0.00%';
    return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
  }

  function pctClass(num) {
    const n = Number(num);
    if (n > 0) return 'pos';
    if (n < 0) return 'neg';
    return 'flat';
  }

  async function loadData() {
    els.refreshBtn.textContent = '載入中...';
    const bust = `?t=${Date.now()}`;
    try {
      const [latestResp, histResp] = await Promise.all([
        fetch(`data/latest.json${bust}`, { cache: 'no-store' }),
        fetch(`data/history.json${bust}`, { cache: 'no-store' }).catch(() => null),
      ]);
      if (!latestResp.ok) throw new Error(`HTTP ${latestResp.status}`);
      state.report = await latestResp.json();
      state.history = histResp && histResp.ok ? await histResp.json() : [];
      renderAll();
    } catch (err) {
      els.analysisHeadline.textContent = '暫時未能載入市場數據';
      els.analysisSummary.textContent = `錯誤：${err.message}。請確認 data/latest.json 存在或稍後重試。`;
    } finally {
      els.refreshBtn.textContent = '重新整理';
    }
  }

  function renderHeaderAndSummary() {
    const r = state.report;
    const session = r.marketSession || { status: 'closed', label: '休市', etTime: '—' };
    els.marketSessionBadge.className = `status-chip status-${session.status}`;
    els.marketSessionText.textContent = session.label;

    const analysis = r.analysis || {};
    els.engineBadge.textContent = analysis.engine === 'gemini'
      ? `AI: ${analysis.model || 'gemini'}`
      : 'Rule-based';

    els.seedBanner.classList.toggle('hidden', !r.isSeedData);

    const alerts = r.alerts || [];
    if (alerts.length) {
      els.alertStrip.classList.remove('hidden');
      els.alertStripList.innerHTML = alerts
        .map((a) => `<div>• ${esc(a.message)}</div>`)
        .join('');
    } else {
      els.alertStrip.classList.add('hidden');
    }

    els.updatedAtText.textContent = `最後更新：${r.updatedAtHkt || '—'}`;
    els.etTimeText.textContent = session.etTime || '—';
    els.analysisHeadline.textContent = analysis.headline || 'US Market Pulse';

    const sent = analysis.sentiment || 'neutral';
    els.sentimentPill.className = `sentiment-pill sentiment-${sent}`;
    els.sentimentLabel.textContent = analysis.sentimentLabel || '中性';

    els.analysisSummary.textContent = analysis.summary || '';
    els.keyDriversList.innerHTML = (analysis.keyDrivers || [])
      .map((d) => `<li>${esc(d)}</li>`)
      .join('') || '<li>暫無資料</li>';
    els.sectorHighlightsList.innerHTML = (analysis.sectorHighlights || [])
      .map((s) => `<li>${esc(s)}</li>`)
      .join('') || '<li>暫無資料</li>';
    els.riskWatchText.textContent = analysis.riskWatch || '注意倉位管理及宏觀數據波動。';
  }

  function renderKpis() {
    const macroOrder = ['SPY', 'QQQ', 'DIA', 'IWM', '^VIX', 'TLT', 'GLD'];
    const bySym = Object.fromEntries((state.report.quotes || []).map((q) => [q.symbol, q]));
    const items = macroOrder.map((s) => bySym[s]).filter(Boolean);
    els.kpiGrid.innerHTML = items.map((q) => {
      const cls = q.symbol === '^VIX'
        ? (q.changePct > 0 ? 'neg' : 'pos')
        : pctClass(q.changePct);
      const pricePrefix = q.symbol === '^VIX' ? '' : '$';
      return `
        <article class="kpi-card">
          <div class="kpi-top">
            <span class="kpi-symbol">${esc(q.symbol)}</span>
            <span class="mono ${cls}" style="font-size:0.78rem;font-weight:600;">${fmtPct(q.changePct)}</span>
          </div>
          <div class="kpi-price">${pricePrefix}${Number(q.price).toFixed(2)}</div>
          <div class="kpi-name">${esc(q.name)}</div>
        </article>
      `;
    }).join('');
  }

  function renderSetups() {
    const setups = (state.report.analysis && state.report.analysis.shortTermSetups) || [];
    if (!setups.length) {
      els.setupsGrid.innerHTML = '<div class="summary-box">暫無符合條件嘅短炒部署。</div>';
      return;
    }
    els.setupsGrid.innerHTML = setups.map((s) => `
      <article class="setup-card">
        <div class="setup-head">
          <div>
            <div class="setup-sym">${esc(s.symbol)}</div>
            <div class="setup-sub">${esc(s.name)} · ${esc(s.category)} · 信心：${esc(s.confidence || '中')}</div>
          </div>
          <span class="dir-badge dir-${esc(s.direction || 'WATCH')}">${esc(s.direction || 'WATCH')}</span>
        </div>
        <div class="levels-row">
          <div class="level-box">
            <div class="level-label">建議入手價</div>
            <div class="level-val" style="color:var(--sky);">${esc(s.entryZone)}</div>
          </div>
          <div class="level-box">
            <div class="level-label">Top Profit 止賺</div>
            <div class="level-val pos">${esc(s.topProfit)}</div>
          </div>
          <div class="level-box">
            <div class="level-label">止蝕位 Stop</div>
            <div class="level-val neg">${esc(s.stopLoss)}</div>
          </div>
        </div>
        <p class="setup-thesis">${esc(s.thesis)}</p>
        <div class="setup-foot">
          <span>盈虧比：<strong class="mono">${esc(s.riskReward || '—')}</strong> · ${esc(s.timeframe || '短線')}</span>
          <span>失效條件：${esc(s.invalidation || '—')}</span>
        </div>
      </article>
    `).join('');
  }

  function renderCategoryFilters() {
    const quotes = state.report.quotes || [];
    const cats = [];
    const seen = new Set();
    quotes.forEach((q) => {
      if (!seen.has(q.categoryId)) {
        seen.add(q.categoryId);
        cats.push({ id: q.categoryId, label: q.categoryName });
      }
    });
    const allBtn = `<button type="button" class="filter-chip ${state.selectedCategory === 'all' ? 'active' : ''}" data-cat="all">全部 (${quotes.length})</button>`;
    els.categoryFilterBar.innerHTML = allBtn + cats.map((c) => `
      <button type="button" class="filter-chip ${state.selectedCategory === c.id ? 'active' : ''}" data-cat="${esc(c.id)}">${esc(c.label)}</button>
    `).join('');

    els.categoryFilterBar.querySelectorAll('.filter-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedCategory = btn.dataset.cat;
        renderCategoryFilters();
        renderQuotes();
      });
    });
  }

  function renderQuotes() {
    const qLower = state.searchQuery.trim().toLowerCase();
    const filtered = (state.report.quotes || []).filter((q) => {
      if (state.selectedCategory !== 'all' && q.categoryId !== state.selectedCategory) return false;
      if (qLower && !`${q.symbol} ${q.name} ${q.categoryName}`.toLowerCase().includes(qLower)) return false;
      return true;
    });

    if (!filtered.length) {
      els.quotesGrid.innerHTML = '<div class="summary-box">搵唔到符合條件嘅股票或 ETF。</div>';
      return;
    }

    els.quotesGrid.innerHTML = filtered.map((q) => {
      const pricePrefix = q.symbol === '^VIX' ? '' : '$';
      return `
        <article class="quote-card">
          <div class="quote-top">
            <div>
              <div class="quote-symbol">${esc(q.symbol)}</div>
              <div class="quote-cat">${esc(q.name)} · ${esc(q.categoryName)}</div>
            </div>
            <div class="quote-price-col">
              <div class="quote-price">${pricePrefix}${Number(q.price).toFixed(2)}</div>
              <div class="mono ${pctClass(q.changePct)}" style="font-size:0.78rem;font-weight:600;">${fmtPct(q.changePct)}</div>
            </div>
          </div>
          <div class="quote-metrics mono">
            <span>5D ${fmtPct(q.change5dPct)}</span>
            <span>RSI ${q.rsi14 ?? '—'}</span>
            <span>SMA20 ${q.sma20 ?? '—'}</span>
            <span>量比 ${q.volRatio ?? '—'}x</span>
            <span class="trend-tag">${esc(q.trend || '')}</span>
          </div>
        </article>
      `;
    }).join('');
  }

  function renderNews() {
    const news = state.report.news || [];
    const cats = [...new Set(news.map((n) => n.category))];
    els.newsFilterBar.innerHTML = `<button type="button" class="filter-chip ${state.selectedNewsCategory === 'all' ? 'active' : ''}" data-ncat="all">全部</button>` +
      cats.map((c) => `<button type="button" class="filter-chip ${state.selectedNewsCategory === c ? 'active' : ''}" data-ncat="${esc(c)}">${esc(c)}</button>`).join('');

    els.newsFilterBar.querySelectorAll('.filter-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedNewsCategory = btn.dataset.ncat;
        renderNews();
      });
    });

    const filtered = news.filter((n) => state.selectedNewsCategory === 'all' || n.category === state.selectedNewsCategory);
    els.newsList.innerHTML = filtered.map((n) => {
      const sentLabel = n.sentiment === 'bullish' ? '偏多' : n.sentiment === 'bearish' ? '偏淡' : '中性';
      const sentCls = n.sentiment === 'bullish' ? 'pos' : n.sentiment === 'bearish' ? 'neg' : 'flat';
      return `
        <a class="news-card" href="${esc(n.link || '#')}" target="_blank" rel="noopener noreferrer">
          <div class="news-meta">
            ${n.urgent ? '<span class="urgent-tag">焦點</span>' : ''}
            <span class="news-tag">${esc(n.category)}</span>
            <span class="${sentCls}">${sentLabel}</span>
            <span>${esc(n.source || '')}</span>
          </div>
          <p class="news-title">${esc(n.title)}</p>
        </a>
      `;
    }).join('') || '<div class="summary-box">暫無新聞資料。</div>';
  }

  function renderHistory() {
    if (!state.history.length) {
      els.historyList.innerHTML = '<div class="summary-box">暫無歷史紀錄，GitHub Actions 執行後會自動累積。</div>';
      return;
    }
    els.historyList.innerHTML = state.history.map((h) => `
      <article class="history-card">
        <div class="history-top mono">
          <span>${esc(h.updatedAtHkt)} · ${esc(h.mode)}</span>
          <span>
            SPY <span class="${pctClass(h.spyChangePct)}">${fmtPct(h.spyChangePct)}</span> ·
            QQQ <span class="${pctClass(h.qqqChangePct)}">${fmtPct(h.qqqChangePct)}</span>
            ${h.topSetup ? ` · Top: <strong>${esc(h.topSetup)}</strong>` : ''}
          </span>
        </div>
        <h3 class="history-headline">${esc(h.headline)}</h3>
        <p class="history-summary">${esc(h.summary)}</p>
      </article>
    `).join('');
  }

  function renderAll() {
    if (!state.report) return;
    renderHeaderAndSummary();
    renderKpis();
    renderSetups();
    renderCategoryFilters();
    renderQuotes();
    renderNews();
    renderHistory();
  }

  function bindEvents() {
    document.querySelectorAll('.tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = btn.dataset.tab;
        state.activeTab = target;
        document.querySelectorAll('.tab-btn').forEach((b) => {
          const active = b.dataset.tab === target;
          b.classList.toggle('active', active);
          b.setAttribute('aria-selected', String(active));
        });
        document.querySelectorAll('.tab-panel').forEach((p) => {
          p.classList.toggle('active', p.id === `panel-${target}`);
        });
      });
    });

    els.tickerSearch.addEventListener('input', (e) => {
      state.searchQuery = e.target.value;
      renderQuotes();
    });

    els.refreshBtn.addEventListener('click', loadData);
  }

  bindEvents();
  loadData();
})();
