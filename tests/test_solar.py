"""Offline browser regressions. Install playwright and its Chromium browser first."""
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1] / "web"
URL = "https://test.invalid/index.html"


class SolarGaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.context = self.browser.new_context(service_workers="block")
        self.addCleanup(self.context.close)
        self.context.set_default_timeout(8000)
        self.context.route("**/*", self.route)

    def route(self, route):
        url = route.request.url
        if url.startswith("https://api.open-meteo.com/v1/forecast?"):
            return route.fulfill(json={"hourly": self.hourly, "utc_offset_seconds": 0},
                                 headers={"Access-Control-Allow-Origin": "*"})
        if url.startswith("https://test.invalid/"):
            path = ROOT / url.removeprefix("https://test.invalid/").split("?")[0]
            if path.is_file() and path.resolve().is_relative_to(ROOT.resolve()):
                return route.fulfill(path=path)
        route.abort()

    def open_page(self):
        page = self.context.new_page()
        page.goto(URL)
        return page

    def forecast(self, page, total, diffuse, *, day=1, omit=False, overrides=None):
        # The next hour is always complete so skipping the missing hour is detectable.
        start = 12 if day else 0
        self.hourly = {
            "time": [f"2026-03-20T{h:02d}:00" for h in (start, start+1)],
            "temperature_2m": [34, 30], "relative_humidity_2m": [50, 50],
            "wind_speed_10m": [2, 2], "cloud_cover": [0, 0],
            "surface_pressure": [1013, 1013], "is_day": [day, day],
            "dew_point_2m": [None, None], "apparent_temperature": [35, 31],
            "shortwave_radiation_instant": [total, 600],
            "diffuse_radiation_instant": [diffuse, 100],
        }
        for field, reading in (overrides or {}).items():
            self.hourly[field][0] = reading
        if omit:
            del self.hourly["diffuse_radiation_instant"]
        page.evaluate("sessionStorage.clear()")
        page.evaluate("iso => { Date.now = () => Date.parse(iso); }",
                      self.hourly["time"][0] + ":00Z")
        page.evaluate("window.__loadLatLon(0, 0)")
        self.assertTrue(page.locator("#current").is_visible())

    def test_gap_clears_old_guidance_without_shifting_the_timeline(self):
        page = self.open_page()
        self.forecast(page, 900, 100)
        self.assertEqual(page.locator("#cur-wbgt").inner_text(), "31.9°C")
        self.assertEqual(page.locator("#cur-flag").inner_text(), "Red flag")
        self.forecast(page, None, None)
        self.assertEqual(page.locator("#cur-flag").inner_text(), "Unavailable")
        self.assertEqual(page.locator("#cur-wbgt").inner_text(), "—")
        self.assertEqual(page.locator("#cur-ta").inner_text(), "34°C")
        self.assertNotIn("Sport/exertion", page.locator("#cur-advice").inner_text())
        self.assertIsNone(page.evaluate("window.__CUR.flag"))
        self.assertEqual(page.locator("#hstrip .wb").count(), 2)
        self.assertEqual(page.locator("#hstrip .wb").first.inner_text(), "—")
        self.assertNotEqual(page.locator("#hstrip .wb").last.inner_text(), "—")
        self.assertEqual(page.locator("#ddays .df").inner_text(), "Incomplete")
        page.locator("#unit-toggle").click()
        self.assertEqual(page.locator("#cur-wbgt").inner_text(), "—")
        self.assertNotIn("NaN", page.locator("main").inner_text())

    def test_partial_and_absent_solar_inputs(self):
        page = self.open_page()
        self.forecast(page, 900, None)
        self.assertIsNone(page.evaluate("window.__CUR.wbgt"))
        self.assertIsNotNone(page.evaluate("window.__CUR.shade"))
        self.forecast(page, None, 100)
        self.assertIsNone(page.evaluate("window.__CUR.shade"))
        self.forecast(page, 900, None, omit=True)
        self.assertEqual(page.locator("#cur-flag").inner_text(), "Unavailable")

    def test_zero_and_night_are_not_missing_daylight(self):
        page = self.open_page()
        self.forecast(page, 0, 0)
        self.assertEqual(page.locator("#cur-wbgt").inner_text(), "27.6°C")
        self.assertEqual(page.locator("#cur-flag").inner_text(), "White flag")
        self.forecast(page, None, None, day=0)
        self.assertIsNotNone(page.evaluate("window.__CUR.wbgt"))
        self.assertTrue(page.evaluate("window.__CUR.wbgt === window.__CUR.shade"))
        self.assertIn("night", page.locator("#wbgt-label").inner_text().lower())

    def test_other_gaps_cannot_move_current_guidance_to_the_next_hour(self):
        page = self.open_page()
        for field, display in (("temperature_2m", "#cur-ta"), ("relative_humidity_2m", "#cur-rh"),
                               ("wind_speed_10m", "#cur-wind"), ("surface_pressure", None),
                               ("cloud_cover", None)):
            with self.subTest(field=field):
                self.forecast(page, 900, 100, overrides={field: None})
                self.assertEqual(page.locator("#cur-flag").inner_text(), "Unavailable")
                self.assertEqual(page.locator("#ddays .df").inner_text(), "Incomplete")
                self.assertEqual(page.locator("#hstrip .hr").first.inner_text(), "12")
                self.assertNotEqual(page.locator("#hstrip .wb").last.inner_text(), "—")
                if display:
                    self.assertEqual(page.locator(display).inner_text(), "—")
                if field in ("temperature_2m", "relative_humidity_2m"):
                    self.assertEqual(page.locator("#cur-hi").inner_text(), "—")
                else:
                    self.assertIsNotNone(page.evaluate("window.__CUR.hi"))

    def test_dewpoint_can_support_wbgt_but_not_heat_index(self):
        page = self.open_page()
        self.forecast(page, 900, 100, overrides={"relative_humidity_2m": None, "dew_point_2m": 20})
        self.assertIsNotNone(page.evaluate("window.__CUR.wbgt"))
        self.assertIsNone(page.evaluate("window.__CUR.hi"))
        self.assertEqual(page.locator("#cur-rh").inner_text(), "—")

    def test_existing_model_examples(self):
        page = self.context.new_page()
        page.goto("https://test.invalid/wbgt-test.html")
        self.assertEqual(page.title(), "WBGT_OK")
        self.assertEqual(page.evaluate("window.__WBGT.out.length"), 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
