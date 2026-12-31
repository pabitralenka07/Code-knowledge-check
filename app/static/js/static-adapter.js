"use strict";

/**
 * Client-side API adapter for static GitHub Pages deployments.
 *
 * GitHub Pages cannot run Flask or SQLite, so this script intercepts calls to
 * `/api/*` and fulfills them using static quiz JSON files (`./data/quizzes/`)
 * and browser `localStorage`. Only included in the static build — the Flask
 * backend does not load this file.
 */
(() => {
  const STORE_KEY = "codequiz_static_store_v1";
  const SESSION_KEY = "codequiz_static_session_v1";
  const DEFAULT_EXPIRY_SEC = 3600;
  const USERNAME_RE = /^[A-Za-z0-9_]{3,30}$/;

  const originalFetch = window.fetch.bind(window);
  let quizzesCache = null;

  function nowSec() {
    return Date.now() / 1000;
  }

  function randomId(prefix = "id") {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return `${prefix}_${window.crypto.randomUUID().replace(/-/g, "")}`;
    }
    return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
  }

  function shuffle(list) {
    const arr = list.slice();
    for (let i = arr.length - 1; i > 0; i -= 1) {
      const j = Math.floor(Math.random() * (i + 1));
      [arr[i], arr[j]] = [arr[j], arr[i]];
    }
    return arr;
  }

  function formatDuration(seconds) {
    const clamped = Math.max(0, Math.round(seconds));
    const mins = Math.floor(clamped / 60);
    const secs = clamped % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  async function hashPassword(password, salt) {
    const input = `${salt}:${password}`;
    if (window.crypto && window.crypto.subtle) {
      const enc = new TextEncoder().encode(input);
      const buf = await window.crypto.subtle.digest("SHA-256", enc);
      return Array.from(new Uint8Array(buf))
        .map((b) => b.toString(16).padStart(2, "0"))
        .join("");
    }
    return input;
  }

  function loadStore() {
    try {
      const raw = localStorage.getItem(STORE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          return {
            nextUserId: Number(parsed.nextUserId || 1),
            users: Array.isArray(parsed.users) ? parsed.users : [],
            attempts: Array.isArray(parsed.attempts) ? parsed.attempts : [],
          };
        }
      }
    } catch {
      // Ignore corrupt storage and reset
    }
    return { nextUserId: 1, users: [], attempts: [] };
  }

  function saveStore(store) {
    localStorage.setItem(STORE_KEY, JSON.stringify(store));
  }

  function loadSession() {
    try {
      const raw = localStorage.getItem(SESSION_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          return {
            userId: typeof parsed.userId === "number" ? parsed.userId : null,
            ownerToken: parsed.ownerToken || randomId("owner"),
            csrfToken: parsed.csrfToken || randomId("csrf"),
          };
        }
      }
    } catch {
      // Ignore corrupt session
    }
    const fresh = {
      userId: null,
      ownerToken: randomId("owner"),
      csrfToken: randomId("csrf"),
    };
    saveSession(fresh);
    return fresh;
  }

  function saveSession(sess) {
    localStorage.setItem(SESSION_KEY, JSON.stringify(sess));
  }

  function rotateSession(userId) {
    const prev = loadSession();
    const next = {
      userId,
      ownerToken: randomId("owner"),
      csrfToken: randomId("csrf"),
    };
    saveSession(next);
    return { oldOwnerToken: prev.ownerToken, next };
  }

  function jsonResponse(body, status = 200) {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }

  async function loadQuizzes() {
    if (quizzesCache) return quizzesCache;
    const manifestResp = await originalFetch("./data/quizzes/index.json");
    if (!manifestResp.ok) {
      throw new Error("Could not load static quiz manifest.");
    }
    const files = await manifestResp.json();
    const map = {};
    for (const file of files) {
      const resp = await originalFetch(`./data/quizzes/${file}`);
      if (!resp.ok) continue;
      const quiz = await resp.json();
      if (quiz && quiz.id) {
        map[quiz.id] = quiz;
      }
    }
    quizzesCache = map;
    return map;
  }

  function serializeQuestion(question, optionOrder, index) {
    const optMap = Object.fromEntries(question.options.map((o) => [o.id, o]));
    return {
      index,
      id: question.id,
      text: question.text,
      code: question.code || null,
      options: optionOrder
        .filter((id) => optMap[id])
        .map((id) => ({ id, text: optMap[id].text })),
    };
  }

  function findAttemptForOwner(store, attemptId, sess) {
    return store.attempts.find(
      (a) =>
        a.id === attemptId &&
        (sess.userId !== null
          ? a.userId === sess.userId || (a.userId === null && a.ownerToken === sess.ownerToken)
          : a.userId === null && a.ownerToken === sess.ownerToken)
    );
  }

  function claimGuestAttempts(store, userId, oldOwnerToken, newOwnerToken) {
    let changed = false;
    for (const att of store.attempts) {
      if (att.userId === null && att.ownerToken === oldOwnerToken) {
        att.userId = userId;
        att.ownerToken = newOwnerToken;
        changed = true;
      }
    }
    if (changed) saveStore(store);
  }

  function evaluateAttempt(attempt, finishedAt) {
    const score = attempt.answers.filter((a) => a.isCorrect).length;
    const total = attempt.totalQuestions;
    const pct = total > 0 ? Math.round((Math.max(0, Math.min(score, total)) / total) * 1000) / 10 : 0;
    const passed = pct >= attempt.passMark;
    const durationSec = Math.max(0, Math.round(finishedAt - attempt.startedAt));
    return { score, pct, passed, durationSec };
  }

  function finalizeIfExpired(store, attempt, now) {
    if (attempt.status !== "active") return attempt;
    const limit = typeof attempt.timeLimitSec === "number" ? attempt.timeLimitSec : DEFAULT_EXPIRY_SEC;
    if (now - attempt.startedAt <= limit) return attempt;

    const finishedAt = attempt.startedAt + limit;
    const ev = evaluateAttempt(attempt, finishedAt);
    attempt.status = "expired";
    attempt.score = ev.score;
    attempt.percentage = ev.pct;
    attempt.passed = ev.passed;
    attempt.finishedAt = finishedAt;
    attempt.durationSec = ev.durationSec;
    saveStore(store);
    return attempt;
  }

  function parseBody(options) {
    if (!options || !options.body) return {};
    try {
      return typeof options.body === "string" ? JSON.parse(options.body) : options.body;
    } catch {
      return {};
    }
  }

  function extractApiPath(input) {
    const raw = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    try {
      const url = new URL(raw, window.location.origin);
      if (url.origin === window.location.origin && url.pathname.startsWith("/api/")) {
        return url;
      }
    } catch {
      return null;
    }
    return null;
  }

  async function handleApi(url, options) {
    const method = ((options && options.method) || "GET").toUpperCase();
    const path = url.pathname;
    const sess = loadSession();
    const store = loadStore();

    // GET /api/auth/me
    if (method === "GET" && path === "/api/auth/me") {
      if (sess.userId === null) {
        return jsonResponse({ authenticated: false, user: null, csrfToken: sess.csrfToken });
      }
      const user = store.users.find((u) => u.id === sess.userId);
      if (!user) {
        const fresh = { userId: null, ownerToken: randomId("owner"), csrfToken: randomId("csrf") };
        saveSession(fresh);
        return jsonResponse({ authenticated: false, user: null, csrfToken: fresh.csrfToken });
      }
      return jsonResponse({
        authenticated: true,
        user: { id: user.id, username: user.username },
        csrfToken: sess.csrfToken,
      });
    }

    // POST /api/auth/register
    if (method === "POST" && path === "/api/auth/register") {
      const body = parseBody(options);
      const username = typeof body.username === "string" ? body.username : "";
      const password = typeof body.password === "string" ? body.password : "";
      if (!USERNAME_RE.test(username)) {
        return jsonResponse(
          { error: "Username must be 3 to 30 characters using only ASCII letters, digits, and '_'." },
          400
        );
      }
      if (password.length < 10 || password.length > 128) {
        return jsonResponse({ error: "Password must be between 10 and 128 characters." }, 400);
      }
      if (store.users.some((u) => u.username.toLowerCase() === username.toLowerCase())) {
        return jsonResponse({ error: "That username is already taken." }, 409);
      }
      const salt = randomId("salt");
      const passwordHash = await hashPassword(password, salt);
      const user = { id: store.nextUserId++, username, salt, passwordHash, createdAt: nowSec() };
      store.users.push(user);
      saveStore(store);

      const { oldOwnerToken, next } = rotateSession(user.id);
      claimGuestAttempts(store, user.id, oldOwnerToken, next.ownerToken);
      return jsonResponse({ user: { id: user.id, username: user.username }, csrfToken: next.csrfToken }, 201);
    }

    // POST /api/auth/login
    if (method === "POST" && path === "/api/auth/login") {
      const body = parseBody(options);
      const username = typeof body.username === "string" ? body.username.trim() : "";
      const password = typeof body.password === "string" ? body.password : "";
      if (!username || !password) {
        return jsonResponse({ error: "Username and password are required." }, 400);
      }
      const user = store.users.find((u) => u.username.toLowerCase() === username.toLowerCase());
      if (!user) {
        return jsonResponse({ error: "Invalid username or password." }, 401);
      }
      const checkHash = await hashPassword(password, user.salt);
      if (checkHash !== user.passwordHash) {
        return jsonResponse({ error: "Invalid username or password." }, 401);
      }
      const { oldOwnerToken, next } = rotateSession(user.id);
      claimGuestAttempts(store, user.id, oldOwnerToken, next.ownerToken);
      return jsonResponse({ user: { id: user.id, username: user.username }, csrfToken: next.csrfToken });
    }

    // POST /api/auth/logout
    if (method === "POST" && path === "/api/auth/logout") {
      const fresh = { userId: null, ownerToken: randomId("owner"), csrfToken: randomId("csrf") };
      saveSession(fresh);
      return jsonResponse({ ok: true, csrfToken: fresh.csrfToken });
    }

    // DELETE /api/auth/account
    if (method === "DELETE" && path === "/api/auth/account") {
      if (sess.userId === null) {
        return jsonResponse({ error: "Authentication required." }, 401);
      }
      store.attempts = store.attempts.filter((a) => a.userId !== sess.userId);
      store.users = store.users.filter((u) => u.id !== sess.userId);
      saveStore(store);
      const fresh = { userId: null, ownerToken: randomId("owner"), csrfToken: randomId("csrf") };
      saveSession(fresh);
      return jsonResponse({ deleted: true, csrfToken: fresh.csrfToken });
    }

    // GET /api/quizzes
    if (method === "GET" && path === "/api/quizzes") {
      const quizzes = await loadQuizzes();
      const payload = Object.values(quizzes)
        .sort((a, b) => a.title.toLowerCase().localeCompare(b.title.toLowerCase()))
        .map((q) => ({
          id: q.id,
          title: q.title,
          description: q.description,
          questionCount: q.questions.length,
          passMark: typeof q.passMark === "number" ? q.passMark : 70,
          timeLimitSec: typeof q.timeLimitSec === "number" ? q.timeLimitSec : null,
        }));
      return jsonResponse({ quizzes: payload });
    }

    // POST /api/quizzes/:quizId/start
    const startMatch = path.match(/^\/api\/quizzes\/([^/]+)\/start$/);
    if (method === "POST" && startMatch) {
      const quizId = decodeURIComponent(startMatch[1]);
      const quizzes = await loadQuizzes();
      const quiz = quizzes[quizId];
      if (!quiz) return jsonResponse({ error: "Quiz not found." }, 404);

      const questionOrder = shuffle(quiz.questions.map((q) => q.id));
      const optionOrders = {};
      for (const q of quiz.questions) {
        optionOrders[q.id] = shuffle(q.options.map((o) => o.id));
      }
      const attempt = {
        id: randomId("att"),
        userId: sess.userId,
        ownerToken: sess.ownerToken,
        quizId: quiz.id,
        quizTitle: quiz.title,
        questionOrder,
        optionOrders,
        currentIndex: 0,
        totalQuestions: quiz.questions.length,
        passMark: typeof quiz.passMark === "number" ? quiz.passMark : 70,
        timeLimitSec: typeof quiz.timeLimitSec === "number" ? quiz.timeLimitSec : null,
        status: "active",
        score: null,
        percentage: null,
        passed: null,
        startedAt: nowSec(),
        finishedAt: null,
        durationSec: null,
        answers: [],
        lastIdempotencyKey: null,
        lastAnswerResponse: null,
      };
      store.attempts.push(attempt);
      saveStore(store);

      const firstQId = questionOrder[0];
      const firstQ = quiz.questions.find((q) => q.id === firstQId);
      return jsonResponse(
        {
          attemptId: attempt.id,
          quizId: quiz.id,
          title: quiz.title,
          total: quiz.questions.length,
          passMark: attempt.passMark,
          timeLimitSec: attempt.timeLimitSec,
          startedAt: attempt.startedAt,
          elapsedSec: 0,
          question: serializeQuestion(firstQ, optionOrders[firstQId], 0),
        },
        201
      );
    }

    // GET /api/attempts/:id/current
    const currentMatch = path.match(/^\/api\/attempts\/([^/]+)\/current$/);
    if (method === "GET" && currentMatch) {
      const attemptId = decodeURIComponent(currentMatch[1]);
      let attempt = findAttemptForOwner(store, attemptId, sess);
      if (!attempt) return jsonResponse({ error: "Quiz attempt not found." }, 404);

      const now = nowSec();
      attempt = finalizeIfExpired(store, attempt, now);
      if (attempt.status !== "active") {
        return jsonResponse({
          attemptId,
          quizId: attempt.quizId,
          title: attempt.quizTitle,
          status: attempt.status,
          finished: true,
          total: attempt.totalQuestions,
          answeredCount: attempt.currentIndex,
          elapsedSec: attempt.durationSec || 0,
          timeLimitSec: attempt.timeLimitSec,
        });
      }

      const quizzes = await loadQuizzes();
      const quiz = quizzes[attempt.quizId];
      if (!quiz) return jsonResponse({ error: "Quiz definition is no longer loaded." }, 404);

      const qId = attempt.questionOrder[attempt.currentIndex];
      const question = quiz.questions.find((q) => q.id === qId);
      const elapsedSec = Math.max(0, Math.round(now - attempt.startedAt));
      return jsonResponse({
        attemptId,
        quizId: attempt.quizId,
        title: attempt.quizTitle,
        status: "active",
        finished: false,
        index: attempt.currentIndex,
        total: attempt.totalQuestions,
        passMark: attempt.passMark,
        timeLimitSec: attempt.timeLimitSec,
        elapsedSec,
        question: serializeQuestion(question, attempt.optionOrders[qId], attempt.currentIndex),
      });
    }

    // POST /api/attempts/:id/answer
    const answerMatch = path.match(/^\/api\/attempts\/([^/]+)\/answer$/);
    if (method === "POST" && answerMatch) {
      const attemptId = decodeURIComponent(answerMatch[1]);
      let attempt = findAttemptForOwner(store, attemptId, sess);
      if (!attempt) return jsonResponse({ error: "Quiz attempt not found." }, 404);

      const headers = new Headers((options && options.headers) || {});
      const idemKey = headers.get("X-Idempotency-Key");
      if (idemKey && attempt.lastIdempotencyKey === idemKey && attempt.lastAnswerResponse) {
        return jsonResponse(attempt.lastAnswerResponse);
      }

      const now = nowSec();
      attempt = finalizeIfExpired(store, attempt, now);
      if (attempt.status === "expired") {
        return jsonResponse({ error: "Quiz time limit expired.", expired: true }, 410);
      }
      if (attempt.status !== "active") {
        return jsonResponse({ error: "Quiz attempt is already finished." }, 409);
      }

      const body = parseBody(options);
      const questionId = body.question_id;
      const optionId = body.option_id;
      const quizzes = await loadQuizzes();
      const quiz = quizzes[attempt.quizId];
      if (!quiz) return jsonResponse({ error: "Quiz definition is no longer loaded." }, 404);

      const expectedQId = attempt.questionOrder[attempt.currentIndex];
      if (questionId !== expectedQId) {
        return jsonResponse({ error: "Submitted question does not match the current active question." }, 409);
      }
      const validOptions = attempt.optionOrders[questionId] || [];
      if (!validOptions.includes(optionId)) {
        return jsonResponse({ error: "Invalid option_id for this question." }, 400);
      }

      const question = quiz.questions.find((q) => q.id === questionId);
      const isCorrect = optionId === question.correctOptionId;
      attempt.currentIndex += 1;
      const finished = attempt.currentIndex >= attempt.totalQuestions;
      attempt.answers.push({ questionId, optionId, isCorrect, answeredAt: now });

      const responsePayload = {
        correct: isCorrect,
        correctOptionId: question.correctOptionId,
        explanation: question.explanation,
        finished,
        answeredCount: attempt.currentIndex,
        total: attempt.totalQuestions,
      };
      attempt.lastIdempotencyKey = idemKey || null;
      attempt.lastAnswerResponse = responsePayload;

      if (finished) {
        const ev = evaluateAttempt(attempt, now);
        attempt.status = "completed";
        attempt.score = ev.score;
        attempt.percentage = ev.pct;
        attempt.passed = ev.passed;
        attempt.finishedAt = now;
        attempt.durationSec = ev.durationSec;
      }
      saveStore(store);
      return jsonResponse(responsePayload);
    }

    // GET /api/attempts/:id/result
    const resultMatch = path.match(/^\/api\/attempts\/([^/]+)\/result$/);
    if (method === "GET" && resultMatch) {
      const attemptId = decodeURIComponent(resultMatch[1]);
      let attempt = findAttemptForOwner(store, attemptId, sess);
      if (!attempt) return jsonResponse({ error: "Quiz attempt not found." }, 404);

      attempt = finalizeIfExpired(store, attempt, nowSec());
      if (attempt.status === "active") {
        return jsonResponse({ error: "Quiz attempt is not finished yet." }, 409);
      }
      const durationSec = attempt.durationSec || 0;
      return jsonResponse({
        attemptId: attempt.id,
        quizId: attempt.quizId,
        quizTitle: attempt.quizTitle,
        score: attempt.score || 0,
        total: attempt.totalQuestions,
        percentage: attempt.percentage || 0,
        passMark: attempt.passMark,
        passed: Boolean(attempt.passed),
        durationSec,
        durationFormatted: formatDuration(durationSec),
        status: attempt.status,
        savedToDashboard: attempt.userId !== null,
        finishedAt: attempt.finishedAt || 0,
      });
    }

    // GET /api/dashboard
    if (method === "GET" && path === "/api/dashboard") {
      if (sess.userId === null) {
        return jsonResponse({ error: "Authentication required." }, 401);
      }
      const rawPage = Number.parseInt(url.searchParams.get("page") || "1", 10);
      const rawPerPage = Number.parseInt(url.searchParams.get("per_page") || "10", 10);
      const perPage = Math.min(Number.isFinite(rawPerPage) && rawPerPage >= 1 ? rawPerPage : 10, 50);

      const finished = store.attempts
        .filter((a) => a.userId === sess.userId && (a.status === "completed" || a.status === "expired"))
        .sort((a, b) => (b.finishedAt || 0) - (a.finishedAt || 0));

      const totalAttempts = finished.length;
      const totalPages = Math.max(1, Math.ceil(totalAttempts / perPage));
      const page = Math.min(Number.isFinite(rawPage) && rawPage >= 1 ? rawPage : 1, totalPages);
      const offset = (page - 1) * perPage;

      const attempts = finished.slice(offset, offset + perPage).map((a) => ({
        attemptId: a.id,
        quizId: a.quizId,
        quizTitle: a.quizTitle,
        score: a.score || 0,
        total: a.totalQuestions,
        percentage: a.percentage || 0,
        passMark: a.passMark,
        passed: Boolean(a.passed),
        durationSec: a.durationSec || 0,
        durationFormatted: formatDuration(a.durationSec || 0),
        status: a.status,
        finishedAt: a.finishedAt || 0,
      }));

      const bestMap = {};
      for (const a of finished) {
        const entry = bestMap[a.quizId] || {
          quizId: a.quizId,
          quizTitle: a.quizTitle,
          bestPercentage: 0,
          bestScore: 0,
          total: a.totalQuestions,
          attemptCount: 0,
        };
        entry.attemptCount += 1;
        if ((a.percentage || 0) >= entry.bestPercentage) {
          entry.bestPercentage = a.percentage || 0;
        }
        if ((a.score || 0) >= entry.bestScore) {
          entry.bestScore = a.score || 0;
        }
        bestMap[a.quizId] = entry;
      }
      const bestScores = Object.values(bestMap).sort((a, b) => a.quizTitle.localeCompare(b.quizTitle));

      const chartMap = {};
      const chronological = finished.slice().reverse();
      for (const a of chronological) {
        const entry = chartMap[a.quizId] || {
          quizId: a.quizId,
          quizTitle: a.quizTitle,
          points: [],
        };
        entry.points.push({ percentage: a.percentage || 0, finishedAt: a.finishedAt || 0 });
        chartMap[a.quizId] = entry;
      }

      return jsonResponse({
        attempts,
        bestScores,
        chartSeries: Object.values(chartMap),
        totalAttempts,
        page,
        perPage,
        totalPages,
      });
    }

    return jsonResponse({ error: "Not found." }, 404);
  }

  window.fetch = async (input, options) => {
    const apiUrl = extractApiPath(input);
    if (apiUrl) {
      return handleApi(apiUrl, options);
    }
    return originalFetch(input, options);
  };
})();
