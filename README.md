# 🧠 CodeQuiz — Coding Knowledge Check

[![Deploy to GitHub Pages](https://github.com/pabitralenka07/Code-knowledge-check/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/pabitralenka07/Code-knowledge-check/actions/workflows/deploy-pages.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.1.0-000000?logo=flask&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-51%20passed-1b7a4e)
![Coverage](https://img.shields.io/badge/coverage-95%25-1b7a4e)
![Type Check](https://img.shields.io/badge/mypy-strict-0f4c5c)
![Lint](https://img.shields.io/badge/ruff-passing-1b7a4e)

A full-stack, security-hardened, accessible coding quiz web application built with **Flask**, **SQLite**, and **vanilla HTML/CSS/JS** — plus a zero-backend static build for **GitHub Pages**.

🌐 **Live Demo (GitHub Pages):** [https://pabitralenka07.github.io/Code-knowledge-check/](https://pabitralenka07.github.io/Code-knowledge-check/)

---

## ✨ Features

- 📚 **4 Curated Quiz Banks (44 Questions)** — Python 3 Basics, JavaScript Fundamentals, HTML5 Essentials, and CSS3 Layout & Styling (11 questions each, with syntax-ready code snippets and explanations).
- ⏱️ **Server-Verified Timing & Scoring** — Question and option shuffling, answer grading, pass/fail evaluation, and attempt expiry are all enforced on the server (never leaking `correctOptionId` or `explanation` before submission).
- 🔁 **Idempotent & Resilient Submissions** — Uses `X-Idempotency-Key` headers so retried requests are never double-counted, plus mid-quiz session resumption.
- 👤 **Guest & Authenticated Flows** — Take quizzes immediately as a guest, then register or log in to automatically claim your guest attempts into your dashboard.
- 📊 **Progress Dashboard** — Paginated attempt history, per-quiz best scores, and an accessible inline SVG score trend chart.
- ♿ **Accessibility & UX** — Semantic HTML5 landmarks, skip link, keyboard shortcuts (`1–4` to answer, `Enter` for Next), `aria-live` announcements, `:focus-visible` outlines, automatic dark mode (`prefers-color-scheme`), and `prefers-reduced-motion` support.
- 📤 **Result Sharing** — Native Web Share API with fallback links (X, LinkedIn) and clipboard copy.
- 🗑️ **Account & Privacy** — One-step confirmed account deletion that permanently removes the user and all associated attempts (`ON DELETE CASCADE`).

---

## 🛡️ Security Highlights

- **Content Security Policy (CSP)** — `script-src 'self'`, `style-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`.
- **Hardened HTTP Headers** — `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`.
- **DOM XSS Prevention** — Zero `innerHTML` usage across the frontend; all dynamic content uses `textContent` and `createElement` / `createElementNS`.
- **CSRF Protection** — Session-bound `X-CSRF-Token` validated with `hmac.compare_digest()` on state-changing routes alongside `Content-Type: application/json` enforcement.
- **Session Hardening** — `HttpOnly`, `SameSite=Lax`, `Secure` cookies (outside debug/testing), and session rotation on login/registration to prevent session fixation.
- **Auth Defenses** — Werkzeug salted password hashing, dummy-hash timing equalization for nonexistent users, and sliding-window rate limiting per IP and username.
- **SQL Injection Prevention** — Parameterized SQLite queries everywhere with `PRAGMA foreign_keys = ON`.
- **Fail-Fast Configuration** — Refuses to start in production mode if `SECRET_KEY` is unset; validates all quiz JSON files strictly on startup.

---

## 🛠️ Tech Stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.11+, Flask 3.1.0, Werkzeug 3.1.3 |
| Database | SQLite 3 (stdlib `sqlite3`) |
| Frontend | Semantic HTML5, CSS3 (custom properties, Grid/Flexbox), Vanilla ES6+ JavaScript |
| Testing & QA | `pytest`, `pytest-cov`, `ruff`, `mypy --strict` |
| Static Hosting | GitHub Actions + GitHub Pages (`scripts/build_pages.py` + client-side adapter) |

---

## 📁 Project Structure

```text
.
├── .github/workflows/
│   └── deploy-pages.yml      # GitHub Actions workflow for GitHub Pages
├── app/
│   ├── __init__.py           # Flask app factory, CSP & security headers
│   ├── auth.py               # Hashing, CSRF, rate limiter, session helpers
│   ├── config.py             # Central constants, limits & error messages
│   ├── db.py                 # SQLite schema & parameterized queries
│   ├── quiz_loader.py        # Strict fail-fast JSON quiz bank validator
│   ├── routes_auth.py        # /api/auth/* endpoints
│   ├── routes_quiz.py        # /api/quizzes* and /api/attempts/* endpoints
│   ├── routes_dashboard.py   # /api/dashboard endpoint
│   ├── scoring.py            # Pure grading, percentage & duration logic
│   ├── data/quizzes/         # python.json, javascript.json, html.json, css.json
│   ├── static/
│   │   ├── css/styles.css    # Responsive light/dark theme stylesheet
│   │   └── js/
│   │       ├── app.js        # Main SPA logic (zero innerHTML)
│   │       └── static-adapter.js # Client-side /api/* adapter (Pages build only)
│   └── templates/
│       └── index.html        # Semantic SPA shell
├── scripts/
│   └── build_pages.py        # Builds self-contained static bundle in dist/
├── tests/                    # Unit & integration test suite (51 tests)
├── pyproject.toml            # pytest, coverage, ruff & mypy configuration
└── requirements.txt          # Pinned Python dependencies
```

---

## 🚀 Quick Start (Local Flask App)

### 1. Clone & Install

```bash
git clone https://github.com/pabitralenka07/Code-knowledge-check.git
cd Code-knowledge-check

python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Run in Development

```bash
FLASK_APP=app:create_app FLASK_DEBUG=1 flask run
```

Open `http://127.0.0.1:5000` in your browser.

### 3. Production Environment Variables

| Variable | Required | Description |
| --- | --- | --- |
| `SECRET_KEY` | **Yes** (when `FLASK_DEBUG` is off) | Cryptographically random secret used to sign session cookies. |
| `FLASK_DEBUG` | No | Set to `1` for local development only (enables dev fallback key and non-HTTPS cookies). |

---

## 🌐 GitHub Pages Static Deployment

GitHub Pages serves static files only and cannot run Flask or SQLite. This repository includes a static build pipeline that keeps the Flask backend untouched:

```bash
python3 scripts/build_pages.py
```

This generates a self-contained `dist/` bundle with relative paths, a quiz manifest (`data/quizzes/index.json`), `.nojekyll`, and `static-adapter.js` (which intercepts `/api/*` calls using the static JSON files and browser `localStorage`).

> **Note:** On the static GitHub Pages demo, accounts, quiz history, scoring, and timers run client-side in `localStorage` rather than on a Flask/SQLite server, so there is no server-verified anti-cheat or cross-device persistence.

### Enable GitHub Pages
1. Push to the `main` branch.
2. Go to **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**.
3. The **Deploy to GitHub Pages** workflow builds `dist/` and publishes the site automatically.

---

## 🔌 REST API Reference

### Authentication (`/api/auth`)

| Method | Endpoint | Auth / CSRF | Description |
| --- | --- | --- | --- |
| `GET` | `/api/auth/me` | — | Returns current session user and `csrfToken`. |
| `POST` | `/api/auth/register` | JSON + CSRF | Creates an account, rotates session, claims guest attempts. |
| `POST` | `/api/auth/login` | JSON + CSRF | Authenticates user with rate limiting & timing equalization. |
| `POST` | `/api/auth/logout` | JSON + CSRF | Clears session and issues fresh anonymous tokens. |
| `DELETE` | `/api/auth/account` | Auth + JSON + CSRF | Permanently deletes account and all saved attempts. |

### Quizzes & Attempts (`/api`)

| Method | Endpoint | Auth / CSRF | Description |
| --- | --- | --- | --- |
| `GET` | `/api/quizzes` | — | Lists available quizzes (metadata only). |
| `POST` | `/api/quizzes/<quiz_id>/start` | JSON + CSRF | Starts a shuffled attempt and returns question 1. |
| `GET` | `/api/attempts/<attempt_id>/current` | Owner | Returns current unanswered question (for Next / reload). |
| `POST` | `/api/attempts/<attempt_id>/answer` | Owner + JSON + CSRF | Grades current answer (supports `X-Idempotency-Key`). |
| `GET` | `/api/attempts/<attempt_id>/result` | Owner | Returns final server-computed score, pass/fail, and timing. |

### Dashboard (`/api`)

| Method | Endpoint | Auth / CSRF | Description |
| --- | --- | --- | --- |
| `GET` | `/api/dashboard?page=1&per_page=10` | Auth | Returns paginated history, best scores, and chart series. |

---

## ➕ Adding a New Quiz

Drop a new `.json` file into `app/data/quizzes/` following this schema — it is automatically validated at startup and included in the GitHub Pages build:

```json
{
  "id": "sql",
  "title": "SQL Essentials",
  "description": "Practice SELECT, JOINs, indexes, and aggregation.",
  "passMark": 70,
  "timeLimitSec": 300,
  "questions": [
    {
      "id": "sql-1",
      "text": "Which clause filters grouped rows after aggregation?",
      "code": "SELECT dept, COUNT(*) FROM employees GROUP BY dept ??? COUNT(*) > 5;",
      "options": [
        { "id": "a", "text": "WHERE" },
        { "id": "b", "text": "HAVING" },
        { "id": "c", "text": "ORDER BY" },
        { "id": "d", "text": "LIMIT" }
      ],
      "correctOptionId": "b",
      "explanation": "HAVING filters groups produced by GROUP BY, whereas WHERE filters individual rows before grouping."
    }
  ]
}
```

Each question must define **exactly 4 options** with unique IDs and a valid `correctOptionId`.

---

## 🧪 Testing & Code Quality

```bash
# Run full test suite with branch coverage
pytest --cov=app

# Lint check
ruff check .

# Strict static type checking
mypy
```

Current verification results:
- ✅ **pytest:** `51 passed` (95% total branch/statement coverage)
- ✅ **ruff:** All checks passed
- ✅ **mypy:** Success — 0 issues across 15 source files (`strict = true`)

---

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feat/your-feature`)
3. Run `pytest --cov=app`, `ruff check .`, and `mypy`
4. Commit your changes and open a pull request
