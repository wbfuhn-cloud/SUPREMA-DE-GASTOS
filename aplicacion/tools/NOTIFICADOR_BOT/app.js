
// Auto-initialize Lucide Icons on DOM changes (Fix v2.7.3: Infinite loop prevention)
if (typeof MutationObserver !== 'undefined' && document.body) {
    const observer = new MutationObserver((mutations) => {
        let shouldUpdate = false;
        for (let mutation of mutations) {
            for (let node of mutation.addedNodes) {
                if (node.nodeType === 1) { // Node.ELEMENT_NODE
                    if (node.hasAttribute && node.hasAttribute('data-lucide')) shouldUpdate = true;
                    else if (node.querySelector && node.querySelector('[data-lucide]')) shouldUpdate = true;
                }
            }
        }
        if (shouldUpdate && window.lucide) {
            observer.disconnect(); // Pausar para evitar loop infinito
            try {
                lucide.createIcons();
                // Limpiar el atributo de los SVG generados para que no se vuelvan a procesar
                document.querySelectorAll('svg[data-lucide]').forEach(svg => {
                    svg.removeAttribute('data-lucide');
                });
            } catch (e) { /* iconos opcionales */ }
            observer.observe(document.body, { childList: true, subtree: true });
        }
    });
    try { observer.observe(document.body, { childList: true, subtree: true }); } catch (e) { /* noop */ }
}

const API_URL = "/api";

function escapeHtml(value) {
    const node = document.createElement('div');
    node.textContent = String(value ?? '');
    return node.innerHTML;
}

// Elements
const marketStatus = document.getElementById("market-status");
const cacheStats = document.getElementById("cache-stats");

const tabBtns = document.querySelectorAll(".tab-btn[data-tab]");
const tabContents = document.querySelectorAll(".tab-content");
const btnPortfolioShortcut = document.getElementById("btn-portfolio-shortcut");

const volatilityTableBody = document.querySelector("#volatility-table tbody");
const gemsTableBody = document.querySelector("#gems-table tbody");
const riskOutput = document.getElementById("risk-output");
const detailsContent = document.getElementById("details-content");
const tslaMonitor = document.getElementById("tsla-monitor");
const tslaContent = document.getElementById("tsla-content");

// Null-safe stubs for removed general-tab elements
const filterViability = { value: 'TODAS', addEventListener: () => {} };
const searchTicker = { value: '', addEventListener: () => {} };

// State
let isScanning = false;
let topHighVolatility = [];
let dailyGems = [];
let statusInterval = null;
let allResults = [];
let lastResultsGeneratedAt = null;
let statusRequestPending = false;
let resultsRequestPending = false;
let selectedTickerData = null;

// El documento usa .page-content como scroller. Durante el movimiento se
// suspenden transiciones y sombras costosas; se restauran al quedar inactivo.
const pageScroller = document.querySelector('.page-content');
let scrollIdleTimer = null;
if (pageScroller) {
    pageScroller.addEventListener('scroll', () => {
        document.documentElement.classList.add('is-scrolling');
        if (scrollIdleTimer) clearTimeout(scrollIdleTimer);
        scrollIdleTimer = setTimeout(() => {
            document.documentElement.classList.remove('is-scrolling');
            scrollIdleTimer = null;
        }, 120);
    }, { passive: true });
}

function hasNumericValue(value) {
    return value !== null && value !== undefined && Number.isFinite(Number(value));
}

function quoteStatus(row) {
    const quote = row.Quote || row.quote;
    if (!quote || !quote.market_timestamp) {
        return { label: 'Datos sin timestamp', cssClass: 'stale', detail: 'Proveedor no identificado' };
    }
    const timestamp = new Date(quote.market_timestamp);
    const formatted = Number.isNaN(timestamp.getTime()) ? quote.market_timestamp : timestamp.toLocaleString();
    const quality = hasNumericValue(quote.quality_score) ? `${(Number(quote.quality_score) * 100).toFixed(0)}%` : 'N/D';
    return {
        label: quote.is_stale ? 'Datos vencidos' : 'Datos vigentes',
        cssClass: quote.is_stale ? 'stale' : 'fresh',
        detail: `${quote.provider || 'proveedor N/D'} · ${formatted} · calidad ${quality}`,
    };
}

function showToast(message, type = "info") {
    const region = document.getElementById("toast-region");
    if (!region) return;
    const toast = document.createElement("div");
    toast.className = `app-toast ${type}`;
    toast.setAttribute("role", type === "error" ? "alert" : "status");
    toast.textContent = message;
    region.appendChild(toast);
    setTimeout(() => toast.remove(), 4500);
}

function requestConfirmation(message) {
    const dialog = document.getElementById("app-confirm-dialog");
    const messageEl = document.getElementById("app-confirm-message");
    const accept = document.getElementById("app-confirm-accept");
    const cancel = document.getElementById("app-confirm-cancel");
    if (!dialog || !messageEl || !accept || !cancel || typeof dialog.showModal !== "function") {
        return Promise.resolve(false);
    }

    messageEl.textContent = message;
    dialog.showModal();
    cancel.focus();
    return new Promise(resolve => {
        const finish = value => {
            accept.removeEventListener("click", onAccept);
            cancel.removeEventListener("click", onCancel);
            dialog.removeEventListener("cancel", onCancel);
            if (dialog.open) dialog.close();
            resolve(value);
        };
        const onAccept = () => finish(true);
        const onCancel = event => { event.preventDefault(); finish(false); };
        accept.addEventListener("click", onAccept);
        cancel.addEventListener("click", onCancel);
        dialog.addEventListener("cancel", onCancel);
    });
}

function activateTab(tabId, button) {
    const panel = document.getElementById(tabId);
    if (!panel || !button) {
        showToast("La sección solicitada no está disponible.", "error");
        return false;
    }

    tabBtns.forEach(item => {
        const active = item === button;
        item.classList.toggle("active", active);
        item.setAttribute("aria-selected", String(active));
        item.tabIndex = active ? 0 : -1;
    });
    tabContents.forEach(content => content.classList.toggle("active", content === panel));
    return true;
}

// Initialization
document.addEventListener("DOMContentLoaded", async () => {
    // 1. Actualizar estadísticas iniciales
    updateCacheStats();

    // 2. Traer inmediatamente los resultados del servidor
    await fetchResults();

    // 3. Cargar estado de escaneo
    await checkScanStatus();
    startStatusPolling();

    // 4. El programador del servidor decide cuándo escanear para no contaminar
    // la evidencia con datos fuera de sesión.
    // Cargar portafolio desde la API (sincronizado con el bot)
    try {
        const res = await fetch(`${API_URL}/portfolio/config`);
        const data = await res.json();
        if (!res.ok || data.status === 'error') {
            throw new Error(data.message || `HTTP ${res.status}`);
        }
        renderPortfolioSnapshot(data.portfolio || {});
        if (data.sync && data.sync.backend === 'cloud' && !data.sync.synchronized) {
            showToast('Portafolio cargado desde respaldo local; la nube no está disponible.', 'warning');
        }
    } catch (e) {
        console.error("Error cargando portafolio:", e);
    }

    // 5. Cargar y analizar portafolio automáticamente al iniciar
    await Promise.all([analyzePortfolio(), loadMaturityStatus()]);
});

// Event Listeners (v2.7.1: guards null — un elemento faltante tumbaba todo el visor en blanco)
// Portfolio elements
const btnAddPortfolio = document.getElementById("btn-add-portfolio");
const portTicker = document.getElementById("port-ticker");
const portQty = document.getElementById("port-qty");
const portPrice = document.getElementById("port-price");
const portfolioTbody = document.getElementById("portfolio-tbody");

if (btnAddPortfolio) {
    btnAddPortfolio.addEventListener("click", handleAddPortfolio);
}

// Navegación accesible y carga diferida de paneles.
tabBtns.forEach(btn => {
    btn.addEventListener("click", async () => {
        const tabId = btn.dataset.tab;
        if (!activateTab(tabId, btn)) return;
        if (tabId === 'ai-tab') {
            startAdaptiveWorkerHeartbeat();
            await Promise.all([loadLearnerStats(), loadLearnerHistory(), loadTransparencyStatus(), loadAdaptiveExperimentStatus()]);
        }
    });
    btn.addEventListener("keydown", event => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const buttons = Array.from(tabBtns);
        const current = buttons.indexOf(btn);
        let next = current;
        if (event.key === 'ArrowLeft') next = (current - 1 + buttons.length) % buttons.length;
        if (event.key === 'ArrowRight') next = (current + 1) % buttons.length;
        if (event.key === 'Home') next = 0;
        if (event.key === 'End') next = buttons.length - 1;
        buttons[next].focus();
        buttons[next].click();
    });
});

if (btnPortfolioShortcut) btnPortfolioShortcut.addEventListener("click", scrollToPortfolio);

const btnRefreshAi = document.getElementById("btn-refresh-ai");
if (btnRefreshAi) {
    btnRefreshAi.addEventListener("click", () => {
        loadLearnerStats();
        loadLearnerHistory();
        loadTransparencyStatus();
        loadMaturityStatus();
    });
}

function renderValidationProgress(maturity) {
    const evidence = maturity.evidence || {};
    const number = value => Number(value || 0).toLocaleString('es-MX');
    const items = [
        ['Sesiones de mercado', evidence.market_sessions, 'sesiones'],
        ['Observaciones elegibles', evidence.eligible_signals, 'observaciones'],
        ['Señales ejecutables', evidence.executable_signals, 'señales'],
        ['Controles de simulación', {current:evidence.paper_checks?.passed, required:evidence.paper_checks?.total, approved:evidence.paper_checks?.approved}, 'controles']
    ];
    const cards = items.map(([title, item = {}, unit]) => {
        const known = Number.isFinite(item.current) && Number.isFinite(item.required) && item.required > 0;
        const percent = known ? Math.min(100, Math.max(0, item.current / item.required * 100)) : 0;
        const remaining = item.required - item.current;
        const detail = item.approved ? 'Cumplido' : !known ? 'Sin evaluación registrada'
            : remaining > 0 ? `${number(remaining)} por completar · ${unit}` : 'Revisar criterios de aprobación';
        return `<article class="validation-card ${item.approved ? 'passed' : ''}"><h3>${title}</h3><strong>${known ? `${number(item.current)} <small>/ ${number(item.required)}</small>` : 'Sin datos'}</strong>${known ? `<progress max="100" value="${percent}" aria-label="${title}"></progress>` : ''}<p>${detail}</p></article>`;
    });
    const quality = evidence.data_quality || {};
    const qualityStatus = quality.approved === true ? 'Aprobada'
        : quality.observed === 0 ? 'Sin muestra de cotizaciones'
        : quality.signal_observations === 0 ? 'Sin señales elegibles'
        : quality.approved === false ? 'Hay datos vencidos o con calidad insuficiente' : 'Sin evaluación registrada';
    const qualityDetail = Number.isFinite(quality.average)
        ? `Promedio ${(quality.average * 100).toFixed(1)}% · ${quality.passing ?? '—'} de ${quality.signal_observations ?? '—'} observaciones elegibles aptas`
        : 'Sin promedio disponible';
    cards.push(`<article class="validation-card ${quality.approved ? 'passed' : ''}"><h3>Calidad de datos</h3><strong>${qualityStatus}</strong><p>${qualityDetail}</p></article>`);
    const approved = maturity.release_decision === 'APPROVED_FOR_PRODUCTION';
    const releaseStatus = approved ? 'Aprobada' : maturity.next_step?.label || 'Sin diagnóstico de aprobación';
    cards.push(`<article class="validation-card ${approved ? 'passed' : ''}"><h3>Aprobación para producción</h3><strong>${escapeHtml(releaseStatus)}</strong><p>${escapeHtml(maturity.next_step?.detail || '')}</p></article>`);
    return cards.join('');
}

let maturityRequestPending = false;
async function loadMaturityStatus() {
    const banner = document.getElementById('maturity-banner');
    if (!banner || maturityRequestPending) return;
    maturityRequestPending = true;
    try {
        const response = await fetch(`${API_URL}/bolsa/maturity`, {signal: AbortSignal.timeout(15000)});
        const data = await response.json();
        if (!response.ok || data.status !== 'ok') throw new Error(data.message || `HTTP ${response.status}`);
        const maturity = data.maturity || {};
        const progressPanel = document.getElementById('validation-progress');
        if (progressPanel) progressPanel.innerHTML = renderValidationProgress(maturity);
        const updated = document.getElementById('validation-updated');
        if (updated) updated.textContent = `Consultado: ${new Date().toLocaleString('es-MX', {timeZone:'America/Mexico_City'})} · CDMX · actualización cada minuto`;

        const phase = maturity.current_phase || {};
        const solidity = maturity.solidity || {};
        const evidence = maturity.evidence || {};
        const sessions = evidence.market_sessions || {};
        const signals = evidence.eligible_signals || {};
        const quality = evidence.data_quality || {};
        const qualityText = quality.average === null || quality.average === undefined
            ? 'Sin muestra actual'
            : `Calidad ${(Number(quality.average) * 100).toFixed(0)}% · ${quality.passing}/${quality.observed} aptos`;

        banner.dataset.level = solidity.level || 'EXPERIMENTAL';
        banner.classList.remove('is-loading');
        const title = document.getElementById('maturity-title');
        const solid = document.getElementById('maturity-solidity');
        const technical = document.getElementById('maturity-technical');
        const evidenceEl = document.getElementById('maturity-evidence');
        const paper = document.getElementById('maturity-paper');
        const next = document.getElementById('maturity-next');
        const nextDetail = document.getElementById('maturity-next-detail');
        const notice = document.getElementById('maturity-notice');
        if (title) title.textContent = `Fase ${phase.number ?? '—'} · ${phase.name || 'Estado no disponible'}`;
        if (solid) solid.textContent = Number.isFinite(solidity.score) ? `${solidity.label || 'Sin evaluar'} · ${solidity.score}%` : 'Solidez sin datos';
        if (technical) technical.textContent = `${maturity.technical?.completed == null ? 'Sin evaluación completa' : `${maturity.technical.completed}/${maturity.technical.total ?? 12}`} · ${maturity.technical?.label || ''}`;
        if (evidenceEl) evidenceEl.textContent = qualityText;
        if (paper) paper.textContent = `${sessions.current ?? '—'}/${sessions.required ?? '—'} sesiones · ${signals.current ?? '—'}/${signals.required ?? '—'} señales`;
        if (next) next.textContent = maturity.next_step?.label || 'Siguiente requisito sin datos';
        if (nextDetail) nextDetail.textContent = maturity.next_step?.detail || '';
        if (notice) notice.textContent = `${maturity.notice || ''} Dinero real: ${solidity.real_money_enabled ? 'habilitado' : 'NO habilitado'}.`;
    } catch (error) {
        banner.dataset.level = 'EXPERIMENTAL';
        const title = document.getElementById('maturity-title');
        const next = document.getElementById('maturity-next');
        if (title) title.textContent = 'Fase no verificable';
        if (next) next.textContent = 'Restablecer el diagnóstico antes de avanzar';
        const updated = document.getElementById('validation-updated');
        if (updated && !updated.textContent.startsWith('Sin actualización')) {
            updated.textContent = `Sin actualización · ${updated.textContent}`;
        }
        console.error('Error loading maturity status', error);
    } finally {
        maturityRequestPending = false;
    }
}
setInterval(loadMaturityStatus, 60000);

const btnFeedbackBad = document.getElementById("btn-feedback-bad");
const btnFeedbackGood = document.getElementById("btn-feedback-good");

async function submitStructuredFeedback(feedback) {
    if (!selectedTickerData) return;
    const ticker = selectedTickerData.Ticker;
    const predictionId = selectedTickerData.Prediction_IDs?.['5'];
    const reason = document.getElementById('feedback-reason')?.value || 'other';
    if (!predictionId) {
        showToast("Esta observación heredada no tiene una predicción auditable.", "error");
        return;
    }
    const label = feedback === 'positive' ? 'útil' : 'no útil';
    if (!await requestConfirmation(`¿Registrar la recomendación de ${ticker} como ${label}?`)) return;
    try {
        const response = await fetch(`${API_URL}/learner/feedback`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                prediction_id: predictionId,
                feedback,
                reason,
                user_id: 'local_user',
                user_role: 'owner'
            })
        });
        const data = await response.json();
        if (!response.ok || data.status !== 'ok') throw new Error(data.message || `HTTP ${response.status}`);
        showToast(`Feedback auditable registrado para ${ticker}.`, "success");
        [btnFeedbackBad, btnFeedbackGood].forEach(button => {
            if (button) button.disabled = true;
        });
    } catch (e) {
        console.error("Error enviando feedback", e);
        showToast("No fue posible registrar el feedback.", "error");
    }
}

if (btnFeedbackBad) btnFeedbackBad.addEventListener("click", () => submitStructuredFeedback('negative'));
if (btnFeedbackGood) btnFeedbackGood.addEventListener("click", () => submitStructuredFeedback('positive'));

let adaptiveWorkerHeartbeat = null;

let lastLearnerSuccess = null;
function updateAdaptiveWorkerBanner(state, stats = {}) {
    const banner = document.getElementById('ai-worker-banner');
    if (!banner) return;
    const now = new Date();
    const set = (id, value) => { document.getElementById(id).textContent = value; };
    banner.dataset.state = state;
    if (state === 'online') {
        lastLearnerSuccess = now;
        const count = (value, label) => Number.isInteger(value) ? value + ' ' + label : label + ' sin dato';
        set('ai-worker-state', 'ESTADÍSTICAS DISPONIBLES');
        set('ai-worker-detail', 'Consulta de predicciones completada.');
        set('ai-worker-progress', [
            count(stats.total_recommendations, 'registradas'),
            count(stats.pending, 'en observación'),
            count(stats.verified, 'verificadas')
        ].join(' · '));
    } else {
        set('ai-worker-state', 'ESTADÍSTICAS SIN CONEXIÓN');
        set('ai-worker-detail', lastLearnerSuccess ? 'Conteos de la última consulta exitosa.' : 'Predicciones sin consultar.');
        if (!lastLearnerSuccess) set('ai-worker-progress', 'Sin estadísticas disponibles');
    }
    const clock = value => value.toLocaleString('es-MX', {timeZone: 'America/Mexico_City'});
    const latest = lastLearnerSuccess ? clock(lastLearnerSuccess) : 'sin contacto previo';
    set('ai-worker-time', 'Último intento · ' + clock(now) + ' · Último éxito · ' + latest + ' (CDMX)');
}

function startAdaptiveWorkerHeartbeat() {
    if (adaptiveWorkerHeartbeat) return;
    adaptiveWorkerHeartbeat = setInterval(() => {
        loadLearnerStats();
        loadAdaptiveExperimentStatus();
    }, 30000);
}

async function loadAdaptiveExperimentStatus() {
    const card = document.getElementById('adaptive-experiment-visual');
    const title = document.getElementById('experiment-visual-title');
    const detail = document.getElementById('experiment-visual-detail');
    if (!card || !title || !detail) return;
    try {
        const [experimentResponse, scanResponse] = await Promise.all([
            fetch(`${API_URL}/bolsa/adaptive-experiment`),
            fetch(`${API_URL}/scan/status`),
        ]);
        const experimentData = await experimentResponse.json();
        const scanData = await scanResponse.json();
        if (!experimentResponse.ok || experimentData.status !== 'ok') {
            throw new Error(experimentData.message || `HTTP ${experimentResponse.status}`);
        }
        const experiment = experimentData.experiment || {};
        const position = experiment.open_position;
        const automation = scanData.automation || {};
        if (position) {
            const entry = Number(position.entry_price || 0);
            const current = Number(position.current_price || entry);
            const performance = entry > 0 ? ((current / entry) - 1) * 100 : 0;
            card.dataset.state = 'active';
            title.textContent = `APRENDIENDO · ${position.ticker} · ${performance >= 0 ? '+' : ''}${performance.toFixed(2)}%`;
            detail.textContent = `Entrada simulada $${entry.toFixed(2)} · ${position.horizon_sessions} sesiones · vence ${position.due_session} · parámetros v${experiment.parameter_version} · mercado ${automation.market_open ? 'abierto' : 'cerrado'}`;
        } else {
            card.dataset.state = 'idle';
            title.textContent = 'ACTIVA · BUSCANDO CANDIDATA';
            detail.textContent = `Sin posición simulada abierta · parámetros v${experiment.parameter_version || 1} · mercado ${automation.market_open ? 'abierto' : 'cerrado'}`;
        }
    } catch (error) {
        card.dataset.state = 'offline';
        title.textContent = 'LABORATORIO SIN CONEXIÓN';
        detail.textContent = `No fue posible consultar el proceso: ${error.message}`;
    }
}

async function loadLearnerStats() {
    const accuracyEl = document.getElementById('ai-accuracy');
    const avgEl = document.getElementById('ai-avg-change');
    const verifiedEl = document.getElementById('ai-verified');
    const adjustmentsEl = document.getElementById('ai-adjustments');
    try {
        const res = await fetch(`${API_URL}/learner/stats`);
        const data = await res.json();
        if (!res.ok || data.status !== 'ok' || !data.stats) throw new Error(data.message || `HTTP ${res.status}`);
        if (data.status === 'ok') {
            updateAdaptiveWorkerBanner('online', data.stats || {});
            const hasVerified = Number(data.stats.verified) > 0;
            accuracyEl.textContent = hasVerified && Number.isFinite(data.stats.accuracy_pct) ? `${data.stats.accuracy_pct}%` : 'N/D';

            const avg = data.stats.avg_change_1d;
            avgEl.textContent = hasVerified && Number.isFinite(avg) ? `${avg > 0 ? '+' : ''}${avg}%` : 'N/D';
            avgEl.style.color = avg > 0 ? 'var(--success-color)' : (avg < 0 ? 'var(--danger-color)' : 'white');

            verifiedEl.textContent = data.stats.verified ?? 'Sin dato';
            adjustmentsEl.textContent = data.stats.total_adjustments ?? 'Sin dato';
        }

    } catch (error) {
        updateAdaptiveWorkerBanner('offline');
        console.error('Error loading learner stats', error);
        return;
    }

    try {
        // Consultar estado de Machine Learning
        const mlRes = await fetch(`${API_URL}/ml/status`);
        const mlData = await mlRes.json();
        if (mlData.status === 'ok' && mlData.ml && mlData.ml.trained) {
            const metrics = mlData.ml.metrics;
            const mlAccEl = document.getElementById('ai-accuracy');
            if (mlAccEl && metrics.full_precision) {
                mlAccEl.title = `Modelo ML GradientBoosting: ${metrics.samples_total} muestras | AUC: ${metrics.auc_score}%`;
            }
        } else if (mlData.status === 'ok' && mlData.ml) {
            accuracyEl.title = `Modelo no aprobado para producción: ${mlData.ml.degraded_reason || 'sin validación temporal'}. Se usa únicamente el motor heurístico.`;
        }
    } catch (e) {
        console.error("Error loading ML status", e);
    }
}

async function loadTransparencyStatus() {
    const panel = document.getElementById('ai-transparency-panel');
    if (!panel) return;
    try {
        const response = await fetch(`${API_URL}/bolsa/transparency`);
        const data = await response.json();
        if (!response.ok || data.status !== 'ok') throw new Error(data.message || `HTTP ${response.status}`);
        const ai = data.adaptive_ai || {};
        const paper = data.paper_trading || {};
        const modules = ai.modules || {};
        const metrics = paper.metrics || {};
        panel.innerHTML = `
            <h3 id="ai-transparency-title">Estado operativo y evidencia</h3>
            <div class="transparency-grid">
                <div><strong>Operación</strong><span>${escapeHtml(ai.operational_state || 'N/D')}</span></div>
                <div><strong>Heurística</strong><span>${escapeHtml(modules.heuristic || 'N/D')}</span></div>
                <div><strong>ML</strong><span>${escapeHtml(modules.ml || 'N/D')}</span></div>
                <div><strong>Fourier</strong><span>${escapeHtml(modules.fourier || 'N/D')}</span></div>
                <div><strong>Último entrenamiento</strong><span>${escapeHtml(ai.last_training || 'N/D')}</span></div>
                <div><strong>Predicciones verificadas</strong><span>${escapeHtml(ai.verified_predictions ?? 'N/D')}</span></div>
                <div><strong>Paper trading</strong><span>${escapeHtml(metrics.market_sessions ?? 0)} sesiones · ${escapeHtml(metrics.eligible_signals ?? 0)} señales</span></div>
                <div><strong>Gate</strong><span>${escapeHtml(paper.approval?.decision || 'N/D')}</span></div>
            </div>
            <p><strong>Razón de degradación:</strong> ${escapeHtml(ai.degradation_reason || 'N/D')}</p>
            <p class="financial-disclaimer">Análisis educativo. No garantiza resultados ni constituye asesoría financiera.</p>`;
    } catch (error) {
        panel.innerHTML = `<h3 id="ai-transparency-title">Estado operativo y evidencia</h3><p class="signal-blocked">No disponible: ${escapeHtml(error.message)}</p>`;
    }
}

let lastHistory = null;
let historyRequest = 0;
async function loadLearnerHistory() {
    const tbody = document.getElementById('ai-history-tbody');
    if (!tbody) return;

    const requestId = ++historyRequest;
    const form = document.getElementById('ai-history-filters');
    const query = form ? new URLSearchParams(new FormData(form)).toString() : '';
    tbody.innerHTML = '<tr><td colspan="6">Cargando historial…</td></tr>';
    try {
        const res = await fetch(`${API_URL}/learner/history${query ? `?${query}` : ''}`);
        const data = await res.json();
        if (requestId !== historyRequest) return;
        if (!res.ok || data.status !== 'ok' || !Array.isArray(data.history)) throw new Error('Historial no disponible');
        if (data.history.length === 0) {
            tbody.innerHTML = '<tr class="empty-row"><td colspan="6">No hay predicciones para estos filtros.</td></tr>';
            lastHistory = {query, html: tbody.innerHTML, checkedAt: new Date()};
            return;
        }
        {
            tbody.innerHTML = '';

            data.history.forEach(row => {
                const tr = document.createElement('tr');
                const outcome = row.outcome;
                let evalBadge = "neutro", evalText = "Estado sin datos";
                if (row.status === 'PENDING') {
                    const missingPrices = {
                        MISSING_ENTRY_PRICE: 'Falta precio de entrada',
                        MISSING_EXIT_PRICE: 'Falta precio de cierre',
                        MISSING_ENTRY_AND_EXIT_PRICES: 'Faltan precios de entrada y cierre'
                    };
                    evalText = missingPrices[row.resolution_reason] ||
                        (row.evaluation_due === true ? 'Plazo cumplido · Por evaluar' : 'En observación');
                    if (row.due_session) evalText += ` · sesión ${row.due_session}`;
                } else if (row.status === 'VERIFIED') {
                    evalText = 'Verificada';
                }
                if (outcome === 'COMPRA_EXITOSA' || outcome === 'SALIDA_CORRECTA') {
                    evalBadge = "alta"; evalText = "🟢 Acertó";
                } else if (outcome === 'COMPRA_FALLIDA' || outcome === 'SALIDA_INCORRECTA') {
                    evalBadge = "evitar"; evalText = "🔴 Falló";
                } else if (row.status === 'IRRECOVERABLE') {
                    evalBadge = "evitar"; evalText = "Irrecuperable";
                } else if (outcome === 'NEUTRAL') {
                    evalText = "Neutral";
                }

                const change = Number.isFinite(row.change_pct_1d) ? `${row.change_pct_1d > 0 ? '+' : ''}${row.change_pct_1d.toFixed(2)}%` : '—';
                const changeColor = row.change_pct_1d > 0 ? 'var(--success-color)' : (row.change_pct_1d < 0 ? 'var(--danger-color)' : 'white');

                tr.innerHTML = `
                    <td>${new Date(row.scan_date).toLocaleString()} · ${row.horizon_sessions}s</td>
                    <td><strong>${row.ticker}</strong></td>
                    <td>${row.score.toFixed(1)}</td>
                    <td>${Number.isFinite(row.price_at_rec) ? '$' + row.price_at_rec.toFixed(2) : '—'}</td>
                    <td style="color:${changeColor}; font-weight:bold;">${change}</td>
                    <td><span class="badge ${evalBadge}">${escapeHtml(evalText)}</span></td>
                `;
                tbody.appendChild(tr);
            });
            const verifiedCount = data.history.filter(row => row.status === 'VERIFIED').length;
            const irrecoverableCount = data.history.filter(row => row.status === 'IRRECOVERABLE').length;
            const summary = document.createElement('tr');
            summary.innerHTML = `<td colspan="6">Registros mostrados · ${data.history.length} · Verificados · ${verifiedCount} · Irrecuperables · ${irrecoverableCount}</td>`;
            tbody.appendChild(summary);
        }
        lastHistory = {query, html: tbody.innerHTML, checkedAt: new Date()};
    } catch (e) {
        if (requestId !== historyRequest) return;
        console.error("Error loading learner history", e);
        if (lastHistory?.query === query) {
            const stamp = lastHistory.checkedAt.toLocaleString('es-MX', {timeZone: 'America/Mexico_City'});
            tbody.innerHTML = `<tr><td colspan="6">Actualización fallida · Historial guardado del ${stamp} (CDMX)</td></tr>${lastHistory.html}`;
        } else {
            tbody.innerHTML = '<tr><td colspan="6">Error al cargar historial</td></tr>';
        }
    }
}

const aiHistoryFilters = document.getElementById('ai-history-filters');
if (aiHistoryFilters) aiHistoryFilters.addEventListener('submit', event => {
    event.preventDefault();
    loadLearnerHistory();
});

filterViability.addEventListener("change", renderTables);
searchTicker.addEventListener("input", renderTables);

document.querySelectorAll(".risk-inputs input").forEach(input => {
    input.addEventListener("input", () => {
        if (selectedTickerData) calculateRisk(selectedTickerData);
    });
});

// API Calls
async function updateCacheStats() {
    try {
        const res = await fetch(`${API_URL}/cache/stats`);
        const data = await res.json();
        const dCache = data.data_cache;
        if (cacheStats) cacheStats.innerHTML = `<i data-lucide="zap"></i> Caché: ${dCache.total_tickers} stocks | ${dCache.total_size_mb.toFixed(1)} MB | Listas: ${data.ticker_cache.cached_sources}`;
    } catch (e) {
        console.error("Error fetching cache stats", e);
    }
}

async function handleAddPortfolio() {
    const ticker = portTicker.value.trim().toUpperCase();
    const qty = parseFloat(portQty.value);
    const price = parseFloat(portPrice.value);

    if (!ticker || !Number.isFinite(qty) || !Number.isFinite(price) || qty <= 0 || price <= 0) {
        showToast("Indica ticker, cantidad y precio de compra mayores que cero.", "error");
        return;
    }

    btnAddPortfolio.disabled = true;
    try {
        const response = await fetch(`${API_URL}/portfolio/update`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ticker, qty, price })
        });
        const raw = await response.text();
        let data;
        try { data = JSON.parse(raw); }
        catch { throw new Error(`El servidor devolvió una respuesta inválida (HTTP ${response.status}).`); }
        if (!response.ok || data.status !== 'ok') throw new Error(data.message || `HTTP ${response.status}`);
        portTicker.value = "";
        portPrice.value = "";
        renderPortfolioSnapshot(data.portfolio || {});
        const cloudOk = data.sync && data.sync.synchronized;
        showToast(cloudOk
            ? `${ticker} quedó guardado y sincronizado en la nube.`
            : `${ticker} quedó guardado sólo en este dispositivo.`, cloudOk ? "success" : "warning");
        // El guardado ya está confirmado; actualizar precios es independiente.
        analyzePortfolio().catch(error => console.error("Error actualizando análisis", error));
    } catch (e) {
        console.error("Error adding to portfolio", e);
        const detail = e instanceof TypeError
            ? 'No hay conexión con el servidor. En esta computadora abre http://localhost:5050/bolsa; la dirección de red anterior puede haber cambiado.'
            : (e.message || 'Error desconocido.');
        showToast(`No fue posible guardar ${ticker}. ${detail}`, "error");
    } finally {
        btnAddPortfolio.disabled = false;
    }
}

function renderPortfolioSnapshot(portfolio) {
    if (!portfolioTbody || !portfolio || Array.isArray(portfolio)) return;
    const entries = Object.entries(portfolio);
    if (entries.length === 0) return;
    portfolioTbody.innerHTML = '';
    entries.forEach(([ticker, position]) => {
        const qty = Number(position?.qty) || 0;
        const entry = Number(position?.avg_price) || 0;
        const tr = document.createElement('tr');
        tr.dataset.portfolioSnapshot = 'true';
        tr.innerHTML = `
            <td><strong style="font-size:16px;color:var(--text-primary);">${escapeHtml(ticker)}</strong></td>
            <td><strong>${qty}</strong> acc<br><small>@ $${entry.toFixed(2)} USD</small></td>
            <td colspan="3" style="color:var(--text-secondary);">Posición guardada · actualizando cotización y análisis…</td>
            <td></td>`;
        portfolioTbody.appendChild(tr);
    });
    const totalCountEl = document.getElementById('port-total-count');
    if (totalCountEl) totalCountEl.textContent = `${entries.length} activos`;
}

function renderPortfolioResearch(report) {
    const panel = document.getElementById('portfolio-research-content');
    if (!panel) return;
    if (!report) {
        panel.textContent = 'Estadísticas de cartera no disponibles.';
        return;
    }
    const mxn = new Intl.NumberFormat('es-MX', {style: 'currency', currency: 'MXN', currencyDisplay: 'code'});
    const money = n => Number.isFinite(n) ? mxn.format(n) : '—';
    const pct = n => Number.isFinite(n) ? n.toFixed(2) + '%' : '—';
    const interval = range => Array.isArray(range) ? range.map(money).join(' a ') : '—';
    const positions = Object.entries(report.positions || {}).map(([ticker, item]) => `
        <details>
            <summary>${escapeHtml(ticker)}${item.leveraged ? ' · Apalancado' : ''} · ${money(item.value_mxn)} · ${pct(item.weight_pct)}</summary>
            <p>${escapeHtml(item.status)}${item.quote_stale ? ' · Cotización vencida' : ''}</p>
            ${Number.isFinite(item.quantity) ? `<p>Cantidad · ${item.quantity} · Costo registrado por unidad · ${item.registered_unit_cost ?? '—'} ${escapeHtml(item.currency)}</p>` : ''}
            ${item.quote_date ? `<p>Fecha del precio · ${escapeHtml(item.quote_date)}</p>` : ''}
            ${item.valuation_fx_date ? `<p>Tipo de cambio aplicado · ${item.valuation_fx_rate.toFixed(4)} MXN/USD · ${escapeHtml(item.valuation_fx_date)}</p>` : ''}
            ${Object.entries(item.horizons || {}).map(([days, h]) => `
                <h4>${escapeHtml(days)} sesiones · ${h.observations} escenarios históricos</h4>
                ${h.mean_winner ? `<p><strong>Mayor resultado neto medio · ${escapeHtml(h.mean_winner)}</strong>${h.advantage_mxn >= 0.01 ? ` · ${money(h.advantage_mxn)} por encima de ${escapeHtml(h.runner_up)}` : ''}</p>
                <p>Menor pérdida media en el peor 5% · <strong>${escapeHtml(h.risk_winner)}</strong></p>` : ''}
                <div class="table-responsive"><table class="data-table"><thead><tr>
                    <th>Alternativa</th><th>Diferencia media vs. mantener</th><th>Intervalo 95% de la media</th><th>Pérdida media en el peor 5%</th><th>Cambio de pérdida vs. mantener</th>
                </tr></thead><tbody>
                    ${h.alternatives.map(a => `<tr><td>${escapeHtml(a.action)}</td><td>${money(a.mean_delta_mxn)}</td><td>${interval(a.mean_ci95_mxn)}</td><td>${money(a.tail_loss_mxn)}</td><td>${money(a.tail_loss_delta_mxn)}</td></tr>`).join('')}
                </tbody></table></div>
                <p><strong>Fourier</strong> · ${escapeHtml(h.fourier.status)} · ${h.fourier.observations} pruebas cronológicas
                    ${Number.isFinite(h.fourier.period_sessions) ? ` · ciclo ${h.fourier.period_sessions.toFixed(1)} sesiones · estabilidad ${pct(h.fourier.period_phase_stability == null ? null : h.fourier.period_phase_stability * 100)}` : ''}</p>
                <p>Mejora neta frente al modelo base · intervalo 95% · ${interval(h.fourier.net_vs_base_ci95_mxn)}</p>
            `).join('')}
        </details>`).join('');
    panel.innerHTML = `
        <p><strong>${escapeHtml(report.status)}</strong> · ${money(report.value_mxn)} en posiciones registradas</p>
        <p>${escapeHtml(report.reconciliation)}</p>
        ${report.observations ? `
            <p>${escapeHtml(report.start_date)} a ${escapeHtml(report.end_date)} · ${report.observations} rendimientos comunes</p>
            <p>Mayor peso · ${pct(report.largest_weight_pct)} · Volatilidad anualizada · ${pct(report.annual_volatility_pct)} · Caída máxima histórica con pesos actuales · ${pct(report.max_drawdown_pct)}</p>
            <p>Pérdida media en el peor 5% de los días · ${money(report.tail_loss_1d_mxn)} · Costo simulado de venta · ${report.assumed_sale_cost_bps} puntos base</p>
        ` : ''}
        ${report.correlations ? `<details><summary>Correlaciones de rendimientos diarios en MXN</summary>
            <div class="table-responsive"><table class="data-table">
                <thead><tr><th>Activo</th>${Object.keys(report.correlations).map(k => `<th>${escapeHtml(k)}</th>`).join('')}</tr></thead>
                <tbody>${Object.entries(report.correlations).map(([k, row]) => `<tr><th>${escapeHtml(k)}</th>
                    ${Object.keys(report.correlations).map(j => `<td>${Number.isFinite(row[j]) ? row[j].toFixed(2) : '—'}</td>`).join('')}</tr>`).join('')}</tbody>
            </table></div></details>` : ''}
        ${positions}`;
}

async function analyzePortfolio() {
    if (!portfolioTbody) return;
    const hasVisibleHoldings = Boolean(portfolioTbody.querySelector('tr[data-portfolio-snapshot], tr[data-portfolio-analyzed]'));
    portfolioTbody.setAttribute('aria-busy', 'true');
    if (!hasVisibleHoldings) {
        portfolioTbody.innerHTML = `<tr><td colspan="6" style="text-align:center; padding: 28px; color:var(--text-secondary);"><i class="fa-solid fa-spinner fa-spin" style="margin-right:8px; color:var(--primary-color)"></i> Analizando Cartera en tiempo real...</td></tr>`;
    }

    try {
        const res = await fetch(`${API_URL}/portfolio/analyze`);
        const data = await res.json();
        if (!res.ok) throw new Error(data.message || `HTTP ${res.status}`);

        if (data.status === 'ok') {
            renderPortfolioResearch(data.statistics);
            portfolioTbody.innerHTML = '';
            const totalCountEl = document.getElementById('port-total-count');
            const totalPlEl = document.getElementById('port-total-pl');

            if (!data.results || data.results.length === 0) {
                portfolioTbody.innerHTML = `<tr class="empty-row"><td colspan="6" style="text-align:center; padding: 32px; color:var(--text-muted);">No tienes posiciones registradas. Agrega tus tickers arriba para que el asesor las monitoree en tiempo real.</td></tr>`;
                if (totalCountEl) totalCountEl.textContent = '0 activos';
                if (totalPlEl) totalPlEl.textContent = '$0.00 USD';
                return;
            }

            if (totalCountEl) totalCountEl.textContent = `${data.results.length} activos`;

            let totalPlUsd = 0;
            let totalCostUsd = 0;
            let hasValidCost = false;

            data.results.forEach(row => {
                const tr = document.createElement('tr');
                tr.dataset.portfolioAnalyzed = 'true';
                const positionStatus = row.portfolio_status || {
                    color: 'yellow', label: 'ESPERAR / VALIDAR',
                    reason: row.error || 'No existe evidencia suficiente.',
                    summary: 'ESPERA: faltan datos para emitir una acción responsable.',
                    monitoring_note: 'Actualizaré el resumen cuando existan datos confiables.',
                    confidence: 'insuficiente'
                };
                tr.classList.add(`portfolio-row-${positionStatus.color || 'yellow'}`);
                if (row.error && !hasNumericValue(row.price)) {
                    tr.innerHTML = `
                        <td><strong style="font-size:15px; color:var(--text-primary);">${escapeHtml(row.ticker)}</strong></td>
                        <td><strong>${escapeHtml(row.qty ?? '—')}</strong> acc<br><small>@ $${hasNumericValue(row.entry_price) ? Number(row.entry_price).toFixed(2) : '—'} USD</small></td>
                        <td style="color:var(--text-secondary);">N/D</td>
                        <td><span class="portfolio-signal ${escapeHtml(positionStatus.color)}">${escapeHtml(positionStatus.label)}</span><strong class="portfolio-action-summary">${escapeHtml(positionStatus.summary || positionStatus.reason)}</strong><small class="portfolio-signal-reason">${escapeHtml(positionStatus.reason)}</small></td>
                        <td style="color:var(--text-secondary);">No calculable</td>
                        <td style="text-align:center;">
                            <button onclick="removePortfolioItem('${escapeHtml(row.ticker)}')" class="btn sm-btn danger-btn" title="Eliminar"><i class="fa-solid fa-trash-can"></i></button>
                        </td>
                    `;
                } else {
                    let badgeClass = "neutro";
                    const verdictUpper = String(row.verdict || "").toUpperCase();
                    if (verdictUpper.includes("COMPRA") || verdictUpper.includes("AUMENTA")) badgeClass = "alta";
                    else if (verdictUpper.includes("MANTEN") || verdictUpper.includes("MEDIA")) badgeClass = "moderado";
                    else if (verdictUpper.includes("VENTA") || verdictUpper.includes("EVITAR") || verdictUpper.includes("REDUCIR")) badgeClass = "evitar";

                    const plPct = Number(row.pl_pct) || 0;
                    const plVal = Number(row.pl_val) || 0;
                    const plMxn = Number(row.pl_mxn) || 0;
                    const plColor = plPct >= 0 ? "var(--success-color)" : "var(--danger-color)";
                    const plSign = plPct >= 0 ? "+" : "";

                    if (row.pl_val !== undefined && row.entry_price > 0 && row.qty > 0 && row.pnl_reliable !== false) {
                        totalPlUsd += plVal;
                        totalCostUsd += (Number(row.entry_price) * Number(row.qty));
                        hasValidCost = true;
                    }

                    const levFlag = row.is_leveraged ? ' <span class="badge evitar" style="font-size:10px; margin-left:6px; letter-spacing:0.4px;">APALANCADO</span>' : '';
                    const reasons = Array.isArray(row.reasons) ? [...row.reasons] : [];
                    if (row.error) reasons.unshift(row.error);
                    const reasonsList = reasons.join(" • ");
                    const pnlValidationLabel = row.pnl_reliable === false ? '<span class="pnl-unverified">NO VALIDADO</span>' : '';

                    tr.innerHTML = `
                        <td>
                            <div style="display:flex; align-items:center; gap:8px;">
                                <strong style="font-size:16px; letter-spacing:-0.3px; color:var(--text-primary);">${escapeHtml(row.ticker)}</strong>
                                ${levFlag}
                            </div>
                        </td>
                        <td>
                            <div style="font-weight:700; color:var(--text-primary); font-size:15px;">${row.qty} <span style="font-size:12px; color:var(--text-secondary); font-weight:500;">acc</span></div>
                            <small style="color:var(--text-muted); font-size:12px;">@ $${row.entry_price ? Number(row.entry_price).toFixed(2) : '0.00'} USD</small>
                        </td>
                        <td>
                            <div style="font-weight:800; font-size:15px; color:var(--text-primary);">$${row.price ? Number(row.price).toFixed(2) : '0.00'} <small style="font-size:11px; color:var(--text-secondary);">USD</small></div>
                            <small style="color:var(--text-secondary); font-weight:600;">$${row.price_mxn ? Number(row.price_mxn).toFixed(2) : '0.00'} MXN</small>
                        </td>
                        <td>
                            <div style="display:flex; flex-direction:column; gap:4px; max-width:320px;">
                                <span class="portfolio-signal ${escapeHtml(positionStatus.color)}">${escapeHtml(positionStatus.label)}</span>
                                <strong class="portfolio-action-summary">${escapeHtml(positionStatus.summary || positionStatus.reason)}</strong>
                                ${Object.entries(data.statistics?.positions?.[row.ticker]?.horizons || {}).filter(([, h]) => h.mean_winner).map(([days, h]) => `<p><b>${escapeHtml(days)} sesiones · ${escapeHtml(h.mean_winner)}</b> por resultado histórico medio</p>`).join('')}
                                <span class="portfolio-signal-reason">${escapeHtml(positionStatus.reason)}${positionStatus.confidence ? ` · Confianza ${escapeHtml(positionStatus.confidence)}` : ''}</span>
                                ${tradingGuide(row, row.entry_price)}
                                ${positionStatus.monitoring_note ? `<span class="portfolio-monitoring-note">${escapeHtml(positionStatus.monitoring_note)}</span>` : ''}
                                ${row.verdict ? `<span class="badge ${badgeClass} portfolio-engine-badge">Motor: ${escapeHtml(row.verdict)}</span>` : ''}
                                ${reasonsList ? `<details class="portfolio-technical-details"><summary>Ver detalle técnico</summary><span>${escapeHtml(reasonsList)}</span></details>` : ''}
                            </div>
                        </td>
                        <td style="color: ${plColor}; font-weight: 800; font-size:15px;">
                            ${plSign}${plPct.toFixed(2)}%
                            <div style="font-size:12px; font-weight:700; opacity:0.9; margin-top:3px;">
                                ${plSign}$${plVal.toFixed(2)} USD
                                ${plMxn ? ` <span style="font-weight:500; opacity:0.8;">(${plSign}$${plMxn.toFixed(2)} MXN)</span>` : ''}
                            </div>
                            ${pnlValidationLabel}
                        </td>
                        <td style="text-align:center;">
                            <button onclick="removePortfolioItem('${escapeHtml(row.ticker)}')" class="btn sm-btn danger-btn" title="Eliminar ${escapeHtml(row.ticker)} de la cartera" style="padding:8px 12px; border-radius:10px;">
                                <i class="fa-solid fa-trash-can"></i>
                            </button>
                        </td>
                    `;

                    // Click en fila para ver desglose en panel superior
                    tr.style.cursor = "pointer";
                    tr.title = "Haz clic para ver análisis en el panel superior";
                    tr.addEventListener("click", (e) => {
                        if (e.target.closest('button, details')) return;
                        inspectPortfolioTicker(row);
                    });
                }
                portfolioTbody.appendChild(tr);
            });

            if (totalPlEl) {
                if (hasValidCost && totalCostUsd > 0) {
                    const totalPlPct = (totalPlUsd / totalCostUsd) * 100;
                    const sign = totalPlUsd >= 0 ? "+" : "";
                    const color = totalPlUsd >= 0 ? "var(--success-color)" : "var(--danger-color)";
                    totalPlEl.innerHTML = `<span style="color:${color}; font-weight:800;">${sign}$${totalPlUsd.toFixed(2)} USD (${sign}${totalPlPct.toFixed(2)}%)</span>`;
                } else {
                    totalPlEl.innerHTML = `<span style="color:var(--text-primary); font-weight:700;">$${totalPlUsd.toFixed(2)} USD</span>`;
                }
            }
        } else {
            throw new Error(data.message || 'No se pudo analizar el portafolio');
        }
    } catch (e) {
        console.error("Error analyzing portfolio", e);
        if (!hasVisibleHoldings) {
            portfolioTbody.innerHTML = `<tr><td colspan="6" style="color:var(--danger-color); padding: 24px; text-align:center;">No se pudo cargar el portafolio. ${escapeHtml(e.message || 'Error de conexión')}</td></tr>`;
        } else {
            showToast(`Tus posiciones siguen guardadas; no se pudo actualizar su análisis.`, "error");
        }
    } finally {
        portfolioTbody.removeAttribute('aria-busy');
    }
}

function scrollToPortfolio() {
    const el = document.getElementById("portfolio-section");
    if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        el.classList.add("highlight-pulse");
        setTimeout(() => el.classList.remove("highlight-pulse"), 1600);
    }
}
window.scrollToPortfolio = scrollToPortfolio;

function inspectPortfolioTicker(row) {
    const existing = allResults.find(r => r.Ticker === row.ticker);
    if (existing) {
        selectTicker({...existing, Entry_Price: row.entry_price}, null);
    } else {
        selectTicker({
            Ticker: row.ticker,
            Entry_Price: row.entry_price,
            Price: row.price,
            Price_MXN: row.price_mxn,
            Viabilidad: row.verdict || 'Portafolio',
            Score: 70,
            ML_Score: 70,
            ML_Confidence: 'Cartera',
            Score_Tech: 28,
            Score_Fund: 27,
            Score_Liq: 15,
            RSI: row.rsi,
            Is_Leveraged: row.is_leveraged,
            Nota: Array.isArray(row.reasons) ? row.reasons.join(', ') : 'Posición activa en portafolio'
        }, null);
    }
    const details = document.querySelector(".ticker-details");
    if (details) {
        details.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
}
window.inspectPortfolioTicker = inspectPortfolioTicker;

async function removePortfolioItem(ticker) {
    if (!await requestConfirmation(`¿Eliminar ${ticker} del portafolio?`)) return;
    try {
        // En server.py creamos una lógica para borrar o actualizar
        const response = await fetch(`${API_URL}/portfolio/config`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                action: 'remove',
                ticker: ticker
            })
        });
        const data = await response.json();
        if (!response.ok || data.status !== 'ok') throw new Error(data.message || `HTTP ${response.status}`);
        analyzePortfolio();
        const cloudOk = data.sync && data.sync.synchronized;
        showToast(cloudOk
            ? `${ticker} se eliminó y el cambio se sincronizó en la nube.`
            : `${ticker} se eliminó sólo en este dispositivo.`, cloudOk ? "success" : "warning");
    } catch (e) {
        console.error("Error removing portfolio item", e);
        showToast(`No fue posible eliminar ${ticker}.`, "error");
    }
}

function startStatusPolling() {
    if (statusInterval) return;
    // El worker puede iniciar un ciclo en cualquier momento; la página debe
    // seguir mostrando su estado aunque el usuario nunca pulse un botón.
    statusInterval = setInterval(checkScanStatus, 5000);
}

async function checkScanStatus() {
    if (statusRequestPending) return;
    statusRequestPending = true;
    try {
        const res = await fetch(`${API_URL}/scan/status`, { signal: AbortSignal.timeout(10000) });
        if (!res.ok) throw new Error(`Estado HTTP ${res.status}`);
        const data = await res.json();

        const automation = data.automation || {};
        const autoLabel = document.getElementById('auto-scan-label');
        if (autoLabel) {
            const state = automation.worker_active && automation.scheduler_active ? 'ACTIVO' : 'SIN CONEXIÓN';
            const market = automation.market_open ? 'mercado abierto' : 'esperando apertura';
            const compute = automation.compute || {};
            const backend = compute.backend ? ` · cálculo ${String(compute.backend).toUpperCase()}` : '';
            autoLabel.classList.toggle('worker-offline', !automation.worker_active);
            autoLabel.textContent = `Escáner · ${state.toLowerCase()} · ${market}${backend}`;
            const gpu = compute.gpu?.available ? ` GPU detectada: ${compute.gpu.name}; modelo actual no compatible con CUDA.` : '';
            autoLabel.title = `${automation.schedule || 'Programador automático del servidor'}.${gpu}`;
        }

        if (!data.is_scanning && isScanning) {
            // Scan just finished
            isScanning = false;
            await fetchResults();
            updateCacheStats();
        } else if (data.is_scanning) {
            isScanning = true;
        } else if (!data.is_scanning && !isScanning && (allResults.length === 0 || (data.generated_at_utc && data.generated_at_utc !== lastResultsGeneratedAt))) {
             // Si no hay resultados cargados pero hay disponibles en el servidor, traerlos
             if (data.results_count > 0) {
                 await fetchResults();
             }
        } else if (data.generated_at_utc && data.generated_at_utc === lastResultsGeneratedAt) {
            renderScanTimestamp();
        }
    } catch (e) {
        console.error("Error checking status", e);
        renderScanTimestamp(true);
        const autoLabel = document.getElementById('auto-scan-label');
        if (autoLabel) {
            autoLabel.classList.add('worker-offline');
            autoLabel.textContent = 'IA AUTOMÁTICA · SIN CONEXIÓN · reintentando';
        }
    } finally {
        statusRequestPending = false;
    }
}

async function fetchResults() {
    if (resultsRequestPending) return;
    resultsRequestPending = true;
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 5000);
    try {
        const res = await fetch(`${API_URL}/scan/results`, { signal: controller.signal });
        if (!res.ok) throw new Error(`Resultados HTTP ${res.status}`);
        const data = await res.json();
        if (data.status !== 'ok' || !Array.isArray(data.results)) throw new Error('Escaneo sin respuesta válida');
        clearTimeout(timeoutId);

        allResults = data.results || [];
        lastResultsGeneratedAt = data.generated_at_utc || null;
        topHighVolatility = data.top_10_high_volatility || [];
        dailyGems = data.daily_gems || [];
        updateMarketContext(data.market_context);
        renderTables();
        renderScanTimestamp();
        await loadMaturityStatus();
    } catch (e) {
        clearTimeout(timeoutId);
        console.error("Error fetching results", e);
        renderScanTimestamp(true);
    } finally {
        clearTimeout(timeoutId);
        resultsRequestPending = false;
    }
}

function renderScanTimestamp(failed = false) {
    const status = document.getElementById('scan-results-timestamp');
    if (!status) return;
    const date = lastResultsGeneratedAt ? new Date(lastResultsGeneratedAt) : null;
    const stamp = date && Number.isFinite(date.getTime())
        ? date.toLocaleString('es-MX', {timeZone: 'America/Mexico_City'}) + ' (CDMX)'
        : 'fecha sin registrar';
    const result = allResults.length ? `Escaneo guardado · ${stamp}` : 'Sin resultados disponibles';
    status.textContent = failed ? `Actualización fallida · ${result}` : result;
}

// UI Rendering
function updateMarketContext(ctx) {
    if (!ctx || !ctx.regime) return;
    const regime = String(ctx.regime);
    let icon = "globe", colorClass = "neutral";
    if (regime.includes("ALCISTA")) { icon = "arrow-trend-up"; colorClass = "alcista"; }
    else if (regime.includes("BAJISTA")) { icon = "arrow-trend-down"; colorClass = "bajista"; }

    if (!marketStatus) return;
    marketStatus.innerHTML = `
        <span class="status-indicator ${colorClass}">
            <i class="fa-solid fa-${icon}"></i> ${regime} | VIX: ${ctx.vix ?? '?'} | SPY vs SMA200: ${ctx.spy_vs_sma200 ?? '?'}%
        </span>
    `;
}

function getBadgeClass(viability) {
    if (viability === undefined || viability === null) return "evitar";
    viability = String(viability);
    if (viability.includes("EXCELENTE")) return "alta";
    if (viability.includes("BUENA")) return "moderado";
    if (viability.includes("MODERADA")) return "neutro";
    return "evitar";
}

let currentViewMode = 'cards';

function switchViewMode(mode) {
    currentViewMode = mode;
    const btnCards = document.getElementById('btn-view-cards');
    const btnTable = document.getElementById('btn-view-table');
    const cardsVolContainer = document.getElementById('volatility-cards-container');
    const tableVolContainer = document.getElementById('volatility-table-container');
    const cardsGemsContainer = document.getElementById('gems-cards-container');
    const tableGemsContainer = document.getElementById('gems-table-container');

    if (btnCards) btnCards.classList.toggle('active', mode === 'cards');
    if (btnTable) btnTable.classList.toggle('active', mode === 'table');

    if (cardsVolContainer && tableVolContainer) {
        cardsVolContainer.style.display = (mode === 'cards') ? 'grid' : 'none';
        tableVolContainer.style.display = (mode === 'table') ? 'block' : 'none';
    }
    if (cardsGemsContainer && tableGemsContainer) {
        cardsGemsContainer.style.display = (mode === 'cards') ? 'grid' : 'none';
        tableGemsContainer.style.display = (mode === 'table') ? 'block' : 'none';
    }

    renderTables();
}

const POSITION_LOSS_LIMIT_PCT = 15;

function tradingGuide(row, entryPrice = null) {
    const entry = Number(entryPrice);
    const hasEntry = Number.isFinite(entry) && entry > 0;
    const reference = hasEntry ? entry : Number(row.Price ?? row.price);
    const valid = Number.isFinite(reference) && reference > 0;
    const currency = escapeHtml(row.Quote?.currency || 'USD');
    const stop = valid ? `$${(reference * (1 - POSITION_LOSS_LIMIT_PCT / 100)).toFixed(2)} ${currency}` : 'N/D';
    const date = row.Quote?.received_at || lastResultsGeneratedAt;
    const parsed = date ? new Date(date) : null;
    const timestamp = parsed && Number.isFinite(parsed.getTime())
        ? parsed.toLocaleString('es-MX', {timeZone:'America/Mexico_City'}) : 'Fecha no disponible';
    return `<div class="trading-guide">
        <strong>Tu límite por posición: −${POSITION_LOSS_LIMIT_PCT}%</strong>
        <p>${hasEntry ? 'Umbral desde tu entrada' : 'Ejemplo si compras al precio mostrado'}: <strong>${stop}</strong></p>
        <small>${hasEntry ? 'Base: precio de entrada registrado.' : 'Al comprar, recalcular: entrada real × 0.85.'} No garantiza la pérdida máxima; puede haber saltos de precio. No coloca órdenes.</small>
        <details><summary>Cuándo revisar compra o venta</summary>
            <p>Compra: revisar 30–60 min después de la apertura de Nueva York, tras completar el escaneo y confirmar la señal. No garantiza un mejor precio.</p>
            <p>Venta: si alcanza tu límite de pérdida, revisar de inmediato con tu intermediario; no esperar al siguiente escaneo. Para ganancias, seguir el objetivo definido antes de entrar.</p>
            <p>Antes de operar: confirmar precio y diferencial en tu casa de bolsa. Una orden limitada controla el precio, pero puede no ejecutarse.</p>
            <p>La página consulta cada 5 s; el análisis se programa cada 60 min. Datos consultados: ${escapeHtml(timestamp)} (CDMX). Revisa también la fecha de cotización.</p>
            <p>Modelo en validación: señales para simulación, sin recomendación validada con dinero real. El 15% corresponde a cada posición, no al capital total.</p>
        </details>
    </div>`;
}

function scannerState(row) {
    const state = row.Fusion_Horizons?.swing?.state || row.Signal_State;
    return ['COMPRAR', 'ESPERAR', 'MANTENER', 'REDUCIR', 'SALIR', 'SIN SEÑAL'].includes(state)
        ? state : 'REQUIERE NUEVO ESCANEO';
}

function formatPercent(value, decimals = 2) {
    return hasNumericValue(value) ? `${Number(value).toFixed(decimals)}%` : 'N/D';
}

function comparableHistory(row) {
    const evidence = row.Historical_Evidence;
    if (evidence?.evidence_version !== 'scoped_history_v1') {
        return { summary: 'Historial por calcular', notes: [] };
    }
    const count = evidence.sample_size ?? row.AI_Sample_Size;
    const notes = Array.isArray(evidence.notes) ? evidence.notes : [];
    if (!Number.isInteger(count) || count < 0) {
        return { summary: 'Historial por calcular', notes };
    }
    if (row.AI_Confidence_Available === true && hasNumericValue(row.AI_Confidence)) {
        return { summary: `${formatPercent(row.AI_Confidence, 1)} · n=${count}`, notes };
    }
    return { summary: count === 1 ? '1 periodo comparable' : `${count} periodos comparables`, notes };
}

function computeFallbackViability(row) {
    if (row && Number.isFinite(row.Viability_Pct)) return row.Viability_Pct;
    if (!row) return 50.0;
    // Heurística matemática determinista si Viability_Pct no vino del backend
    if (row.Is_Leveraged) return 32.5; // Drag cap por decaimiento estructural
    let base = 50.0;
    const rsi = Number(row.RSI);
    if (Number.isFinite(rsi)) {
        if (rsi < 30) base += 8.0;
        else if (rsi > 70) base -= 15.0;
        else if (rsi >= 40 && rsi <= 60) base += 2.0;
    }
    const score = Number(row.Score);
    if (Number.isFinite(score)) {
        base += (score - 50.0) * 0.25;
    }
    const signal = String(row.Signal_State || row.Decision || '').toUpperCase();
    if (signal.includes('COMPRA') || signal.includes('ENTRADA')) base += 6.0;
    else if (signal.includes('VENTA') || signal.includes('SALIDA') || signal.includes('EVITAR')) base -= 12.0;
    return Math.min(85.0, Math.max(10.0, Number(base.toFixed(1))));
}

function renderViabilityBar(row) {
    const pct = computeFallbackViability(row);
    const band = row.Viability_Band || (pct >= 60 ? '🟡 ALTA' : pct >= 45 ? '🟠 MODERADA' : pct >= 30 ? '🔴 BAJA' : '⛔ MUY BAJA');
    const colorClass = pct >= 60 ? 'alta' : (pct >= 45 ? 'moderada' : 'baja');
    const colorHex = pct >= 65 ? '#10B981' : (pct >= 45 ? '#F59E0B' : '#EF4444');
    const reco = row.Viability_Recommendation ? ` · ${escapeHtml(row.Viability_Recommendation)}` : '';

    return `
        <div class="viability-bar-container" title="Probabilidad estimada de viabilidad de compra: ${pct.toFixed(1)}%">
            <div class="viability-bar-header">
                <span><i class="fa-solid fa-chart-line"></i> Viabilidad de Compra</span>
                <span class="viability-pct-text" style="color: ${colorHex};">${pct.toFixed(1)}% <small style="font-size:10px; font-weight:600;">(${escapeHtml(band)}${reco})</small></span>
            </div>
            <div class="viability-bar-track">
                <div class="viability-bar-fill ${colorClass}" style="width: ${Math.min(100, Math.max(5, pct))}%;"></div>
            </div>
        </div>
    `;
}

function renderGBMCards(container, items, showRealizedVolatility = false) {
    if (!container) return;
    container.innerHTML = "";
    if (!items || items.length === 0) {
        container.innerHTML = `<div class="placeholder-text" style="grid-column: 1/-1; padding: 40px; text-align: center;">No hay datos para mostrar en este escaneo.</div>`;
        return;
    }

    items.forEach(row => {
        const card = document.createElement("div");
        card.className = "gbm-stock-card";
        card.onclick = (event) => { if (!event.target.closest('details')) selectTicker(row, card); };

        const badgeClass = getBadgeClass(scannerState(row));
        const vol = showRealizedVolatility
            ? `Vol. anualizada (20 días) ${formatPercent(row.Realized_Volatility_20d_Pct)}`
            : `ATR / precio ${formatPercent(row.Volatility_Percent)}`;
        const levWarning = row.Is_Leveraged ? '<span class="badge evitar" style="font-size:9px;margin-left:4px;">APALANCADO</span>' : '';
        const history = comparableHistory(row);
        const dataStatus = quoteStatus(row);

        card.innerHTML = `
            <div class="gbm-card-header">
                <div>
                    <div class="gbm-ticker">${row.Ticker}${levWarning}</div>
                    <div class="gbm-company">${row.Nombre || row.Category || 'Acción / Asset'}</div>
                </div>
                <div class="gbm-price-block">
                    <div class="gbm-price">$${row.Price.toFixed(2)}</div>
                    <div class="gbm-change">${vol}</div>
                </div>
            </div>

            <div class="gbm-card-metrics">
                <div class="gbm-metric-item">
                    <span>Señal del sistema</span>
                    <span><span class="badge ${badgeClass}">${escapeHtml(scannerState(row))}</span></span>
                </div>
                <div class="gbm-metric-item">
                    <span>Historial comparable (5 sesiones)</span>
                    <span class="ml-confidence-pill neutro" title="${escapeHtml(history.notes.join(' '))}">${escapeHtml(history.summary)}</span>
                </div>
                <div class="gbm-metric-item">
                    <span>RSI</span>
                    <span>${row.RSI || 'N/A'}</span>
                </div>
                <div class="gbm-metric-item">
                    <span>ATR (MXN)</span>
                    <span>$${row.ATR_MXN?.toFixed(2) || '0'}</span>
                </div>
            </div>

            ${renderViabilityBar(row)}

            <div class="stock-note">
                <strong>Nota técnica</strong>
                <span>${escapeHtml(row.Nota || 'Sin nota disponible')}</span>
            </div>
            <div class="data-freshness ${dataStatus.cssClass}" title="${escapeHtml(dataStatus.detail)}">
                ${dataStatus.label} · ${escapeHtml(dataStatus.detail)}
            </div>
            ${tradingGuide(row)}
        `;

        container.appendChild(card);
    });
}

function mediumVolatilityRanking(rows) {
    const eligible = rows.filter(row => row.Ticker && !row.Is_Leveraged &&
        row.Realized_Volatility_20d_Pct != null &&
        String(row.Realized_Volatility_20d_Pct).trim() !== '' &&
        Number.isFinite(Number(row.Realized_Volatility_20d_Pct)) && Number(row.Realized_Volatility_20d_Pct) >= 0
    ).sort((a, b) => a.Realized_Volatility_20d_Pct - b.Realized_Volatility_20d_Pct || a.Ticker.localeCompare(b.Ticker));
    if (eligible.length < 3) return [];
    const values = eligible.map(row => Number(row.Realized_Volatility_20d_Pct));
    function quantile(fraction) {
        const pos = (values.length - 1) * fraction;
        const low = Math.floor(pos);
        return values[low] + (pos - low) * (values[Math.ceil(pos)] - values[low]);
    }
    const lower = quantile(1 / 3);
    const upper = quantile(2 / 3);
    return eligible.filter(row => row.Realized_Volatility_20d_Pct >= lower && row.Realized_Volatility_20d_Pct <= upper)
        .sort((a, b) => b.Realized_Volatility_20d_Pct - a.Realized_Volatility_20d_Pct || a.Ticker.localeCompare(b.Ticker)).slice(0, 10);
}

function renderMediumVolatility(filtered) {
    const day = new Intl.DateTimeFormat('es-MX', {timeZone: 'America/Mexico_City'});
    const stamp = new Date(lastResultsGeneratedAt || NaN);
    const today = Number.isFinite(stamp.getTime()) && day.format(stamp) === day.format(new Date());
    const ranking = today ? mediumVolatilityRanking(allResults) : [];
    const visible = ranking.filter(row => filtered.includes(row));
    const cards = document.getElementById('medium-cards');
    const table = document.getElementById('medium-table');
    document.getElementById('medium-status').textContent = !today ? 'Sin escaneo fechado hoy.' :
        !ranking.length ? 'Sin clasificación. Se necesitan al menos tres instrumentos sin apalancamiento con volatilidad calculada.' :
        !visible.length ? 'Ninguna coincidencia con los filtros.' : 'Escaneo del ' + day.format(stamp) + ' · Precios sin vigencia confirmada: ' + visible.filter(row => row.Quote?.is_stale !== false).length + ' de ' + visible.length;
    cards.style.display = visible.length && currentViewMode === 'cards' ? 'grid' : 'none';
    table.style.display = visible.length && currentViewMode === 'table' ? 'block' : 'none';
    renderGBMCards(cards, visible, true);
    const body = table.querySelector('tbody');
    body.replaceChildren();
    visible.forEach(row => {
        const tr = body.insertRow();
        for (const value of [ranking.indexOf(row) + 1, row.Ticker, formatPercent(row.Realized_Volatility_20d_Pct), scannerState(row)]) {
            tr.insertCell().textContent = value;
        }
        tr.onclick = () => selectTicker(row, tr);
    });
}

function renderTables() {
    // v2.7.1: si faltan los tbody (HTML parcial), no tumbar el visor
    if (!volatilityTableBody || !gemsTableBody) return;
    const filter = filterViability.value;
    const search = searchTicker.value.toUpperCase();

    let filtered = allResults;
    if (filter !== "TODAS") {
        filtered = filtered.filter(r => r.Viabilidad === filter);
    }
    if (search) {
        filtered = filtered.filter(r => r.Ticker.toUpperCase().includes(search));
    }


    renderMediumVolatility(filtered);

    // Volatility Table (Sorted by Viability then Volatility)
    volatilityTableBody.innerHTML = "";

    const viabilityPriority = {
        "🟢 EXCELENTE": 100,
        "🟡 BUENA": 80,
        "🟠 MODERADA": 50,
        "🔴 EVITAR": 0,
        "TODAS": 0
    };

    const volSorted = [...(topHighVolatility.length ? topHighVolatility : filtered)].sort((a,b) => {
        if (a.High_Volatility_Rank && b.High_Volatility_Rank) {
            return a.High_Volatility_Rank - b.High_Volatility_Rank;
        }
        const pA = viabilityPriority[a.Viabilidad] || 0;
        const pB = viabilityPriority[b.Viabilidad] || 0;
        if (pA !== pB) return pB - pA;
        return (b.Volatility_Percent || 0) - (a.Volatility_Percent || 0);
    }).slice(0, 10);

    // Render GBM Cards
    renderGBMCards(document.getElementById('volatility-cards-container'), volSorted, true);

    // Alertas Críticas (TSLA)
    updateTslaMonitor();
    if (volSorted.length === 0) {
        volatilityTableBody.innerHTML = `<tr class="empty-row"><td colspan="7">No hay datos que mostrar.</td></tr>`;
    } else {
        volSorted.forEach(row => {
            const tr = document.createElement("tr");
            tr.onclick = () => selectTicker(row, tr);

            const badgeClass = getBadgeClass(scannerState(row));
            const vol = formatPercent(row.Realized_Volatility_20d_Pct);
            const history = comparableHistory(row);
            const viabPct = computeFallbackViability(row);
            const viabBand = row.Viability_Band || (viabPct >= 60 ? 'ALTA' : viabPct >= 45 ? 'MODERADA' : 'BAJA');
            const viabColor = viabPct >= 60 ? '#10B981' : (viabPct >= 45 ? '#F59E0B' : '#EF4444');
            const viabReco = row.Viability_Recommendation ? ` (${escapeHtml(row.Viability_Recommendation)})` : '';

            const levWarning = row.Is_Leveraged ? '<span class="badge evitar" style="font-size:9px;margin-left:4px;">APALANCADO</span>' : '';
            tr.innerHTML = `
                <td><strong>${row.Ticker}${levWarning}</strong>${tradingGuide(row)}</td>
                <td>$${(row.Price || 0).toFixed(2)} <br><small style="color:var(--text-secondary)">$${row.Price_MXN?.toFixed(2) || 'N/A'} MXN</small></td>
                <td style="color: var(--warning-color); font-weight: bold;">${vol}</td>
                <td><span class="badge ${badgeClass}">${escapeHtml(scannerState(row))}</span>
                    <div style="font-size: 11px; font-weight: 700; color: ${viabColor}; margin-top: 4px;">Viabilidad: ${viabPct.toFixed(1)}% <small style="font-size:9px;opacity:0.85;">${escapeHtml(viabBand)}${viabReco}</small></div>
                </td>
                <td>$${row.ATR_MXN?.toFixed(2) || '0'} MXN</td>
                <td>${row.RSI}</td>
                <td>
                    <span style="font-size:10px;color:var(--text-secondary)" title="${escapeHtml(history.notes.join(' '))}">Historial: ${escapeHtml(history.summary)}</span>
                    <span class="stock-note-text">${escapeHtml(row.Nota || '')}</span>
                </td>
            `;
            volatilityTableBody.appendChild(tr);
        });
    }

    // Gems Table (Breakout Hunters)
    gemsTableBody.innerHTML = "";
    console.log("Total de resultados para filtrar gemas:", allResults.length);
    const gems = dailyGems.filter(row => (filter === 'TODAS' || row.Viabilidad === filter) && row.Ticker.toUpperCase().includes(search));
    const universe = allResults.filter(row => !row.Is_Leveraged);
    const volumeCount = universe.filter(row => Number(row.Vol_Ratio) >= 1.1).length;
    const eligibleCount = universe.filter(row => row.Signal_Eligible === true).length;
    const status = document.getElementById('gems-status');
    status.textContent = dailyGems.length ? `Gemas visibles: ${gems.length} de ${dailyGems.length}.` :
        allResults.length ? `Sin gemas en este escaneo. De ${universe.length} instrumentos sin apalancamiento, ${volumeCount} alcanzaron el volumen mínimo (1.1× el habitual) y ${eligibleCount} tenían señal habilitada.` : 'El escaneo todavía no contiene instrumentos.';
    renderGBMCards(document.getElementById('gems-cards-container'), gems);
    if (gems.length === 0) {
        gemsTableBody.innerHTML = `<tr class="empty-row"><td colspan="7">No se encontraron gemas en esta búsqueda.</td></tr>`;
    } else {
        gems.forEach(row => {
            const tr = document.createElement("tr");
            tr.onclick = () => selectTicker(row, tr);

            const capStr = (row.Market_Cap / 1000000000).toFixed(1) + 'B';

            let potClass = "neutro";
            if (row.Vol_Ratio > 2.0) potClass = "alta";
            else if (row.Vol_Ratio > 1.5) potClass = "moderado";

            const levWarning = row.Is_Leveraged ? '<span class="badge evitar" style="font-size:9px;margin-left:4px;">APALANCADO</span>' : '';
            tr.innerHTML = `
                <td><strong>${row.Ticker}${levWarning}</strong>${tradingGuide(row)}</td>
                <td>$${(row.Price || 0).toFixed(2)} <br><small style="color:var(--text-secondary)">$${row.Price_MXN?.toFixed(2) || 'N/A'} MXN</small></td>
                <td>$${capStr}</td>
                <td style="color: var(--accent-color); font-weight: bold;">${row.Vol_Ratio || 0}x</td>
                <td>${(row.MACD || 0).toFixed(2)}</td>
                <td>${row.RSI || 'N/A'}</td>
                <td><span class="badge ${potClass}">Breakout Setup</span></td>
            `;
            gemsTableBody.appendChild(tr);
        });
    }
}

function selectTicker(row, trElement) {
    // Highlight row
    document.querySelectorAll(".data-table tbody tr").forEach(tr => tr.classList.remove("selected"));
    if (trElement && trElement.classList) trElement.classList.add("selected");

    selectedTickerData = row;

    // Update Details Panel
    const badgeClass = getBadgeClass(scannerState(row));

    const dataStatus = quoteStatus(row);
    const fundamentalsAvailable = row.Fundamentals_Available === true;
    const viabPctSelected = computeFallbackViability(row);
    const viabColorSelected = viabPctSelected >= 60 ? 'var(--success-color)' : (viabPctSelected >= 45 ? 'var(--warning-color)' : '#ef4444');
    const viabBandSelected = row.Viability_Band || (viabPctSelected >= 60 ? '🟡 ALTA' : viabPctSelected >= 45 ? '🟠 MODERADA' : '🔴 BAJA');
    const viabRecoSelected = row.Viability_Recommendation ? ` · ${escapeHtml(row.Viability_Recommendation)}` : '';
    const detailsHTML = `
        <div class="detail-section">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                <h3 style="margin:0; border:none; font-size:18px; color:white;">${row.Ticker}</h3>
                <span class="badge ${badgeClass}">${escapeHtml(scannerState(row))}</span>
            </div>
            ${row.Is_Leveraged ? '<div style="background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:12px;color:#ef4444;"><strong>ADVERTENCIA:</strong> ETF apalancado. El analisis tecnico clasico NO es aplicable. Estos instrumentos tienen decaimiento estructural por diseno y NO son para hold.</div>' : ''}
            <div class="detail-grid">
                <div class="detail-item"><span class="label">Precio USD</span><span class="val">$${(row.Price || 0).toFixed(2)}</span></div>
                <div class="detail-item"><span class="label">Precio MXN</span><span class="val" style="color:var(--success-color)">$${row.Price_MXN?.toFixed(2) || 'N/A'}</span></div>
                <div class="detail-item"><span class="label">Viabilidad de Compra</span><span class="val" style="color:${viabColorSelected}; font-weight:bold;">${viabPctSelected.toFixed(1)}% <small style="font-size:10px;opacity:0.9;">(${escapeHtml(viabBandSelected)}${viabRecoSelected})</small></span></div>
                <div class="detail-item"><span class="label">Score Heurístico</span><span class="val" style="color:var(--primary-color)">${row.Score || 0}/100</span></div>
                <div class="detail-item" style="grid-column: 1 / -1;"><span class="label">Score ML</span><span class="val" style="color:var(--accent-color); font-weight:bold;">${row.ML_Source === 'validated_ml_model' && hasNumericValue(row.ML_Score) ? `${Number(row.ML_Score).toFixed(1)}/100 <small style="font-size:10px;opacity:0.8;">(${escapeHtml(row.ML_Confidence || 'ML')})</small>` : `N/D <small style="font-size:10px;opacity:0.8;">(solo heurística${row.ML_Degraded_Reason ? ': '+escapeHtml(row.ML_Degraded_Reason) : ''})</small>`}</span></div>
            </div>
        </div>

        ${tradingGuide(row, row.Entry_Price)}
        <div class="detail-section data-contract ${dataStatus.cssClass}">
            <h3>Calidad y frescura</h3>
            <p><strong>${dataStatus.label}</strong></p>
            <p>${escapeHtml(dataStatus.detail)}</p>
            ${row.Signal_Eligible === false || row.signal_eligible === false ? `<p class="signal-blocked">SIN SEÑAL: ${row.Quote?.is_stale ? 'datos vencidos' : (Number(row.Data_Quality ?? row.Quote?.quality_score ?? 0) < .90 ? `calidad insuficiente (${(Number(row.Data_Quality ?? row.Quote?.quality_score ?? 0) * 100).toFixed(0)}%, mínimo 90%)` : 'la estrategia no confirmó una oportunidad de entrada')}.</p>` : ''}
            ${row.Secondary_Verification ? `<p><strong>Segunda fuente:</strong> ${row.Secondary_Verification.status === 'confirmed' ? 'Nasdaq confirma' : (row.Secondary_Verification.status === 'conflict' ? 'conflicto entre fuentes' : 'no disponible')} · ${row.Secondary_Verification.checked ? `diferencia ${Number(row.Secondary_Verification.difference_pct).toFixed(2)}%` : 'Yahoo continúa como fuente principal'}</p>` : ''}
        </div>

        <div class="detail-section">
            <h3>Desglose de Score</h3>
            <div class="detail-grid">
                <div class="detail-item"><span class="label">Técnico</span><span class="val">${hasNumericValue(row.Score_Tech) ? `${row.Score_Tech}/40` : 'N/D'}</span></div>
                <div class="detail-item"><span class="label">Fundamental</span><span class="val">${fundamentalsAvailable && hasNumericValue(row.Score_Fund) ? `${row.Score_Fund}/40` : 'N/D'}</span></div>
                <div class="detail-item"><span class="label">Liquidez</span><span class="val">${hasNumericValue(row.Score_Liq) ? `${row.Score_Liq}/20` : 'N/D'}</span></div>
            </div>
        </div>

        <div class="detail-section">
            <h3>Indicadores Técnicos</h3>
            <div class="detail-grid">
                <div class="detail-item"><span class="label">RSI</span><span class="val">${hasNumericValue(row.RSI) ? row.RSI : 'N/D'}</span></div>
                <div class="detail-item"><span class="label">MACD / señal / hist.</span><span class="val">${hasNumericValue(row.MACD) && hasNumericValue(row.MACD_Signal) && hasNumericValue(row.MACD_Hist) ? `${Number(row.MACD).toFixed(2)} / ${Number(row.MACD_Signal).toFixed(2)} / ${Number(row.MACD_Hist).toFixed(2)}` : 'N/D'}</span></div>
                <div class="detail-item"><span class="label">MA100</span><span class="val">${hasNumericValue(row.MA100) ? '$'+row.MA100 : 'N/D'}</span></div>
                <div class="detail-item"><span class="label">MA200</span><span class="val">${hasNumericValue(row.MA200) ? '$'+row.MA200 : 'N/D'}</span></div>
            </div>
        </div>

        <div class="detail-section">
            <h3>Motor heurístico ${escapeHtml(row.Heuristic_Version || 'sin versión')}</h3>
            <p>${row.ML_Source === 'validated_ml_model' ? 'Modelo validado disponible; consultar alcance y plazo.' : 'Reglas heurísticas: sin probabilidad predictiva validada.'}</p>
            <p><strong>Estado:</strong> ${escapeHtml(scannerState(row))}</p>
            <p><strong>Horizontes:</strong> ${Object.entries(row.Horizon_Scores || {}).map(([name, item]) => `${escapeHtml(name)} ${escapeHtml(item.sessions)}: ${escapeHtml(item.state)} (${Number(item.score).toFixed(2)})`).join(' · ') || 'N/D'}</p>
            <p><strong>Contribuciones:</strong> ${Object.entries(row.Score_Contributions || {}).map(([name, value]) => `${escapeHtml(name)} ${Number(value) >= 0 ? '+' : ''}${Number(value).toFixed(2)}`).join(' · ') || 'N/D'}</p>
            <p><strong>Datos faltantes:</strong> ${row.Heuristic_Version ? ((row.Missing_Indicators || []).map(escapeHtml).join(', ') || 'ninguno') : 'no evaluado (resultado heredado)'}</p>
            ${(row.Signal_Restrictions || []).length ? `<p class="signal-blocked"><strong>Restricciones:</strong> ${row.Signal_Restrictions.map(escapeHtml).join(' · ')}</p>` : ''}
        </div>

        ${row.Fusion_Explanation ? `
        <div class="detail-section" style="border:1px solid var(--primary-color);border-radius:8px;padding:10px;">
            <h3>Veredicto fusionado ${escapeHtml(row.Fusion_Version || '')}</h3>
            <p><strong>A favor:</strong> ${(row.Fusion_Explanation.factors_for || []).map(escapeHtml).join(' · ')}</p>
            <p><strong>En contra:</strong> ${(row.Fusion_Explanation.factors_against || []).map(escapeHtml).join(' · ')}</p>
            <p><strong>Invalidación:</strong> ${(row.Fusion_Explanation.invalidation_triggers || []).map(escapeHtml).join(' · ')}</p>
            ${row.Risk_Plan ? `<p><strong>Riesgo:</strong> ${row.Risk_Plan.position_size_shares} acciones · stop $${Number(row.Risk_Plan.stop_price).toFixed(2)} · pérdida máxima $${Number(row.Risk_Plan.maximum_loss).toFixed(2)} · horizonte ${escapeHtml(row.Risk_Plan.horizon)}</p>` : ''}
        </div>` : ''}

        <div class="detail-section signal-transparency" aria-label="Transparencia de la señal">
            <h3>Qué sabe el sistema y qué no</h3>
            <p><strong>Horizonte:</strong> ${escapeHtml(row.Risk_Plan?.horizon || 'swing 5-20 sesiones')} · <strong>Frescura:</strong> ${escapeHtml(row.Quote?.freshness_seconds ?? 'N/D')} s · <strong>Proveedor:</strong> ${escapeHtml(row.Quote?.provider || 'N/D')}</p>
            <p><strong>Probabilidad ML calibrada:</strong> ${hasNumericValue(row.Calibrated_Probability) ? `${(Number(row.Calibrated_Probability) * 100).toFixed(1)}%` : 'N/D — modelo no aprobado o sin calibración'}</p>
            <p><strong>Heurística:</strong> ${hasNumericValue(row.Score) ? Number(row.Score).toFixed(2) : 'N/D'} · <strong>Fourier:</strong> ${row.Spectral_Validated ? escapeHtml(row.Spectral_Score) : 'experimental, no usado en el veredicto'}</p>
            <p><strong>Calidad de datos:</strong> ${hasNumericValue(row.Data_Quality) ? `${(Number(row.Data_Quality) * 100).toFixed(1)}%` : 'N/D'} · <strong>Incertidumbre:</strong> ${row.Data_Quality < .90 ? 'alta' : (hasNumericValue(row.Calibrated_Probability) ? 'cuantificada' : 'no cuantificada')}</p>
            <p><strong>Versiones:</strong> reglas ${escapeHtml(row.Fusion_Version || 'N/D')} · modelo ${escapeHtml(row.Model_Version || 'N/D')}</p>
            <p class="financial-disclaimer">No garantiza resultados ni constituye asesoría financiera.</p>
        </div>

        <div class="detail-section">
            <h3>Volatilidad y Fundamentales</h3>
            <div class="detail-grid">
                <div class="detail-item"><span class="label">ATR USD</span><span class="val">${hasNumericValue(row.ATR) ? '$'+Number(row.ATR).toFixed(2) : 'N/D'}</span></div>
                <div class="detail-item"><span class="label">ATR MXN</span><span class="val">${hasNumericValue(row.ATR_MXN) ? '$'+Number(row.ATR_MXN).toFixed(2) : 'N/D'}</span></div>
                <div class="detail-item"><span class="label">ATR / precio</span><span class="val">${formatPercent(row.Volatility_Percent)}</span></div>
                <div class="detail-item"><span class="label">Vol. anualizada (20 días)</span><span class="val">${formatPercent(row.Realized_Volatility_20d_Pct)}</span></div>
                <div class="detail-item"><span class="label">Beta</span><span class="val">${fundamentalsAvailable && hasNumericValue(row.Beta) ? row.Beta : 'N/D'}</span></div>
            </div>
        </div>

        <div class="detail-section">
            <h3>Notas</h3>
            <p style="color: var(--warning-color); font-size:13px;">${row.Nota || 'Sin notas'}</p>
        </div>

        ${row.ML_Breakdown && Object.keys(row.ML_Breakdown).length > 0 ? `
        <div class="detail-section" style="border: 1px solid var(--accent-color); padding: 10px; border-radius: 8px;">
            <h3 style="color: var(--accent-color); margin-top: 0;"><i class="fa-solid fa-brain"></i> Análisis ML Predictivo</h3>
            <div class="detail-grid">
                ${Object.entries(row.ML_Breakdown).map(([k, v]) => `
                    <div class="detail-item">
                        <span class="label">${k}</span>
                        <span class="val" style="color:${v > 0 ? 'var(--success-color)' : 'var(--danger-color)'}">${v > 0 ? '+' : ''}${v}</span>
                    </div>
                `).join('')}
            </div>
            <p style="font-size: 11px; color: var(--text-secondary); margin-top: 8px; margin-bottom: 0;">* Top features de impacto en la predicción actual (Modelo Gradient Boosting).</p>
        </div>
        ` : ''}
    `;

    if (detailsContent) detailsContent.innerHTML = detailsHTML;

    // Configurar Confianza IA
    const aiConfContent = document.getElementById("ai-confidence-content");
    const feedbackButtons = [
        document.getElementById("btn-feedback-good"),
        document.getElementById("btn-feedback-bad")
    ];
    if (aiConfContent) {
        const history = comparableHistory(row);
        const notesHtml = history.notes.length ? `
            <ul style="margin: 5px 0 0 15px; padding: 0; font-size: 12px; color: var(--text-secondary);">
                ${history.notes.map(note => `<li>${escapeHtml(note)}</li>`).join('')}
            </ul>` : '';
        aiConfContent.innerHTML = `
            <p><strong>Historial comparable (5 sesiones)</strong> · ${escapeHtml(history.summary)}</p>
            ${notesHtml}
        `;
        const feedbackAvailable = Boolean(row.Prediction_IDs?.['5']);
        const feedbackControls = document.getElementById('feedback-controls');
        if (feedbackControls) feedbackControls.style.display = feedbackAvailable ? 'block' : 'none';
        feedbackButtons.forEach(button => {
            if (!button) return;
            button.style.display = feedbackAvailable ? "block" : "none";
            button.disabled = false;
        });
    }

    // Calculate Risk
    calculateRisk(row);
}

async function calculateRisk(row) {
    try {
        const capital = document.getElementById("risk-capital").value;
        const riskPct = document.getElementById("risk-pct").value;
        const atrMult = document.getElementById("risk-atr").value;

        const res = await fetch(`${API_URL}/risk/calculate`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                capital: capital,
                price: row.Price,
                atr: row.ATR || 0,
                risk_pct: riskPct,
                atr_multiplier: atrMult
            })
        });

        const data = await res.json();

        if (data.error) {
            riskOutput.innerHTML = `<p style="color:var(--danger-color)"><i data-lucide="alert-triangle"></i> ${data.error}</p>`;
        } else {
            const levRiskWarn = row.Is_Leveraged ? '<div style="background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.4);border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:12px;color:#ef4444;"><strong>NO RECOMENDADO:</strong> Los calculos de riesgo no son confiables en ETFs apalancados. Su volatilidad multiplicada y decaimiento diario invalidan los metodos tradicionales.</div>' : '';
            riskOutput.innerHTML = levRiskWarn + `
                <div style="margin-bottom:10px; font-weight:600; color:white;">Plan para ${row.Ticker}</div>
                <div class="risk-calc-grid">
                    <div class="risk-stat"><span>Acciones</span><span>${data.num_acciones}</span></div>
                    <div class="risk-stat"><span>Inversión</span><span>$${data.capital_requerido}</span></div>
                    <div class="risk-stat stop"><span>Stop-Loss</span><span>$${data.stop_loss}</span></div>
                    <div class="risk-stat target"><span>Target (2:1)</span><span>$${data.precio_objetivo}</span></div>
                    <div class="risk-stat"><span>Riesgo Máx</span><span>$${data.riesgo_maximo}</span></div>
                    <div class="risk-stat target"><span>Beneficio Pot.</span><span>+$${data.beneficio_potencial}</span></div>
                </div>
            `;
        }

    } catch (e) {
        console.error("Error calculating risk", e);
    }
}

function updateTslaMonitor() {
    if (!tslaMonitor || !tslaContent) return;

    const tslaData = allResults.find(r => r.Ticker === "TSLA");
    if (!tslaData) {
        tslaMonitor.style.display = "none";
        return;
    }

    tslaMonitor.style.display = "block";
    const rsi = tslaData.RSI;
    let badgeClass = "hold";
    let actionText = "MANTENER";

    if (rsi < 35) {
        badgeClass = "buy"; actionText = "🟢 COMPRA / ENTRADA";
    } else if (rsi > 65) {
        badgeClass = "sell"; actionText = "🛑 VENTA / SALIDA";
    }

    const reasons = [];
    if (rsi < 35) reasons.push(`<li><i data-lucide="check"></i> RSI en sobreventa (${rsi})</li>`);
    if (rsi > 65) reasons.push(`<li><i data-lucide="alert-triangle"></i> RSI en sobrecompra (${rsi})</li>`);
    if (String(tslaData.Viabilidad || "").includes("EXCELENTE")) reasons.push(`<li><i class="fa-solid fa-star"></i> Viabilidad Excelente detectada</li>`);

    tslaContent.innerHTML = `
        <div class="tsla-price">$${tslaData.Price.toFixed(2)}</div>
        <div class="tsla-badge ${badgeClass}">${actionText}</div>
        <ul class="tsla-reasons">
            ${reasons.length > 0 ? reasons.join('') : '<li><i class="fa-solid fa-circle-notch"></i> Tendencia estable. Sin señales de entrada/salida.</li>'}
        </ul>
        <div style="font-size: 11px; color: var(--text-secondary); margin-top: 10px;">
            Basado en RSI y Viabilidad Técnica Pro.
        </div>
    `;
}

/* ── Global Theme Toggle (v2.7.7) ── */
function toggleTheme() {
    const html = document.documentElement;
    const isDark = html.classList.contains('dark') || html.getAttribute('data-theme') === 'dark';
    const next = isDark ? 'light' : 'dark';

    if (next === 'dark') {
        html.classList.add('dark');
        html.classList.remove('light');
        html.setAttribute('data-theme', 'dark');
    } else {
        html.classList.add('light');
        html.classList.remove('dark');
        html.setAttribute('data-theme', 'light');
    }

    try { localStorage.setItem('theme', next); } catch (e) {}
    updateThemeIcon(next);

    if (window.liquidGL && typeof window.liquidGL.syncWith === 'function') {
        requestAnimationFrame(() => { try { window.liquidGL.syncWith(); } catch(e){} });
    }
}

function updateThemeIcon(theme) {
    const btn = document.getElementById('theme-btn');
    if (btn) {
        btn.innerHTML = theme === 'dark' ? '<i data-lucide="sun"></i>' : '<i data-lucide="moon"></i>';
        btn.setAttribute('title', theme === 'dark' ? 'Cambiar a Modo Claro' : 'Cambiar a Modo Oscuro');
        if (window.lucide && typeof lucide.createIcons === 'function') {
            try { lucide.createIcons(); } catch(e) {}
        }
    }
}

(function() {
    const savedTheme = (function() {
        try { return localStorage.getItem('theme') || 'dark'; } catch(e) { return 'dark'; }
    })();
    document.documentElement.classList.remove('light', 'dark');
    document.documentElement.classList.add(savedTheme);
    document.documentElement.setAttribute('data-theme', savedTheme);

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', () => updateThemeIcon(savedTheme));
    } else {
        updateThemeIcon(savedTheme);
    }
})();

async function loadHistoricalResearch() {
    const panel = document.getElementById('historical-report');
    if (!panel) return;
    try {
        const response = await fetch('/api/bolsa/historico', {cache:'no-store'});
        if (!response.ok) throw new Error('HTTP ' + response.status);
        const report = await response.json();
        if (!report.results) { panel.textContent = 'Sin reporte todavía. Ejecuta diagnostico.py historico --actualizar --json o espera el próximo escaneo tras reiniciar el servidor.'; return; }
        const pct = value => Number.isFinite(value) ? (value*100).toFixed(2)+'%' : 'N/D';
        panel.innerHTML = `<p>${escapeHtml(report.strategy_version)} · Actualizado: ${escapeHtml(report.generated_at_utc)}</p>
          <div class="table-responsive"><table class="data-table"><thead><tr><th>Activo / periodo</th><th>Retorno neto</th><th>Caída máxima</th><th>Operaciones cerradas</th><th>Aciertos</th><th>Mantener activo</th><th>Costos USD</th></tr></thead><tbody>
          ${report.results.map(r=>`<tr><td>${escapeHtml(r.ticker)}<br><small>${escapeHtml(r.start.slice(0,10))} — ${escapeHtml(r.end.slice(0,10))}</small></td><td>${pct(r.net_return)}</td><td>${pct(r.maximum_drawdown)}</td><td>${r.closed_trades}</td><td>${pct(r.win_rate)}</td><td>${pct(r.benchmark_return)}</td><td>${Number(r.costs).toFixed(2)}</td></tr>`).join('')}</tbody></table></div>
          <p>Capital inicial por activo: USD 10,000. Estrategia: máximo 10% por posición; referencia: mantener el activo con fracciones y mayor exposición. Precios ajustados, costos modelados y posiciones abiertas valoradas al cierre. Sin certificación fuera de muestra ni cambios automáticos de parámetros.</p>
          ${report.errors.length ? '<p>No se completaron: '+report.errors.map(e=>escapeHtml(e.ticker)).join(', ')+'</p>' : ''}`;
    } catch (error) { panel.textContent = 'Reporte histórico no disponible. Comprueba el CLI y reinicia el servidor si aún usa la versión anterior.'; }
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded',loadHistoricalResearch);
else loadHistoricalResearch();
setInterval(loadHistoricalResearch, 300000);

async function refreshMarketBulletin() {
    const fx = document.getElementById('boletin-fx');
    const news = document.getElementById('boletin-news');
    try {
        const response = await fetch('/api/bolsa/boletin', {signal: AbortSignal.timeout(30000)});
        if (!response.ok) throw new Error();
        const data = await response.json();
        document.getElementById('boletin-calendar').textContent = data.holiday
            ? 'NYSE cerrada por ' + data.holiday + '. El escaneo se reanuda en la siguiente sesión.' : '';
        const [current, previous] = data.fix.observations;
        const [rate] = data.rate.observations;
        const formatDay = iso => new Date(iso + 'T12:00:00Z').toLocaleDateString('es-MX', {day:'numeric', month:'short', year:'numeric', timeZone:'UTC'});
        for (const [key, row, cached] of [['fix', current, data.fix.cached], ['rate', rate, data.rate.cached]]) {
            document.getElementById(key + '-value').textContent = !row ? '—' : key === 'fix' ? '$' + row[1].toFixed(4) : row[1].toFixed(2) + '%';
            document.getElementById(key + '-date').textContent = row ? formatDay(row[0]) + (cached ? ' · guardado' : '') : 'Sin lectura disponible';
        }
        if (current && previous && previous[1] > 0) {
            const pct = 100 * (current[1] / previous[1] - 1);
            fx.textContent = (pct > 0 ? 'Alza del dólar · +' : pct < 0 ? 'Baja del dólar · ' : 'Sin cambio · ') + pct.toFixed(2) + '% frente al ' + formatDay(previous[0]) + '.';
        } else fx.textContent = current ? 'Primera lectura del FIX. La variación estará disponible con la siguiente publicación.' : 'Sin variación disponible.';
        news.replaceChildren();
        for (const item of data.news) {
            const url = new URL(item.link);
            if (url.origin !== 'https://www.federalreserve.gov') continue;
            const link = document.createElement('a');
            link.href = url.href;
            link.textContent = item.title;
            const li = document.createElement('li');
            const date = document.createElement('time');
            date.textContent = new Date(item.date).toLocaleDateString('es-MX', {day:'numeric', month:'short', year:'numeric'});
            li.append(date, link);
            news.append(li);
        }
        if (!news.childElementCount) news.textContent = 'Sin comunicados disponibles en esta consulta.';
    } catch {
        if (!news.querySelector('a')) news.textContent = 'Publicaciones sin conexión.';
        fx.textContent = 'Boletín sin conexión. Consulta las publicaciones oficiales en los enlaces.';
    }
}
document.addEventListener('DOMContentLoaded', () => {
    refreshMarketBulletin();
    setInterval(refreshMarketBulletin, 900000);
});

async function cloudMaturity(method) {
    const output = document.getElementById('cloud-maturity');
    try {
        const response = await fetch(API_URL + '/bolsa/maturity/cloud', {method, signal: AbortSignal.timeout(15000)});
        const data = await response.json();
        if (!response.ok) throw new Error(data.message || 'Error de conexión con D1');
        output.textContent = data.snapshot
            ? 'Respaldo D1: ' + data.snapshot.score + '% · ' + new Date(data.snapshot.saved_at).toLocaleString('es-MX')
            : 'Aún no hay un respaldo en D1.';
    } catch (error) {
        output.textContent = error.message;
    }
}
document.addEventListener('click', event => {
    if (event.target.id === 'save-maturity') cloudMaturity('POST');
    if (event.target.id === 'read-maturity') cloudMaturity('GET');
});
