#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kick_tg.py — Телеграм-бот для накрутки зрителей Kick.
Вставь TOKEN и OWNER ниже. Запуск: python main.py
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
    from aiogram import Bot, Dispatcher, F
    from aiogram.filters import Command
    from aiogram.types import (BufferedInputFile, CallbackQuery,
                               InlineKeyboardButton, InlineKeyboardMarkup, Message)
except ImportError:
    print("pip install aiogram websockets python-socks matplotlib")
    sys.exit(1)

# ==================== ВСТАВЬ СЮДА ====================
TOKEN = "8658142852:AAEs8eleODNngk8lgpU4sv96Mh1OGniw18U"
OWNER = "5801537556"
# =====================================================

CFG_FILE = "cfg.json"
PROXY_FILE = "proxies.txt"
PASSWORD = "7024"
TRIES = 3
LOCK_MIN = 10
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
HARD_CAP = 340 * 60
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

AUTH = {}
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
            if v:
                self.cfg[k] = v.lower() if k == "channel" else int(v)
        self.running = False
        self.manual_stop = False
        self.stop_ev = None
        self.tasks = []
        self.stats = {}
        self.state = {}
        self.status_msg = None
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
                json.dump({k: v for k, v in self.cfg.items() if not k.startswith("_")}, f)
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

    async def start(self, auto=False):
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

        n = int(self.cfg["count"])
        interval = int(self.cfg["ramp"]) / max(1, n)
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


def authed(chat_id) -> bool:
    a = AUTH.get(chat_id)
    return bool(a and a.get("ok"))


def kb_pad():
    rows = []
    for chunk in ("123", "456", "789"):
        rows.append([InlineKeyboardButton(text=c, callback_data=f"pw_{c}") for c in chunk])
    rows.append([InlineKeyboardButton(text="0", callback_data="pw_0"),
                 InlineKeyboardButton(text="⌫", callback_data="pw_del"),
                 InlineKeyboardButton(text="✓", callback_data="pw_ok")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def kb_main():
    r = "⏹ Стоп" if ramp.running else "▶️ Запустить"
    d = "stop" if ramp.running else "start"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=r, callback_data=d),
         InlineKeyboardButton(text="📊 Статус", callback_data="status")],
        [InlineKeyboardButton(text="📈 График", callback_data="chart"),
         InlineKeyboardButton(text="📡 Прокси", callback_data="proxies")],
        [InlineKeyboardButton(text="⚙️ Канал", callback_data="set_channel"),
         InlineKeyboardButton(text="👥 Ботов", callback_data="set_count")],
        [InlineKeyboardButton(text="⏱ Разгон", callback_data="set_ramp"),
         InlineKeyboardButton(text="⌛ Лимит", callback_data="set_duration")],
        [InlineKeyboardButton(text="🔍 Диагностика", callback_data="diag")],
    ])


def kb_back():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="menu")]])


def owner_ok(m) -> bool:
    return not OWNER or str(m.chat.id) == str(OWNER)


@dp.message(Command("start"))
async def cmd_start(m: Message):
    if not owner_ok(m):
        await m.answer(f"Доступ закрыт. Твой id: <code>{m.chat.id}</code>")
        return
    if not authed(m.chat.id):
        AUTH[m.chat.id] = {"ok": False, "tries": 0, "buf": "", "lock": 0}
        await m.answer("Пароль. Введи кнопками:", reply_markup=kb_pad())
        return
    await m.answer("Меню:", reply_markup=kb_main())


@dp.callback_query(F.data.startswith("pw_"))
async def cb_pw(c: CallbackQuery):
    a = AUTH.setdefault(c.chat.id, {"ok": False, "tries": 0, "buf": "", "lock": 0})
    if time.time() < a.get("lock", 0):
        left = int((a["lock"] - time.time()) / 60) + 1
        await c.answer(f"Заблокировано на {left} мин", show_alert=True)
        return
    act = c.data[3:]
    if act == "del":
        a["buf"] = a["buf"][:-1]
    elif act != "ok":
        a["buf"] = (a["buf"] + act)[:4]

    if a["buf"] == PASSWORD:
        a["ok"] = True
        a["tries"] = 0
        await c.message.edit_text("Верно. Меню:", reply_markup=kb_main())
        await c.answer()
        return

    if len(a["buf"]) >= 4:
        a["tries"] = a.get("tries", 0) + 1
        a["buf"] = ""
        if a["tries"] >= TRIES:
            a["lock"] = time.time() + LOCK_MIN * 60
            a["tries"] = 0
            await c.message.edit_text(f"Неверно {TRIES} раза. Пауза {LOCK_MIN} мин.",
                                      reply_markup=kb_pad())
            await c.answer()
            return
        await c.message.edit_text(f"Неверно. Осталось {TRIES - a['tries']}:",
                                  reply_markup=kb_pad())
        await c.answer()
        return

    await c.message.edit_text(f"Ввод: <code>{a['buf'] or '·'}</code>", reply_markup=kb_pad())
    await c.answer()


@dp.callback_query(F.data == "menu")
async def cb_menu(c: CallbackQuery):
    if not authed(c.chat.id):
        await cmd_start(c.message)
        return
    await c.message.edit_text(
        f"канал: <code>{ramp.cfg['channel']}</code> | ботов: {ramp.cfg['count']}",
        reply_markup=kb_main())
    await c.answer()


@dp.callback_query(F.data == "start")
async def cb_start(c: CallbackQuery):
    if not authed(c.chat.id):
        return
    await c.answer("Запускаю...")
    err = await ramp.start()
    ramp.status_msg = await c.message.edit_text(
        (err if err else "Поехали.") + "\n\n" + ramp.report(), reply_markup=kb_main())


@dp.callback_query(F.data == "stop")
async def cb_stop(c: CallbackQuery):
    if not authed(c.chat.id):
        return
    await c.answer("Останавливаю...")
    await ramp.stop(manual=True)
    await c.message.edit_text("Остановлено.\n\n" + ramp.summary(), reply_markup=kb_main())


@dp.callback_query(F.data == "status")
async def cb_status(c: CallbackQuery):
    if not authed(c.chat.id):
        return
    await c.message.edit_text(ramp.report(), reply_markup=kb_main())
    await c.answer()


@dp.callback_query(F.data == "chart")
async def cb_chart(c: CallbackQuery):
    if not authed(c.chat.id):
        return
    if not ramp.samples:
        await c.answer("Пока нечего рисовать", show_alert=True)
        return
    await c.answer("Рисую...")
    png = await asyncio.to_thread(make_chart, ramp.samples, ramp.samples[0][0])
    if not png:
        await c.message.answer("График не собрался: нет matplotlib")
        return
    await c.message.answer_photo(BufferedInputFile(png, "chart.png"), caption=ramp.summary())


@dp.callback_query(F.data == "proxies")
async def cb_proxies(c: CallbackQuery):
    if not authed(c.chat.id):
        return
    txt = (f"Прокси: <b>{len(PROXIES)}</b>\n"
           f"живых: {sum(1 for p in PROXIES if PROXY_FAILS.get(p, 0) < PROXY_MAXFAIL)}\n\n"
           "Кинь .txt по одному в строке — подхвачу сразу.\n"
           "Формат: <code>http://user:pass@host:port</code> или <code>host:port</code>")
    await c.message.edit_text(txt, reply_markup=kb_back())
    await c.answer()


@dp.message(F.document)
async def on_file(m: Message):
    if not authed(m.chat.id):
        return
    if not (m.document.file_name or "").lower().endswith((".txt", ".list")):
        await m.answer("Нужен .txt")
        return
    f = await m.bot.download(m.document)
    with open(PROXY_FILE, "w", encoding="utf-8") as out:
        out.write(f.read().decode("utf-8", "ignore"))
    load_proxies()
    await m.answer(f"Принял {len(PROXIES)} прокси. Режим: {PROXY_MODE}", reply_markup=kb_main())


@dp.callback_query(F.data == "diag")
async def cb_diag(c: CallbackQuery):
    if not authed(c.chat.id):
        return
    await c.answer("Проверяю...")
    slug = ramp.cfg["channel"]
    try:
        cid, lid, vid, cnt = await asyncio.to_thread(fetch_channel, slug)
    except Exception as e:
        await c.message.edit_text(f"Канал не открылся: {e}", reply_markup=kb_back())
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
        await c.message.edit_text("\n".join(out), reply_markup=kb_back())
        return
    try:
        ws = await _connect(VIEWER_WS + urllib.parse.quote(tok), prof)
    except Exception as e:
        out.append(f"сокет: ❌ {type(e).__name__} {str(e)[:80]}")
        await c.message.edit_text("\n".join(out), reply_markup=kb_back())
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
    await c.message.edit_text("\n".join(out), reply_markup=kb_back())


async def ask(c: CallbackQuery, key: str, hint: str, kb=None):
    if not authed(c.chat.id):
        return
    ramp.cfg["_await"] = key
    await c.message.edit_text(hint, reply_markup=kb or kb_back())
    await c.answer()


@dp.callback_query(F.data == "set_channel")
async def cb_channel(c: CallbackQuery):
    await ask(c, "channel", "Пришли slug канала, например <code>xqc</code>")


@dp.callback_query(F.data == "set_count")
async def cb_count(c: CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=str(v), callback_data=f"cnt_{v}") for v in (10, 25, 50)],
        [InlineKeyboardButton(text="100", callback_data="cnt_100"),
         InlineKeyboardButton(text="◀️ Назад", callback_data="menu")]])
    await ask(c, "count", "Сколько ботов?", kb)


@dp.callback_query(F.data.startswith("cnt_"))
async def cb_cnt(c: CallbackQuery):
    if not authed(c.chat.id):
        return
    ramp.cfg["count"] = int(c.data.split("_")[1])
    ramp.cfg.pop("_await", None)
    ramp.save()
    await c.message.edit_text(f"Ботов: {ramp.cfg['count']}", reply_markup=kb_main())
    await c.answer()


@dp.callback_query(F.data == "set_ramp")
async def cb_ramp(c: CallbackQuery):
    await ask(c, "ramp", "За сколько минут выпустить всех? Пришли число минут.")


@dp.callback_query(F.data == "set_duration")
async def cb_duration(c: CallbackQuery):
    await ask(c, "duration", "Лимит работы в минутах. <code>0</code> — до конца эфира.")


@dp.message(F.text)
async def on_text(m: Message):
    if not authed(m.chat.id):
        return
    key = ramp.cfg.get("_await")
    if not key:
        await m.answer("Меню:", reply_markup=kb_main())
        return
    val = m.text.strip()
    if key == "channel":
        ramp.cfg["channel"] = val.lower().lstrip("@/").split("/")[-1]
    elif key in ("ramp", "duration"):
        if not val.isdigit():
            await m.answer("Нужно число минут.")
            return
        ramp.cfg[key] = int(val) * 60
    else:
        await m.answer("Не понял.")
        return
    ramp.cfg.pop("_await", None)
    ramp.save()
    await m.answer("Сохранено.", reply_markup=kb_main())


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
                err = await ramp.start(auto=True)
                b = bot_ref["bot"]
                if b and OWNER:
                    await b.send_message(int(OWNER),
                                         err or "Эфир пошёл, запускаю.\n\n" + ramp.report())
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
                    f"Канал <code>{ramp.cfg['channel']}</code>.")
            except Exception:
                pass


async def status_loop():
    while True:
        await asyncio.sleep(25)
        if ramp.running and ramp.status_msg:
            try:
                await ramp.status_msg.edit_text(ramp.report(), reply_markup=kb_main())
            except Exception:
                pass


async def main():
    if "ВСТАВЬ" in TOKEN:
        print("Впиши TOKEN и OWNER")
        return
    load_proxies()
    b = Bot(TOKEN)
    bot_ref["bot"] = b
    asyncio.create_task(status_loop())
    asyncio.create_task(live_watch())
    asyncio.create_task(reminder())
    if os.getenv("AUTOSTART") == "1" and OWNER:
        async def auto():
            await asyncio.sleep(4)
            err = await ramp.start(auto=True)
            await b.send_message(int(OWNER), err or "Автостарт.\n\n" + ramp.report(),
                                 reply_markup=kb_main())
        asyncio.create_task(auto())
    log("бот поднят")
    await dp.start_polling(b)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
