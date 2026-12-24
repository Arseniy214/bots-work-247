import html, io, json, logging, re, socket, sys, time, urllib.request
from datetime import datetime
from pathlib import Path
from curl_cffi import requests

BASE = Path(__file__).parent
CONFIG_PATH, STATE_PATH, PROFILE_DIR = BASE / "config.json", BASE / "state.json", BASE / "chrome_profile"
TG_HOST, WB_HOST = "https://api." + "telegram.org", "https://www." + "wildberries.ru"
CHECK_SEC, CACHED_PROXY = 7200, "UNSET"
KB = {"keyboard": [[{"text": "➕ Добавить"}, {"text": "📋 Список"}], [{"text": "📈 График"}, {"text": "🗑 Удалить"}], [{"text": "🔄 Проверить"}]], "resize_keyboard": True, "is_persistent": True}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("wb-bot")

def load_json(p, d):
    try: return json.loads(p.read_text(encoding="utf-8")) if p.exists() else d
    except Exception: return d

def save_json(p, d): p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

def get_proxies():
    res = []
    for port in (10808, 10809, 2080, 2081, 12334, 7890, 1080, 8080, 8888):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                res += [{"http": f"socks5h://127.0.0.1:{port}", "https": f"socks5h://127.0.0.1:{port}"}, {"http": f"http://127.0.0.1:{port}", "https": f"http://127.0.0.1:{port}"}]
        except OSError: pass
    sp = urllib.request.getproxies()
    if sp.get("https") or sp.get("http"): res.append(sp)
    return res + [None]

def tg_req(tok, method, payload, timeout=12):
    global CACHED_PROXY
    url = f"{TG_HOST}/bot{tok}/{method}"
    if CACHED_PROXY != "UNSET":
        try:
            r = requests.post(url, json=payload, proxies=CACHED_PROXY, timeout=timeout)
            if r.status_code == 200: return r.json()
        except Exception: CACHED_PROXY = "UNSET"
    for pr in get_proxies():
        try:
            r = requests.post(url, json=payload, proxies=pr, timeout=4)
            if r.status_code == 200:
                CACHED_PROXY = pr
                log.info("Прокси для TG запомнен: %s", pr or "напрямую")
                return r.json()
        except Exception: continue
    return None

def send_tg(tok, cid, text, rm=None):
    r = tg_req(tok, "sendMessage", {"chat_id": cid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True, "reply_markup": rm if rm is not None else KB}, 8)
    return bool(r and r.get("ok"))

def send_photo(tok, cid, img, cap):
    import requests as std_req
    global CACHED_PROXY
    url = f"{TG_HOST}/bot{tok}/sendPhoto"
    is_png = img.startswith(bytes.fromhex("89504e470d0a1a0a"))
    photo_name, photo_type = ("chart.png", "image/png") if is_png else ("product.webp", "image/webp")
    for pr in ([CACHED_PROXY] if CACHED_PROXY != "UNSET" else get_proxies()):
        try:
            r = std_req.post(
                url,
                data={"chat_id": str(cid), "caption": cap, "parse_mode": "HTML"},
                files={"photo": (photo_name, img, photo_type)},
                proxies=pr,
                timeout=20,
            )
            if r.status_code == 200:
                CACHED_PROXY = pr
                log.info("Фото успешно отправлено в Telegram!")
                return True
            else:
                log.error("Ошибка отправки фото (%s): %s", r.status_code, r.text[:200])
        except Exception as e:
            log.warning("Не удалось отправить фото через %s: %s", pr, e)
    return False

def fmt_rub(v): return f"{v:,.0f}".replace(",", " ") + " ₽"

def product_image(nm):
    """Загружает основное фото WB по артикулу."""
    nm = int(nm)
    vol, part = nm // 100000, nm // 1000
    ranges = (
        (143, 1), (287, 2), (431, 3), (719, 4), (1007, 5),
        (1061, 6), (1115, 7), (1169, 8), (1313, 9), (1601, 10),
        (1655, 11), (1919, 12), (2045, 13), (2189, 14), (2405, 15),
        (2621, 16), (2837, 17), (3053, 18), (3269, 19), (3485, 20),
        (3701, 21), (3917, 22), (4133, 23), (4350, 24),
    )
    basket = next((number for limit, number in ranges if vol <= limit), 25 + (vol - 4351) // 216)
    # В штатном случае достаточно одной корзины. Соседние корзины оставляем
    # только как короткий запасной вариант для редких старых артикулов.
    for number in (basket, basket - 1):
        if number < 1:
            continue
        url = f"https://basket-{number:02d}.wbbasket.ru/vol{vol}/part{part}/{nm}/images/big/1.webp"
        try:
            response = requests.get(url, impersonate="chrome124", timeout=4)
            if response.status_code == 200 and response.content:
                return response.content
        except Exception as e:
            log.debug("Фото nm=%s basket=%s: %s", nm, number, e)
    return None

def send_product_notice(tok, cid, nm, caption):
    image = product_image(nm)
    if image and send_photo(tok, cid, image, caption):
        return True
    return send_tg(tok, cid, caption)

def render_chart(name, nm, entry):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    hist = entry.get("history") or ([{"t": entry.get("updated_at", datetime.now().isoformat()), "p": entry["price"]}] if entry.get("price") else [])
    dates, prices = [], []
    for h in hist:
        try:
            if h.get("p") is not None:
                dates.append(datetime.fromisoformat(h["t"]))
                prices.append(float(h["p"]))
        except Exception: pass
    if not prices: return None
    fig, ax = plt.subplots(figsize=(9, 4.6), dpi=150)
    fig.patch.set_facecolor("#131722"); ax.set_facecolor("#1E222D")
    ax.grid(True, linestyle="--", linewidth=0.6, color="#2A2E39", alpha=0.8)
    for s in ("top", "right"): ax.spines[s].set_visible(False)
    for s in ("left", "bottom"): ax.spines[s].set_color("#2A2E39")
    low = min(prices)
    if len(prices) > 1:
        ax.plot(dates, prices, color="#CB11AB", linewidth=2.6, zorder=4)
        ax.fill_between(dates, prices, low * 0.96, color="#CB11AB", alpha=0.16, zorder=3)
        ax.set_ylim(low * 0.96, max(prices) * 1.04)
    else: ax.set_ylim(prices[0] * 0.9, prices[0] * 1.1)
    ax.scatter(dates, prices, color="#FFF", edgecolor="#CB11AB", s=50, linewidth=2, zorder=5)
    ax.axhline(low, color="#00E676", linestyle=":", linewidth=1.3, zorder=2)
    for idx in {0, len(prices) - 1, prices.index(low)}:
        ax.annotate(fmt_rub(prices[idx]), (dates[idx], prices[idx]), textcoords="offset points", xytext=(0, 10), ha="center", fontsize=8.5, fontweight="bold", color="#FFF", bbox=dict(boxstyle="round,pad=0.22", fc="#2A2E39", ec="#CB11AB", lw=1), zorder=6)
    status_lbl = fmt_rub(prices[-1]) if entry.get("in_stock", True) else f"Нет в наличии (посл. {fmt_rub(prices[-1])})"
    ax.set_title(f"{name[:42]} (арт. {nm})\nСейчас: {status_lbl} | Мин: {fmt_rub(low)} | Макс: {fmt_rub(max(prices))}", fontsize=10.5, fontweight="bold", color="#E0E3EB", pad=12, loc="left")
    ax.tick_params(colors="#9598A1", labelsize=8)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: fmt_rub(x)))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m\n%H:%M" if len(dates) > 1 else "%d.%m %H:%M"))
    if len(dates) == 1: ax.set_xticks([dates[0]])
    plt.tight_layout()
    buf = io.BytesIO(); plt.savefig(buf, format="png", facecolor="#131722"); plt.close(fig); buf.seek(0)
    return buf.getvalue()

def fetch_prices_api(nms, dest=-1114932, spp=30):
    """Возвращает dict: {nm: {"in_stock": bool, "price": float|None}}."""
    res = {}
    joined = ";".join(str(x) for x in nms)
    for ver in ("v2", "v1"):
        url = f"https://card.wb.ru/cards/{ver}/detail?appType=1&curr=rub&dest={dest}&spp={spp}&nm={joined}"
        try:
            r = requests.get(
                url,
                headers={"Accept": "*/*", "Origin": WB_HOST, "Referer": f"{WB_HOST}/"},
                impersonate="chrome124",
                timeout=10,
                proxies=None,
            )
            if r.status_code != 200:
                continue
            j = r.json()
            prods = j.get("products") or j.get("data", {}).get("products") or []
            for pr in prods:
                pid = str(pr.get("id"))
                price_val = None
                has_stocks = bool(pr.get("totalQuantity", 0) > 0)
                for sz in pr.get("sizes") or []:
                    if sz.get("stocks"):
                        has_stocks = True
                    cur = (sz.get("price") or {}).get("product") or (sz.get("price") or {}).get("total")
                    if cur and not price_val:
                        price_val = cur / 100
                if not price_val and pr.get("salePriceU"):
                    price_val = pr["salePriceU"] / 100
                if price_val:
                    res[pid] = {"in_stock": True, "price": price_val}
                elif not has_stocks:
                    res[pid] = {"in_stock": False, "price": None}
            if res:
                break
        except Exception as e:
            log.debug("API %s ошибка: %s", ver, e)
    return res

def fetch_price_browser(page, nm):
    """Возвращает {"in_stock": bool, "price": float|None} или None при сетевой ошибке."""
    url = f"{WB_HOST}/catalog/{nm}/detail.aspx"
    cap = {}
    def on_res(r):
        if "res" not in cap and r.status == 200 and ("wb.ru" in r.url or "wbbasket.ru" in r.url):
            try:
                j = r.json()
                prods = (j.get("products") or j.get("data", {}).get("products") or [])
                for pr in prods:
                    if str(pr.get("id")) == str(nm) or len(prods) == 1:
                        price_val = None
                        has_stocks = bool(pr.get("totalQuantity", 0) > 0)
                        for sz in (pr.get("sizes") or []):
                            if sz.get("stocks"):
                                has_stocks = True
                            cur = (sz.get("price") or {}).get("product") or (sz.get("price") or {}).get("total")
                            if cur and not price_val:
                                price_val = cur / 100
                        if price_val:
                            cap["res"] = {"in_stock": True, "price": price_val}
                            return
                        if not has_stocks and "sizes" in pr:
                            cap["res"] = {"in_stock": False, "price": None}
                            return
            except Exception: pass
    page.on("response", on_res)
    try:
        page.goto(url, wait_until="commit", timeout=25000)
        captcha_waited = False
        normal_checks = 0
        for _ in range(95):
            if "res" in cap: return cap["res"]
            try:
                txt = page.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception:
                page.wait_for_timeout(400)
                continue
            if txt and "Подозрительная активность" in txt:
                if not captcha_waited:
                    log.info("nm=%s защита WB (таймер ~55 сек), жду авто-проход...", nm)
                    captcha_waited = True
                page.wait_for_timeout(1000)
                continue
            if txt:
                low_txt = txt.lower()
                if any(phrase in low_txt for phrase in ("нет в наличии", "товар закончился", "распродано", "по вашему запросу ничего не найдено")):
                    return {"in_stock": False, "price": None}
                vals = [float(re.sub(r"[^\d]", "", m)) for m in re.findall(r"(\d[\d\s\u00A0\u202F]{0,12})\s*₽", txt) if re.sub(r"[^\d]", "", m)]
                vals = [v for v in vals if 50 <= v <= 5000000]
                if vals:
                    return {"in_stock": True, "price": vals[0]}
                normal_checks += 1
                # Если страница уже загрузилась, но за 10 секунд не появилось ни цены, ни статуса — считаем что товара нет в наличии
                if normal_checks >= 25:
                    return {"in_stock": False, "price": None}
            page.wait_for_timeout(400)
    except Exception as e:
        log.warning("nm=%s ошибка браузера: %s", nm, e)
    finally:
        page.remove_listener("response", on_res)
    return None

def check_once(cfg, state, send_all_photos=False):
    items, changed, alerts = cfg.get("items", []), False, []
    if not items: return 0

    nms = [str(it["nm"]) for it in items]
    dest = cfg.get("dest", -1114932)
    spp = cfg.get("spp", 30)

    fetched = fetch_prices_api(nms, dest=dest, spp=spp)
    missing = [it for it in items if str(it["nm"]) not in fetched]

    if missing:
        from playwright.sync_api import sync_playwright
        log.info("Через API не найдено %d шт., открываю браузер...", len(missing))
        with sync_playwright() as p:
            launch_args = ["--disable-blink-features=AutomationControlled", "--no-proxy-server"]
            try:
                ctx = p.chromium.launch_persistent_context(
                    str(PROFILE_DIR), channel="chrome", headless=False, locale="ru-RU", args=launch_args
                )
            except Exception:
                ctx = p.chromium.launch_persistent_context(
                    str(PROFILE_DIR), headless=False, locale="ru-RU", args=launch_args
                )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            for it in missing:
                nm = str(it["nm"])
                info = fetch_price_browser(page, nm)
                if info:
                    fetched[nm] = info
                time.sleep(1.5)
            ctx.close()

    for it in items:
        nm = str(it["nm"])
        info = fetched.get(nm)
        if not info:
            log.warning("nm=%s не удалось проверить статус/цену", nm)
            continue

        now_s = datetime.now().isoformat(timespec="seconds")
        ent = state.get(nm, {})
        was_in_stock = ent.get("in_stock")
        old_p = ent.get("price")
        name = it.get("name", nm)
        safe_name = html.escape(name)
        link = f"<a href='{WB_HOST}/catalog/{nm}/detail.aspx'>Открыть товар</a>"

        if not info["in_stock"]:
            ent.update({"name": name, "updated_at": now_s, "in_stock": False})
            if was_in_stock is True:
                log.info("nm=%s закончился (нет в наличии)", nm)
            else:
                log.info("nm=%s нет в наличии", nm)
            state[nm], changed = ent, True
            continue

        new_p = info["price"]
        hist = ent.get("history") or ([{"t": ent.get("updated_at", now_s), "p": old_p}] if old_p else [])
        hist.append({"t": now_s, "p": new_p})
        lowest = min(ent["lowest"], new_p) if ent.get("lowest") is not None else new_p

        if was_in_stock is False:
            price_note = f"Цена: <b>{fmt_rub(new_p)}</b>" + (f" (было <s>{fmt_rub(old_p)}</s>)" if old_p and old_p != new_p else "")
            alerts.append((nm, f"🟢 <b>Снова в наличии</b>\n{safe_name}\n{price_note}\n{link}"))
            log.info("nm=%s появился в наличии: %s", nm, fmt_rub(new_p))
        elif old_p is None:
            log.info("nm=%s старт (в наличии): %s", nm, fmt_rub(new_p))
        elif new_p < old_p:
            drop, pct = old_p - new_p, (old_p - new_p) / old_p * 100
            alerts.append((nm, f"📉 <b>Цена снизилась</b>\n{safe_name}\n<s>{fmt_rub(old_p)}</s> → <b>{fmt_rub(new_p)}</b>\nЭкономия {fmt_rub(drop)} (−{pct:.1f}%)\n{link}"))
            log.info("nm=%s %s -> %s", nm, fmt_rub(old_p), fmt_rub(new_p))
        elif new_p > old_p:
            increase, pct = new_p - old_p, (new_p - old_p) / old_p * 100
            alerts.append((nm, f"📈 <b>Цена выросла</b>\n{safe_name}\n<s>{fmt_rub(old_p)}</s> → <b>{fmt_rub(new_p)}</b>\nПодорожание {fmt_rub(increase)} (+{pct:.1f}%)\n{link}"))
            log.info("nm=%s подорожал %s -> %s", nm, fmt_rub(old_p), fmt_rub(new_p))
        else:
            log.info("nm=%s в наличии, без изменений: %s", nm, fmt_rub(new_p))

        ent.update({
            "name": name,
            "updated_at": now_s,
            "in_stock": True,
            "history": hist[-200:],
            "price": new_p,
            "lowest": lowest,
        })
        state[nm], changed = ent, True

    if changed: save_json(STATE_PATH, state)
    tok, cid = cfg["telegram_token"], cfg["chat_id"]
    alert_nms = set()
    for nm, caption in alerts:
        alert_nms.add(nm)
        send_product_notice(tok, cid, nm, caption)
    if send_all_photos:
        for it in items:
            nm = str(it["nm"])
            if nm in alert_nms:
                continue
            ent = state.get(nm, {})
            name = html.escape(it.get("name", nm))
            if ent.get("in_stock") and ent.get("price") is not None:
                caption = f"🛍 <b>{name}</b>\nЦена: <b>{fmt_rub(ent['price'])}</b>\n<a href='{WB_HOST}/catalog/{nm}/detail.aspx'>Открыть товар</a>"
                send_product_notice(tok, cid, nm, caption)
            elif ent.get("in_stock") is False:
                caption = f"📦 <b>{name}</b>\nСейчас нет в наличии."
                send_product_notice(tok, cid, nm, caption)
    return len(alerts)

def handle_tg(cfg, offset, ustate):
    tok, cid, force = cfg["telegram_token"], str(cfg["chat_id"]), False
    res = tg_req(tok, "getUpdates", {"offset": offset, "timeout": 10}, 15)
    if not res or not res.get("ok"): return offset, False, ustate
    for u in res.get("result", []):
        offset = u["update_id"] + 1
        if "callback_query" in u:
            cb = u["callback_query"]
            tg_req(tok, "answerCallbackQuery", {"callback_query_id": cb["id"]}, 5)
            if str(cb.get("message", {}).get("chat", {}).get("id", "")) != cid: continue
            data = cb.get("data", "")
            if data == "cancel": ustate = None; send_tg(tok, cid, "Отменено.")
            elif data.startswith("del_"):
                nm = int(data[4:])
                cfg["items"] = [i for i in cfg.get("items", []) if int(i["nm"]) != nm]
                save_json(CONFIG_PATH, cfg); st = load_json(STATE_PATH, {}); st.pop(str(nm), None); save_json(STATE_PATH, st)
                send_tg(tok, cid, f"🗑 Товар {nm} удалён.")
            elif data.startswith("chart_"):
                nm = data[6:]; st = load_json(STATE_PATH, {}); ent = st.get(nm)
                name = next((i.get("name") for i in cfg.get("items", []) if str(i["nm"]) == nm), f"Товар {nm}")
                img = render_chart(name, nm, ent) if ent else None
                if img: send_photo(tok, cid, img, f'📈 <b>{name}</b>\n<a href="{WB_HOST}/catalog/{nm}/detail.aspx">Открыть на WB</a>')
                else: send_tg(tok, cid, "Нет данных для графика. Нажмите <b>🔄 Проверить</b>.")
            continue

        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id", "")) != cid or not msg.get("text"): continue
        txt = msg["text"].strip(); low = txt.lower()

        if low in ("/start", "/help"):
            ustate = None; send_tg(tok, cid, "🛍 <b>WB Трекер</b>\nОтслеживаю цены и наличие ваших товаров.\nДобавьте артикул, чтобы начать.")
        elif txt == "➕ Добавить" or low == "/add":
            ustate = "add"; send_tg(tok, cid, "➕ <b>Добавление товара</b>\nПришлите артикул или ссылку WB и название.\nНапример: <code>123456789 Кроссовки</code>", {"inline_keyboard": [[{"text": "❌ Отмена", "callback_data": "cancel"}]]})
        elif txt == "📋 Список" or low == "/list":
            ustate = None; st = load_json(STATE_PATH, {}); items = cfg.get("items", [])
            if not items: send_tg(tok, cid, "Список пуст."); continue
            lines = []
            for i, it in enumerate(items, 1):
                ent = st.get(str(it["nm"]))
                if not ent:
                    status_str = "ждёт проверки"
                elif ent.get("in_stock") is False:
                    last_p = f" (посл. {fmt_rub(ent['price'])})" if ent.get("price") else ""
                    status_str = f"❌ <b>Нет в наличии</b>{last_p}"
                elif ent.get("price"):
                    status_str = f"✅ <b>{fmt_rub(ent['price'])}</b>"
                else:
                    status_str = "ждёт"
                lines.append(f"{i}. <a href='{WB_HOST}/catalog/{it['nm']}/detail.aspx'>{it.get('name', it['nm'])}</a> — {status_str}")
            send_tg(tok, cid, "📋 <b>Товары:</b>\n" + "\n".join(lines))
        elif txt == "📈 График" or low == "/chart":
            ustate = None; items = cfg.get("items", [])
            kb = [[{"text": f"📈 {i.get('name', i['nm'])}"[:55], "callback_data": f"chart_{i['nm']}"}] for i in items] + [[{"text": "Отмена", "callback_data": "cancel"}]]
            send_tg(tok, cid, "Выберите товар для графика:" if items else "Список пуст.", {"inline_keyboard": kb} if items else None)
        elif txt == "🗑 Удалить" or low == "/del":
            ustate = None; items = cfg.get("items", [])
            kb = [[{"text": f"❌ {i.get('name', i['nm'])}"[:55], "callback_data": f"del_{i['nm']}"}] for i in items] + [[{"text": "Отмена", "callback_data": "cancel"}]]
            send_tg(tok, cid, "Нажмите на товар для удаления:" if items else "Список пуст.", {"inline_keyboard": kb} if items else None)
        elif txt == "🔄 Проверить" or low == "/check":
            ustate = None; send_tg(tok, cid, "🔄 Проверяю цены..."); force = True
        else:
            clean = re.sub(r"^/add\s*", "", txt, flags=re.I)
            m = re.search(r"/catalog/(\d{6,12})", clean) or re.search(r"\b(\d{6,12})\b", clean)
            if m:
                ustate = None; nm = int(m.group(1))
                name = re.sub(r"https?://\S+", "", clean).replace(m.group(1), "", 1).strip(" -—:") or f"Товар {nm}"
                items = cfg.setdefault("items", [])
                for it in items:
                    if int(it["nm"]) == nm: it["name"] = name; break
                else: items.append({"nm": nm, "name": name})
                save_json(CONFIG_PATH, cfg)
                send_tg(tok, cid, f"✅ Сохранено: {name} ({nm})")
            else:
                send_tg(tok, cid, "⚠️ Не вижу артикул. Напишите так: 123456789 Название" if ustate == "add" else "Используйте кнопки внизу экрана.")
    return offset, force, ustate

def main():
    cfg = load_json(CONFIG_PATH, None)
    if not cfg: sys.exit("Нет config.json")
    if "--once" in sys.argv: check_once(cfg, load_json(STATE_PATH, {}), send_all_photos=True); return
    sec, off, nxt, ust = int(cfg.get("check_interval_seconds", CHECK_SEC)), 0, 0, None
    log.info("Бот запущен (интервал %.1f ч)", sec / 3600)
    send_tg(cfg["telegram_token"], str(cfg["chat_id"]), "🟢 Бот запущен!")
    while True:
        cfg = load_json(CONFIG_PATH, cfg)
        off, force, ust = handle_tg(cfg, off, ust)
        if force or time.time() >= nxt:
            try: check_once(cfg, load_json(STATE_PATH, {}), send_all_photos=False)
            except Exception as e: log.exception("Ошибка: %s", e)
            nxt = time.time() + sec
            log.info("Следующая проверка в %s", datetime.fromtimestamp(nxt).strftime("%H:%M:%S"))
            if force: send_tg(cfg["telegram_token"], str(cfg["chat_id"]), "✅ Проверка завершена!")
        time.sleep(0.3)

if __name__ == "__main__":
    main()

