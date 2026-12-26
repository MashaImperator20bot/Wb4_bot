```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kick_ramp_bot.py — зрители на Kick через user_event tracking.user.watch.livestream.
Telegram-бот версия (aiogram 3).
Pydroid 3: pip install aiogram websockets
Прокси (необязательно): proxies.txt рядом, по одному в строке.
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

try:
    import websockets
except ImportError:
    print("Нет websockets.\nPydroid 3: меню -> Pip -> установить 'websockets'")
    sys.exit(1)

try:
    from aiogram import Bot, Dispatcher
    from aiogram.filters import Command
    from aiogram.types import Message
except ImportError:
    print("Нет aiogram.\nPydroid 3: меню -> Pip -> установить 'aiogram'")
    sys.exit(1)

BOT_TOKEN     = "СЮДА_ВСТАВЬ_ТОКЕН_БОТА"

CHANNEL       = "t2xone"
RAMP_SECONDS  = 600
CONCURRENCY   = 4
CONNECT_GAP   = (0.4, 1.2)
MONITOR_SEC   = 20
COUNT_SEC     = 15
HANDSHAKE_SEC = 15
PING_SEC      = 30
CHURN         = (600, 1200)
MAX_RETRIES   = 30
RETRY_CAP     = 300
FLAT_LIMIT    = 180
LIVE_WAIT     = 600
PROXY_MAXFAIL = 3

TOKEN_URL = "https://websockets.kick.com/viewer/v1/token"
VIEWER_WS = "wss://websockets.kick.com/viewer/v1/connect?token="
SETTINGS_URL = "https://kick.com/api/internal/settings/global"
CLIENT_TOKEN = "e1393935a959b4020a4491574f6490129f678acdaa92760471263db43487f823"
PROXY_FILE = "proxies.txt"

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

stats = {"ok": 0, "fail": 0, "active": 0, "peak": 0, "dead": 0,
         "watched": 0, "closed": 0, "errs": 0, "proxyfail": 0}
STATE = {"channel_id": None, "livestream_id": None, "vod_id": None,
         "count": None, "flat_since": time.time(), "last_verdict": 0}
TARGET = {"n": 0}
VERBOSE = {"left": 0}
PROXIES = []
PROXY_FAILS = {}
PROXY_MODE = "none"
WATCH = {"ms": 120000, "ts": 0.0}
sem = asyncio.Semaphore(CONCURRENCY)
gate = asyncio.Lock()
SSL_CTX = ssl.create_default_context()

# ===== телеграм-часть =====
bot_app = None
dp = Dispatcher()
LOG_CHAT = {"id": None}
TG_QUEUE = []
ENGINE = {"running": False, "stop": None, "task": None, "slug": None}


def log(*a):
    text = " ".join(str(x) for x in a)
    print(text, flush=True)
    if LOG_CHAT["id"]:
        TG_QUEUE.append(text)
        if len(TG_QUEUE) > 150:
            del TG_QUEUE[:50]


async def tg_flush():
    while True:
        await asyncio.sleep(2)
        if TG_QUEUE and LOG_CHAT["id"]:
            text = "\n".join(TG_QUEUE)[:3900]
            TG_QUEUE.clear()
            try:
                await bot_app.send_message(LOG_CHAT["id"], text)
            except Exception:
                pass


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


def detect_proxy_mode():
    global PROXY_MODE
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
    if PROXY_MODE == "none":
        log("! прокси есть, но websockets старый и нет python-socks")
        log("! поставь: pip install python-socks (иначе всё с одного IP)")


def load_proxies():
    if not os.path.exists(PROXY_FILE):
        return []
    out = []
    try:
        with open(PROXY_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    out.append(line if "://" in line else "http://" + line)
    except Exception as e:
        log("proxies.txt:", e)
    return out


def pick_proxy():
    if not PROXIES or PROXY_MODE == "none":
        return None
    alive = [p for p in PROXIES if PROXY_FAILS.get(p, 0) < PROXY_MAXFAIL]
    return random.choice(alive) if alive else None


def mark_proxy(proxy, ok):
    if not proxy:
        return
    if ok:
        PROXY_FAILS[proxy] = 0
    else:
        PROXY_FAILS[proxy] = PROXY_FAILS.get(proxy, 0) + 1
        stats["proxyfail"] += 1


def _session(proxy=None):
    jar = http.cookiejar.CookieJar()
    handlers = [urllib.request.HTTPCookieProcessor(jar)]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)
``````python
# ==================== ТЕЛЕГРАМ-ХВОСТ (вместо main) ====================

async def cmd_start(m: Message):
    LOG_CHAT["id"] = m.chat.id
    await m.answer("Бот готов.\n"
                   "/diag <канал> — диагностика\n"
                   "/ramp <канал> <кол-во> — накрутка\n"
                   "/status — статистика\n"
                   "/stop — остановить")


async def cmd_status(m: Message):
    total = STATE["count"] if isinstance(STATE["count"], int) else 0
    real = max(0, total - stats["active"])
    await m.answer(f"активно {stats['active']} | watch {stats['watched']} | "
                   f"сбоев {stats['fail']} | в счётчике {STATE['count']} | "
                   f"реальных ~{real} | канал: {ENGINE['slug'] or '—'}")


async def cmd_stop(m: Message):
    if not ENGINE["running"]:
        await m.answer("Ничего не запущено.")
        return
    ENGINE["stop"].set()
    await m.answer("Останавливаю...")


async def ramp_run(slug, n):
    TARGET["n"] = n
    ENGINE["slug"] = slug
    log(f"Прокси: {len(PROXIES) if PROXIES else 'нет (один IP)'} | режим: {PROXY_MODE}")
    log(f"Интервал watch: {watch_interval() // 1000} с")

    log("Проверяю эфир...")
    if not await wait_live(slug):
        log("=== СТОП ===")
        if not STATE["livestream_id"]:
            log("  канал офлайн. Запусти стрим и повтори /ramp.")
        else:
            log("  vod_id не приходит — без него watch не привяжется к эфиру.")
        return

    log(f"channel_id={STATE['channel_id']} livestream_id={STATE['livestream_id']} "
        f"vod_id={STATE['vod_id']} зрителей={STATE['count']}")

    VERBOSE["left"] = 1
    interval = RAMP_SECONDS / n
    log(f"Разгон: {n} за {RAMP_SECONDS // 60} мин")

    stop = asyncio.Event()
    ENGINE["stop"] = stop
    tasks = []
    t0 = time.time()
    mon = asyncio.create_task(monitor(stop, t0))
    cnt = asyncio.create_task(counter(stop))
    sup = asyncio.create_task(supervisor(slug, stop))
    try:
        step = max(1, n // 10)
        for i in range(1, n + 1):
            tasks.append(asyncio.create_task(bot(slug, stop)))
            if i % step == 0 or i == n:
                log(f"[{time.time() - t0:5.0f}с] выпущено {i}/{n} | активно {stats['active']}")
            if i < n:
                await asyncio.sleep(interval * random.uniform(0.65, 1.35))
        log("Все выпущены. /stop — стоп.")
        while not stop.is_set():
            await asyncio.sleep(45)
            dead = sum(1 for t in tasks if t.done())
            if dead:
                tasks = [t for t in tasks if not t.done()]
                for _ in range(dead):
                    tasks.append(asyncio.create_task(bot(slug, stop)))
                log(f"  добираю {dead}")
    finally:
        stop.set()
        for t in (mon, cnt, sup):
            t.cancel()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, mon, cnt, sup, return_exceptions=True)
        log("Остановлено.")
        verdict(force=True)
        ENGINE["running"] = False


async def cmd_ramp(m: Message):
    LOG_CHAT["id"] = LOG_CHAT["id"] or m.chat.id
    if ENGINE["running"]:
        await m.answer("Уже запущено. Сначала /stop")
        return
    args = m.get_args().split()
    if not args:
        await m.answer(f"Формат: /ramp <канал> <кол-во>  (канал по умолчанию {CHANNEL})")
        return
    slug = args[0].lower().lstrip("@/")
    try:
        n = int(args[1]) if len(args) > 1 else 10
    except ValueError:
        await m.answer("Кол-во — число.")
        return
    global PROXIES
    PROXIES = load_proxies()
    detect_proxy_mode()
    ENGINE["running"] = True
    await m.answer(f"Запускаю: {slug}, {n} ботов.")
    asyncio.create_task(ramp_run(slug, n))


async def cmd_diag(m: Message):
    LOG_CHAT["id"] = LOG_CHAT["id"] or m.chat.id
    if ENGINE["running"]:
        await m.answer("Идёт накрутка. Сначала /stop")
        return
    args = m.get_args().split()
    slug = args[0].lower().lstrip("@/") if args else CHANNEL
    await m.answer(f"Диагностика {slug}...")
    asyncio.create_task(diag(slug))


async def main():
    global bot_app
    bot_app = Bot(BOT_TOKEN)
    dp.message.register(cmd_start, Command("start"))
    dp.message.register(cmd_diag, Command("diag"))
    dp.message.register(cmd_ramp, Command("ramp"))
    dp.message.register(cmd_status, Command("status"))
    dp.message.register(cmd_stop, Command("stop"))
    asyncio.create_task(tg_flush())
    log("Бот запущен, жду команд.")
    await dp.start_polling(bot_app)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nПрервано.")
``````python
# ==================== СЕРЕДИНА (твой оригинал, без изменений) ====================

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
            raise RuntimeError(f"канал: HTTP {code} {str(d)[:120]}")
    live = d.get("livestream") or {}
    cid, lid, vid = d.get("id"), live.get("id"), live.get("vod_id")
    is_live = bool(live.get("is_live", bool(live))) if lid else False
    return cid, (lid if is_live else None), vid, live.get("viewer_count", 0)


def get_token(prof, proxy=None):
    op = _session(proxy)
    try:
        with op.open(urllib.request.Request("https://kick.com/", headers=_h(prof)), timeout=25) as r:
            r.read(1024)
        time.sleep(random.uniform(0.4, 1.2))
    except Exception:
        pass
    code, d = _json(op, TOKEN_URL, prof, {"X-CLIENT-TOKEN": CLIENT_TOKEN})
    if code != 200:
        raise RuntimeError(f"токен: HTTP {code} {str(d)[:150]}")
    tok = (d.get("data") or {}).get("token") if isinstance(d, dict) else None
    if not tok:
        raise RuntimeError(f"токен пустой: {str(d)[:150]}")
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


def watch_interval():
    if time.time() - WATCH["ts"] < 600:
        return WATCH["ms"]
    WATCH["ts"] = time.time()
    try:
        code, d = _json(_session(), SETTINGS_URL, profile())
        sec = (((d.get("events") or {}).get("tracking.user.watch.livestream") or {})
               .get("interval")) if isinstance(d, dict) else None
        if isinstance(sec, (int, float)) and sec > 0:
            WATCH["ms"] = int(min(300, max(30, sec)) * 1000)
    except Exception:
        pass
    return WATCH["ms"]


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
            log(f"! websockets не знает proxy=, режим -> {PROXY_MODE}")
            return await _open(url, kw, proxy)
    if proxy and PROXY_MODE == "socks":
        try:
            sock = await _socks(proxy)
        except Exception:
            PROXY_MODE = "none"
            log("! SOCKS не поднялся, иду напрямую")
            return await websockets.connect(url, **kw)
        return await websockets.connect(url, sock=sock, ssl=SSL_CTX,
                                        server_hostname="websockets.kick.com", **kw)
    return await websockets.connect(url, **kw)


async def _connect(url, prof, proxy=None):
    base = dict(ping_interval=None, ping_timeout=None, open_timeout=30,
                close_timeout=5, max_queue=32)
    variants = [
        {"additional_headers": {"User-Agent": prof["ua"], "Origin": "https://kick.com"}},
        {"extra_headers": [("User-Agent", prof["ua"]), ("Origin", "https://kick.com")]},
        {},
    ]
    for hv in variants:
        kw = dict(base)
        kw.update(hv)
        try:
            return await _open(url, kw, proxy)
        except TypeError:
            continue
    raise RuntimeError("connect failed")


def num(v):
    try:
        return int(v)
    except Exception:
        return v


def handshake():
    return json.dumps({"type": "channel_handshake",
                       "data": {"message": {"channelId": num(STATE["channel_id"])}}})


def watch_event():
    msg = {"name": "tracking.user.watch.livestream",
           "channel_id": num(STATE["channel_id"]),
           "livestream_id": num(STATE["livestream_id"])}
    if STATE["vod_id"]:
        msg["vod_id"] = STATE["vod_id"]
    return json.dumps({"type": "user_event", "data": {"message": msg}})


def explain():
    if not STATE["livestream_id"]:
        return "канал офлайн — счётчик живёт только на эфире"
    if not STATE["vod_id"]:
        return "нет vod_id — watch-событие уходит без привязки к эфиру"
    if stats["ok"] == 0:
        return "ни одного соединения — смотри ошибки выше"
    if stats["watched"] == 0 and stats["active"] >= 3:
        return "watch-события не отправляются — сокеты падают сразу после открытия"
    if stats["active"] >= 5 and time.time() - STATE["flat_since"] > FLAT_LIMIT:
        if not PROXIES:
            return "watch-события идут, но цифра стоит — режут по одному IP, добавь proxies.txt"
        return "watch-события идут, цифра стоит — прокси, похоже, в чёрных списках"
    if PROXIES and PROXY_MODE == "none":
        return "прокси заданы, но не подключились — стоят без дела"
    return None


def verdict(force=False):
    now = time.time()
    if not force and now - STATE["last_verdict"] < 90:
        return
    reason = explain()
    if not reason:
        return
    STATE["last_verdict"] = now
    log("")
    log("=== ПОЧЕМУ НЕ РАСТЁТ ===")
    log("  " + reason)
    log(f"  факты: активно {stats['active']}, watch {stats['watched']}, "
        f"закрыто сервером {stats['closed']}, сбоев {stats['fail']}, в счётчике {STATE['count']}")
    log("")


async def wait_live(slug):
    end = time.time() + LIVE_WAIT
    while time.time() < end:
        try:
            cid, lid, vid, cnt = await asyncio.to_thread(fetch_channel, slug)
        except Exception as e:
            log("  ошибка опроса:", str(e)[:100])
            await asyncio.sleep(15)
            continue
        STATE.update(channel_id=cid, livestream_id=lid, vod_id=vid)
        if cnt is not None:
            STATE["count"] = cnt
        if lid and vid:
            return True
        log(f"  жду эфир: livestream_id={lid} vod_id={vid}")
        await asyncio.sleep(20)
    return False


async def diag(slug):
    log("=== ДИАГНОСТИКА ===")
    try:
        cid, lid, vid, cnt = await asyncio.to_thread(fetch_channel, slug)
    except Exception as e:
        log("Канал:", e)
        return
    STATE.update(channel_id=cid, livestream_id=lid, vod_id=vid)
    log(f"channel_id={cid} livestream_id={lid} vod_id={vid} зрителей={cnt}")
    if not lid:
        log("!! эфира нет")
    if not vid:
        log("!! vod_id нет")

    prof = profile()
    try:
        tok = await asyncio.to_thread(get_token, prof)
        log("ТОКЕН OK")
    except Exception as e:
        log("ТОКЕН ФЕЙЛ:", e)
        return
    try:
        ws = await _connect(VIEWER_WS + urllib.parse.quote(tok), prof)
    except Exception as e:
        log("WS ФЕЙЛ:", type(e).__name__, str(e)[:180])
        return
    log("WS ОТКРЫТ")

    log(f"-> handshake: {handshake()[:120]}")
    await ws.send(handshake())
    await asyncio.sleep(0.6)
    log(f"-> watch: {watch_event()[:200]}")
    await ws.send(watch_event())

    log("Слушаю 40 секунд, шлю пинг и watch каждые 10 с...")
    for _ in range(4):
        await asyncio.sleep(10)
        try:
            await ws.send(json.dumps({"type": "ping"}))
            await ws.send(watch_event())
        except Exception as e:
            log("сокет умер:", e)
            break
        while True:
            try:
                fr = await asyncio.wait_for(ws.recv(), 0.8)
            except asyncio.TimeoutError:
                break
            log(f"  << {str(fr)[:150]}")

    after = await asyncio.to_thread(get_count, lid)
    log(f"Счётчик: было {cnt}, стало {after}")
    log("ИТОГ:", "прирост есть" if (after is not None and cnt is not None and after > cnt) else "прироста нет")
    await ws.close()


async def _beater(ws, stop):
    while not stop.is_set():
        await asyncio.sleep(HANDSHAKE_SEC + random.uniform(-1, 1))
        await ws.send(handshake())


async def _pinger(ws, stop):
    while not stop.is_set():
        await asyncio.sleep(PING_SEC + random.uniform(-2, 2))
        await ws.send(json.dumps({"type": "ping"}))


async def _watcher(ws, stop):
    while not stop.is_set():
        await asyncio.sleep(watch_interval() / 1000 * random.uniform(0.95, 1.05))
        await ws.send(watch_event())
        stats["watched"] += 1


async def bot(slug, stop):
    prof = profile()
    fails = 0
    while not stop.is_set():
        ws = None
        connected = False
        beat = ping = watch = None
        proxy = pick_proxy()
        try:
            if not STATE["channel_id"]:
                await asyncio.sleep(5)
                continue
            tok = await asyncio.to_thread(get_token, prof, proxy)
            async with gate:
                async with sem:
                    ws = await _connect(VIEWER_WS + urllib.parse.quote(tok), prof, proxy)
                await asyncio.sleep(random.uniform(*CONNECT_GAP))
            mark_proxy(proxy, True)

            await ws.send(handshake())
            await asyncio.sleep(random.uniform(0.3, 0.8))
            await ws.send(watch_event())
            stats["watched"] += 1

            connected = True
            fails = 0
            stats["ok"] += 1
            stats["active"] += 1
            stats["peak"] = max(stats["peak"], stats["active"])
            if TARGET["n"] <= 40:
                log(f"  + зритель ({stats['active']}/{TARGET['n']}) watch отправлен")

            beat = asyncio.create_task(_beater(ws, stop))
            ping = asyncio.create_task(_pinger(ws, stop))
            watch = asyncio.create_task(_watcher(ws, stop))
            until = time.time() + random.uniform(*CHURN)
            while not stop.is_set() and time.time() < until:
                try:
                    fr = await asyncio.wait_for(ws.recv(), 20)
                except asyncio.TimeoutError:
                    continue
                if VERBOSE["left"] > 0:
                    log(f"    << {str(fr)[:120]}")
                if '"ping"' in str(fr).lower():
                    await ws.send(json.dumps({"type": "pong"}))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            mark_proxy(proxy, False)
            stats["fail"] += 1
            if stats["errs"] < 8:
                stats["errs"] += 1
                log(f"  ! {type(e).__name__}: {str(e)[:120]}")
            fails += 1
            if fails >= MAX_RETRIES:
                stats["dead"] += 1
                await asyncio.sleep(600 * random.uniform(0.8, 1.3))
                fails = 0
            else:
                await asyncio.sleep(min(RETRY_CAP, (2 ** min(fails, 8)) * random.uniform(1.5, 3.0)))
        finally:
            for t in (beat, ping, watch):
                if t:
                    t.cancel()
            if connected:
                stats["active"] = max(0, stats["active"] - 1)
            if ws is not None:
                try:
                    await ws.close()
                except Exception:
                    pass


async def monitor(stop, t0):
    while not stop.is_set():
        await asyncio.sleep(MONITOR_SEC)
        total = STATE["count"] if isinstance(STATE["count"], int) else 0
        real = max(0, total - stats["active"])
        log(f"[{time.time() - t0:5.0f}с] активно {stats['active']} | watch {stats['watched']}"
            f" | сбоев {stats['fail']} | в счётчике {STATE['count']} | реальных ~{real}")
        verdict()


async def counter(stop):
    while not stop.is_set():
        await asyncio.sleep(COUNT_SEC)
        c = await asyncio.to_thread(get_count, STATE["livestream_id"])
        if c is None:
            continue
        if STATE["count"] is not None and c > STATE["count"]:
            STATE["flat_since"] = time.time()
            real = max(0, c - stats["active"])
            log(f"    счётчик вырос: {STATE['count']} -> {c} (реальных ~{real})")
        STATE["count"] = c


async def supervisor(slug, stop):
    while not stop.is_set():
        try:
            await asyncio.sleep(240)
            cid, lid, vid, _ = await asyncio.to_thread(fetch_channel, slug)
            STATE["channel_id"] = cid
            if lid:
                STATE["livestream_id"] = lid
            if vid:
                STATE["vod_id"] = vid
        except Exception:
            pass
```
