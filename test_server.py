"""Інтеграційні тести REST API вебсервера Cat Café Manager.

Запуск:
    python -m unittest test_server -v
"""

import http.cookiejar
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from server import BASE_DIR, create_server


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        os.environ["CATCAFE_QUIET"] = "1"
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self.tmp_dir.name)
        data_dir = self.base_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy(BASE_DIR / "data" / "config.json", data_dir / "config.json")

        self.server = create_server("127.0.0.1", 0, base_dir=self.base_dir)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = self._new_opener()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp_dir.cleanup()

    @staticmethod
    def _new_opener():
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def request(self, method, path, body=None, raw=None, opener=None, headers=None):
        opener = opener or self.opener
        url = self.base_url + path
        data = None
        req_headers = dict(headers or {})
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode("utf-8")
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with opener.open(request, timeout=10) as response:
                status = response.status
                resp_headers = response.headers
                payload = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            resp_headers = exc.headers
            payload = exc.read()
            exc.close()

        content_type = resp_headers.get("Content-Type", "")
        if "application/json" in content_type:
            parsed = json.loads(payload.decode("utf-8"))
        else:
            parsed = payload.decode("utf-8")
        return status, resp_headers, parsed

    def get_state(self, opener=None):
        status, _headers, data = self.request("GET", "/api/state", opener=opener)
        self.assertEqual(status, 200)
        return data["state"]


class TestStaticFiles(ServerTestCase):
    def test_root_serves_html(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("Cat Café Manager", body)
        self.assertIn('src="js/app.js"', body)

    def test_js_and_css_served(self):
        status, headers, body = self.request("GET", "/js/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        self.assertIn("/api/shift/start", body)

        status, headers, _body = self.request("GET", "/css/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("Content-Type", ""))

    def test_health(self):
        status, _headers, data = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"status": "ok"})

    def test_unknown_api_returns_json_404(self):
        status, _headers, data = self.request("GET", "/api/unknown")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_wrong_method_returns_405(self):
        status, headers, data = self.request("POST", "/api/state", body={})
        self.assertEqual(status, 405)
        self.assertIn("GET", headers.get("Allow", ""))
        self.assertIn("error", data)


class TestGameApi(ServerTestCase):
    def test_state_creates_session_cookie(self):
        status, headers, data = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertIn("catcafe_sid", headers.get("Set-Cookie", ""))
        state = data["state"]
        self.assertEqual(state["day"], 1)
        self.assertEqual(state["max_days"], 5)
        self.assertEqual(state["budget"], 2500.0)
        self.assertEqual(state["beans"], 20)
        self.assertEqual(state["reputation"], 70.0)
        self.assertEqual(len(state["cats"]), 7)
        self.assertIsNone(state["pending_event"])
        self.assertFalse(state["is_game_over"])

    def test_sessions_are_isolated(self):
        other_opener = self._new_opener()
        state_a = self.get_state()
        state_b = self.get_state(opener=other_opener)

        status, _headers, _data = self.request(
            "POST", "/api/shift/start", body={"beans": 5, "cup_price": 60})
        self.assertEqual(status, 200)
        self.assertIsNotNone(self.get_state()["pending_event"])
        self.assertIsNone(self.get_state(opener=other_opener)["pending_event"])
        self.assertEqual(state_a["budget"], state_b["budget"])

    def test_new_game_validation_and_reset(self):
        status, _headers, data = self.request("POST", "/api/game/new", body={"max_days": 0})
        self.assertEqual(status, 400)
        self.assertIn("error", data)

        status, _headers, data = self.request("POST", "/api/game/new", body={"max_days": 7})
        self.assertEqual(status, 200)
        self.assertEqual(data["state"]["max_days"], 7)
        self.assertEqual(data["state"]["day"], 1)
        self.assertEqual(data["state"]["shift_history"], [])

        status, _headers, data = self.request("POST", "/api/game/new", body={"max_days": "7"})
        self.assertEqual(status, 400)

    def test_update_max_days(self):
        status, _headers, data = self.request("PATCH", "/api/settings", body={"max_days": 12})
        self.assertEqual(status, 200)
        self.assertEqual(data["state"]["max_days"], 12)

        status, _headers, data = self.request("PATCH", "/api/settings", body={})
        self.assertEqual(status, 400)
        status, _headers, data = self.request("PATCH", "/api/settings", body={"max_days": 101})
        self.assertEqual(status, 400)

    def test_start_shift_validation(self):
        bad_bodies = [
            {},
            {"beans": -1, "cup_price": 60},
            {"beans": "5", "cup_price": 60},
            {"beans": 5, "cup_price": 0},
            {"beans": 5, "cup_price": -10},
            {"beans": 5, "cup_price": "abc"},
            {"beans": 5.5, "cup_price": 60},
        ]
        for body in bad_bodies:
            status, _headers, data = self.request("POST", "/api/shift/start", body=body)
            self.assertEqual(status, 400, msg=f"body={body}")
            self.assertIn("error", data)

    def test_start_shift_insufficient_funds(self):
        status, _headers, data = self.request(
            "POST", "/api/shift/start", body={"beans": 1000, "cup_price": 60})
        self.assertEqual(status, 409)
        self.assertIn("Недостатньо коштів", data["error"])
        self.assertEqual(data["state"]["budget"], 2500.0)
        self.assertEqual(data["state"]["beans"], 20)
        self.assertIsNone(data["state"]["pending_event"])

    def test_malformed_json_returns_400(self):
        status, _headers, data = self.request(
            "POST", "/api/shift/start", raw="{not valid json")
        self.assertEqual(status, 400)
        self.assertIn("JSON", data["error"])

        status, _headers, data = self.request(
            "POST", "/api/shift/start", raw="[1, 2, 3]")
        self.assertEqual(status, 400)

    def test_full_shift_flow(self):
        status, _headers, data = self.request(
            "POST", "/api/shift/start", body={"beans": 5, "cup_price": 60})
        self.assertEqual(status, 200)
        self.assertEqual(data["message"], "Придбано 5 порцій зерен за 125.00 грн.")
        state = data["state"]
        self.assertEqual(state["budget"], 2375.0)
        self.assertEqual(state["beans"], 25)
        self.assertIsNotNone(state["pending_event"])
        self.assertTrue(state["pending_event"]["title"])
        self.assertTrue(state["pending_event"]["options"])

        # Повторний старт зміни під час активної події заборонено
        status, _headers, error_data = self.request(
            "POST", "/api/shift/start", body={"beans": 0, "cup_price": 60})
        self.assertEqual(status, 409)

        # Некоректний індекс варіанта
        status, _headers, error_data = self.request(
            "POST", "/api/shift/choose", body={"choice_index": 99})
        self.assertEqual(status, 400)
        self.assertIn("state", error_data)
        self.assertIsNotNone(error_data["state"]["pending_event"])

        # Коректний вибір обробляє подію та симулює день на сервері
        status, _headers, result = self.request(
            "POST", "/api/shift/choose", body={"choice_index": 0})
        self.assertEqual(status, 200)
        self.assertIn("event_result", result)
        self.assertIsNone(result["game_over"])
        new_state = result["state"]
        self.assertEqual(new_state["day"], 2)
        self.assertEqual(len(new_state["shift_history"]), 1)
        self.assertIsNone(new_state["pending_event"])
        self.assertIsNotNone(new_state["last_shift"])
        stats = new_state["last_shift"]["stats"]
        self.assertEqual(stats["day"], 1)
        self.assertEqual(stats["total_guests"],
                         len(new_state["last_shift"]["customers"]))
        self.assertEqual(stats["revenue"], stats["served"] * 60.0)
        self.assertEqual(new_state["last_shift"]["event_result"], result["event_result"])

    def test_choose_without_pending_event(self):
        status, _headers, data = self.request(
            "POST", "/api/shift/choose", body={"choice_index": 0})
        self.assertEqual(status, 409)
        self.assertIn("error", data)

    def test_play_until_victory_and_report_saved(self):
        status, _headers, data = self.request("POST", "/api/game/new", body={"max_days": 3})
        self.assertEqual(status, 200)
        outcome = None
        for _ in range(30):
            status, _headers, started = self.request(
                "POST", "/api/shift/start", body={"beans": 0, "cup_price": 60})
            self.assertEqual(status, 200)
            self.assertIsNotNone(started["state"]["pending_event"])

            status, _headers, result = self.request(
                "POST", "/api/shift/choose", body={"choice_index": 0})
            self.assertEqual(status, 200)
            outcome = result["game_over"]
            if outcome is not None:
                final_state = result["state"]
                break
        self.assertIsNotNone(outcome)
        self.assertTrue(outcome["victory"])
        self.assertTrue(final_state["is_game_over"])
        self.assertEqual(final_state["shift_history"][-1]["day"], 3)
        report_path = self.base_dir / "data" / "report.json"
        self.assertTrue(report_path.exists())
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["days_passed"], 3)
        self.assertFalse(report["is_bankrupt"])

        # Після завершення гри нові зміни недоступні
        status, _headers, data = self.request(
            "POST", "/api/shift/start", body={"beans": 0, "cup_price": 60})
        self.assertEqual(status, 409)
        self.assertIn("state", data)

        # Нова гра скидає прогрес
        status, _headers, data = self.request("POST", "/api/game/new", body={"max_days": 2})
        self.assertEqual(status, 200)
        self.assertEqual(data["state"]["day"], 1)
        self.assertEqual(data["state"]["shift_history"], [])
        self.assertFalse(data["state"]["is_game_over"])

    def test_pet_cat(self):
        state = self.get_state()
        cat_name = state["cats"][0]["name"]
        status, _headers, data = self.request(
            "POST", "/api/cats/pet", body={"cat_name": cat_name})
        self.assertEqual(status, 200)
        self.assertEqual(data["cat_name"], cat_name)
        self.assertIn(cat_name, data["reaction"])

        status, _headers, data = self.request(
            "POST", "/api/cats/pet", body={"cat_name": "Неіснуючий Кіт"})
        self.assertEqual(status, 404)
        status, _headers, data = self.request(
            "POST", "/api/cats/pet", body={})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
