#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kick_tg.py — бот накрутки Kick. Команды вместо кнопок.
Вставь TOKEN и OWNER ниже.
"""

import asyncio
import http.cookiejar
import json
import os
import random
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

try:
    import websockets
    from aiogram import Bot, Dispatcher
    from aiogram.filters import Command
    from aiogram.types import BufferedInputFile, Message
except ImportError:
    print("pip install aiogram websockets python-socks matplotlib")
    sys.exit(1)

# ==================== ВСТАВЬ СЮДА ====================
TOKEN = "8658142852:AAEs8eleODNngk8lgpU4sv96Mh1OGniw18U"
OWNER = "5801537556"
# =====================================================

CFG_FILE = "cfg.json"
PROXY_FILE = "proxies.txt"
TZ = ZoneInfo("Europe/Moscow")
REMIND_AT = (21, 0)

TOKEN_URL = "https://websockets.kick.com/viewer/v1/token"
VIEWER_WS = "wss://websockets.kick.com/viewer/v1/connect?token="
CLIENT_TOKEN = "e1393935a959b4020a4491574f6490129f678acdaa92760471263db43487f823"

HANDSHAKE_SEC = 15
PING_SEC = 30
CHURN = (900, 1500)
CONCURRENCY = 4
CONNECT_GAP = (0.4, 1.2)
PROXY_MAXFAIL = 3
LIVE_CHECK = 300
OFFLINE_LIMIT = 2
HARD_CAP = 330 * 60
LIFETIME_MIN = 300
SSL_CTX = ssl.create_default_context()

PROFILES = [
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
     '"Not_A Brand";v="8", "Chromium";v="131", "Google Chrome";v="131"', '"Windows"', "?0"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
     '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="24"', '"Windows"', "?0"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
     '"Not_A Brand";v="8", "Chromium";v="131", "Google Chrome";v="131"', '"macOS"', "?0"),
    ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
     '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="24"', '"Linux"', "?0"),
    ("Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
     '"Not_A Brand";v="8", "Chromium";v="131", "Google Chrome";v="131"', '"Android"', "?1"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
     None, '"iOS"', "?1"),
]

PROXY_MODE = "none"
PROXIES = []
PROXY_FAILS = {}
bot_ref = {"bot": None}


def log(*a):
    print(*a, flush=True)


def profile():
    ua, ch, plat, mob = random.choice(PROFILES)
    return {"ua": ua, "ch": ch, "plat": plat, "mob": mob}


def _h(prof, extra=None):
    h = {"User-Agent": prof["ua"],
         "Accept": "application/json, text/plain, */*",
         "Accept-Language": "en-US,en;q=0.9",
         "Referer": "https://kick.com/", "Origin": "https://kick.com",
         "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors",
         "Sec-Fetch-Site": "same-origin",
         "sec-ch-ua-mobile": prof["mob"],
         "sec-ch-ua-platform": prof["plat"]}
    if prof["ch"]:
        h["sec-ch-ua"] = prof["ch"]
    if extra:
        h.update(extra)
    return h


def _has_socks():
    try:
        import python_socks  # noqa: F401
        return True
    except ImportError:
        return False


def load_proxies():
    global PROXIES, PROXY_MODE
    PROXIES = []
    if os.path.exists(PROXY_FILE):
        with open(PROXY_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    PROXIES.append(line if "://" in line else "http://" + line)
    if not PROXIES:
        PROXY_MODE = "none"
        return
    try:
        if int(websockets.__version__.split(".")[0]) >= 14:
            PROXY_MODE = "native"
            return
    except Exception:
        pass
    PROXY_MODE = "socks" if _has_socks() else "none"


def pick_proxy():
    if not PROXIES or PROXY_MODE == "none":
        return None
    alive = [p for p in PROXIES if PROXY_FAILS.get(p, 0) < PROXY_MAXFAIL]
    return random.choice(alive) if alive else None


def mark_proxy(p, ok):
    if not p:
        return
    PROXY_FAILS[p] = 0 if ok else PROXY_FAILS.get(p, 0) + 1


def _session(proxy=None):
    jar = http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)


def _json(op, url, prof, extra=None):
    req = urllib.request.Request(url, headers=_h(prof, extra))
    try:
        with op.open(req, timeout=25) as r:
            return r.status, json.loads(r.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")[:300]


def fetch_channel(slug, proxy=None):
    op = _session(proxy)
    code, d = _json(op, f"https://kick.com/api/v2/channels/{slug}/info", profile())
    if code != 200:
        code, d = _json(op, f"https://kick.com/api/v2/channels/{slug}", profile())
        if code != 200:
            raise RuntimeError(f"HTTP {code}")
    live = d.get("livestream") or {}
    cid = d.get("id")
    lid = live.get("id")
    vid = live.get("vod_id")
    is_live = bool(live.get("is_live", bool(live))) if lid else False
    return cid, (lid if is_live else None), vid, live.get("viewer_count", 0)


def get_token(prof, proxy=None):
    op = _session(proxy)
    try:
        with op.open(urllib.request.Request("https://kick.com/", headers=_h(prof)), timeout=25) as r:
            r.read(1024)
        time.sleep(random.uniform(0.3, 1.0))
    except Exception:
        pass
    code, d = _json(op, TOKEN_URL, prof, {"X-CLIENT-TOKEN": CLIENT_TOKEN})
    if code != 200:
        raise RuntimeError(f"токен HTTP {code}")
    tok = (d.get("data") or {}).get("token") if isinstance(d, dict) else None
    if not tok:
        raise RuntimeError("пустой токен")
    return tok


def get_count(lid, proxy=None):
    if not lid:
        return None
    try:
        code, d = _json(_session(proxy), f"https://kick.com/current-viewers?ids[]={lid}", profile())
        if code == 200 and isinstance(d, list) and d:
            v = d[0].get("viewers")
            return v if isinstance(v, int) else None
    except Exception:
        pass
    return None


def num(v):
    try:
        return int(v)
    except Exception:
        return v


async def _socks(proxy):
    from python_socks.async_.asyncio import Proxy
    return await Proxy.from_url(proxy).connect(dest_host="websockets.kick.com", dest_port=443)


async def _open(url, kw, proxy):
    global PROXY_MODE
    if proxy and PROXY_MODE == "native":
        try:
            return await websockets.connect(url, proxy=proxy, **kw)
        except TypeError:
            PROXY_MODE = "socks" if _has_socks() else "none"
            return await _open(url, kw, proxy)
    if proxy and PROXY_MODE == "socks":
        try:
            sock = await _socks(proxy)
        except Exception:
            return await websockets.connect(url, **kw)
        return await websockets.connect(url, sock=sock, ssl=SSL_CTX,
                                        server_hostname="websockets.kick.com", **kw)
    return await websockets.connect(url, **kw)


async def _connect(url, prof, proxy=None):
    base = dict(ping_interval=None, ping_timeout=None, open_timeout=30,
                close_timeout=5, max_queue=32)
    for hv in ({"additional_headers": {"User-Agent": prof["ua"], "Origin": "https://kick.com"}},
               {"extra_headers": [("User-Agent", prof["ua"]), ("Origin", "https://kick.com")]},
               {}):
        kw = dict(base)
        kw.update(hv)
        try:
            return await _open(url, kw, proxy)
        except TypeError:
            continue
    raise RuntimeError("connect failed")


def make_chart(samples, t0):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from io import BytesIO
        xs = [(t - t0) / 60 for t, _ in samples]
        ys = [c for _, c in samples]
        fig, ax = plt.subplots(figsize=(7, 3.2), dpi=130)
        ax.plot(xs, ys, color="#53fc18", linewidth=2)
        ax.fill_between(xs, ys, color="#53fc18", alpha=0.15)
        ax.set_xlabel("минуты")
        ax.set_ylabel("зрителей")
        ax.set_title("онлайн за сессию")
        ax.grid(alpha=0.25)
        fig.tight_layout()
        buf = BytesIO()
        fig.savefig(buf, format="png")
        plt.close(fig)
        buf.seek(0)
        return buf.read()
    except Exception as e:
        log("график:", e)
        return None


class Ramp:
    def __init__(self):
        self.cfg = {"channel": "t2xone", "count": 25, "ramp": 480, "duration": 0}
        self.load()
        for k, e in (("channel", "KICK_CHANNEL"), ("count", "KICK_COUNT"),
                     ("ramp", "KICK_RAMP"), ("duration", "KICK_DURATION")):
            v = os.getenv(e)
            if not v:
                continue
            if k == "channel":
                self.cfg[k] = v.lower()
            elif k == "count":
                self.cfg[k] = int(v)
            else:
                self.cfg[k] = int(v) * 60
        self.running = False
        self.manual_stop = False
        self.stop_ev = None
        self.tasks = []
        self.stats = {}
        self.state = {}
        self.started_at = 0
        self.last_error = ""
        self.log_lines = []
        self.samples = []
        self.max_count = 0
        self.max_at = []
        self.reason = ""
        self.reset()

    def load(self):
        if os.path.exists(CFG_FILE):
            try:
                with open(CFG_FILE, "r", encoding="utf-8") as f:
                    self.cfg.update(json.load(f))
            except Exception:
                pass

    def save(self):
        try:
            with open(CFG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f)
        except Exception:
            pass

    def reset(self):
        self.stats = {"ok": 0, "fail": 0, "active": 0, "peak": 0,
                      "watched": 0, "errs": 0, "dead": 0}
        self.state = {"channel_id": None, "livestream_id": None, "vod_id": None,
                      "count": None, "flat_since": time.time()}
        self.log_lines = []
        self.samples = []
        self.max_count = 0
        self.max_at = []
        self.reason = ""

    def note(self, s):
        self.log_lines.append(f"{time.strftime('%H:%M:%S')} {s}")
        del self.log_lines[:-8]

    def handshake(self):
        return json.dumps({"type": "channel_handshake",
                           "data": {"message": {"channelId": num(self.state["channel_id"])}}})

    def watch_event(self):
        m = {"name": "tracking.user.watch.livestream",
             "channel_id": num(self.state["channel_id"]),
             "livestream_id": num(self.state["livestream_id"])}
        if self.state["vod_id"]:
            m["vod_id"] = self.state["vod_id"]
        return json.dumps({"type": "user_event", "data": {"message": m}})

    def explain(self):
        if not self.state["livestream_id"]:
            return "канал офлайн"
        if not self.state["vod_id"]:
            return "нет vod_id — watch уходит без привязки"
        if self.stats["ok"] == 0:
            return "соединения не встают — смотри ошибку ниже"
        if self.stats["active"] >= 5 and time.time() - self.state["flat_since"] > 180:
            if not PROXIES:
                return "всё идёт, но цифра стоит — режут по IP, нужны прокси"
            return "всё идёт, цифра стоит — прокси, похоже, в чёрных списках"
        return ""

    async def _beater(self, ws, stop):
        while not stop.is_set():
            await asyncio.sleep(HANDSHAKE_SEC + random.uniform(-1, 1))
            await ws.send(self.handshake())

    async def _pinger(self, ws, stop):
        while not stop.is_set():
            await asyncio.sleep(PING_SEC + random.uniform(-2, 2))
            await ws.send(json.dumps({"type": "ping"}))

    async def _watcher(self, ws, stop):
        while not stop.is_set():
            await asyncio.sleep(120 * random.uniform(0.95, 1.05))
            await ws.send(self.watch_event())
            self.stats["watched"] += 1

    async def _bot(self, slug, stop):
        prof = profile()
        fails = 0
        while not stop.is_set():
            ws = None
            conn = False
            bg = []
            proxy = pick_proxy()
            try:
                if not self.state["channel_id"]:
                    await asyncio.sleep(3)
                    continue
                tok = await asyncio.to_thread(get_token, prof, proxy)
                async with _sem:
                    ws = await _connect(VIEWER_WS + urllib.parse.quote(tok), prof, proxy)
                mark_proxy(proxy, True)
                await asyncio.sleep(random.uniform(*CONNECT_GAP))

                await ws.send(self.handshake())
                await asyncio.sleep(random.uniform(0.3, 0.8))
                await ws.send(self.watch_event())
                self.stats["watched"] += 1

                conn = True
                fails = 0
                self.stats["ok"] += 1
                self.stats["active"] += 1
                self.stats["peak"] = max(self.stats["peak"], self.stats["active"])

                for fn in (self._beater, self._pinger, self._watcher):
                    bg.append(asyncio.create_task(fn(ws, stop)))
                until = time.time() + random.uniform(*CHURN)
                while not stop.is_set() and time.time() < until:
                    try:
                        fr = await asyncio.wait_for(ws.recv(), 20)
                    except asyncio.TimeoutError:
                        continue
                    if '"ping"' in str(fr).lower():
                        await ws.send(json.dumps({"type": "pong"}))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                mark_proxy(proxy, False)
                self.stats["fail"] += 1
                fails += 1
                if self.stats["errs"] < 5:
                    self.stats["errs"] += 1
                    self.last_error = f"{type(e).__name__}: {str(e)[:110]}"
                await asyncio.sleep(min(300, (2 ** min(fails, 7)) * random.uniform(1.5, 3)))
            finally:
                for t in bg:
                    t.cancel()
                if conn:
                    self.stats["active"] = max(0, self.stats["active"] - 1)
                if ws:
                    try:
                        await ws.close()
                    except Exception:
                        pass

    async def _counter(self, stop):
        while not stop.is_set():
            await asyncio.sleep(15)
            c = await asyncio.to_thread(get_count, self.state["livestream_id"])
            if c is None:
                continue
            if self.state["count"] is not None and c > self.state["count"]:
                self.state["flat_since"] = time.time()
            self.state["count"] = c
            self.samples.append((time.time(), c))
            if c > self.max_count:
                self.max_count = c
                self.max_at = [datetime.now(TZ).strftime("%H:%M")]
            elif c == self.max_count and self.max_count > 0:
                t = datetime.now(TZ).strftime("%H:%M")
                if not self.max_at or self.max_at[-1] != t:
                    self.max_at.append(t)

    async def start(self):
        if self.running:
            return "Уже запущено."
        slug = self.cfg["channel"]
        try:
            cid, lid, vid, cnt = await asyncio.to_thread(fetch_channel, slug)
        except Exception as e:
            return f"Не открыл канал: {e}"
        if not lid:
            return "Канал офлайн."
        if not vid:
            return "Нет vod_id — учёт не пойдёт."

        self.reset()
        self.state.update(channel_id=cid, livestream_id=lid, vod_id=vid, count=cnt)
        self.running = True
        self.manual_stop = False
        self.started_at = time.time()
        self.stop_ev = asyncio.Event()
        stop = self.stop_ev

        n = max(1, int(self.cfg["count"]))
        interval = max(0.5, int(self.cfg["ramp"]) / n)
        global _sem
        _sem = asyncio.Semaphore(CONCURRENCY)

        async def runner():
            for _ in range(n):
                if stop.is_set():
                    return
                self.tasks.append(asyncio.create_task(self._bot(slug, stop)))
                await asyncio.sleep(interval * random.uniform(0.65, 1.35))

        self.tasks.append(asyncio.create_task(runner()))
        self.tasks.append(asyncio.create_task(self._counter(stop)))
        self.tasks.append(asyncio.create_task(self._watchdog(slug, stop)))
        return ""

    async def _watchdog(self, slug, stop):
        cap = int(self.cfg["duration"]) or HARD_CAP
        end = time.time() + cap
        while not stop.is_set():
            await asyncio.sleep(60)
            try:
                _, lid, vid, _ = await asyncio.to_thread(fetch_channel, slug)
                if vid:
                    self.state["vod_id"] = vid
            except Exception:
                pass
            if time.time() > end:
                self.reason = "вышло время"
                await self.stop()
                asyncio.create_task(end_report())
                return

    async def stop(self, manual=False):
        if not self.running:
            return "Не запущено."
        if manual:
            self.manual_stop = True
            self.reason = "остановлено вручную"
        self.running = False
        if self.stop_ev:
            self.stop_ev.set()
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks = []
        return ""

    def summary(self):
        if not self.samples:
            return "сессия без данных"
        dur = int(self.samples[-1][0] - self.samples[0][0])
        avg = sum(c for _, c in self.samples) / len(self.samples)
        mins = ", ".join(self.max_at[:6]) or "—"
        return (f"длительность: {dur // 60} мин\n"
                f"средний онлайн: {avg:.1f}\n"
                f"максимум: {self.max_count}\n"
                f"минуты максимума: {mins}\n"
                f"причина остановки: {self.reason or '—'}")

    def report(self):
        total = self.state.get("count")
        active = self.stats["active"]
        total_s = "?" if total is None else str(total)
        real = "?" if total is None else str(max(0, total - active))
        lines = [
            f"<b>{self.cfg['channel']}</b>",
            f"смотрят: <b>{total_s}</b>",
            f"из них людей ≈ <b>{real}</b>",
            f"ботов держится: <b>{active}</b>",
            f"watch: {self.stats['watched']} | сбоев {self.stats['fail']}",
            f"настройки: {self.cfg['count']} ботов, разгон {self.cfg['ramp'] // 60} мин, "
            f"лимит {self.cfg['duration'] // 60 or 'до конца'} мин",
        ]
        if self.running:
            lines.append(f"работаю: {int(time.time() - self.started_at)} с")
        why = self.explain()
        if why:
            lines.append(f"\n⚠️ {why}")
        if self.last_error and self.stats["active"] == 0:
            lines.append(f"\n<code>{self.last_error}</code>")
        if self.log_lines:
            lines.append("\n" + "\n".join(self.log_lines[-3:]))
        return "\n".join(lines)


_sem = asyncio.Semaphore(CONCURRENCY)
ramp = Ramp()
dp = Dispatcher()


def owner_ok(m) -> bool:
    return not OWNER or str(m.chat.id) == str(OWNER)


async def say(m: Message, text: str):
    await m.answer(text, parse_mode="HTML")


async def end_report():
    b = bot_ref["bot"]
    if not b or not OWNER:
        return
    try:
        await b.send_message(int(OWNER), "Сессия завершена.\n\n" + ramp.summary())
        if ramp.samples:
            png = await asyncio.to_thread(make_chart, ramp.samples, ramp.samples[0][0])
            if png:
                await b.send_photo(int(OWNER), BufferedInputFile(png, "chart.png"))
    except Exception as e:
        log("отчёт:", e)


def dispatch_next():
    tok = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPOSITORY")
    ref = os.getenv("GITHUB_REF_NAME") or "main"
    if not tok or not repo:
        return False
    body = json.dumps({"ref": ref, "inputs": {
        "channel": ramp.cfg["channel"],
        "count": str(ramp.cfg["count"]),
        "ramp": str(max(1, ramp.cfg["ramp"] // 60)),
        "duration": str(ramp.cfg["duration"] // 60),
    }}).encode()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/kick.yml/dispatches",
        data=body, method="POST",
        headers={"Authorization": f"Bearer {tok}",
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status in (201, 204)
    except Exception as e:
        log("перезапуск:", e)
        return False


async def live_watch():
    strikes = 0
    was_live = False
    while True:
        await asyncio.sleep(LIVE_CHECK)
        slug = ramp.cfg["channel"]
        try:
            cid, lid, vid, cnt = await asyncio.to_thread(fetch_channel, slug)
        except Exception:
            continue
        if lid:
            strikes = 0
            ramp.state.update(channel_id=cid, livestream_id=lid)
            if vid:
                ramp.state["vod_id"] = vid
            if not was_live:
                was_live = True
                ramp.manual_stop = False
            if not ramp.running and not ramp.manual_stop:
                err = await ramp.start()
                b = bot_ref["bot"]
                if b and OWNER:
                    await b.send_message(int(OWNER),
                                         err or "Эфир пошёл, запускаю.\n\n" + ramp.report(),
                                         parse_mode="HTML")
        else:
            was_live = False
            if ramp.running:
                strikes += 1
                ramp.note(f"проверка: офлайн {strikes}/{OFFLINE_LIMIT}")
                if strikes >= OFFLINE_LIMIT:
                    strikes = 0
                    await ramp.stop()
                    ramp.reason = "эфир закончился"
                    await end_report()


async def reminder():
    while True:
        now = datetime.now(TZ)
        target = now.replace(hour=REMIND_AT[0], minute=REMIND_AT[1], second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        b = bot_ref["bot"]
        if b and OWNER:
            try:
                await b.send_message(
                    int(OWNER),
                    f"Напоминание: сегодня стрим в {REMIND_AT[0]}:{REMIND_AT[1]:02d}. "
                    f"Канал <code>{ramp.cfg['channel']}</code>.", parse_mode="HTML")
            except Exception:
                pass


async def status_loop():
    while True:
        await asyncio.sleep(25)
        b = bot_ref["bot"]
        if ramp.running and b and OWNER:
            try:
                await b.send_message(int(OWNER), ramp.report(), parse_mode="HTML")
            except Exception:
                pass


async def lifetime(stop_polling):
    await asyncio.sleep(LIFETIME_MIN * 60)
    if ramp.running:
        ramp.reason = "смена джобы"
        await ramp.stop()
        await end_report()
    ok = dispatch_next()
    b = bot_ref["bot"]
    if b and OWNER:
        try:
            await b.send_message(int(OWNER),
                                 "Меняю джобу." if ok else "Меняю джобу, но запрос не ушёл.")
        except Exception:
            pass
    await asyncio.sleep(3)
    stop_polling.set()


@dp.message(Command("start"))
async def cmd_start(m: Message):
    if not owner_ok(m):
        await say(m, f"Доступ закрыт. Твой id: <code>{m.chat.id}</code>")
        return
    await say(m,
              "<b>Команды</b>\n"
              "/go — запустить\n/stop — остановить\n/status — состояние\n"
              "/chart — график\n/diag — диагностика\n/proxies — прокси\n"
              "/set channel xqc\n/set count 25\n/set ramp 8\n/set duration 0\n\n"
              + ramp.report())


@dp.message(Command("go"))
async def cmd_go(m: Message):
    if not owner_ok(m):
        return
    err = await ramp.start()
    await say(m, err or "Поехали.\n\n" + ramp.report())


@dp.message(Command("stop"))
async def cmd_stop(m: Message):
    if not owner_ok(m):
        return
    res = await ramp.stop(manual=True)
    await say(m, "Остановлено.\n\n" + ramp.summary() if not res else res)


@dp.message(Command("status"))
async def cmd_status(m: Message):
    if not owner_ok(m):
        return
    await say(m, ramp.report())


@dp.message(Command("chart"))
async def cmd_chart(m: Message):
    if not owner_ok(m):
        return
    if not ramp.samples:
        await say(m, "Пока нечего рисовать.")
        return
    png = await asyncio.to_thread(make_chart, ramp.samples, ramp.samples[0][0])
    if not png:
        await say(m, "График не собрался: нет matplotlib.")
        return
    await m.answer_photo(BufferedInputFile(png, "chart.png"), caption=ramp.summary())


@dp.message(Command("proxies"))
async def cmd_proxies(m: Message):
    if not owner_ok(m):
        return
    alive = sum(1 for p in PROXIES if PROXY_FAILS.get(p, 0) < PROXY_MAXFAIL)
    await say(m, f"Прокси: <b>{len(PROXIES)}</b>, живых {alive}, режим {PROXY_MODE}.\n"
                 "Кинь .txt по одному в строке.")


@dp.message(Command("set"))
async def cmd_set(m: Message):
    if not owner_ok(m):
        return
    parts = (m.text or "").split(maxsplit=2)
    if len(parts) < 3:
        await say(m, "Формат: /set channel xqc | /set count 25 | /set ramp 8 | /set duration 0")
        return
    key, val = parts[1].lower(), parts[2].strip()
    if key == "channel":
        ramp.cfg["channel"] = val.lower().lstrip("@/").split("/")[-1]
    elif key == "count":
        if not val.isdigit():
            await say(m, "Нужно число.")
            return
        ramp.cfg["count"] = int(val)
    elif key in ("ramp", "duration"):
        if not val.isdigit():
            await say(m, "Нужно число минут.")
            return
        ramp.cfg[key] = int(val) * 60
    else:
        await say(m, "Неизвестный параметр.")
        return
    ramp.save()
    await say(m, f"Сохранено: {key} = {val}")


@dp.message(Command("diag"))
async def cmd_diag(m: Message):
    if not owner_ok(m):
        return
    slug = ramp.cfg["channel"]
    try:
        cid, lid, vid, cnt = await asyncio.to_thread(fetch_channel, slug)
    except Exception as e:
        await say(m, f"Канал не открылся: {e}")
        return
    out = [f"channel_id={cid}", f"livestream_id={lid}", f"vod_id={vid}", f"зрителей={cnt}"]
    if not lid:
        out.append("❌ офлайн")
    prof = profile()
    try:
        tok = await asyncio.to_thread(get_token, prof)
        out.append("токен: ок")
    except Exception as e:
        out.append(f"токен: ❌ {e}")
        await say(m, "\n".join(out))
        return
    try:
        ws = await _connect(VIEWER_WS + urllib.parse.quote(tok), prof)
    except Exception as e:
        out.append(f"сокет: ❌ {type(e).__name__} {str(e)[:80]}")
        await say(m, "\n".join(out))
        return
    ramp.state.update(channel_id=cid, livestream_id=lid, vod_id=vid)
    await ws.send(ramp.handshake())
    await asyncio.sleep(0.6)
    await ws.send(ramp.watch_event())
    out.append("сокет открыт, watch отправлен")
    await asyncio.sleep(20)
    after = await asyncio.to_thread(get_count, lid)
    out.append(f"счётчик: {cnt} -> {after}")
    out.append("✅ прирост есть" if (after and cnt is not None and after > cnt) else "❌ прироста нет")
    await ws.close()
    await say(m, "\n".join(out))


@dp.message(lambda m: m.document is not None)
async def on_file(m: Message):
    if not owner_ok(m):
        return
    if not (m.document.file_name or "").lower().endswith((".txt", ".list")):
        await say(m, "Нужен .txt")
        return
    f = await m.bot.download(m.document)
    with open(PROXY_FILE, "w", encoding="utf-8") as out:
        out.write(f.read().decode("utf-8", "ignore"))
    load_proxies()
    await say(m, f"Принял {len(PROXIES)} прокси, режим {PROXY_MODE}.")


async def main():
    if "ВСТАВЬ" in TOKEN:
        print("Впиши TOKEN и OWNER")
        return
    load_proxies()
    b = Bot(TOKEN)
    bot_ref["bot"] = b
    stop_polling = asyncio.Event()
    asyncio.create_task(status_loop())
    asyncio.create_task(live_watch())
    asyncio.create_task(reminder())
    asyncio.create_task(lifetime(stop_polling))
    if os.getenv("AUTOSTART") == "1" and OWNER:
        async def auto():
            await asyncio.sleep(4)
            err = await ramp.start()
            await b.send_message(int(OWNER), err or "Автостарт.\n\n" + ramp.report(),
                                 parse_mode="HTML")
        asyncio.create_task(auto())
    log("бот поднят")
    poll = asyncio.create_task(dp.start_polling(b))
    await stop_polling.wait()
    await dp.stop_polling()
    poll.cancel()
    await asyncio.gather(poll, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
