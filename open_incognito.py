"""Проверка объявлений в окне Chrome, предоставленном через browse."""

import ipaddress
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

SELLER = "e4d94426f9bffa99b07bb3e5d67ae5d2"
SELLER_URL = "https://www.avito.ru/brands/e4d94426f9bffa99b07bb3e5d67ae5d2/all?ysclid=my7ecvc8jc628243177&sellerId=144f8e2ed2cba82bb7df605187762d61"
IP_URL = "https://ifconfig.me/ip"
LIMIT = 10
CHALLENGE_WAIT_SECONDS = 30
MIN_VIEW_SECONDS = 10
SCROLL_TIMEOUT_SECONDS = 60
LOG_FILE = Path(__file__).with_name("avito_check.log")


class Tee:
    def __init__(self, stream, log):
        self.stream = stream
        self.log = log

    def write(self, text):
        self.stream.write(text)
        self.log.write(text)
        self.log.flush()

    def flush(self):
        self.stream.flush()
        self.log.flush()


def browse(tool, **arguments):
    result = subprocess.run(
        ["browse", tool, "--json", json.dumps(arguments, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=100,
        shell=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip()[:200])
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Не удалось прочитать ответ browse: {result.stdout[:150]}") from exc


def evaluate(tab, expression):
    result = browse("eval", tab=tab, expression=expression)
    return result.get("value") if isinstance(result, dict) and "value" in result else result


def is_challenge(tab):
    return bool(evaluate(tab, "(() => /доступ ограничен|подтвердите, что вы человек|проверка безопасности|captcha|робот/i.test(document.title + ' ' + document.body.innerText.slice(0, 3000)))()"))


def wait_for_user(tab):
    if not is_challenge(tab):
        return
    print(f"Ожидаем автоматического прохождения проверки до {CHALLENGE_WAIT_SECONDS} секунд...", flush=True)
    deadline = time.monotonic() + CHALLENGE_WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(min(2, max(0, deadline - time.monotonic())))
        if not is_challenge(tab):
            print("Проверка пройдена автоматически.", flush=True)
            return
    while is_challenge(tab):
        input("Автоматическая проверка не завершилась. Пройдите её в браузере и нажмите Enter: ")


def read_ip(tab):
    result = browse("navigate", tab=tab, url=IP_URL, waitUntil="load", timeout=30000)
    if result.get("status") and result["status"] >= 400:
        raise RuntimeError(f"IP: HTTP {result['status']}")
    text = str(evaluate(tab, "document.body.innerText.trim()"))
    try:
        return str(ipaddress.ip_address(text))
    except ValueError as exc:
        raise RuntimeError("IP: сервис не вернул адрес") from exc


def listings(tab):
    return evaluate(tab, "Array.from(document.querySelectorAll('a[href]'), a => a.href).filter(x => /_[0-9]{6,}(?:[?#]|$)/.test(x))") or []


def view_to_bottom(tab):
    started = time.monotonic()
    deadline = started + SCROLL_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        result = browse("scroll", tab=tab, deltaY=600)
        time.sleep(1)
        if result.get("atBottom"):
            # Recheck after the page has had time to append lazy-loaded content.
            result = browse("scroll", tab=tab, to="bottom")
            if result.get("atBottom"):
                time.sleep(max(0, MIN_VIEW_SECONDS - (time.monotonic() - started)))
                result = browse("scroll", tab=tab, to="bottom")
                if result.get("atBottom"):
                    return
    raise RuntimeError("не удалось подтвердить конец страницы")


def total_listings(tab):
    value = evaluate(tab, "(() => {const m = document.body.innerText.match(/Найдено\\s+([\\d\\s\\u00a0]+)\\s+объявлени/i); return m ? m[1].replace(/\\D/g, '') : null})()")
    return int(value) if value else None


def load_more(tab):
    control = evaluate(tab, """(() => {
      const all = document.querySelector('[data-marker="item_list_with_filters/show_all_button"]');
      if (all) return 'all';
      const more = [...document.querySelectorAll('button, a, [role="button"]')].find(e =>
        /^показать\\s+(ещ[её]|больше)$/i.test(e.innerText.trim()) && e.getClientRects().length);
      if (!more) return null;
      more.setAttribute('data-lutic-load-more', 'true');
      return 'more';
    })()""")
    if control:
        selector = '[data-marker="item_list_with_filters/show_all_button"]' if control == "all" else '[data-lutic-load-more="true"]'
        browse("click", tab=tab, selector=selector)
    else:
        browse("scroll", tab=tab, to="bottom")
    time.sleep(3)
    wait_for_user(tab)


def open_avito():
    roots = (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA"))
    for root in filter(None, roots):
        chrome = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
        if chrome.is_file():
            subprocess.Popen([str(chrome), "--incognito", "--new-window", "https://www.avito.ru/"])
            return
    raise RuntimeError("Google Chrome не найден в стандартных папках установки.")


def main():
    open_avito()
    print("Открывается Chrome инкогнито с Авито. При необходимости пройдите проверку.", flush=True)
    while True:
        input("Предоставьте эту вкладку расширению browse и нажмите Enter: ")
        tabs = browse("tabs").get("tabs", [])
        matches = [t for t in tabs if t.get("lent") and t.get("browser") == "chrome-this-computer" and urlparse(t.get("url", "")).hostname in ("avito.ru", "www.avito.ru")]
        if len(matches) == 1:
            break
        print("Нужна ровно одна переданная вкладка Авито в Chrome. Проверьте доступ и повторите.", flush=True)
    seller_tab = matches[0]["tab"]
    wait_for_user(seller_tab)
    if SELLER not in matches[0].get("url", ""):
        result = browse("navigate", tab=seller_tab, url=SELLER_URL, waitUntil="load", timeout=30000)
        if result.get("status") and result["status"] >= 400:
            raise RuntimeError(f"Страница магазина: HTTP {result['status']}")
    print("Используется переданная вкладка магазина. Для остановки нажмите Ctrl+C.", flush=True)
    wait_for_user(seller_tab)
    seen = set()
    count = 0
    successes = 0
    errors = 0
    total = None
    unchanged = 0
    while True:
        total = total_listings(seller_tab) or total
        found = []
        for url in listings(seller_tab):
            path = urlparse(url).path
            match = re.search(r"_(\d{6,})$", path)
            if match and match.group(1) not in seen:
                seen.add(match.group(1))
                found.append((match.group(1), url))
        if not found:
            if total is not None and count >= total:
                print(f"Проверка завершена. Обработано: {count} из {total}; успешно: {successes}, ошибок: {errors}.", flush=True)
                break
            load_more(seller_tab)
            after = listings(seller_tab)
            unseen = any(re.search(r"_(\d{6,})(?:[?#]|$)", u) and re.search(r"_(\d{6,})(?:[?#]|$)", u).group(1) not in seen for u in after)
            unchanged = 0 if unseen else unchanged + 1
            if unchanged >= 5:
                expected = str(total) if total is not None else "неизвестно"
                print(f"Не удалось загрузить новые объявления. Обработано: {count} из {expected}; успешно: {successes}, ошибок: {errors}. Полнота проверки не подтверждена.", flush=True)
                break
            continue
        unchanged = 0
        for start in range(0, len(found), LIMIT):
            batch = found[start:start + LIMIT]
            opened = []
            try:
                for item_id, url in batch:
                    result = browse("tabs", action="new", url="about:blank", windowOf=seller_tab, browser="chrome-this-computer")
                    opened.append((result["tab"], item_id, url))
                while opened:
                    tab, item_id, url = opened.pop(0)
                    ip = "не определён"
                    reached_bottom = False
                    try:
                        ip = read_ip(tab)
                        result = browse("navigate", tab=tab, url=url, waitUntil="domcontentloaded", timeout=30000)
                        browse("wait_for", tab=tab, selector="h1", timeout=20000)
                        wait_for_user(tab)
                        status = result.get("status")
                        if status and status >= 400:
                            raise RuntimeError(f"HTTP {status}")
                        if result.get("warning") or result.get("pending"):
                            raise RuntimeError("загрузка не подтверждена")
                        view_to_bottom(tab)
                        reached_bottom = True
                        outcome = "страница загружена"
                    except Exception as exc:
                        outcome = f"ошибка: {str(exc)[:120]}"
                    finally:
                        if reached_bottom:
                            try:
                                browse("tabs", action="close", tab=tab)
                            except Exception as exc:
                                outcome += f"; вкладка не закрыта: {str(exc)[:80]}"
                        else:
                            outcome += "; вкладка оставлена открытой"
                    count += 1
                    if outcome == "страница загружена":
                        successes += 1
                    else:
                        errors += 1
                    expected = str(total) if total is not None else "?"
                    print(f"[{count}/{expected}; успешно: {successes}, ошибок: {errors}] Объявление {item_id} | IP проверки: {ip} | {outcome}", flush=True)
            finally:
                for tab, _, _ in opened:
                    try:
                        browse("tabs", action="close", tab=tab)
                    except Exception:
                        pass


if __name__ == "__main__":
    with LOG_FILE.open("a", encoding="utf-8") as log:
        original_stdout, original_stderr = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = Tee(original_stdout, log), Tee(original_stderr, log)
        try:
            print(f"\n--- Запуск: {datetime.now():%Y-%m-%d %H:%M:%S} ---", flush=True)
            try:
                main()
            except KeyboardInterrupt:
                print("\nОстановлено пользователем.")
            except Exception as exc:
                print(f"Ошибка: {exc}", file=sys.stderr)
                try:
                    input("Нажмите Enter, чтобы закрыть окно...")
                except EOFError:
                    pass
                sys.exit(1)
        finally:
            sys.stdout, sys.stderr = original_stdout, original_stderr

