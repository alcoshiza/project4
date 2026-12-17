#!/usr/bin/env python3
"""Веб-сервер Cat Café Manager.

Сервер віддає статичні файли (HTML/CSS/JS) та REST API, який обробляє
ігрову логіку симулятора котячого кафе й повертає клієнту JSON-результат.
Кожен відвідувач отримує окрему ігрову сесію (cookie `catcafe_sid`).

Запуск:
    python server.py [--host 127.0.0.1] [--port 8000] [--open]
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

from engine import GameEngine
from interfaces import IEvent
from services import FileLoggerService, JsonStorageService

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
COOKIE_NAME = "catcafe_sid"
SESSION_TTL_SECONDS = 24 * 60 * 60
MAX_BODY_BYTES = 64 * 1024
MAX_DAYS_LIMIT = 100
MAX_BEANS_PURCHASE = 100_000
MAX_CUP_PRICE = 1_000_000.0

# Кумедні реакції котиків на пестощі (обробляються на сервері).
CAT_REACTIONS: Dict[str, str] = {
    "Барсік": "Барсік солодко позіхнув, витягнув пухнасте пузико та знову заснув 💤",
    "Скумбрія": "Скумбрія потерлася об ногу і тихо замуркотіла: «А де рибка? Хоч кусочок!» 🐟",
    "Прікол": "Прікол зробив потрійне сальто, вкусив за шнурок і побіг за уявним метеликом ⚡",
    "Люся": "Люся дозволила торкнутися своєї королівської шерсті й з гідністю замуркотіла 👑",
    "Тузік": "Тузік віддав честь хвостом і гордо загарчав у бік вхідних дверей 🐕",
    "Шарік": "Шарік перекотився на спинку, як пухнастий колобок, і підставив животик ❤️",
    "Кульок": "Кульок радісно заліз у найближчий паперовий пакет і голосно зашелестів 🛍️",
}


class ApiError(Exception):
    """Помилка API, яка перетворюється на JSON-відповідь із відповідним статусом."""

    def __init__(self, status: int, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.extra = extra or {}


def _require_int(value: Any, field: str, minimum: Optional[int] = None,
                 maximum: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Поле «{field}» має бути цілим числом.")
    if minimum is not None and value < minimum:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Поле «{field}» має бути не менше {minimum}.")
    if maximum is not None and value > maximum:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Поле «{field}» має бути не більше {maximum}.")
    return value


def _require_number(value: Any, field: str, minimum_exclusive: Optional[float] = None,
                    minimum_inclusive: Optional[float] = None,
                    maximum: Optional[float] = None) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(float(value))):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Поле «{field}» має бути числом.")
    number = float(value)
    if minimum_exclusive is not None and number <= minimum_exclusive:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Поле «{field}» має бути більше {minimum_exclusive}.")
    if minimum_inclusive is not None and number < minimum_inclusive:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Поле «{field}» має бути не менше {minimum_inclusive}.")
    if maximum is not None and number > maximum:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Поле «{field}» має бути не більше {maximum}.")
    return number


@dataclass
class GameSession:
    """Стан однієї ігрової сесії (одного гравця)."""

    engine: GameEngine
    report_path: Path
    lock: threading.RLock = field(default_factory=threading.RLock)
    pending_event: Optional[IEvent] = None
    pending_cup_price: Optional[float] = None
    game_over: bool = False
    victory: bool = False
    final_report: Optional[Dict[str, Any]] = None
    last_access: float = field(default_factory=time.time)

    def reset(self, max_days: Optional[int] = None) -> None:
        self.engine.init_game(max_days=max_days)
        self.pending_event = None
        self.pending_cup_price = None
        self.game_over = False
        self.victory = False
        self.final_report = None

    def finish_game(self, victory: bool) -> Dict[str, Any]:
        self.game_over = True
        self.victory = victory
        self.final_report = self.engine.save_final_report(str(self.report_path))
        return self.final_report

    def snapshot(self) -> Dict[str, Any]:
        """Серіалізований стан гри для клієнта."""
        engine = self.engine
        state = engine.state
        last_shift = None
        if engine.last_shift_stats:
            last_shift = {
                "stats": dict(engine.last_shift_stats),
                "customers": [dict(c) for c in engine.last_shift_customers],
                "event_result": engine.last_event_result,
            }
        pending_event = None
        if self.pending_event is not None:
            pending_event = {
                "title": self.pending_event.title,
                "description": self.pending_event.description,
                "options": list(self.pending_event.options),
                "cup_price": self.pending_cup_price,
            }
        return {
            "day": state.current_day,
            "max_days": state.max_days,
            "budget": round(state.budget.value, 2),
            "beans": state.beans.count,
            "reputation": state.reputation.value,
            "price_per_pack": engine.price_per_pack,
            "is_bankrupt": state.is_bankrupt,
            "is_game_over": self.game_over,
            "victory": self.victory,
            "cats": [dict(c) for c in engine.resident_cats],
            "last_shift": last_shift,
            "shift_history": [dict(h) for h in engine.shift_history],
            "pending_event": pending_event,
            "final_report": dict(self.final_report) if self.final_report else None,
        }


class SessionManager:
    """Потокобезпечне сховище ігрових сесій у пам'яті процесу."""

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self.data_dir = self.base_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.report_path = self.data_dir / "report.json"
        self._storage = JsonStorageService()
        self._logger = FileLoggerService(str(self.base_dir / "app.log"))
        self._sessions: Dict[str, GameSession] = {}
        self._lock = threading.Lock()

    def _prune(self) -> None:
        now = time.time()
        expired = [token for token, s in self._sessions.items()
                   if now - s.last_access > SESSION_TTL_SECONDS]
        for token in expired:
            del self._sessions[token]

    def create(self) -> Tuple[str, GameSession]:
        engine = GameEngine(
            storage=self._storage,
            logger=self._logger,
            config_path=str(self.config_path),
        )
        session = GameSession(engine=engine, report_path=self.report_path)
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._prune()
            self._sessions[token] = session
        return token, session

    def get(self, token: Optional[str]) -> Optional[GameSession]:
        if not token:
            return None
        with self._lock:
            session = self._sessions.get(token)
            if session is not None:
                session.last_access = time.time()
            return session

    def close(self) -> None:
        """Звільняє ресурси менеджера сесій (файловий обробник логів)."""
        self._logger.close()


# --------------------------------------------------------------------------
# Обробники API (бізнес-логіка запитів)
# --------------------------------------------------------------------------

def api_health(_session: GameSession, _body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    return HTTPStatus.OK, {"status": "ok"}


def api_get_state(session: GameSession, _body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    with session.lock:
        return HTTPStatus.OK, {"state": session.snapshot()}


def api_new_game(session: GameSession, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    max_days = body.get("max_days")
    if max_days is not None:
        max_days = _require_int(max_days, "max_days", minimum=1, maximum=MAX_DAYS_LIMIT)
    with session.lock:
        session.reset(max_days=max_days)
        return HTTPStatus.OK, {"state": session.snapshot(), "message": "Нову гру розпочато!"}


def api_update_settings(session: GameSession, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    if "max_days" not in body:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Вкажіть поле «max_days».")
    max_days = _require_int(body["max_days"], "max_days", minimum=1, maximum=MAX_DAYS_LIMIT)
    with session.lock:
        session.engine.set_max_days(max_days)
        return HTTPStatus.OK, {"state": session.snapshot()}


def api_start_shift(session: GameSession, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    if "beans" not in body:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Вкажіть кількість зерен для закупівлі (поле «beans»).")
    if "cup_price" not in body:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Вкажіть ціну чашки (поле «cup_price»).")

    beans = _require_int(body["beans"], "beans", minimum=0, maximum=MAX_BEANS_PURCHASE)
    cup_price_raw = _require_number(body["cup_price"], "cup_price",
                                    minimum_exclusive=0.0, maximum=MAX_CUP_PRICE)
    cup_price = round(cup_price_raw, 2)
    if cup_price <= 0:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Ціна чашки має бути додатним числом (мінімум 0.01 грн).")

    with session.lock:
        if session.game_over:
            raise ApiError(HTTPStatus.CONFLICT, "Гру завершено. Розпочніть нову гру, щоб продовжити.",
                           {"state": session.snapshot()})
        if session.pending_event is not None:
            raise ApiError(HTTPStatus.CONFLICT, "Спочатку оберіть варіант дій у ранковій події.",
                           {"state": session.snapshot()})

        success, message = session.engine.buy_supplies(beans)
        if not success:
            raise ApiError(HTTPStatus.CONFLICT, message, {"state": session.snapshot()})

        event = session.engine.get_random_event()
        session.pending_event = event
        session.pending_cup_price = cup_price
        return HTTPStatus.OK, {"message": message, "state": session.snapshot()}


def api_choose_event(session: GameSession, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    if "choice_index" not in body:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Вкажіть індекс вибраного варіанта (поле «choice_index»).")

    with session.lock:
        if session.game_over:
            raise ApiError(HTTPStatus.CONFLICT, "Гру завершено. Розпочніть нову гру, щоб продовжити.",
                           {"state": session.snapshot()})
        event = session.pending_event
        if event is None:
            raise ApiError(HTTPStatus.CONFLICT, "Зараз немає активної події. Розпочніть зміну.",
                           {"state": session.snapshot()})

        options_count = len(event.options)
        choice_index = _require_int(body["choice_index"], "choice_index")
        if not 0 <= choice_index < options_count:
            raise ApiError(HTTPStatus.BAD_REQUEST,
                           f"Некоректний варіант вибору. Доступні індекси: 0–{options_count - 1}.",
                           {"state": session.snapshot()})

        cup_price = session.pending_cup_price if session.pending_cup_price is not None else 0.0
        engine = session.engine

        event_result = engine.process_event_choice(event, choice_index)
        session.pending_event = None
        session.pending_cup_price = None

        outcome: Optional[Dict[str, Any]] = None
        if engine.state.is_bankrupt:
            report = session.finish_game(victory=False)
            outcome = {
                "victory": False,
                "reason": "bankruptcy",
                "title": "Банкрутство 💀",
                "message": "Гроші закінчилися! Кафе зачиняється.",
                "report": report,
            }
            return HTTPStatus.OK, {
                "event_result": event_result,
                "state": session.snapshot(),
                "game_over": outcome,
            }

        engine.simulate_day(cup_price)

        if engine.state.is_bankrupt:
            report = session.finish_game(victory=False)
            outcome = {
                "victory": False,
                "reason": "bankruptcy",
                "title": "Банкрутство 💀",
                "message": "Гроші закінчилися! Кафе зачиняється.",
                "report": report,
            }
        elif engine.state.current_day >= engine.state.max_days:
            report = session.finish_game(victory=True)
            outcome = {
                "victory": True,
                "reason": "completed",
                "title": "Перемога! 🎉",
                "message": (
                    "Вітаємо! Усі дні гри успішно завершено! "
                    f"Фінальний бюджет кафе: {engine.state.budget.value:.2f} грн. "
                    f"Репутація: {engine.state.reputation.value}/100."
                ),
                "report": report,
            }
        else:
            engine.next_day()

        return HTTPStatus.OK, {
            "event_result": event_result,
            "state": session.snapshot(),
            "game_over": outcome,
        }


def api_pet_cat(session: GameSession, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    cat_name = body.get("cat_name")
    if not isinstance(cat_name, str) or not cat_name.strip():
        raise ApiError(HTTPStatus.BAD_REQUEST, "Вкажіть ім'я котика (поле «cat_name»).")
    cat_name = cat_name.strip()
    with session.lock:
        known_names = {cat["name"] for cat in session.engine.resident_cats}
        if cat_name not in known_names:
            raise ApiError(HTTPStatus.NOT_FOUND, "Котика з таким ім'ям не знайдено в кафе.")
        reaction = CAT_REACTIONS.get(cat_name, f"Кіт {cat_name} задоволено муркоче!")
        return HTTPStatus.OK, {"cat_name": cat_name, "reaction": reaction}


# --------------------------------------------------------------------------
# HTTP-обробник
# --------------------------------------------------------------------------

ROUTES = {
    ("GET", "/api/health"): api_health,
    ("GET", "/api/state"): api_get_state,
    ("POST", "/api/game/new"): api_new_game,
    ("PATCH", "/api/settings"): api_update_settings,
    ("POST", "/api/shift/start"): api_start_shift,
    ("POST", "/api/shift/choose"): api_choose_event,
    ("POST", "/api/cats/pet"): api_pet_cat,
}
API_PATHS = {path for _, path in ROUTES}


class CatCafeRequestHandler(SimpleHTTPRequestHandler):
    """Обробник статичних файлів і JSON API."""

    server_version = "CatCafeServer/2.0"
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
    }

    # Атрибути, що виставляються на кожен запит
    _pending_cookie: Optional[str] = None

    @property
    def manager(self) -> SessionManager:
        return self.server.session_manager  # type: ignore[attr-defined]

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    # ---- службові методи ----

    def _get_session(self) -> Tuple[GameSession, bool]:
        """Повертає сесію з cookie або створює нову. Друге значення — чи створено щойно."""
        token: Optional[str] = None
        raw_cookie = self.headers.get("Cookie", "")
        if raw_cookie:
            try:
                cookie = SimpleCookie()
                cookie.load(raw_cookie)
                if COOKIE_NAME in cookie:
                    token = cookie[COOKIE_NAME].value
            except Exception:
                token = None
        session = self.manager.get(token)
        if session is not None:
            return session, False
        new_token, new_session = self.manager.create()
        self._pending_cookie = f"{COOKIE_NAME}={new_token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"
        return new_session, True

    def _read_json_body(self) -> Dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return {}
        try:
            length = int(length_header)
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Некоректний заголовок Content-Length.")
        if length < 0 or length > MAX_BODY_BYTES:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Занадто великий розмір запиту.")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Некоректний JSON у тілі запиту.")
        if not isinstance(data, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Тіло запиту має бути JSON-об'єктом.")
        return data

    def _send_json(self, status: int, payload: Dict[str, Any],
                   extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self._pending_cookie:
            self.send_header("Set-Cookie", self._pending_cookie)
            self._pending_cookie = None
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _handle_api(self, method: str, path: str) -> None:
        try:
            lookup_method = "GET" if method == "HEAD" else method
            route = ROUTES.get((lookup_method, path))
            if route is None:
                if path in API_PATHS:
                    allowed = sorted(m for m, p in ROUTES if p == path)
                    raise ApiError(
                        HTTPStatus.METHOD_NOT_ALLOWED,
                        f"Метод {method} не підтримується для {path}.",
                        {"allowed": allowed},
                    )
                raise ApiError(HTTPStatus.NOT_FOUND, "API-маршрут не знайдено.")

            session, _created = self._get_session()
            body = self._read_json_body() if method in ("POST", "PATCH", "PUT") else {}
            status, payload = route(session, body)
            self._send_json(status, payload)
        except ApiError as exc:
            headers: Dict[str, str] = {}
            allowed = exc.extra.get("allowed")
            if exc.status == HTTPStatus.METHOD_NOT_ALLOWED and allowed:
                headers["Allow"] = ", ".join(allowed)
            payload = {"error": exc.message}
            payload.update({k: v for k, v in exc.extra.items() if k != "allowed"})
            self._send_json(exc.status, payload, headers)
        except Exception:
            traceback.print_exc()
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "Внутрішня помилка сервера. Спробуйте ще раз."})

    # ---- HTTP-методи ----

    def _dispatch(self, method: str) -> None:
        self._pending_cookie = None
        path = urlsplit(self.path).path
        if path == "/api" or path.startswith("/api/"):
            self._handle_api(method, path)
            return
        if method in ("GET", "HEAD"):
            super().do_GET() if method == "GET" else super().do_HEAD()
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Ресурс не знайдено."})

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def end_headers(self) -> None:
        # Не кешуємо статику під час розробки, щоб зміни було видно одразу.
        if not (urlsplit(self.path).path or "").startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if os.environ.get("CATCAFE_QUIET") == "1":
            return
        super().log_message(fmt, *args)


class CatCafeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], base_dir: Path = BASE_DIR):
        self.session_manager = SessionManager(base_dir)
        super().__init__(server_address, CatCafeRequestHandler)

    def server_close(self) -> None:
        super().server_close()
        self.session_manager.close()


def create_server(host: str = "127.0.0.1", port: int = 8000,
                  base_dir: Path = BASE_DIR) -> CatCafeServer:
    return CatCafeServer((host, port), base_dir=base_dir)


def _configure_console() -> None:
    """Робить вивід у консоль стійким до кодувань Windows (cp1251/cp866)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(errors="replace")
        except Exception:
            pass


def main() -> None:
    _configure_console()
    parser = argparse.ArgumentParser(description="Веб-сервер Cat Café Manager")
    parser.add_argument("--host", default="127.0.0.1", help="Адреса для прив'язки (типово 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Порт сервера (типово 8000)")
    parser.add_argument("--open", action="store_true", help="Відкрити застосунок у браузері після запуску")
    args = parser.parse_args()

    try:
        server = create_server(args.host, args.port, BASE_DIR)
    except OSError as exc:
        print(f"❌ Не вдалося запустити сервер на {args.host}:{args.port}: {exc}")
        raise SystemExit(1)

    host, port = server.server_address[:2]
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/"
    print("🐾 Cat Café Manager — веб-сервер запущено")
    print(f"   Локальна адреса: {url}")
    print("   Натисніть Ctrl+C, щоб зупинити сервер.")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер зупинено. До зустрічі! 🐾")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
