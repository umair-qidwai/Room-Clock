"""Optional real Chromium regressions; all requests are fulfilled locally.
Run: python -m unittest discover -s tests -p test_browser.py -v
Install playwright and Chromium; CHROMIUM_PATH overrides binary discovery.
"""
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import unittest
from urllib.parse import parse_qs, urlparse

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]
TIMEZONE = "America/New_York"
BASELINE = datetime(2026, 10, 11, 10, 0, tzinfo=ZoneInfo(TIMEZONE))
CHROMIUM = next((path for path in ("/usr/lib/chromium/chromium", "/usr/bin/chromium")
                 if Path(path).is_file()), None)


@unittest.skipIf(sync_playwright is None, "optional playwright not installed")
class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(
                executable_path=os.environ.get("CHROMIUM_PATH", CHROMIUM),
                headless=True, args=["--no-sandbox"], timeout=30000)
        except Exception:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 800, "height": 360},
                                                timezone_id=TIMEZONE,
                                                has_touch=self._testMethodName in {"test_weather_dismissal_does_not_click_underlying_widget", "test_weather_full_day_scroll_preserves_tap_and_header", "test_light_control_has_same_geometry_on_both_pages"})
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.set_default_timeout(5000)
        self.page.set_default_navigation_timeout(30000)
        # Freeze Date, not timers: gestures/animations keep real timing.
        self.fixture_now = BASELINE
        self.page.clock.set_fixed_time(self.fixture_now)
        self.posts = []
        self.health_reports = []
        self.state_requests = 0
        self.fail_posts = False
        self.fail_state = False
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.state = {
            "room": {"state": "off"},
            "date": self.now().date().isoformat(),
            "server_now": self.now().timestamp(),
            "timezone": TIMEZONE,
            "morning_weather_until": 0,
            "user_name": "Umair",
            "shuruq": {"state": (self.now() + timedelta(hours=1)).isoformat()},
            "isha_iqama": {"state": (self.now() + timedelta(hours=2)).isoformat()},
            "morning_done": False, "night_done": True,
            "morning_automation_configured": True,
            "night_automation_configured": True,
            "weather": {"state": "clear", "attributes": {"temperature": 72, "temperature_unit": "°F"}},
            "usage": {"codex": {"five_hour_remaining": 100, "weekly_remaining": 78},
                      "claude": {"five_hour_remaining": 64, "weekly_remaining": 92}}}
        if self._testMethodName in {"test_weather_two_minute_deadline_applies_to_manual_view",
                                    "test_only_usage_and_weather_widgets_keep_routine_notices",
                                    "test_weather_full_day_scroll_preserves_tap_and_header",
                                    "test_hourly_columns_are_borderless_and_larger",
                                    "test_weather_redesign_readability_bounds_and_shared_renderer",
                                    "test_weather_dismissal_does_not_click_underlying_widget",
                                    "test_weather_dismissal_survives_refresh_reload_and_next_day",
                                    "test_night_success_opens_clock_and_does_not_return_to_widgets"}:
            self.state["morning_done"] = True
        # The preceding evening is completed unless a test exercises night flow.
        if self._testMethodName in {"test_night_flow_failure_stays_on_welcome",
                                    "test_welcome_is_a_glass_notification_over_the_clock",
                                    "test_reload_after_isha_uses_ha_next_iqama_cycle",
                                    "test_night_success_opens_clock_and_does_not_return_to_widgets",
                                    "test_flow_pages_fit_landscape_and_portrait"}:
            self.state["night_done"] = False
        self.context.route("**/*", self.route)
        self.page.goto("http://room-clock.test/", wait_until="domcontentloaded", timeout=30000)
        self.page.wait_for_function("document.fonts.status === 'loaded'", timeout=5000)
        self.page.wait_for_function("!refreshInFlight && Array.isArray(data.weather_hourly)", timeout=5000)
        self.page.wait_for_timeout(100)

    def now(self):
        """Shared fixed API/browser baseline; never re-enter Playwright in a route."""
        return self.fixture_now

    def set_fixture_time(self, now):
        self.fixture_now = now
        self.page.clock.set_fixed_time(now)

    def route(self, route):
        url = urlparse(route.request.url)
        path = url.path
        if path == "/api/display-health" and route.request.method == "POST":
            self.health_reports.append(route.request.post_data_json)
            route.fulfill(json={"ok": True})
        elif route.request.method == "POST":
            params = parse_qs(url.query)
            self.posts.append(path + ('?automatic=true' if params.get('automatic') == ['true'] else ''))
            if self.fail_posts:
                route.fulfill(status=503, json={"detail": "Home Assistant unavailable"})
            elif path == '/api/room/toggle':
                target = 'off' if self.state['room']['state'] == 'on' else 'on'
                self.state['room']['state'] = target
                route.fulfill(json={'accepted': True, 'requested_state': target})
            else:
                if path in ('/api/morning', '/api/night'):
                    self.state[path.removeprefix('/api/') + '_done'] = True
                if path == '/api/morning':
                    automatic = params.get('automatic') == ['true']
                    self.state['morning_weather_until'] = 0 if automatic else self.now().timestamp() + 120
                    self.state['morning_weather_start'] = 0 if automatic else float(params['tapped_at'][0])
                route.fulfill(json={"ok": True,
                                    "morning_weather_until": self.state['morning_weather_until'],
                                    "morning_weather_start": self.state.get('morning_weather_start', 0)})
        elif path == "/api/state":
            self.state_requests += 1
            self.state['server_now'] = self.now().timestamp()
            if self.fail_state:
                route.fulfill(status=503, json={"detail": "offline"})
            else:
                route.fulfill(json=self.state)
        elif path == "/api/weather":
            now = self.now()
            route.fulfill(json={"forecast": [{"datetime":now.isoformat(),"temperature":78,"templow":56,"condition":"partlycloudy"}], "hourly": [
                {"datetime": (now + timedelta(hours=hour)).isoformat(), "temperature": 72-hour,
                 "condition": "clear", "precipitation_probability": hour * 5}
                for hour in range(8)]})
        elif path in ("/", "/oswald-clock.ttf", "/manifest.webmanifest", "/icon.svg", "/display-health.js"):
            file = ROOT / "static" / ("index.html" if path == "/" else path[1:])
            route.fulfill(path=str(file))
        else:
            route.abort()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def test_fixture_clock_matches_server_date_and_weather_without_automatic_posts(self):
        self.assertEqual(self.page.evaluate('new Date().toISOString()'), '2026-10-11T14:00:00.000Z')
        self.assertEqual(self.state['date'], '2026-10-11')
        self.assertEqual(self.page.evaluate('flowDate()'), self.state['date'])
        self.assertEqual(self.page.evaluate('serverNow().getTime()/1000'), self.state['server_now'])
        self.assertEqual(self.page.evaluate('data.weather_hourly[0].datetime'), '2026-10-11T10:00:00-04:00')
        self.assertEqual(self.active_page(), 'clock')
        self.assertFalse(self.page.locator('#flow-overlay').is_visible())
        self.assertEqual(self.posts, [])

    def test_noon_automatic_morning_still_runs_once_with_fixed_fixture(self):
        self.set_fixture_time(BASELINE.replace(hour=12))
        self.page.evaluate("refresh()")
        self.page.wait_for_function("data.morning_done && !flowBusy", timeout=5000)
        self.assertEqual(self.posts, ["/api/morning?automatic=true"])
        self.assertEqual(self.active_page(), "clock")
        self.assertFalse(self.page.locator("#flow-overlay").is_visible())
        self.page.evaluate("refresh()")
        self.assertEqual(self.posts, ["/api/morning?automatic=true"])
        self.page.evaluate('localStorage.clear()')
        self.page.reload()
        self.page.wait_for_function('data.morning_done && !refreshInFlight')
        self.assertFalse(self.page.locator('[data-summary-open]').is_visible())
        self.assertFalse(self.page.locator('#flow-overlay').is_visible())
        self.assertEqual(self.posts, ['/api/morning?automatic=true'])

    def test_watchdog_repairs_stale_digits_without_focus(self):
        self.page.evaluate("document.querySelectorAll('.time-face').forEach(face => {face.dataset.value='9:59'; face.textContent='9:59';})")
        self.page.wait_for_function("document.querySelector('#time .time-face').dataset.value === '10:00'", timeout=20000)  # up to 3 five-second checks; interval jitter can miss the 5 s mismatch bound once
        self.page.wait_for_timeout(100)
        self.assertTrue(any(report['event'] == 'recovered' for report in self.health_reports))
        self.assertEqual(self.posts, [], 'Watchdog must not replay routines or light commands')

    def test_focus_repaints_clock_without_waiting_for_suspended_timer(self):
        result = self.page.evaluate("""() => {
          const RealDate = Date, advanced = RealDate.now() + 61000;
          window.Date = class extends RealDate {
            constructor(...args) { super(...(args.length ? args : [advanced])); }
            static now() { return advanced; }
          };
          const now = new Date(), expected = `${now.getHours()%12||12}:${String(now.getMinutes()).padStart(2,'0')}`;
          window.dispatchEvent(new Event('focus'));
          return {expected, actual: document.querySelector('#time .time-face').dataset.value};
        }""")
        self.assertEqual(result['actual'], result['expected'],
                         'Returning to the clock must immediately repaint stale time')

    def pointer(self, selector, kind, y):
        self.page.locator(selector).dispatch_event(kind, {
            "pointerId": 7, "pointerType": "touch", "isPrimary": True,
            "button": 0, "clientX": 140, "clientY": y})

    def swipe(self, selector, dy=-100, slow=False, cancel=False, move=True):
        self.pointer(selector, "pointerdown", 180)
        if move:
            self.pointer(selector, "pointermove", 180 + dy)
        if slow:
            self.page.wait_for_timeout(650)
        self.pointer(selector, "pointercancel" if cancel else "pointerup", 180 + dy)
        self.page.wait_for_timeout(320)

    def active_page(self):
        return self.page.locator('.page:not([inert])').get_attribute('data-page')

    def go_to_page(self, name):
        if self.active_page() != name:
            self.swipe('.page:not([inert]) .clock-pane', -150)
        self.assertEqual(self.active_page(), name)

    def test_reference_font_and_screen_center(self):
        self.page.evaluate('clock=()=>{}')
        self.assertTrue(self.page.evaluate("document.fonts.check('800 100px ReferenceClock')"))
        self.assertIn('ReferenceClock', self.page.locator('.clock-only .time').evaluate('e=>getComputedStyle(e).fontFamily'))
        for width, height in [(800,360),(640,320),(390,844)]:
            self.page.set_viewport_size({'width':width,'height':height})
            for value in ['9:00','10:48','8:08','1:11']:
                self.page.evaluate('(v)=>{paintTime(v,null,false);fitTime()}',value)
                self.page.wait_for_timeout(60)
                r=self.page.locator('.clock-only .time-face').bounding_box()
                self.assertAlmostEqual(r['x']+r['width']/2,width/2,delta=1)
                self.assertAlmostEqual(r['y']+r['height']/2,height/2,delta=1)

    def test_matte_night_theme(self):
        style = self.page.locator('.clock-only .time').evaluate('''e => {
            const s=getComputedStyle(e);return {color:s.color,font:s.fontFamily,shadow:s.textShadow};
        }''')
        self.assertEqual(style['color'], 'rgb(104, 113, 117)')
        self.assertIn('ReferenceClock', style['font'])
        self.assertEqual(style['shadow'], 'none')
        glyph = self.page.locator('.clock-only .time-char>span').first
        self.assertEqual(glyph.evaluate('e=>getComputedStyle(e).backgroundImage'), 'none')
        self.assertEqual(glyph.evaluate('e=>getComputedStyle(e).color'), 'rgb(104, 113, 117)')

    def test_two_pages_default_and_bidirectional_drag(self):
        self.assertEqual(self.page.locator('.page').count(), 2)
        self.assertEqual(self.active_page(), 'clock')
        self.pointer('.page:not([inert]) .clock-pane', 'pointerdown', 240)
        self.pointer('.page:not([inert]) .clock-pane', 'pointermove', 100)
        self.assertTrue(self.page.locator('.page[data-page="widgets"]').is_visible())
        transform = self.page.locator('.page.clock-only').evaluate('e=>getComputedStyle(e).transform')
        self.assertIn('-140', transform)
        self.pointer('.page.clock-only .clock-pane', 'pointerup', 100)
        self.page.wait_for_timeout(320)
        self.assertEqual(self.active_page(), 'widgets')
        self.assertEqual(self.page.locator('.page.clock-only .widgets').count(), 0)
        self.assertEqual(self.page.locator('.page.clock-only .date').count(), 1)
        self.swipe('.page:not([inert]) .clock-pane', 100)
        self.assertEqual(self.active_page(), 'clock')
        self.assertEqual(self.posts, [])

    def test_page_cancel_reversal_flick_and_repeated_swipes(self):
        clock = '.page:not([inert]) .clock-pane'
        self.swipe(clock, -15, slow=True)
        self.assertEqual(self.active_page(), 'clock')
        self.swipe(clock, -150, cancel=True)
        self.assertEqual(self.active_page(), 'clock')
        self.pointer(clock, 'pointerdown', 180)
        self.pointer(clock, 'pointermove', 60)
        self.page.wait_for_timeout(650)
        self.pointer(clock, 'pointerup', 178)
        self.page.wait_for_timeout(320)
        self.assertEqual(self.active_page(), 'clock')
        for dy in (-25, -25, 25, 25):
            before = self.active_page()
            self.swipe(clock, dy, move=False)
            self.assertNotEqual(self.active_page(), before)
            self.assertEqual(self.page.locator('.page:visible').count(), 1)
        self.assertEqual(self.posts, [])

    def test_minute_animation_keeps_full_size(self):
        self.page.evaluate('clock=()=>{}')
        for previous, value in [('6:21', '6:22'), ('6:59', '7:00'), ('9:59', '10:00')]:
            self.page.evaluate('(v)=>{paintTime(v,null,false);fitTime()}', value)
            expected = self.page.locator('.clock-only .time').evaluate('e=>parseFloat(getComputedStyle(e).fontSize)')
            self.page.evaluate('([p,v])=>{paintTime(p,null,false);paintTime(v,p,true);fitTime()}', [previous,value])
            for delay in [50, 750]:
                self.page.wait_for_timeout(delay)
                actual = self.page.locator('.clock-only .time').evaluate('e=>parseFloat(getComputedStyle(e).fontSize)')
                self.assertAlmostEqual(actual, expected, delta=1, msg=(previous,value,delay))

    def test_clock_scheduler_survives_one_failed_tick(self):
        # Advance scheduled callbacks, not a wall-clock sleep on a loaded host.
        self.page.clock.install(time=BASELINE - timedelta(minutes=1))
        self.page.clock.pause_at(BASELINE)
        self.page.evaluate('''() => {
            window.clockTickCalls = 0;
            clock = () => {
                window.clockTickCalls += 1;
                if (window.clockTickCalls === 1) throw new Error('injected clock tick failure');
            };
        }''')
        self.page.clock.run_for(2300)
        calls = self.page.evaluate('window.clockTickCalls')
        self.errors.clear()  # The pre-fix page reports the deliberately injected failure.
        self.assertGreaterEqual(calls, 2)

    def test_pageshow_recovers_an_interrupted_page_gesture(self):
        clock = '.page:not([inert]) .clock-pane'
        self.pointer(clock, 'pointerdown', 240)
        self.pointer(clock, 'pointermove', 150)
        self.assertTrue(self.page.evaluate('pageDrag !== null'))
        self.page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow'))")
        self.assertFalse(self.page.evaluate('pageDrag !== null || pageBusy'))
        self.assertEqual(self.page.locator('.page:visible').count(), 1)
        before = self.active_page()
        self.swipe(clock, -150)
        self.assertNotEqual(self.active_page(), before)

    def test_native_touch_on_digits_loops_pages(self):
        session = self.context.new_cdp_session(self.page)
        session.send('Emulation.setTouchEmulationEnabled', {'enabled': True})
        for expected, start, end in [('widgets', 240, 80), ('clock', 240, 80),
                                     ('widgets', 80, 240), ('clock', 80, 240)]:
            session.send('Input.dispatchTouchEvent', {'type': 'touchStart',
                'touchPoints': [{'x': 300, 'y': start}]})
            for step in range(1, 6):
                session.send('Input.dispatchTouchEvent', {'type': 'touchMove',
                    'touchPoints': [{'x': 300, 'y': start+(end-start)*step/5}]})
                self.page.wait_for_timeout(40)
            session.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
            self.page.wait_for_timeout(400)
            self.assertEqual(self.active_page(), expected)
        self.assertEqual(self.posts, [])

    def test_touch_event_fallback_loops_pages(self):
        # OnePlus-era Chromium may not implement HTMLElement.inert. Page switching
        # must therefore update the actual attribute, not only the JS property.
        self.assertTrue(self.page.evaluate('delete HTMLElement.prototype.inert'))
        self.assertFalse(self.page.evaluate("'inert' in HTMLElement.prototype"))
        def touch(kind, y):
            self.page.evaluate('''([kind,y]) => {
                const target=document.querySelector('.page:not([inert]) .clock-pane');
                const touch=new Touch({identifier:9,target,clientX:140,clientY:y});
                const active=kind==='touchend'?[]:[touch];
                target.dispatchEvent(new TouchEvent(kind,{bubbles:true,cancelable:true,
                    touches:active,targetTouches:active,changedTouches:[touch]}));
            }''', [kind, y])
        for expected, start, end in [('widgets', 240, 80), ('clock', 80, 240),
                                     ('widgets', 240, 80), ('clock', 80, 240)]:
            touch('touchstart', start)
            touch('touchmove', end)
            touch('touchend', end)
            self.page.wait_for_timeout(320)
            self.assertEqual(self.active_page(), expected)
        self.assertEqual(self.posts, [])

    def test_widget_gesture_and_wheel_are_independent(self):
        self.go_to_page('widgets')
        self.swipe('#rail', -100)
        self.assertIn('today', self.page.locator('#rail').inner_text().lower())
        self.assertEqual(self.active_page(), 'widgets')
        self.swipe('#rail', 100)
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.swipe('#rail', -15, slow=True)
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.swipe('#rail', -100, cancel=True)
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.swipe('#rail', -25, move=False)
        self.assertIn('today', self.page.locator('#rail').inner_text().lower())
        self.assertEqual(self.page.locator('#rail .card').count(), 1)
        self.assertEqual(self.posts, [])

    def wheel_burst(self, selector, deltas, gap=16):
        self.page.locator(selector).evaluate(
            '(el, [deltas, gap]) => new Promise(done => { let i = 0; const next = () => {'
            ' if (i >= deltas.length) return done();'
            ' el.dispatchEvent(new WheelEvent("wheel", {deltaY: deltas[i++], bubbles: true, cancelable: true}));'
            ' setTimeout(next, gap); }; next(); })', [deltas, gap])

    def test_wheel_and_trackpad_move_one_step_per_gesture(self):
        self.assertEqual(self.active_page(), 'clock')
        # A trackpad flick: many small events, then a long momentum tail.
        flick = [4, 12, 30, 45, 40, 30, 22, 15, 10, 8, 6, 5, 4, 3, 3, 2, 2, 2] + [1] * 30
        self.wheel_burst('.page:not([inert]) .clock-pane', flick)
        self.page.wait_for_timeout(450)
        self.assertEqual(self.active_page(), 'widgets')
        self.wheel_burst('.page:not([inert]) .clock-pane', [-100])
        self.page.wait_for_timeout(450)
        self.assertEqual(self.active_page(), 'clock')
        self.page.wait_for_timeout(250)
        self.wheel_burst('.page:not([inert]) .clock-pane', [3, 3])  # tiny nudge: no change
        self.page.wait_for_timeout(450)
        self.assertEqual(self.active_page(), 'clock')
        self.go_to_page('widgets')
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.wheel_burst('#rail', flick)
        self.page.wait_for_timeout(450)
        self.assertIn('today', self.page.locator('#rail').inner_text().lower())
        self.assertEqual(self.active_page(), 'widgets')
        self.page.wait_for_timeout(250)
        self.wheel_burst('#rail', [-100])  # a mouse-wheel notch the other way
        self.page.wait_for_timeout(450)
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.assertEqual(self.page.locator('#rail .card').count(), 1)
        self.assertEqual(self.posts, [])

    def test_new_swipe_during_momentum_still_steps(self):
        self.go_to_page('widgets')
        # Swipe, long momentum tail, then a second swipe with no pause in between.
        tail = [40, 45, 35, 25, 18, 12, 9, 7, 5, 4, 3, 3, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1]
        second = [3, 9, 18, 28, 30, 20, 10]
        self.wheel_burst('#rail', tail + second)
        self.page.wait_for_timeout(450)
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.assertEqual(self.page.locator('#rail .card').count(), 1)

    def test_wheel_page_change_slides(self):
        self.assertEqual(self.active_page(), 'clock')
        self.wheel_burst('.page:not([inert]) .clock-pane', [60])
        self.page.wait_for_timeout(90)
        y = self.page.locator('.page.clock-only').evaluate('e=>new DOMMatrix(getComputedStyle(e).transform).m42')
        distance = self.page.evaluate('pageDistance()')
        self.assertLess(y, -30)
        self.assertGreater(y, -distance + 1)
        self.page.wait_for_timeout(350)
        self.assertEqual(self.active_page(), 'widgets')

    def test_day_summary_widget_opens_hourly_weather_and_dismisses_anywhere(self):
        self.page.evaluate('activatePage(0)')
        self.page.wait_for_timeout(300)
        self.page.evaluate('selectWidget(1,0,false)')
        self.assertIn('today', self.page.locator('#rail').inner_text().lower())
        self.page.locator('[data-summary-open]').click()
        overlay = self.page.locator('#flow-overlay')
        self.assertTrue(overlay.is_visible())
        self.assertEqual(overlay.get_attribute('data-flow'), 'hourly')
        self.assertTrue(overlay.locator('.hourly-grid').is_visible())
        overlay.click(position={'x': 5, 'y': 5})
        self.assertFalse(overlay.is_visible())

    def assert_weather_bounds(self, selector):
        failures = self.page.locator(selector).evaluate('''root => {
            const bounds=root.getBoundingClientRect(), failures=[];
            for(const e of [root,...root.querySelectorAll('*')]){
                if(e instanceof SVGElement || !e.getClientRects().length)continue;
                const r=e.getBoundingClientRect();
                const strip=e.closest('.hourly-grid'),insideStrip=strip&&e!==strip;
                if((!insideStrip&&(r.left<bounds.left-1||r.right>bounds.right+1))||r.top<bounds.top-1||r.bottom>bounds.bottom+1||r.bottom>innerHeight+1||(e!==strip&&e.scrollWidth>e.clientWidth+1)||e.scrollHeight>e.clientHeight+1)failures.push(e.className);
                for(const node of e.childNodes){
                    if(node.nodeType!==Node.TEXT_NODE||!node.textContent.trim())continue;
                    const range=document.createRange();range.selectNodeContents(node);
                    for(const ink of range.getClientRects())if(ink.left<r.left-1||ink.right>r.right+1||ink.top<r.top-1||ink.bottom>r.bottom+1)failures.push('text:'+e.className);
                }
            }
            return failures;
        }''')
        self.assertEqual(failures, [])

    def test_weather_redesign_readability_bounds_and_shared_renderer(self):
        self.state['night_done'] = True
        self.state['morning_done'] = True
        self.page.evaluate('setFlowVisible(false)')
        output = Path(os.environ.get('ROOM_CLOCK_SCREENSHOTS', '/tmp/room-clock-weather-redesign'))
        output.mkdir(parents=True, exist_ok=True)
        self.page.evaluate('''() => {clock=()=>{};paintTime('8:08',null,false);
            data.weather_forecast=[{datetime:serverNow().toISOString(),temperature:78,templow:56,condition:'partlycloudy'}];
        }''')
        for width,height in [(800,360),(390,844),(640,320)]:
            self.page.set_viewport_size({'width':width,'height':height})
            self.page.evaluate('activatePage(0);selectWidget(1,0,false)')
            self.page.wait_for_timeout(100)
            self.assertEqual(self.page.locator('.summary-card .weather-range strong').count(), 2)
            self.assertGreaterEqual(self.page.locator('.summary-card .weather-range strong').first.evaluate('e=>parseFloat(getComputedStyle(e).fontSize)'), 28)
            self.assert_weather_bounds('.summary-card')
            self.page.screenshot(path=str(output/f'{width}x{height}-weather-widget.png'))
            self.page.locator('[data-summary-open]').click()
            self.page.wait_for_timeout(650)
            manual = self.page.locator('#flow-overlay .flow-surface').inner_html()
            self.assertGreaterEqual(self.page.locator('.hourly-header .weather-range strong').first.evaluate('e=>parseFloat(getComputedStyle(e).fontSize)'), 36)
            self.assertGreater(self.page.locator('.hourly-grid').bounding_box()['width'], width*.85)
            self.assert_weather_bounds('#flow-overlay .flow-surface')
            self.page.screenshot(path=str(output/f'{width}x{height}-hourly-weather.png'))
            self.page.evaluate('showMorningWeather(serverNow().getTime()+120000)')
            self.assertFalse(self.page.locator('#flow-overlay').is_visible())
            self.page.locator('[data-summary-open]').click()
            self.assertEqual(self.page.locator('#flow-overlay .flow-surface').inner_html(), manual)
            self.page.evaluate('dismissWeather();finishMorningWeather()')
        self.assertEqual(self.posts, [])

    def test_hourly_columns_are_borderless_and_larger(self):
        self.page.evaluate('openHourlyWeather()')
        styles = self.page.locator('.hour-card').evaluate_all('''items => items.map(e => {
            const s=getComputedStyle(e), font=q=>parseFloat(getComputedStyle(e.querySelector(q)).fontSize);
            return {background:s.backgroundColor,image:s.backgroundImage,
                borders:[s.borderTopWidth,s.borderRightWidth,s.borderBottomWidth,s.borderLeftWidth],
                shadow:s.boxShadow,time:font('.hour'),temp:font('.temp'),
                icon:e.querySelector('.weather-symbol').getBoundingClientRect().width};
        })''')
        self.assertGreater(len(styles), 0)
        for style in styles:
            self.assertEqual(style['background'], 'rgba(0, 0, 0, 0)')
            self.assertEqual(style['image'], 'none')
            self.assertEqual(style['borders'], ['0px'] * 4)
            self.assertEqual(style['shadow'], 'none')
            self.assertGreaterEqual(style['time'], 20)
            self.assertGreaterEqual(style['temp'], 44)
            self.assertGreaterEqual(style['icon'], 48)
        self.assert_weather_bounds('#flow-overlay .flow-surface')
        self.page.evaluate('''() => {
            const conditions=['partlycloudy','lightning-rainy','snowy-rainy','pouring','cloudy','clear-night'];
            data.weather_hourly=data.weather_hourly.map((item,i)=>({...item,
                condition:conditions[i%conditions.length],temperature:i%2?-12:105,
                precipitation_probability:100}));
        }''')
        for width,height in [(800,360),(640,320),(390,844)]:
            self.page.set_viewport_size({'width':width,'height':height})
            self.page.evaluate('openHourlyWeather()')
            self.assert_weather_bounds('#flow-overlay .flow-surface')
            for icon in self.page.locator('.hour-card .weather-symbol').all():
                box=icon.bounding_box()
                self.assertGreaterEqual(box['y'], 0)
                self.assertLessEqual(box['y']+box['height'], height)

    def test_default_ai_no_prayer_takeover_and_idle_during_drag(self):
        self.go_to_page('widgets')
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.state['isha_iqama']['state'] = '2099-01-01T20:00:00Z'
        self.page.evaluate('refresh()')
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.swipe('#rail', -100)
        self.page.evaluate('manualUntil=Date.now()-1')
        self.pointer('#rail', 'pointerdown', 180)
        self.pointer('#rail', 'pointermove', 100)
        self.page.wait_for_timeout(1200)
        self.assertEqual(self.page.locator('#rail .card').count(), 2)
        self.pointer('#rail', 'pointercancel', 100)
        self.page.wait_for_timeout(1500)
        self.assertIn('ai usage', self.page.locator('#rail').inner_text().lower())
        self.assertEqual(self.page.locator('#rail .card').count(), 1)
        self.assertEqual(self.posts, [])

    def test_only_usage_and_weather_widgets_keep_routine_notices(self):
        self.page.evaluate('activatePage(0)')
        self.assertEqual(self.page.evaluate('widgetList()'), ['usage', 'summary'])
        for index in range(6):
            self.page.evaluate('(index)=>selectWidget(index,0,false)', index)
            self.assertEqual(self.page.locator('[data-action]').count(), 0)
            self.assertEqual(self.page.locator('#dots .dot').count(), 2)
            self.assertEqual(self.page.locator('#rail .card').count(), 1)
        for kind in ('morning', 'night'):
            self.page.evaluate('(kind)=>showWelcome(kind)', kind)
            self.assertEqual(self.page.locator('#flow-overlay').get_attribute('data-flow'), kind)
            self.assertTrue(self.page.locator('#flow-overlay').is_visible())
            self.page.evaluate('setFlowVisible(false)')
        self.assertEqual(self.posts, [])

    def test_morning_tap_shows_weather_beside_clock_then_returns_to_usage(self):
        self.state['shuruq']['state'] = (self.now() - timedelta(minutes=1)).isoformat()
        self.page.evaluate('refresh()')
        overlay = self.page.locator('#flow-overlay')
        overlay.wait_for(state='visible')
        self.assertIn('Good Morning, Umair!', overlay.inner_text())
        overlay.click(position={'x': 10, 'y': 10})
        self.page.wait_for_function('data.morning_done && !flowBusy')
        self.assertEqual(self.posts, ['/api/morning'])
        self.assertFalse(overlay.is_visible())
        self.assertEqual(self.active_page(), 'widgets')
        self.assertTrue(self.page.locator('#time .time-face').is_visible())
        weather = self.page.get_by_role('button', name="Open today's hourly weather")
        self.assertTrue(weather.is_visible())
        self.fail_state = True  # Let the virtual clock advance without stale server snapshots.
        self.page.clock.install(time=BASELINE - timedelta(hours=1))
        self.page.clock.pause_at(BASELINE)
        self.page.evaluate('serverClockOffset=0')
        self.page.clock.fast_forward(90000)
        weather.click(force=True)
        self.assertEqual(overlay.get_attribute('data-flow'), 'hourly')
        self.assertTrue(overlay.locator('.hour-card').first.is_visible())
        overlay.click(position={'x': 10, 'y': 10}, force=True)
        self.assertTrue(weather.is_visible())
        weather.click(force=True)
        self.page.clock.fast_forward(29000)
        self.assertTrue(overlay.is_visible())
        self.page.clock.fast_forward(1001)
        self.assertFalse(overlay.is_visible())
        self.assertTrue(self.page.get_by_role('heading', name='AI usage').is_visible())
        self.page.clock.run_for(50)
        self.assertTrue(self.page.locator('#time .time-face').is_visible())
        self.assertEqual(self.posts, ['/api/morning'])

    def test_welcome_swipe_contact_runs_routine_once(self):
        self.state['shuruq']['state'] = (self.now() - timedelta(minutes=1)).isoformat()
        self.page.evaluate('refresh()')
        welcome = self.page.locator('#flow-overlay')
        self.assertTrue(welcome.is_visible())
        self.swipe('#flow-overlay', dy=-100)
        self.assertEqual(self.posts, ['/api/morning'])
        self.assertFalse(welcome.is_visible())
        self.assertTrue(self.page.locator('[data-summary-open]').is_visible())

    def test_morning_weather_shows_readable_hourly_forecast(self):
        self.state['shuruq']['state'] = (self.now() - timedelta(minutes=1)).isoformat()
        self.page.evaluate('refresh()')
        self.page.locator('#flow-overlay').click(position={'x': 10, 'y': 10})
        self.page.locator('[data-summary-open]').click()
        self.assertTrue(self.page.locator('.hourly-grid').is_visible())
        self.assertGreaterEqual(self.page.locator('.hour-card').count(), 4)
        self.assertLessEqual(self.page.locator('.hour-card').count(), 8)
        self.assertLessEqual(max((self.page.locator('.hour-card').nth(i).bounding_box()['y'] + self.page.locator('.hour-card').nth(i).bounding_box()['height']) for i in range(self.page.locator('.hour-card').count())), self.page.viewport_size['height'])
        self.assertIn('today', self.page.locator('#flow-overlay').inner_text().lower())
        self.assertIn('high', self.page.locator('#flow-overlay').inner_text().lower())
        self.assertIn('low', self.page.locator('#flow-overlay').inner_text().lower())
        self.assertNotIn('hourly forecast', self.page.locator('#flow-overlay').inner_text().lower())
        self.page.locator('#flow-overlay').click(position={'x': 10, 'y': 10})
        self.assertFalse(self.page.locator('#flow-overlay').is_visible())

    def test_night_flow_failure_stays_on_welcome(self):
        self.state['isha_iqama']['state'] = (self.now() - timedelta(minutes=21)).isoformat()
        self.page.evaluate('refresh()')
        welcome = self.page.locator('#flow-overlay')
        self.assertIn('Good Night, Umair!', welcome.inner_text())
        self.fail_posts = True
        welcome.click(position={'x': 10, 'y': 10})
        self.page.wait_for_timeout(100)
        self.assertTrue(welcome.is_visible())
        self.assertEqual(welcome.get_attribute('data-flow'), 'night')

    def test_welcome_is_a_glass_notification_over_the_clock(self):
        self.state['isha_iqama']['state'] = (self.now() - timedelta(minutes=21)).isoformat()
        self.page.evaluate('refresh()')
        result = self.page.locator('#flow-overlay').evaluate('''e => ({
            background: getComputedStyle(e).backgroundColor,
            cardBackground: getComputedStyle(e.querySelector('.flow-surface')).backgroundImage,
            cardBackdrop: getComputedStyle(e.querySelector('.flow-surface')).backdropFilter,
            title: e.querySelector('.flow-title').textContent,
            lightTop: getComputedStyle(document.querySelector('#light')).top,
            lightBottom: getComputedStyle(document.querySelector('#light')).bottom
        })''')
        self.assertEqual(result['background'], 'rgba(0, 0, 0, 0)')
        self.assertEqual(result['cardBackdrop'], 'none')
        self.assertIn('rgba(15, 20, 21, 0.28)', result['cardBackground'])
        self.assertEqual(result['title'], 'Good Night, Umair!')
        self.assertNotEqual(result['lightTop'], '8px')
        self.assertNotEqual(result['lightBottom'], 'auto')

    def test_light_control_has_same_geometry_on_both_pages(self):
        light = self.page.locator('#light')
        for width, height in [(845, 390), (640, 320), (390, 844)]:
            self.page.set_viewport_size({'width': width, 'height': height})
            clock = light.bounding_box()
            self.assertEqual((clock['width'], clock['height']), (120, 44))
            self.assertAlmostEqual(clock['x'] + clock['width'] / 2, width / 2, delta=0.5)
            for index in (1, 0):
                self.page.evaluate('(i)=>{activatePage(i);fitTime()}', index)
                self.assertEqual(light.bounding_box(), clock)
                selector = '.page:not([inert]) ' + ('.time-face' if index == 1 else '#rail')
                other = self.page.locator(selector).bounding_box()
                self.assertLessEqual(other['y'] + other['height'], clock['y'])
            self.page.evaluate('activatePage(1)')
        self.assertEqual(light.inner_text().strip(), 'Light')
        for index, state in [(1, 'on'), (0, 'off')]:
            self.page.evaluate('(i)=>activatePage(i)', index)
            box = light.bounding_box()
            # This point is outside the drawn pill but inside its touch target.
            self.page.touchscreen.tap(box['x'] + 3, box['y'] + box['height'] / 2)
            self.page.wait_for_function('(expected)=>pendingExpected===null && data.room.state===expected', arg=state)
            self.assertEqual(light.get_attribute('aria-pressed'), 'true' if state == 'on' else 'false')
        self.assertEqual(self.posts, ['/api/room/toggle', '/api/room/toggle'])

    def test_page_height_follows_layout_viewport_not_dvh(self):
        # Android Chrome's fullscreen web app can keep a stale 100dvh on existing
        # elements after the window settles, pushing the Light lane off-screen
        # so the digits grow behind the pill. Percent heights track the window.
        html = (ROOT / 'static' / 'index.html').read_text()
        self.assertNotIn('dvh', html)
        self.page.set_viewport_size({'width': 823, 'height': 411})
        heights = self.page.evaluate("[...document.querySelectorAll('#pages, .app')].map(e => e.getBoundingClientRect().height)")
        self.assertEqual(set(heights), {411})

    def test_welcome_without_name_has_clean_punctuation(self):
        self.state['user_name'] = ''
        self.state['shuruq']['state'] = (self.now() - timedelta(minutes=1)).isoformat()
        self.page.evaluate('refresh()')
        title = self.page.locator('#flow-overlay h1').inner_text()
        self.assertEqual(title, 'Good Morning!')
        self.assertNotIn(',', title)

    def test_reload_after_shuruq_uses_ha_next_rising_cycle(self):
        tomorrow = self.now() + timedelta(days=1)
        self.state['shuruq']['state'] = tomorrow.replace(hour=7, minute=0).isoformat()
        self.page.evaluate('refresh()')
        self.assertEqual(self.page.locator('#flow-overlay').get_attribute('data-flow'), 'morning')

    def test_reload_after_isha_uses_ha_next_iqama_cycle(self):
        next_cycle = self.now() + timedelta(days=1, minutes=-21)
        self.state['isha_iqama']['state'] = next_cycle.isoformat()
        self.page.evaluate('refresh()')
        self.assertEqual(self.page.locator('#flow-overlay').get_attribute('data-flow'), 'night')

    def test_night_success_opens_clock_and_does_not_return_to_widgets(self):
        self.state['morning_done'] = True
        self.page.evaluate('data.morning_done=true;setFlowVisible(false);refresh()')
        self.go_to_page('widgets')
        self.state['isha_iqama']['state'] = (self.now() - timedelta(minutes=21)).isoformat()
        self.page.evaluate('refresh()')
        self.page.locator('#flow-overlay').click(position={'x': 10, 'y': 10})
        self.page.wait_for_timeout(100)
        self.assertFalse(self.page.locator('#flow-overlay').is_visible())
        self.assertEqual(self.active_page(), 'clock')

    def test_weather_phase_survives_page_reload(self):
        self.state['shuruq']['state'] = (self.now() - timedelta(minutes=1)).isoformat()
        self.page.evaluate('refresh()')
        self.page.locator('#flow-overlay').click(position={'x': 10, 'y': 10})
        self.page.wait_for_timeout(100)
        self.assertEqual(self.page.evaluate('MORNING_WEATHER_MS'), 120000)
        self.page.evaluate('localStorage.clear()')
        self.page.reload()
        self.page.locator('[data-summary-open]').wait_for()
        self.assertFalse(self.page.locator('#flow-overlay').is_visible())
        self.assertEqual(self.active_page(), 'widgets')
        self.assertEqual(self.posts, ['/api/morning'])

    def test_weather_dismissal_survives_refresh_reload_and_next_day(self):
        self.state['morning_done'] = True
        self.state['morning_weather_until'] = self.now().timestamp()+120
        self.page.evaluate('data.morning_done=true;scheduledFlowSuppressedDate=null;clearStoredFlow();setFlowVisible(false);refresh()')
        overlay = self.page.locator('#flow-overlay')
        self.page.locator('[data-summary-open]').wait_for()
        self.page.evaluate('finishMorningWeather()')
        self.page.evaluate('refresh()')
        self.assertFalse(overlay.is_visible())
        self.page.reload()
        self.page.wait_for_timeout(150)
        self.assertFalse(overlay.is_visible())
        # A deliberate widget open remains available, but never restarts the schedule.
        self.page.evaluate('openHourlyWeather()')
        self.page.evaluate('refresh()')
        self.assertEqual(overlay.get_attribute('data-flow'), 'hourly')
        overlay.click(position={'x':799,'y':359})
        self.page.reload()
        self.page.wait_for_timeout(150)
        self.assertFalse(overlay.is_visible())
        tomorrow = self.now() + timedelta(days=1)
        self.set_fixture_time(tomorrow)
        self.state['date'] = self.page.evaluate('localDateKey(new Date())')
        for key in ('shuruq', 'isha_iqama'):
            self.state[key]['state'] = (datetime.fromisoformat(self.state[key]['state']) + timedelta(days=1)).isoformat()
        self.state['morning_weather_until'] = tomorrow.timestamp() + 120
        self.page.evaluate('refresh()')
        self.assertEqual(self.page.evaluate('flowDate()'), self.state['date'])
        self.assertFalse(overlay.is_visible())
        self.assertTrue(self.page.locator('[data-summary-open]').is_visible())
        self.assertEqual(self.posts, [])

    def test_weather_two_minute_deadline_applies_to_manual_view(self):
        self.state.update(morning_done=True, night_done=True)
        self.page.evaluate('refresh()')
        self.fail_state = True  # Freeze server clock responses while virtual time advances.
        self.page.clock.install(time=BASELINE - timedelta(hours=1))
        self.page.clock.pause_at(BASELINE)
        self.page.evaluate('serverClockOffset=0;activatePage(0);openDaySummary()')
        overlay = self.page.locator('#flow-overlay')
        self.page.clock.fast_forward(119000)
        self.assertTrue(overlay.is_visible())
        self.page.evaluate('openHourlyWeather(hourlyWeatherExpires)')
        self.page.clock.fast_forward(1001)
        self.assertFalse(overlay.is_visible())
        self.assertEqual(self.active_page(), 'widgets')
        self.page.evaluate('window.manualWeatherDeadline=serverNow().getTime()+120000;openHourlyWeather(manualWeatherDeadline)')
        self.page.clock.fast_forward(119000)
        self.assertTrue(overlay.is_visible())
        # Repainting fetched forecast data must not restart the deadline.
        self.page.evaluate('openHourlyWeather(manualWeatherDeadline)')
        self.page.clock.fast_forward(1001)
        self.assertFalse(overlay.is_visible())

    def test_weather_dismissal_does_not_click_underlying_widget(self):
        self.state['morning_done'] = True
        self.page.evaluate('data.morning_done=true;activatePage(0);selectWidget(1,0,false)')
        widget = self.page.locator('[data-summary-open]')
        box = widget.bounding_box()
        x, y = box['x'] + box['width']/2, box['y'] + box['height']/2
        self.page.touchscreen.tap(x, y)
        overlay = self.page.locator('#flow-overlay')
        self.assertTrue(overlay.is_visible())
        self.page.touchscreen.tap(x, y)
        self.page.wait_for_timeout(150)
        self.assertFalse(overlay.is_visible())
        # A separate deliberate click must still open it again.
        self.page.touchscreen.tap(x, y)
        self.assertTrue(overlay.is_visible())

    def test_weather_full_day_scroll_preserves_tap_and_header(self):
        self.fail_state = True
        self.page.clock.install(time=BASELINE - timedelta(hours=1))
        self.page.clock.pause_at(BASELINE)
        self.page.evaluate("""() => {
            serverClockOffset=0;
            window.forecastTestNow=new Date('2026-10-11T13:30:00');
            serverNow=()=>forecastTestNow;
            data.morning_done=true;data.night_done=true;
            data.weather_hourly=Array.from({length:15},(_,i)=>({
                datetime:new Date(2026,9,11,12+i).toISOString(),
                temperature:70-i,condition:'partlycloudy',precipitation_probability:5
            }));
            openHourlyWeather();
        }""")
        overlay=self.page.locator('#flow-overlay')
        grid=self.page.locator('.hourly-grid')
        self.assertEqual(grid.locator('.hour-card').count(), 10)
        header_before=self.page.locator('.hourly-header').bounding_box()
        size=grid.evaluate('e=>({w:e.clientWidth,sw:e.scrollWidth})')
        self.assertGreater(size['sw'], size['w'])
        # Real browser touch input: drag the bottom strip, not the header.
        box=grid.bounding_box()
        x,y=box['x']+box['width']*.8,box['y']+box['height']*.5
        cdp=self.context.new_cdp_session(self.page)
        cdp.send('Input.dispatchTouchEvent', {'type':'touchStart','touchPoints':[{'x':x,'y':y}]})
        for step in range(1,6):
            cdp.send('Input.dispatchTouchEvent', {'type':'touchMove','touchPoints':[{'x':x-step*70,'y':y}]})
        cdp.send('Input.dispatchTouchEvent', {'type':'touchEnd','touchPoints':[]})
        self.page.clock.run_for(300)
        self.assertTrue(overlay.is_visible())
        self.assertGreater(grid.evaluate('e=>e.scrollLeft'), 50)
        self.assertEqual(self.page.locator('.hourly-header').bounding_box(), header_before)
        # Forecast repaint keeps both browsing position and expiry.
        before=grid.evaluate('e=>e.scrollLeft')
        self.page.evaluate('openHourlyWeather(hourlyWeatherExpires)')
        self.assertAlmostEqual(grid.evaluate('e=>e.scrollLeft'), before, delta=1)
        self.page.clock.run_for(700)  # Complete the shared entrance fade before capture.
        self.page.screenshot(path='/home/umair/.hermes/cache/scratch/room-clock-weather-hours.png')
        grid.evaluate('e=>e.scrollLeft=0')
        self.page.screenshot(path='/home/umair/.hermes/cache/scratch/room-clock-weather-hours-start.png')
        self.page.touchscreen.tap(header_before['x']+20,header_before['y']+20)
        self.assertFalse(overlay.is_visible())
        # Short coalesced drag must not be treated as a tap either.
        self.page.evaluate('openHourlyWeather()')
        overlay.dispatch_event('pointerdown', {'pointerId':7,'pointerType':'touch','clientX':500,'clientY':200})
        overlay.dispatch_event('pointerup', {'pointerId':7,'pointerType':'touch','clientX':400,'clientY':200})
        overlay.dispatch_event('click')
        self.assertTrue(overlay.is_visible())
        grid.evaluate('e=>e.scrollLeft=0')
        self.page.mouse.move(x,y)
        self.page.mouse.down()
        self.page.mouse.move(x-250,y,steps=5)
        self.page.mouse.up()
        self.assertTrue(overlay.is_visible())
        self.assertGreater(grid.evaluate('e=>e.scrollLeft'),50)
        for width,height in [(390,844),(640,320)]:
            self.page.set_viewport_size({'width':width,'height':height})
            self.page.evaluate('openHourlyWeather(hourlyWeatherExpires)')
            self.page.clock.run_for(700)
            bounds=grid.evaluate('e=>({w:e.clientWidth,sw:e.scrollWidth,h:e.clientHeight,sh:e.scrollHeight,bottom:e.getBoundingClientRect().bottom})')
            self.assertGreater(bounds['sw'],bounds['w'])
            self.assertLessEqual(bounds['sh'],bounds['h']+1)
            self.assertLessEqual(bounds['bottom'],height)
            self.assertEqual(self.page.evaluate('document.body.scrollWidth'),width)
        self.page.wait_for_timeout(100)
        self.page.clock.run_for(700)
        self.page.screenshot(path='/home/umair/.hermes/cache/scratch/room-clock-weather-hours-short.png')
        self.page.evaluate('dismissWeather()')
        self.assertEqual(self.posts, [])

    def test_state_refresh_is_single_flight(self):
        before = self.state_requests
        self.page.evaluate('Promise.all([refresh(), refresh(), refresh()])')
        self.assertEqual(self.state_requests, before + 1)

    def test_ha_reconnect_does_not_dismiss_pending_welcome(self):
        self.state['shuruq']['state'] = (self.now() - timedelta(minutes=1)).isoformat()
        self.page.evaluate('refresh()')
        self.fail_state = True
        self.page.evaluate('refresh()')
        self.assertEqual(self.page.locator('#flow-overlay').get_attribute('data-flow'), 'morning')
        self.fail_state = False
        self.page.evaluate('refresh()')
        self.assertEqual(self.page.locator('#flow-overlay').get_attribute('data-flow'), 'morning')

    def test_flow_pages_fit_landscape_and_portrait(self):
        output = Path(os.environ.get('ROOM_CLOCK_SCREENSHOTS', '/tmp/room-clock-preview'))
        output.mkdir(parents=True, exist_ok=True)
        for width, height in [(800, 360), (390, 844)]:
            self.page.set_viewport_size({'width': width, 'height': height})
            for kind in ('morning', 'night'):
                if kind == 'morning':
                    self.state['shuruq']['state'] = (self.now() - timedelta(minutes=1)).isoformat()
                    self.state['isha_iqama']['state'] = (self.now() + timedelta(hours=2)).isoformat()
                else:
                    self.state['isha_iqama']['state'] = (self.now() - timedelta(minutes=21)).isoformat()
                self.page.evaluate('refresh()')
                self.page.wait_for_timeout(650)
                overflow = self.page.locator('#flow-overlay').evaluate(
                    'e=>({x:e.scrollWidth-e.clientWidth,y:e.scrollHeight-e.clientHeight})')
                self.assertLessEqual(overflow['x'], 1)
                self.assertLessEqual(overflow['y'], 1)
                self.page.screenshot(path=str(output / f'{width}x{height}-{kind}-welcome.png'))
            self.page.evaluate('openHourlyWeather()')
            self.page.wait_for_timeout(650)
            overflow = self.page.locator('#flow-overlay').evaluate(
                'e=>({x:e.scrollWidth-e.clientWidth,y:e.scrollHeight-e.clientHeight})')
            self.assertLessEqual(overflow['x'], 1)
            self.assertLessEqual(overflow['y'], 1)
            self.page.screenshot(path=str(output / f'{width}x{height}-weather-flow.png'))
            self.page.evaluate('dismissWeather()')

    def test_layout_clock_fitting_and_screenshots(self):
        output = Path(os.environ.get('ROOM_CLOCK_SCREENSHOTS', '/tmp/room-clock-preview'))
        output.mkdir(parents=True, exist_ok=True)
        self.page.evaluate('clock=()=>{}')
        for width, height in [(800, 360), (640, 320), (390, 844), (1440, 900)]:
            self.page.set_viewport_size({'width': width, 'height': height})
            for name in ['widgets', 'clock']:
                if self.active_page() != name:
                    self.swipe('.page:not([inert]) .clock-pane', -max(100, int(height * .3)))
                for value in ['1:11', '12:58', '8:08', '10:00', '11:11']:
                    self.page.evaluate('(value)=>paintTime(value,null,false)', value)
                    self.page.wait_for_timeout(100)
                    bounds = self.page.evaluate('''() => {
                        const pane=document.querySelector('.page:not([inert]) .clock-pane');
                        const row=pane.querySelector('.clock-row').getBoundingClientRect();
                        const face=pane.querySelector('.time-face'), date=pane.querySelector('.date').getBoundingClientRect();
                        const c=document.createElement('canvas').getContext('2d');
                        let left=Infinity,right=-Infinity,top=Infinity,bottom=-Infinity;
                        for(const slot of face.children){
                            const glyph=slot.querySelector('.static,.enter'), r=glyph.getBoundingClientRect(), s=getComputedStyle(glyph);
                            c.font=`${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
                            const m=c.measureText(glyph.textContent);
                            const baseline=r.top+(parseFloat(s.lineHeight)-m.fontBoundingBoxAscent-m.fontBoundingBoxDescent)/2+m.fontBoundingBoxAscent;
                            left=Math.min(left,r.left-m.actualBoundingBoxLeft);
                            right=Math.max(right,r.left+m.actualBoundingBoxRight);
                            top=Math.min(top,baseline-m.actualBoundingBoxAscent);
                            bottom=Math.max(bottom,baseline+m.actualBoundingBoxDescent);
                        }
                        const light=document.querySelector('#light').getBoundingClientRect();
                        return {left:left-row.left,right:row.right-right,top:top-row.top,bottom:row.bottom-bottom,
                            width:right-left,height:bottom-top,rowWidth:row.width,rowHeight:row.height,
                            dateGap:top-date.bottom, transform:getComputedStyle(face).transform,
                            lightOverlap:right>light.left&&left<light.right&&bottom>light.top&&top<light.bottom};
                    }''')
                    for edge in ['left','right','top','bottom','dateGap']:
                        self.assertGreaterEqual(bounds[edge], -1.5, (width,height,name,value,bounds))
                    self.assertEqual(bounds['transform'], 'none')
                    self.assertFalse(bounds['lightOverlap'], (width,height,name,value,bounds))
                    # At least one axis must be filled: both cannot fill at once
                    # without distorting the font's native aspect ratio.
                    self.assertGreater(max(bounds['width']/bounds['rowWidth'],
                                           bounds['height']/bounds['rowHeight']), .975,
                                       (width,height,name,value,bounds))
                    self.assertAlmostEqual(bounds['left'], bounds['right'], delta=2)
                    self.assertAlmostEqual(bounds['top'], bounds['bottom'], delta=3)
                overflow = self.page.evaluate('''() => [...document.querySelectorAll('.page:not([inert]) .card,.page:not([inert]) .rings')].filter(e=>e.scrollWidth>e.clientWidth+1||e.scrollHeight>e.clientHeight+1).map(e=>({className:e.className,clientWidth:e.clientWidth,scrollWidth:e.scrollWidth,clientHeight:e.clientHeight,scrollHeight:e.scrollHeight}))''')
                self.assertEqual(overflow, [])
                self.page.screenshot(path=str(output / f'{width}x{height}-{name}.png'))
                if name == 'widgets':
                    self.page.evaluate('selectWidget(1,0,false)')
                    self.page.wait_for_timeout(100)
                    card = self.page.locator('#rail').bounding_box()
                    light = self.page.locator('#light').bounding_box()
                    self.assertLess(card['y']+card['height'], light['y'])
                    self.page.screenshot(path=str(output / f'{width}x{height}-summary.png'))
                    self.page.evaluate('selectWidget(0,0,false)')
        self.assertEqual(self.posts, [])


if __name__ == '__main__':
    unittest.main()
