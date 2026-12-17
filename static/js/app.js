/**
 * Cat Café Manager — клієнтська частина (HTML + JavaScript, Fetch API).
 *
 * Клієнт не містить ігрової логіки: він лише надсилає JSON-запити
 * до REST API сервера (server.py) та відображає отримані результати.
 */

const $ = (selector, root = document) => root.querySelector(selector);

const numberFormat = new Intl.NumberFormat("uk-UA", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const integerFormat = new Intl.NumberFormat("uk-UA");
const plainNumberFormat = new Intl.NumberFormat("uk-UA", { maximumFractionDigits: 2 });

const fmtMoney = (value) => `${numberFormat.format(Number(value) || 0)} грн`;
const fmtNumber = (value) => numberFormat.format(Number(value) || 0);
const fmtInt = (value) => integerFormat.format(Math.trunc(Number(value) || 0));
const fmtPlain = (value) => plainNumberFormat.format(Number(value) || 0);
const fmtRep = (value) => `${(Number(value) || 0).toFixed(1)} / 100`;

function pluralGuests(count) {
  const n = Math.abs(Math.trunc(count)) % 100;
  if (n >= 11 && n <= 14) return "гостей";
  const last = n % 10;
  if (last === 1) return "гість";
  if (last >= 2 && last <= 4) return "гості";
  return "гостей";
}

/* --------------------------------------------------------------------------
   Клієнт REST API
   -------------------------------------------------------------------------- */

const api = {
  async request(path, { method = "GET", body } = {}) {
    const options = { method, credentials: "same-origin", headers: { Accept: "application/json" } };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }

    let response;
    try {
      response = await fetch(path, options);
    } catch {
      const error = new Error("Немає зв'язку із сервером. Перевірте, чи запущено server.py.");
      error.isNetwork = true;
      throw error;
    }

    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }

    if (!response.ok) {
      const error = new Error(data?.error || `Помилка сервера (HTTP ${response.status}).`);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  },
};

/* --------------------------------------------------------------------------
   Стан інтерфейсу
   -------------------------------------------------------------------------- */

let state = null;
let busyAction = null; // null | "shift" | "choice" | "new" | "settings"
let activeTab = "hall";
let petReactions = {};

const refs = {
  dayBadge: $("#day-badge"),
  budget: $("#metric-budget"),
  beans: $("#metric-beans"),
  reputation: $("#metric-reputation"),
  reputationBar: $("#reputation-bar"),
  reputationProgress: $("#reputation-progress"),

  maxDays: $("#input-max-days"),
  btnApplyDays: $("#btn-apply-days"),
  btnNewGame: $("#btn-new-game"),

  shiftForm: $("#shift-form"),
  inputBeans: $("#input-beans"),
  inputPrice: $("#input-price"),
  packPriceLabel: $("#pack-price-label"),
  beansCostHint: $("#beans-cost-hint"),
  btnStartShift: $("#btn-start-shift"),
  controlsNote: $("#controls-note"),

  tabs: Array.from(document.querySelectorAll('[role="tab"]')),
  panels: {
    hall: $("#panel-hall"),
    cats: $("#panel-cats"),
    finance: $("#panel-finance"),
  },

  shiftBannerTitle: $("#shift-banner-title"),
  shiftBannerSubtitle: $("#shift-banner-subtitle"),
  guestCountBadge: $("#guest-count-badge"),
  customersList: $("#customers-list"),

  catsGrid: $("#cats-grid"),

  summaryRevenue: $("#summary-revenue"),
  summaryServed: $("#summary-served"),
  summaryLost: $("#summary-lost"),
  summaryRep: $("#summary-rep"),
  historyBody: $("#history-body"),
  historyEmpty: $("#history-empty"),

  eventDialog: $("#event-dialog"),
  eventTitle: $("#event-title"),
  eventDescription: $("#event-description"),
  eventOptions: $("#event-options"),

  gameoverDialog: $("#gameover-dialog"),
  gameoverIcon: $("#gameover-icon"),
  gameoverTitle: $("#gameover-title"),
  gameoverMessage: $("#gameover-message"),
  gameoverBudget: $("#gameover-budget"),
  gameoverReputation: $("#gameover-reputation"),
  gameoverDays: $("#gameover-days"),
  gameoverBeans: $("#gameover-beans"),
  btnGameoverNew: $("#btn-gameover-new"),

  toasts: $("#toast-container"),
};

/* --------------------------------------------------------------------------
   Допоміжні функції інтерфейсу
   -------------------------------------------------------------------------- */

function createElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showToast(message, type = "info", duration = 4500) {
  const toast = createElement("div", `toast toast--${type}`);
  toast.setAttribute("role", type === "error" ? "alert" : "status");
  const text = createElement("span", "toast__text", message);
  const close = createElement("button", "toast__close", "✕");
  close.type = "button";
  close.setAttribute("aria-label", "Закрити сповіщення");

  let timer = null;
  const remove = () => {
    if (toast.classList.contains("is-leaving")) return;
    toast.classList.add("is-leaving");
    if (timer) clearTimeout(timer);
    setTimeout(() => toast.remove(), 240);
  };

  close.addEventListener("click", remove);
  toast.append(text, close);
  refs.toasts.appendChild(toast);

  while (refs.toasts.children.length > 4) {
    refs.toasts.firstElementChild.remove();
  }
  if (duration > 0) timer = setTimeout(remove, duration);
}

function handleApiError(error) {
  if (error?.isNetwork) {
    showToast(error.message, "error", 9000);
  } else {
    showToast(error?.message || "Сталася невідома помилка. Спробуйте ще раз.", "error", 6500);
  }
}

function setBusy(action) {
  busyAction = action;
  syncControls();
}

function closeDialog(dialog) {
  if (dialog?.open) dialog.close();
}

function syncControls() {
  const locked = !state || state.is_game_over || busyAction !== null || Boolean(state.pending_event);

  refs.inputBeans.disabled = locked;
  refs.inputPrice.disabled = locked;
  refs.btnStartShift.disabled = locked;
  refs.btnStartShift.classList.toggle("is-loading", busyAction === "shift");

  document.querySelectorAll("[data-beans-step], [data-beans-quick], [data-price-step], [data-price-quick]")
    .forEach((button) => { button.disabled = locked; });

  refs.maxDays.disabled = busyAction !== null;
  refs.btnApplyDays.disabled = busyAction !== null || !state;
  refs.btnNewGame.disabled = busyAction !== null;
  refs.btnGameoverNew.disabled = busyAction !== null;

  refs.controlsNote.hidden = Boolean(state?.is_game_over);
}

function updateSelectionHighlight(input, attr) {
  if (!state) return;
  const value = input.value.trim();
  document.querySelectorAll(`[${attr}]`).forEach((chip) => {
    chip.classList.toggle("is-selected", chip.getAttribute(attr) === value);
  });
}

function updateCostHint() {
  if (!state) return;
  const raw = refs.inputBeans.value.trim();
  const beans = Number(raw);
  const packPrice = Number(state.price_per_pack) || 0;
  if (raw === "" || !Number.isFinite(beans) || beans < 0) {
    refs.beansCostHint.textContent = "Вартість закупівлі: —";
  } else {
    refs.beansCostHint.textContent = `Вартість закупівлі: ${fmtMoney(Math.floor(beans) * packPrice)}`;
  }
  updateSelectionHighlight(refs.inputBeans, "data-beans-quick");
  updateSelectionHighlight(refs.inputPrice, "data-price-quick");
}

const previousMetrics = { budget: null, beans: null, reputation: null };

function setMetric(element, key, text) {
  if (previousMetrics[key] !== null && previousMetrics[key] !== text) {
    element.classList.remove("is-positive-pulse");
    void element.offsetWidth; // перезапуск CSS-анімації
    element.classList.add("is-positive-pulse");
  }
  previousMetrics[key] = text;
  element.textContent = text;
}

/* --------------------------------------------------------------------------
   Відображення стану
   -------------------------------------------------------------------------- */

function renderState() {
  if (!state) return;

  refs.dayBadge.textContent = `ДЕНЬ ${state.day} / ${state.max_days}`;
  refs.dayBadge.classList.toggle("is-over", state.is_game_over);

  if (document.activeElement !== refs.maxDays) {
    refs.maxDays.value = String(state.max_days);
  }

  setMetric(refs.budget, "budget", fmtMoney(state.budget));
  refs.budget.classList.toggle("is-negative", state.budget < 0);

  setMetric(refs.beans, "beans", `${fmtInt(state.beans)} порцій`);
  setMetric(refs.reputation, "reputation", fmtRep(state.reputation));

  const reputation = Math.max(0, Math.min(100, Number(state.reputation) || 0));
  refs.reputationBar.style.width = `${reputation}%`;
  refs.reputationBar.classList.toggle("is-high", reputation >= 75);
  refs.reputationBar.classList.toggle("is-low", reputation < 35);
  refs.reputationProgress.setAttribute("aria-valuenow", String(Math.round(reputation)));

  refs.packPriceLabel.textContent = `${fmtPlain(state.price_per_pack)} грн / порція`;
  updateCostHint();
  syncControls();

  renderHall();
  renderCats();
  renderFinance();
}

function renderHall() {
  const list = refs.customersList;
  list.replaceChildren();
  const lastShift = state.last_shift;

  if (!lastShift) {
    refs.shiftBannerTitle.textContent = state.is_game_over
      ? "🏁 Гру завершено"
      : "☀️ Зміна готова до відкриття";
    refs.shiftBannerSubtitle.textContent = state.is_game_over
      ? "Розпочніть нову гру, щоб знову відкрити кафе."
      : "Оберіть закупівлю зерен та встановіть ціну напою ліворуч, потім натисніть «Розпочати зміну».";
    refs.guestCountBadge.textContent = "0 гостей";

    const welcome = createElement("div", "welcome-card");
    welcome.append(
      createElement("h4", "welcome-card__title", "☕ Зала відкрита для гостей!"),
      createElement(
        "p",
        "welcome-card__text",
        "Закупуйте зерна кави та встановіть ціну чашки в панелі ліворуч, після чого натисніть «Розпочати зміну». Кожен гість отримає своє замовлення та статус обслуговування.",
      ),
    );
    list.appendChild(welcome);
    return;
  }

  const { stats, customers, event_result: eventResult } = lastShift;
  refs.shiftBannerTitle.textContent =
    `✨ Підсумки зміни Дня ${stats.day}: Виручка +${fmtMoney(stats.revenue)}`;
  refs.shiftBannerSubtitle.textContent =
    `Обслуговано: ${stats.served} з ${stats.total_guests} гостей | Подія ранку: ${eventResult ?? "—"}`;
  refs.guestCountBadge.textContent =
    `${stats.total_guests} ${pluralGuests(stats.total_guests)}`;

  customers.forEach((customer, index) => {
    const card = createElement("article", `customer-card ${customer.served ? "is-served" : "is-unserved"}`);
    card.style.animationDelay = `${Math.min(index * 35, 350)}ms`;

    const main = createElement("div", "customer-card__main");
    const avatar = createElement("span", "customer-card__avatar", customer.served ? "👤" : "🚶");
    avatar.setAttribute("aria-hidden", "true");

    const info = createElement("div", "customer-card__info");
    info.append(
      createElement("div", "customer-card__name", customer.name),
      createElement("div", "customer-card__order", `Замовлення: ☕ ${customer.drink}`),
    );
    main.append(avatar, info);

    const badge = createElement(
      "span",
      `status-badge ${customer.served ? "status-badge--served" : "status-badge--unserved"}`,
      customer.served
        ? `✓ Виконано (+${fmtNumber(customer.price)} грн)`
        : `✕ Не вистачило зерен (${Number(customer.rep_delta).toFixed(0)} ⭐)`,
    );

    card.append(main, badge);
    list.appendChild(card);
  });
}

function renderCats() {
  const grid = refs.catsGrid;
  grid.replaceChildren();

  state.cats.forEach((cat) => {
    const card = createElement("article", "cat-card");
    card.dataset.catName = cat.name;

    const head = createElement("div", "cat-card__head");
    const icon = createElement("span", "cat-card__icon", cat.icon);
    icon.setAttribute("aria-hidden", "true");
    const titleBox = createElement("div", "cat-card__title");
    titleBox.append(
      createElement("div", "cat-card__name", cat.name),
      createElement("div", "cat-card__breed", `Порода: ${cat.breed}`),
    );
    head.append(icon, titleBox);

    const mood = createElement("p", "cat-card__mood", `Настрій: ${cat.mood}`);

    const reaction = createElement("p", "cat-card__reaction");
    reaction.setAttribute("aria-live", "polite");
    const existingReaction = petReactions[cat.name];
    if (existingReaction) {
      reaction.textContent = existingReaction;
      reaction.classList.add("is-visible");
    }

    const button = createElement("button", "btn btn--secondary cat-card__btn", "Погладити котика ❤️");
    button.type = "button";
    button.dataset.action = "pet";
    button.dataset.catName = cat.name;
    button.setAttribute("aria-label", `Погладити котика ${cat.name}`);

    card.append(head, mood, reaction, button);
    grid.appendChild(card);
  });
}

function renderFinance() {
  const history = state.shift_history || [];
  const totals = history.reduce(
    (acc, item) => {
      acc.revenue += Number(item.revenue) || 0;
      acc.served += Number(item.served) || 0;
      acc.unserved += Number(item.unserved) || 0;
      acc.rep += Number(item.rep_delta) || 0;
      return acc;
    },
    { revenue: 0, served: 0, unserved: 0, rep: 0 },
  );

  refs.summaryRevenue.textContent = fmtMoney(totals.revenue);
  refs.summaryServed.textContent = fmtInt(totals.served);
  refs.summaryLost.textContent = fmtInt(totals.unserved);
  refs.summaryRep.textContent =
    `${totals.rep > 0 ? "+" : ""}${totals.rep.toFixed(1)}`;

  refs.historyBody.replaceChildren();
  history.forEach((item) => {
    const row = document.createElement("tr");
    const cells = [
      { value: `День ${item.day}` },
      { value: fmtInt(item.total_guests) },
      { value: fmtInt(item.served) },
      { value: fmtInt(item.unserved) },
      { value: fmtNumber(item.revenue) },
      {
        value: `${Number(item.rep_delta) > 0 ? "+" : ""}${Number(item.rep_delta).toFixed(1)}`,
        className: Number(item.rep_delta) > 0 ? "is-good" : Number(item.rep_delta) < 0 ? "is-bad" : "",
      },
    ];
    cells.forEach(({ value, className }) => {
      const td = createElement("td", className, value);
      row.appendChild(td);
    });
    refs.historyBody.appendChild(row);
  });

  refs.historyEmpty.hidden = history.length > 0;
}

/* --------------------------------------------------------------------------
   Вкладки
   -------------------------------------------------------------------------- */

function activateTab(name, { focus = false } = {}) {
  activeTab = name;
  refs.tabs.forEach((tab) => {
    const selected = tab.dataset.tab === name;
    tab.classList.toggle("is-active", selected);
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    if (selected && focus) tab.focus();
  });
  Object.entries(refs.panels).forEach(([key, panel]) => {
    panel.hidden = key !== name;
  });
}

function onTabKeydown(event) {
  const currentIndex = refs.tabs.findIndex((tab) => tab.dataset.tab === activeTab);
  let nextIndex = null;
  if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % refs.tabs.length;
  if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + refs.tabs.length) % refs.tabs.length;
  if (event.key === "Home") nextIndex = 0;
  if (event.key === "End") nextIndex = refs.tabs.length - 1;
  if (nextIndex === null) return;
  event.preventDefault();
  activateTab(refs.tabs[nextIndex].dataset.tab, { focus: true });
}

/* --------------------------------------------------------------------------
   Модальні вікна
   -------------------------------------------------------------------------- */

function openEventDialog(event) {
  if (!event) return;
  refs.eventTitle.textContent = event.title;
  refs.eventDescription.textContent = event.description;
  refs.eventOptions.replaceChildren();

  event.options.forEach((optionText, index) => {
    const button = createElement("button", "event-option");
    button.type = "button";
    button.dataset.choice = String(index);
    const number = createElement("span", "event-option__num", String(index + 1));
    number.setAttribute("aria-hidden", "true");
    const text = createElement("span", "event-option__text", optionText);
    button.append(number, text);
    button.addEventListener("click", () => handleEventChoice(index));
    refs.eventOptions.appendChild(button);
  });

  if (!refs.eventDialog.open) refs.eventDialog.showModal();
  refs.eventOptions.querySelector("button")?.focus();
}

function setEventButtonsDisabled(disabled) {
  refs.eventOptions.querySelectorAll("button").forEach((button) => {
    button.disabled = disabled;
  });
}

function openGameOverDialog(outcome) {
  const report = outcome.report || {};
  const victory = Boolean(outcome.victory);

  refs.gameoverIcon.textContent = victory ? "🎉" : "💀";
  refs.gameoverTitle.textContent = outcome.title || (victory ? "Перемога! 🎉" : "Банкрутство 💀");
  refs.gameoverMessage.textContent = outcome.message || "";

  const budget = report.final_budget ?? state?.budget ?? 0;
  const reputation = report.final_reputation ?? state?.reputation ?? 0;
  const days = report.days_passed ?? state?.day ?? 0;
  const beans = report.final_beans ?? state?.beans ?? 0;

  refs.gameoverBudget.textContent = fmtMoney(budget);
  refs.gameoverReputation.textContent = fmtRep(reputation);
  refs.gameoverDays.textContent = fmtInt(days);
  refs.gameoverBeans.textContent = `${fmtInt(beans)} порцій`;

  if (!refs.gameoverDialog.open) refs.gameoverDialog.showModal();
  refs.btnGameoverNew.focus();
}

function restoreGameOverFromState() {
  if (!state?.is_game_over || !state.final_report) return;
  const report = state.final_report;
  const victory = Boolean(state.victory);
  openGameOverDialog({
    victory,
    title: victory ? "Перемога! 🎉" : "Банкрутство 💀",
    message: victory
      ? `Вітаємо! Усі дні гри успішно завершено! Фінальний бюджет кафе: ${fmtMoney(report.final_budget)}. Репутація: ${Number(report.final_reputation).toFixed(1)}/100.`
      : "Гроші закінчилися! Кафе зачиняється.",
    report,
  });
}

/* --------------------------------------------------------------------------
   Дії користувача (запити до сервера)
   -------------------------------------------------------------------------- */

async function handleStartShift(event) {
  event.preventDefault();
  if (busyAction) return;
  if (!state || state.is_game_over) {
    showToast("Гру завершено. Розпочніть нову гру, щоб продовжити.", "error");
    return;
  }

  const beansRaw = refs.inputBeans.value.trim();
  const priceRaw = refs.inputPrice.value.trim();
  const beans = Number(beansRaw);
  const cupPrice = Number(priceRaw);

  if (!/^\d+$/.test(beansRaw) || !Number.isSafeInteger(beans) || beans < 0) {
    showToast("Вкажіть коректну цілу кількість порцій зерен (0 або більше).", "error");
    refs.inputBeans.focus();
    return;
  }
  if (priceRaw === "" || !Number.isFinite(cupPrice) || cupPrice <= 0) {
    showToast("Вкажіть коректну ціну чашки — додатне число.", "error");
    refs.inputPrice.focus();
    return;
  }

  setBusy("shift");
  let data = null;
  let failure = null;
  try {
    data = await api.request("/api/shift/start", {
      method: "POST",
      body: { beans, cup_price: cupPrice },
    });
  } catch (error) {
    failure = error;
  }
  setBusy(null);

  if (data) {
    state = data.state;
    renderState();
    showToast(data.message, "success");
    if (state.pending_event) openEventDialog(state.pending_event);
    return;
  }

  handleApiError(failure);
  if (failure.data?.state) {
    state = failure.data.state;
    renderState();
  }
}

async function handleEventChoice(choiceIndex) {
  if (busyAction) return;
  setBusy("choice");
  setEventButtonsDisabled(true);

  let data = null;
  let failure = null;
  try {
    data = await api.request("/api/shift/choose", {
      method: "POST",
      body: { choice_index: choiceIndex },
    });
  } catch (error) {
    failure = error;
  }

  if (data) {
    state = data.state;
    closeDialog(refs.eventDialog);
    setBusy(null);
    renderState();
    if (activeTab !== "hall") activateTab("hall");

    showToast(
      `Подія: ${data.event_result}`,
      data.game_over ? (data.game_over.victory ? "success" : "error") : "info",
      6500,
    );
    if (data.game_over) {
      openGameOverDialog(data.game_over);
    } else if (state.pending_event) {
      openEventDialog(state.pending_event);
    }
    return;
  }

  setEventButtonsDisabled(false);
  setBusy(null);
  handleApiError(failure);
  if (failure.data?.state) {
    state = failure.data.state;
    renderState();
    if (!state.pending_event) closeDialog(refs.eventDialog);
    restoreGameOverFromState();
  }
}

async function handleNewGame() {
  if (busyAction) return;

  const daysRaw = refs.maxDays.value.trim();
  const maxDays = Number(daysRaw);
  if (!/^\d+$/.test(daysRaw) || !Number.isInteger(maxDays) || maxDays < 1 || maxDays > 100) {
    showToast("Тривалість гри має бути цілим числом від 1 до 100 днів.", "error");
    refs.maxDays.focus();
    return;
  }

  setBusy("new");
  try {
    const data = await api.request("/api/game/new", {
      method: "POST",
      body: { max_days: maxDays },
    });
    state = data.state;
    petReactions = {};
    closeDialog(refs.eventDialog);
    closeDialog(refs.gameoverDialog);

    refs.inputBeans.value = "5";
    refs.inputPrice.value = "60";
    previousMetrics.budget = null;
    previousMetrics.beans = null;
    previousMetrics.reputation = null;

    renderState();
    activateTab("hall");
    showToast(data.message, "success");
  } catch (error) {
    handleApiError(error);
    if (error.data?.state) {
      state = error.data.state;
      renderState();
    }
  } finally {
    setBusy(null);
  }
}

async function handleApplyDays() {
  if (busyAction || !state) return;

  const daysRaw = refs.maxDays.value.trim();
  const days = Number(daysRaw);
  if (!/^\d+$/.test(daysRaw) || !Number.isInteger(days) || days < 1 || days > 100) {
    showToast("Будь ласка, вкажіть коректне число днів (від 1 до 100).", "error");
    refs.maxDays.value = String(state.max_days);
    refs.maxDays.focus();
    return;
  }

  setBusy("settings");
  try {
    const data = await api.request("/api/settings", {
      method: "PATCH",
      body: { max_days: days },
    });
    state = data.state;
    renderState();
    showToast(`Тривалість гри встановлено: ${days} дн.`, "success");
  } catch (error) {
    handleApiError(error);
    if (error.data?.state) {
      state = error.data.state;
      renderState();
    }
  } finally {
    setBusy(null);
  }
}

async function handlePet(catName, button) {
  button.disabled = true;
  try {
    const data = await api.request("/api/cats/pet", {
      method: "POST",
      body: { cat_name: catName },
    });
    petReactions[catName] = data.reaction;

    const card = button.closest(".cat-card");
    const reaction = card?.querySelector(".cat-card__reaction");
    if (reaction) {
      reaction.textContent = data.reaction;
      reaction.classList.remove("is-visible");
      void reaction.offsetWidth;
      reaction.classList.add("is-visible");
    }
  } catch (error) {
    handleApiError(error);
  } finally {
    button.disabled = false;
  }
}

/* --------------------------------------------------------------------------
   Обробники подій та ініціалізація
   -------------------------------------------------------------------------- */

function adjustNumericInput(input, delta, { min, max, integer = false, defaultValue }) {
  const current = Number(input.value);
  let next = (Number.isFinite(current) ? current : defaultValue) + delta;
  next = integer ? Math.round(next) : Math.round(next * 100) / 100;
  next = Math.max(min, Math.min(max, next));
  input.value = String(next);
  updateCostHint();
}

function bindEvents() {
  refs.shiftForm.addEventListener("submit", handleStartShift);

  refs.inputBeans.addEventListener("input", updateCostHint);
  refs.inputPrice.addEventListener("input", updateCostHint);

  document.querySelectorAll("[data-beans-step]").forEach((button) => {
    button.addEventListener("click", () => {
      adjustNumericInput(refs.inputBeans, Number(button.dataset.beansStep), {
        min: 0, max: 100000, integer: true, defaultValue: 0,
      });
    });
  });

  document.querySelectorAll("[data-beans-quick]").forEach((button) => {
    button.addEventListener("click", () => {
      refs.inputBeans.value = button.dataset.beansQuick;
      updateCostHint();
    });
  });

  document.querySelectorAll("[data-price-step]").forEach((button) => {
    button.addEventListener("click", () => {
      adjustNumericInput(refs.inputPrice, Number(button.dataset.priceStep), {
        min: 0.01, max: 1000000, defaultValue: 60,
      });
    });
  });

  document.querySelectorAll("[data-price-quick]").forEach((button) => {
    button.addEventListener("click", () => {
      refs.inputPrice.value = button.dataset.priceQuick;
      updateCostHint();
    });
  });

  refs.btnApplyDays.addEventListener("click", handleApplyDays);
  refs.maxDays.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      handleApplyDays();
    }
  });
  refs.btnNewGame.addEventListener("click", handleNewGame);

  refs.tabs.forEach((tab) => {
    tab.addEventListener("click", () => activateTab(tab.dataset.tab));
    tab.addEventListener("keydown", onTabKeydown);
  });

  // Кнопка «Погладити котика» (делегування подій)
  refs.catsGrid.addEventListener("click", (event) => {
    const button = event.target.closest('[data-action="pet"]');
    if (!button) return;
    handlePet(button.dataset.catName, button);
  });

  // Подію ранку не можна закрити клавішею Esc — потрібно зробити вибір
  refs.eventDialog.addEventListener("cancel", (event) => event.preventDefault());

  refs.btnGameoverNew.addEventListener("click", () => {
    closeDialog(refs.gameoverDialog);
    handleNewGame();
  });
}

async function init() {
  bindEvents();
  syncControls();
  updateCostHint();

  try {
    const data = await api.request("/api/state");
    state = data.state;
    renderState();
    if (state.pending_event) openEventDialog(state.pending_event);
    restoreGameOverFromState();
  } catch (error) {
    handleApiError(error);
    refs.customersList.replaceChildren();
    const card = createElement("div", "welcome-card");
    card.append(
      createElement("h4", "welcome-card__title", "⚠️ Сервер недоступний"),
      createElement(
        "p",
        "welcome-card__text",
        "Не вдалося отримати стан гри. Переконайтеся, що запущено «python server.py», і оновіть сторінку.",
      ),
    );
    refs.customersList.appendChild(card);
  }
}

init();
