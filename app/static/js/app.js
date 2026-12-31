"use strict";

(() => {
  const ATTEMPT_STORAGE_KEY = "codequiz_active_attempt_id";
  const CHART_COLORS = ["#0f4c5c", "#1b7a4e", "#d97706", "#b42318", "#6d28d9"];

  const state = {
    csrfToken: "",
    user: null,
    quizzes: [],
    screen: "home",
    authMode: "login",
    activeAttempt: null, // { attemptId, quizId, title, total, passMark, timeLimitSec, startedClientMs, elapsedBaseSec, question, answered, inFlight, lastSubmission }
    timerHandle: null,
    warned30: false,
    warned10: false,
    lastResult: null,
    dashboardPage: 1,
  };

  // ---------------------------------------------------------------------------
  // DOM helpers (never use innerHTML)
  // ---------------------------------------------------------------------------

  const el = (id) => document.getElementById(id);

  function clearChildren(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function show(node) {
    node.classList.remove("hidden");
  }

  function hide(node) {
    node.classList.add("hidden");
  }

  function setAlert(message) {
    const alertBox = el("global-alert");
    if (!message) {
      alertBox.textContent = "";
      hide(alertBox);
      return;
    }
    alertBox.textContent = message;
    show(alertBox);
  }

  function announcePolite(message) {
    const announcer = el("polite-announcer");
    announcer.textContent = "";
    window.setTimeout(() => {
      announcer.textContent = message;
    }, 30);
  }

  function formatDuration(totalSec) {
    const clamped = Math.max(0, Math.floor(totalSec));
    const mins = Math.floor(clamped / 60);
    const secs = clamped % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function makeIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
  }

  // ---------------------------------------------------------------------------
  // API client
  // ---------------------------------------------------------------------------

  async function apiRequest(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = new Headers(options.headers || {});

    if (method !== "GET" && method !== "HEAD") {
      headers.set("Content-Type", "application/json");
      if (state.csrfToken) {
        headers.set("X-CSRF-Token", state.csrfToken);
      }
    }

    const fetchOptions = {
      method,
      headers,
      credentials: "same-origin",
    };

    if (method !== "GET" && method !== "HEAD") {
      fetchOptions.body = JSON.stringify(options.body !== undefined ? options.body : {});
    }

    const response = await fetch(url, fetchOptions);
    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }

    if (!response.ok) {
      const err = new Error(data.error || `Request failed (${response.status})`);
      err.status = response.status;
      err.data = data;
      throw err;
    }

    if (data && typeof data.csrfToken === "string" && data.csrfToken) {
      state.csrfToken = data.csrfToken;
    }
    return data;
  }

  // ---------------------------------------------------------------------------
  // Navigation & screen switching
  // ---------------------------------------------------------------------------

  const screens = {
    home: el("screen-home"),
    question: el("screen-question"),
    result: el("screen-result"),
    auth: el("screen-auth"),
    dashboard: el("screen-dashboard"),
  };

  function showScreen(name, focusTargetId = null) {
    state.screen = name;
    setAlert("");
    Object.entries(screens).forEach(([key, section]) => {
      if (key === name) {
        show(section);
      } else {
        hide(section);
      }
    });
    if (name !== "question") {
      stopQuestionTimer();
    }
    if (focusTargetId) {
      const target = el(focusTargetId);
      if (target) {
        target.focus();
      }
    }
  }

  function updateNav() {
    const authBtn = el("nav-auth-btn");
    const logoutBtn = el("nav-logout-btn");
    const dashBtn = el("nav-dashboard-btn");
    const badge = el("nav-user-badge");

    if (state.user) {
      hide(authBtn);
      show(logoutBtn);
      show(dashBtn);
      badge.textContent = `Signed in as ${state.user.username}`;
      show(badge);
    } else {
      show(authBtn);
      hide(logoutBtn);
      hide(dashBtn);
      badge.textContent = "";
      hide(badge);
    }
  }

  // ---------------------------------------------------------------------------
  // Home screen (Quiz picker)
  // ---------------------------------------------------------------------------

  async function loadQuizzes() {
    try {
      const data = await apiRequest("/api/quizzes");
      state.quizzes = Array.isArray(data.quizzes) ? data.quizzes : [];
      renderQuizList();
    } catch (err) {
      setAlert(err.message || "Could not load quizzes.");
    }
  }

  function renderQuizList() {
    const grid = el("quiz-list");
    clearChildren(grid);

    if (state.quizzes.length === 0) {
      const empty = document.createElement("p");
      empty.textContent = "No quizzes available.";
      grid.appendChild(empty);
      return;
    }

    state.quizzes.forEach((quiz) => {
      const card = document.createElement("article");
      card.className = "card quiz-card";

      const top = document.createElement("div");
      const title = document.createElement("h2");
      title.textContent = quiz.title;
      const desc = document.createElement("p");
      desc.textContent = quiz.description;
      top.appendChild(title);
      top.appendChild(desc);

      const meta = document.createElement("div");
      meta.className = "quiz-card-meta";

      const countChip = document.createElement("span");
      countChip.className = "meta-chip";
      countChip.textContent = `${quiz.questionCount} questions`;
      meta.appendChild(countChip);

      const passChip = document.createElement("span");
      passChip.className = "meta-chip";
      passChip.textContent = `Pass: ${quiz.passMark}%`;
      meta.appendChild(passChip);

      if (quiz.timeLimitSec) {
        const timeChip = document.createElement("span");
        timeChip.className = "meta-chip";
        timeChip.textContent = `Limit: ${formatDuration(quiz.timeLimitSec)}`;
        meta.appendChild(timeChip);
      }

      const startBtn = document.createElement("button");
      startBtn.type = "button";
      startBtn.className = "btn btn-primary";
      startBtn.textContent = "Start quiz";
      startBtn.addEventListener("click", () => startQuiz(quiz.id, startBtn));

      card.appendChild(top);
      card.appendChild(meta);
      card.appendChild(startBtn);
      grid.appendChild(card);
    });
  }

  // ---------------------------------------------------------------------------
  // Quiz flow & timers
  // ---------------------------------------------------------------------------

  async function startQuiz(quizId, triggerBtn = null) {
    if (triggerBtn) {
      triggerBtn.disabled = true;
    }
    setAlert("");
    try {
      const data = await apiRequest(`/api/quizzes/${encodeURIComponent(quizId)}/start`, {
        method: "POST",
        body: {},
      });
      sessionStorage.setItem(ATTEMPT_STORAGE_KEY, data.attemptId);
      initActiveAttempt(data);
      renderQuestionScreen();
    } catch (err) {
      setAlert(err.message || "Could not start quiz.");
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
      }
    }
  }

  function initActiveAttempt(data) {
    state.activeAttempt = {
      attemptId: data.attemptId,
      quizId: data.quizId,
      title: data.title,
      total: data.total,
      passMark: data.passMark,
      timeLimitSec: data.timeLimitSec,
      elapsedBaseSec: Number(data.elapsedSec || 0),
      syncedAtMs: Date.now(),
      question: data.question,
      answered: false,
      inFlight: false,
      lastSubmission: null,
    };
    state.warned30 = false;
    state.warned10 = false;
  }

  function stopQuestionTimer() {
    if (state.timerHandle !== null) {
      window.clearInterval(state.timerHandle);
      state.timerHandle = null;
    }
  }

  function updateTimersDisplay() {
    const attempt = state.activeAttempt;
    if (!attempt) {
      return;
    }
    const deltaSec = Math.floor((Date.now() - attempt.syncedAtMs) / 1000);
    const elapsed = Math.max(0, attempt.elapsedBaseSec + deltaSec);
    el("elapsed-display").textContent = formatDuration(elapsed);

    const countdownEl = el("countdown-display");
    if (attempt.timeLimitSec) {
      const remaining = Math.max(0, attempt.timeLimitSec - elapsed);
      countdownEl.textContent = `Left ${formatDuration(remaining)}`;
      show(countdownEl);

      if (remaining <= 30 && remaining > 10 && !state.warned30) {
        state.warned30 = true;
        countdownEl.classList.add("warning");
        announcePolite("30 seconds remaining.");
      } else if (remaining <= 10 && remaining > 0 && !state.warned10) {
        state.warned10 = true;
        countdownEl.classList.add("warning");
        announcePolite("10 seconds remaining.");
      } else if (remaining > 30) {
        countdownEl.classList.remove("warning");
      }
    } else {
      hide(countdownEl);
    }
  }

  function startQuestionTimer() {
    stopQuestionTimer();
    updateTimersDisplay();
    state.timerHandle = window.setInterval(updateTimersDisplay, 1000);
  }

  function renderQuestionScreen() {
    const attempt = state.activeAttempt;
    if (!attempt || !attempt.question) {
      return;
    }

    showScreen("question");
    startQuestionTimer();

    const q = attempt.question;
    const questionNum = q.index + 1;
    el("quiz-active-title").textContent = attempt.title;
    el("quiz-progress").textContent = `Question ${questionNum} of ${attempt.total}`;
    const pct = Math.round((q.index / attempt.total) * 100);
    el("progress-bar-fill").value = pct;

    const heading = el("question-heading");
    heading.textContent = q.text;

    const codeBlock = el("question-code-block");
    const codeEl = el("question-code");
    if (q.code) {
      codeEl.textContent = q.code;
      show(codeBlock);
    } else {
      codeEl.textContent = "";
      hide(codeBlock);
    }

    const feedbackBox = el("feedback-box");
    feedbackBox.classList.remove("correct", "incorrect");
    hide(feedbackBox);
    hide(el("answer-retry-box"));

    const optionsContainer = el("options-container");
    clearChildren(optionsContainer);

    q.options.forEach((opt, idx) => {
      const label = document.createElement("label");
      label.className = "option-label";
      label.dataset.optionId = opt.id;

      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "quiz-option";
      radio.value = opt.id;
      radio.className = "option-radio";
      radio.addEventListener("change", () => {
        submitSelectedOption(opt.id);
      });

      const keyBadge = document.createElement("span");
      keyBadge.className = "option-key";
      keyBadge.textContent = String(idx + 1);
      keyBadge.setAttribute("aria-hidden", "true");

      const textSpan = document.createElement("span");
      textSpan.className = "option-text";
      textSpan.textContent = opt.text;

      const marker = document.createElement("span");
      marker.className = "option-marker";
      marker.setAttribute("aria-hidden", "true");

      label.appendChild(radio);
      label.appendChild(keyBadge);
      label.appendChild(textSpan);
      label.appendChild(marker);
      optionsContainer.appendChild(label);
    });

    heading.focus();
  }

  function setOptionsDisabled(disabled) {
    const labels = el("options-container").querySelectorAll(".option-label");
    labels.forEach((label) => {
      if (disabled) {
        label.classList.add("disabled");
      } else {
        label.classList.remove("disabled");
      }
      const input = label.querySelector("input");
      if (input) {
        input.disabled = disabled;
      }
    });
  }

  async function submitSelectedOption(optionId, existingKey = null) {
    const attempt = state.activeAttempt;
    if (!attempt || !attempt.question || attempt.answered || attempt.inFlight) {
      return;
    }

    const questionId = attempt.question.id;
    const idempotencyKey = existingKey || makeIdempotencyKey();
    attempt.lastSubmission = { questionId, optionId, idempotencyKey };
    attempt.inFlight = true;
    setAlert("");
    hide(el("answer-retry-box"));
    setOptionsDisabled(true);

    try {
      const result = await apiRequest(
        `/api/attempts/${encodeURIComponent(attempt.attemptId)}/answer`,
        {
          method: "POST",
          headers: { "X-Idempotency-Key": idempotencyKey },
          body: { question_id: questionId, option_id: optionId },
        }
      );
      attempt.inFlight = false;
      attempt.answered = true;
      renderAnswerFeedback(optionId, result);
    } catch (err) {
      attempt.inFlight = false;
      if (err.status === 410 && err.data && err.data.expired) {
        await loadAttemptResult(attempt.attemptId, "Time limit expired. Here is your final score.");
        return;
      }
      if (err.status === 404 || err.status === 409) {
        await resumeAttempt(attempt.attemptId);
        return;
      }
      setOptionsDisabled(false);
      setAlert(err.message || "Network error submitting answer. You can retry safely.");
      show(el("answer-retry-box"));
    }
  }

  function renderAnswerFeedback(selectedOptionId, result) {
    const labels = el("options-container").querySelectorAll(".option-label");
    labels.forEach((label) => {
      const oid = label.dataset.optionId;
      const marker = label.querySelector(".option-marker");
      if (oid === result.correctOptionId) {
        label.classList.add("is-correct");
        if (marker) marker.textContent = "✓ Correct";
      } else if (oid === selectedOptionId && !result.correct) {
        label.classList.add("is-incorrect");
        if (marker) marker.textContent = "✗ Your choice";
      }
    });

    const feedbackBox = el("feedback-box");
    feedbackBox.classList.remove("correct", "incorrect");
    feedbackBox.classList.add(result.correct ? "correct" : "incorrect");

    el("feedback-status").textContent = result.correct
      ? "✓ Correct!"
      : "✗ Incorrect";
    el("feedback-explanation").textContent = result.explanation;

    const nextBtn = el("next-question-btn");
    nextBtn.textContent = result.finished ? "See results" : "Next question";
    nextBtn.disabled = false;
    show(feedbackBox);
    nextBtn.focus();
  }

  async function handleNextClick() {
    const attempt = state.activeAttempt;
    if (!attempt || attempt.inFlight) {
      return;
    }
    const nextBtn = el("next-question-btn");
    nextBtn.disabled = true;
    attempt.inFlight = true;
    setAlert("");

    try {
      const current = await apiRequest(
        `/api/attempts/${encodeURIComponent(attempt.attemptId)}/current`
      );
      attempt.inFlight = false;
      if (current.finished) {
        await loadAttemptResult(attempt.attemptId);
        return;
      }
      initActiveAttempt(current);
      renderQuestionScreen();
    } catch (err) {
      attempt.inFlight = false;
      nextBtn.disabled = false;
      setAlert(err.message || "Could not load the next question.");
    }
  }

  async function resumeAttempt(attemptId) {
    try {
      const data = await apiRequest(
        `/api/attempts/${encodeURIComponent(attemptId)}/current`
      );
      if (data.finished) {
        await loadAttemptResult(attemptId);
        return;
      }
      initActiveAttempt(data);
      renderQuestionScreen();
    } catch (err) {
      sessionStorage.removeItem(ATTEMPT_STORAGE_KEY);
      if (err.status !== 404) {
        setAlert(err.message || "Could not resume previous attempt.");
      }
      showScreen("home");
    }
  }

  // ---------------------------------------------------------------------------
  // Result & sharing screen
  // ---------------------------------------------------------------------------

  async function loadAttemptResult(attemptId, bannerMessage = "") {
    try {
      const result = await apiRequest(
        `/api/attempts/${encodeURIComponent(attemptId)}/result`
      );
      sessionStorage.removeItem(ATTEMPT_STORAGE_KEY);
      state.activeAttempt = null;
      state.lastResult = result;
      renderResultScreen(result, bannerMessage);
    } catch (err) {
      setAlert(err.message || "Could not load quiz result.");
    }
  }

  function renderResultScreen(result, bannerMessage = "") {
    showScreen("result", "result-heading");
    if (bannerMessage) {
      setAlert(bannerMessage);
    }

    el("result-quiz-title").textContent = result.quizTitle;
    el("result-score").textContent = `${result.score} / ${result.total}`;
    el("result-percentage").textContent = `${result.percentage}%`;
    el("result-time").textContent = result.durationFormatted;
    el("result-pass-mark").textContent = `${result.passMark}%`;

    const verdict = el("result-verdict");
    verdict.classList.remove("passed", "failed");
    if (result.passed) {
      verdict.classList.add("passed");
      verdict.textContent = `✓ PASSED — You met the ${result.passMark}% pass mark!`;
    } else {
      verdict.classList.add("failed");
      verdict.textContent = `✗ FAILED — ${result.passMark}% required to pass.`;
    }

    const guestCta = el("result-guest-cta");
    if (!state.user) {
      show(guestCta);
    } else {
      hide(guestCta);
    }

    hide(el("share-fallback"));
    el("copy-status").textContent = "";
  }

  function buildShareText(result) {
    const outcome = result.passed ? "PASSED" : "FAILED";
    return `I scored ${result.score}/${result.total} (${result.percentage}%) on the ${result.quizTitle} quiz (${outcome})!`;
  }

  async function handleShare() {
    const result = state.lastResult;
    if (!result) return;
    const shareText = buildShareText(result);
    const shareUrl = window.location.origin + window.location.pathname;

    if (navigator.share) {
      try {
        await navigator.share({
          title: `CodeQuiz — ${result.quizTitle}`,
          text: shareText,
          url: shareUrl,
        });
        return;
      } catch (err) {
        if (err && err.name === "AbortError") {
          return;
        }
      }
    }

    el("share-preview").textContent = `${shareText} ${shareUrl}`;
    const encodedText = encodeURIComponent(shareText);
    const encodedUrl = encodeURIComponent(shareUrl);
    el("share-x-link").href = `https://twitter.com/intent/tweet?text=${encodedText}&url=${encodedUrl}`;
    el("share-linkedin-link").href = `https://www.linkedin.com/sharing/share-offsite/?url=${encodedUrl}`;
    show(el("share-fallback"));
  }

  async function copyShareText() {
    const result = state.lastResult;
    if (!result) return;
    const text = `${buildShareText(result)} ${window.location.origin}${window.location.pathname}`;
    const statusEl = el("copy-status");
    try {
      await navigator.clipboard.writeText(text);
      statusEl.textContent = "Copied share text to clipboard.";
    } catch {
      statusEl.textContent = "Could not access clipboard; copy the text above manually.";
    }
  }

  // ---------------------------------------------------------------------------
  // Authentication screen
  // ---------------------------------------------------------------------------

  function setAuthMode(mode) {
    state.authMode = mode;
    const isLogin = mode === "login";
    el("tab-login").classList.toggle("active", isLogin);
    el("tab-login").setAttribute("aria-selected", String(isLogin));
    el("tab-register").classList.toggle("active", !isLogin);
    el("tab-register").setAttribute("aria-selected", String(!isLogin));

    el("auth-heading").textContent = isLogin ? "Log in" : "Create account";
    el("auth-submit-btn").textContent = isLogin ? "Log in" : "Create account";
    el("auth-password").setAttribute(
      "autocomplete",
      isLogin ? "current-password" : "new-password"
    );
    hide(el("auth-error"));
    el("auth-error").textContent = "";
  }

  function showAuthScreen(mode = "login") {
    setAuthMode(mode);
    showScreen("auth", "auth-heading");
  }

  async function handleAuthSubmit(event) {
    event.preventDefault();
    const errorBox = el("auth-error");
    errorBox.textContent = "";
    hide(errorBox);

    const username = el("auth-username").value.trim();
    const password = el("auth-password").value;
    const submitBtn = el("auth-submit-btn");
    submitBtn.disabled = true;

    const endpoint = state.authMode === "login" ? "/api/auth/login" : "/api/auth/register";
    try {
      const data = await apiRequest(endpoint, {
        method: "POST",
        body: { username, password },
      });
      state.user = data.user;
      el("auth-password").value = "";
      updateNav();

      if (state.lastResult) {
        await loadAttemptResult(state.lastResult.attemptId, "Signed in! Your score is saved to your dashboard.");
      } else {
        await openDashboard();
      }
    } catch (err) {
      errorBox.textContent = err.message || "Authentication failed.";
      show(errorBox);
    } finally {
      submitBtn.disabled = false;
    }
  }

  async function handleLogout() {
    try {
      await apiRequest("/api/auth/logout", { method: "POST", body: {} });
    } catch (err) {
      setAlert(err.message || "Logout error.");
    }
    state.user = null;
    updateNav();
    showScreen("home", "home-heading");
  }

  // ---------------------------------------------------------------------------
  // Dashboard & inline SVG chart
  // ---------------------------------------------------------------------------

  async function openDashboard(page = 1) {
    if (!state.user) {
      showAuthScreen("login");
      return;
    }
    state.dashboardPage = page;
    showScreen("dashboard", "dashboard-heading");
    hide(el("delete-confirm-box"));

    try {
      const data = await apiRequest(`/api/dashboard?page=${page}&per_page=10`);
      renderDashboard(data);
    } catch (err) {
      if (err.status === 401) {
        state.user = null;
        updateNav();
        showAuthScreen("login");
        return;
      }
      setAlert(err.message || "Could not load dashboard.");
    }
  }

  function renderDashboard(data) {
    el("dashboard-summary").textContent =
      `${data.totalAttempts} completed quiz attempt${data.totalAttempts === 1 ? "" : "s"}`;

    // Best scores
    const bestGrid = el("best-scores-grid");
    clearChildren(bestGrid);
    if (data.bestScores.length === 0) {
      const msg = document.createElement("p");
      msg.textContent = "Complete a quiz to see your best scores here.";
      bestGrid.appendChild(msg);
    } else {
      data.bestScores.forEach((item) => {
        const card = document.createElement("div");
        card.className = "best-score-card";
        const h3 = document.createElement("h3");
        h3.textContent = item.quizTitle;
        const val = document.createElement("p");
        val.className = "best-score-val";
        val.textContent = `${item.bestPercentage}% (${item.bestScore}/${item.total})`;
        const sub = document.createElement("p");
        sub.className = "best-score-sub";
        sub.textContent = `${item.attemptCount} attempt${item.attemptCount === 1 ? "" : "s"}`;
        card.appendChild(h3);
        card.appendChild(val);
        card.appendChild(sub);
        bestGrid.appendChild(card);
      });
    }

    // Inline SVG chart
    renderSvgChart(data.chartSeries || []);

    // Attempts table
    const tbody = el("attempts-tbody");
    clearChildren(tbody);
    if (data.attempts.length === 0) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 6;
      cell.textContent = "No completed attempts yet.";
      row.appendChild(cell);
      tbody.appendChild(row);
    } else {
      data.attempts.forEach((att) => {
        const tr = document.createElement("tr");

        const tdQuiz = document.createElement("td");
        tdQuiz.textContent = att.quizTitle;

        const tdDate = document.createElement("td");
        tdDate.textContent = att.finishedAt
          ? new Date(att.finishedAt * 1000).toLocaleString()
          : "—";

        const tdScore = document.createElement("td");
        tdScore.textContent = `${att.score}/${att.total}`;

        const tdPct = document.createElement("td");
        tdPct.textContent = `${att.percentage}%`;

        const tdTime = document.createElement("td");
        tdTime.textContent = att.durationFormatted;

        const tdResult = document.createElement("td");
        const pill = document.createElement("span");
        pill.className = `status-pill ${att.passed ? "passed" : "failed"}`;
        pill.textContent = att.passed ? "PASSED" : "FAILED";
        tdResult.appendChild(pill);

        tr.appendChild(tdQuiz);
        tr.appendChild(tdDate);
        tr.appendChild(tdScore);
        tr.appendChild(tdPct);
        tr.appendChild(tdTime);
        tr.appendChild(tdResult);
        tbody.appendChild(tr);
      });
    }

    const pagination = el("pagination-controls");
    if (data.totalPages > 1) {
      show(pagination);
      el("page-info").textContent = `Page ${data.page} of ${data.totalPages}`;
      el("page-prev-btn").disabled = data.page <= 1;
      el("page-next-btn").disabled = data.page >= data.totalPages;
    } else {
      hide(pagination);
    }
  }

  function renderSvgChart(series) {
    const container = el("chart-container");
    const legend = el("chart-legend");
    clearChildren(container);
    clearChildren(legend);

    const hasPoints = series.some((s) => s.points && s.points.length > 0);
    if (!hasPoints) {
      const empty = document.createElement("p");
      empty.textContent = "Complete at least one quiz to plot your score trend.";
      container.appendChild(empty);
      return;
    }

    const svgNs = "http://www.w3.org/2000/svg";
    const width = 640;
    const height = 220;
    const padLeft = 42;
    const padRight = 18;
    const padTop = 16;
    const padBottom = 28;
    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;

    const svg = document.createElementNS(svgNs, "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("class", "chart-svg");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Line chart of quiz score percentages over attempts");

    const title = document.createElementNS(svgNs, "title");
    title.textContent = "Quiz Score Percentages Over Attempts";
    svg.appendChild(title);

    // Horizontal grid lines at 0, 50, 70 (pass mark reference), 100
    [0, 50, 70, 100].forEach((pctVal) => {
      const y = padTop + plotH - (pctVal / 100) * plotH;
      const line = document.createElementNS(svgNs, "line");
      line.setAttribute("x1", String(padLeft));
      line.setAttribute("x2", String(width - padRight));
      line.setAttribute("y1", String(y));
      line.setAttribute("y2", String(y));
      line.setAttribute("stroke", "currentColor");
      line.setAttribute("stroke-opacity", pctVal === 70 ? "0.45" : "0.18");
      if (pctVal === 70) {
        line.setAttribute("stroke-dasharray", "4 4");
      }
      svg.appendChild(line);

      const label = document.createElementNS(svgNs, "text");
      label.setAttribute("x", String(padLeft - 6));
      label.setAttribute("y", String(y + 4));
      label.setAttribute("text-anchor", "end");
      label.setAttribute("font-size", "11");
      label.setAttribute("fill", "currentColor");
      label.textContent = `${pctVal}%`;
      svg.appendChild(label);
    });

    const maxPoints = Math.max(...series.map((s) => s.points.length), 1);

    series.forEach((quizSeries, sIdx) => {
      const color = CHART_COLORS[sIdx % CHART_COLORS.length];
      const pts = quizSeries.points || [];
      if (pts.length === 0) return;

      const coords = pts.map((pt, idx) => {
        const x =
          maxPoints === 1
            ? padLeft + plotW / 2
            : padLeft + (idx / (maxPoints - 1)) * plotW;
        const y = padTop + plotH - (Math.max(0, Math.min(100, pt.percentage)) / 100) * plotH;
        return { x, y, pct: pt.percentage };
      });

      if (coords.length > 1) {
        const polyline = document.createElementNS(svgNs, "polyline");
        polyline.setAttribute("fill", "none");
        polyline.setAttribute("stroke", color);
        polyline.setAttribute("stroke-width", "2.5");
        polyline.setAttribute(
          "points",
          coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ")
        );
        svg.appendChild(polyline);
      }

      coords.forEach((c, idx) => {
        const circle = document.createElementNS(svgNs, "circle");
        circle.setAttribute("cx", c.x.toFixed(1));
        circle.setAttribute("cy", c.y.toFixed(1));
        circle.setAttribute("r", "4.5");
        circle.setAttribute("fill", color);
        const ptTitle = document.createElementNS(svgNs, "title");
        ptTitle.textContent = `${quizSeries.quizTitle} #${idx + 1}: ${c.pct}%`;
        circle.appendChild(ptTitle);
        svg.appendChild(circle);
      });

      const legItem = document.createElement("span");
      legItem.className = "legend-item";
      const swatch = document.createElementNS(svgNs, "svg");
      swatch.setAttribute("width", "12");
      swatch.setAttribute("height", "12");
      swatch.setAttribute("aria-hidden", "true");
      const rect = document.createElementNS(svgNs, "rect");
      rect.setAttribute("width", "12");
      rect.setAttribute("height", "12");
      rect.setAttribute("rx", "3");
      rect.setAttribute("fill", color);
      swatch.appendChild(rect);
      const legText = document.createElement("span");
      legText.textContent = quizSeries.quizTitle;
      legItem.appendChild(swatch);
      legItem.appendChild(legText);
      legend.appendChild(legItem);
    });

    container.appendChild(svg);
  }

  async function handleAccountDelete() {
    const confirmBtn = el("confirm-delete-btn");
    confirmBtn.disabled = true;
    try {
      await apiRequest("/api/auth/account", { method: "DELETE", body: {} });
      state.user = null;
      state.lastResult = null;
      sessionStorage.removeItem(ATTEMPT_STORAGE_KEY);
      updateNav();
      showScreen("home", "home-heading");
      announcePolite("Your account and saved scores have been deleted.");
    } catch (err) {
      setAlert(err.message || "Could not delete account.");
    } finally {
      confirmBtn.disabled = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Event bindings & keyboard navigation
  // ---------------------------------------------------------------------------

  function bindEvents() {
    el("brand-btn").addEventListener("click", () => {
      showScreen("home", "home-heading");
    });
    el("nav-home-btn").addEventListener("click", () => {
      showScreen("home", "home-heading");
    });
    el("nav-dashboard-btn").addEventListener("click", () => {
      openDashboard(1);
    });
    el("nav-auth-btn").addEventListener("click", () => {
      showAuthScreen("login");
    });
    el("nav-logout-btn").addEventListener("click", handleLogout);

    el("next-question-btn").addEventListener("click", handleNextClick);
    el("retry-answer-btn").addEventListener("click", () => {
      const attempt = state.activeAttempt;
      if (attempt && attempt.lastSubmission) {
        submitSelectedOption(
          attempt.lastSubmission.optionId,
          attempt.lastSubmission.idempotencyKey
        );
      }
    });

    el("retry-quiz-btn").addEventListener("click", () => {
      if (state.lastResult) {
        startQuiz(state.lastResult.quizId, el("retry-quiz-btn"));
      }
    });
    el("choose-quiz-btn").addEventListener("click", () => {
      showScreen("home", "home-heading");
    });
    el("share-result-btn").addEventListener("click", handleShare);
    el("copy-share-btn").addEventListener("click", copyShareText);
    el("result-login-btn").addEventListener("click", () => {
      showAuthScreen("login");
    });

    el("tab-login").addEventListener("click", () => setAuthMode("login"));
    el("tab-register").addEventListener("click", () => setAuthMode("register"));
    el("auth-form").addEventListener("submit", handleAuthSubmit);
    el("auth-cancel-btn").addEventListener("click", () => {
      showScreen("home", "home-heading");
    });

    el("dashboard-new-quiz-btn").addEventListener("click", () => {
      showScreen("home", "home-heading");
    });
    el("page-prev-btn").addEventListener("click", () => {
      if (state.dashboardPage > 1) {
        openDashboard(state.dashboardPage - 1);
      }
    });
    el("page-next-btn").addEventListener("click", () => {
      openDashboard(state.dashboardPage + 1);
    });

    el("delete-account-btn").addEventListener("click", () => {
      show(el("delete-confirm-box"));
    });
    el("cancel-delete-btn").addEventListener("click", () => {
      hide(el("delete-confirm-box"));
    });
    el("confirm-delete-btn").addEventListener("click", handleAccountDelete);

    document.addEventListener("keydown", (event) => {
      if (state.screen !== "question" || !state.activeAttempt || !state.activeAttempt.question) {
        return;
      }
      const tag = event.target && event.target.tagName ? event.target.tagName.toUpperCase() : "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
        // Allow 1-4 only if focus isn't in a text field; for radio inputs, let 1-4 work too
        const inputType = event.target.type ? event.target.type.toLowerCase() : "";
        if (tag !== "INPUT" || inputType !== "radio") {
          return;
        }
      }

      if (!state.activeAttempt.answered && ["1", "2", "3", "4"].includes(event.key)) {
        const idx = Number(event.key) - 1;
        const opt = state.activeAttempt.question.options[idx];
        if (opt) {
          event.preventDefault();
          const radio = el("options-container").querySelectorAll(".option-radio")[idx];
          if (radio && !radio.disabled) {
            radio.checked = true;
            submitSelectedOption(opt.id);
          }
        }
      } else if (
        state.activeAttempt.answered &&
        event.key === "Enter" &&
        event.target !== el("next-question-btn") &&
        tag !== "BUTTON" &&
        tag !== "A"
      ) {
        event.preventDefault();
        handleNextClick();
      }
    });
  }

  // ---------------------------------------------------------------------------
  // Bootstrap
  // ---------------------------------------------------------------------------

  async function init() {
    bindEvents();
    try {
      const me = await apiRequest("/api/auth/me");
      state.user = me.authenticated ? me.user : null;
      state.csrfToken = me.csrfToken || "";
    } catch {
      state.user = null;
    }
    updateNav();
    await loadQuizzes();

    const savedAttemptId = sessionStorage.getItem(ATTEMPT_STORAGE_KEY);
    if (savedAttemptId) {
      await resumeAttempt(savedAttemptId);
    } else {
      showScreen("home");
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
