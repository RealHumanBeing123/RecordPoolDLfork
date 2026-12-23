"""Prompt-free record pool downloader (BPM Supreme, DJCity, Beatjunkies) used by TuneHarbor.

Usage:
    bpmsupreme-dl login    [--site all|bpmsupreme|djcity|beatjunkies] [--profile DIR] [--browser edge|chrome]
    bpmsupreme-dl download URL --out DIR [--profile DIR] [--pages N] [--tracks N] [--pool NAME]
                               [--browser edge|chrome] [--headless] [--login-wait SECONDS]

It drives Microsoft Edge (pre-installed on Windows) with its OWN profile folder, so it never
touches your normal browser and you only have to log in once. Selenium Manager (part of
Selenium 4) fetches the matching Edge driver automatically.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    ElementNotInteractableException,
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By

from .pools import POOLS, pool_for_url

PARTIAL_SUFFIXES = (".crdownload", ".tmp", ".part")


def say(msg: str) -> None:
    print(msg, flush=True)


def kill_profile_browsers(profile: Path) -> int:
    """Windows: close leftover Edge/Chrome processes that still hold THIS tool's profile folder
    (for example the login window, or a crashed earlier run). Normal browsers are not touched
    because only processes whose command line contains our profile path are stopped."""
    if os.name != "nt":
        return 0
    ps = ("$p=[regex]::Escape('%s'); $n=0; "
          "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match $p -and "
          "$_.Name -match '^(msedge|chrome)\\.exe$' } | ForEach-Object { "
          "Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $n++ }; $n"
          % str(profile).replace("'", "''"))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           text=True, timeout=60, creationflags=0x08000000)
        time.sleep(1.5)
        return int((r.stdout or "0").strip().splitlines()[-1] or 0)
    except Exception:
        return 0


def _build(browser, profile, out_dir, headless, driver_path, extra):
    if browser == "edge":
        from selenium.webdriver.edge.options import Options
        from selenium.webdriver.edge.service import Service
        opts, ctor = Options(), webdriver.Edge
    else:
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        opts, ctor = Options(), webdriver.Chrome
    opts.add_argument(f"--user-data-dir={profile}")
    opts.add_argument("--no-first-run")
    opts.add_argument("--no-default-browser-check")
    opts.add_argument("--disable-infobars")
    for e in extra + os.environ.get("BPMDL_EXTRA_ARGS", "").split():   # retries / testing / odd setups
        opts.add_argument(e)
    if headless:
        opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1400,1000")
    prefs = {"download.prompt_for_download": False, "download.directory_upgrade": True,
             "safebrowsing.enabled": True,
             # allow several automatic downloads in a row without a permission prompt
             "profile.default_content_setting_values.automatic_downloads": 1}
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        prefs["download.default_directory"] = str(out_dir)
    opts.add_experimental_option("prefs", prefs)
    kwargs = {"options": opts}
    if driver_path:
        kwargs["service"] = Service(executable_path=driver_path)
    return ctor(**kwargs)


def make_driver(browser: str, profile: Path, out_dir: Path | None, headless: bool,
                driver_path: str | None = None):
    profile = Path(profile)
    profile.mkdir(parents=True, exist_ok=True)
    attempts = [[], ["--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
                     "--disable-features=msEdgeSidebarV2"]]
    last = ""
    for n, extra in enumerate(attempts):
        if n == 1:
            say("Browser did not start; closing leftover windows of this tool and retrying...")
            kill_profile_browsers(profile)
        try:
            driver = _build(browser, profile, out_dir, headless, driver_path, extra)
            driver.implicitly_wait(0.5)
            return driver
        except WebDriverException as e:
            last = str(e)
    first = last.splitlines()[0] if last else "unknown error"
    raise SystemExit(f"Could not start {browser.title()}: {first}\n"
                     "Close every Edge window that this tool opened (including the login window) "
                     "and try again. If it keeps failing, check that Microsoft Edge is up to date and "
                     "that this PC can reach Microsoft's driver download (first run only).")


def needs_login(driver, pool=None) -> bool:
    url = driver.current_url.lower()
    if any(w in url for w in ("login", "signin", "sign-in")):
        return True
    if driver.find_elements(By.CSS_SELECTOR, "input[type=password]"):
        return True
    return bool(pool and pool.logged_out(driver))


def wait_for_login(driver, seconds: int, pool=None) -> bool:
    """Return True once the page no longer shows a login form."""
    if not needs_login(driver, pool):
        return True
    say(f"Please log in to {pool.name if pool else 'the record pool'} in the browser window (waiting up to {seconds} s)...")
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(2)
        try:
            if not needs_login(driver, pool):
                time.sleep(1.5)
                return True
        except WebDriverException:
            return False
    return False


def download_files_in(out_dir: Path) -> set[str]:
    return {p.name for p in out_dir.iterdir() if p.is_file()}


def wait_for_downloads(out_dir: Path, timeout: int = 180) -> bool:
    """Wait until no partial files remain and the folder has stopped changing."""
    end = time.time() + timeout
    last, stable_since = None, time.time()
    while time.time() < end:
        names = download_files_in(out_dir)
        partial = [n for n in names if n.lower().endswith(PARTIAL_SUFFIXES)]
        snap = tuple(sorted(names))
        if snap != last:
            last, stable_since = snap, time.time()
        if not partial and time.time() - stable_since >= 2:
            return True
        time.sleep(0.5)
    return False


def wait_for_new_file(out_dir: Path, before: set[str], timeout: int = 90) -> bool:
    """After a click: wait for a new finished (non-partial) file to show up."""
    end = time.time() + timeout
    while time.time() < end:
        names = download_files_in(out_dir)
        new = [n for n in names - before if not n.lower().endswith(PARTIAL_SUFFIXES)]
        partial = [n for n in names if n.lower().endswith(PARTIAL_SUFFIXES)]
        if new and not partial:
            return True
        time.sleep(0.3)
    return False


def dump_page(driver, out: Path, pool) -> None:
    """Save the page the tool is looking at, so selectors can be fixed from it."""
    try:
        f = out / f"_{pool.id}_debug_page.html"
        f.write_text(driver.page_source, encoding="utf-8")
        say(f"Saved the page this tool was looking at to {f} (you can send it to whoever fixes the "
            "selectors; it may contain your username, so look before sharing).")
    except Exception:
        pass


def cmd_login(a) -> int:
    driver = make_driver(a.browser, Path(a.profile), None, False, a.driver_path)
    try:
        wanted = [POOLS[a.site]] if a.site != "all" else list(POOLS.values())
        for n, cls in enumerate(wanted):
            if n == 0:
                driver.get(cls.start_url)
            else:
                driver.switch_to.new_window("tab")      # a real tab (window.open gets popup-blocked)
                driver.get(cls.start_url)
        say("Log in to the record pool site(s) in the window that opened (one tab each). "
            "Close the window when you're done.")
        while True:
            time.sleep(1)
            try:
                driver.current_url  # raises once the user closes the window
            except WebDriverException:
                break
    finally:
        try:
            driver.quit()
        except WebDriverException:
            pass
    say("Login saved in this tool's own browser profile.")
    return 0


def cmd_download(a) -> int:
    cls = POOLS.get(a.pool) if a.pool else pool_for_url(a.url)
    if cls is None:
        say("ERROR: this link is not from a supported record pool (BPM Supreme, DJCity, "
            "Beatjunkies). Use --pool to force one.")
        return 4
    pool = cls({"djcity_rating": a.djcity_rating})
    out = Path(a.out).resolve()
    driver = make_driver(a.browser, Path(a.profile), out, a.headless, a.driver_path)
    total = 0
    try:
        say(f"Pool: {pool.name}")
        driver.get(a.url)
        if not wait_for_login(driver, a.login_wait, pool):
            say("ERROR: not logged in. Run the login step first (TuneHarbor: Tools tab, select "
                "the BPM Supreme downloader, 'Open console (log in / set up)').")
            return 3
        if pool.id == "bpmsupreme" and driver.current_url.rstrip("/") != a.url.rstrip("/") \
                and "bpmsupreme" in driver.current_url:
            driver.get(a.url)       # after login the site may redirect elsewhere
        for page in range(1, a.pages + 1):
            items = pool.collect(driver, a.tracks)
            if not items:
                dump_page(driver, out, pool)
                say(f"ERROR: no downloadable tracks found on page {page}. The link may not be a "
                    f"list page, your account may not have access, or {pool.name} changed its layout.")
                return 2 if page == 1 else 0
            say(f"Page {page}/{a.pages}: {len(items)} file(s)")
            for i, item in enumerate(items, 1):
                before = download_files_in(out)
                try:
                    pool.fire(driver, item)
                except WebDriverException as e:
                    say(f"  could not start file {i}: {str(e).splitlines()[0][:100]}")
                    if "Download Now" in str(e):
                        dump_page(driver, out, pool)
                    continue
                if not wait_for_new_file(out, before):
                    say("  (no new file appeared for this one; continuing)")
                total += 1
                pct = int(((page - 1) + i / len(items)) * 100 / a.pages)
                say(f"  file {i}/{len(items)} requested ({pct}%)")
            if not wait_for_downloads(out):
                say("WARNING: some downloads were still running after 3 minutes.")
            if page < a.pages and not pool.next_page(driver):
                say("No more pages.")
                break
    finally:
        try:
            driver.quit()
        except WebDriverException:
            pass
    say(f"Finished: {total} file(s) requested, saved to {out} (100%)")
    return 0


def main(argv: list[str] | None = None) -> int:
    default_profile = os.environ.get("BPMDL_PROFILE") or str(Path.home() / ".bpmsupreme-dl" / "profile")
    ap = argparse.ArgumentParser(prog="bpmsupreme-dl", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("login", "download"):
        p = sub.add_parser(name)
        p.add_argument("--profile", default=default_profile, help="browser profile folder (keeps your logins)")
        p.add_argument("--browser", choices=("edge", "chrome"), default="edge")
        p.add_argument("--driver-path", default=None, help="use this browser driver instead of auto-download")
    sub.choices["login"].add_argument("--site", choices=["all", *POOLS], default="all",
                                      help="which record pool(s) to open for login")
    d = sub.choices["download"]
    d.add_argument("url", help="a list page from BPM Supreme, DJCity or Beatjunkies")
    d.add_argument("--out", required=True, help="folder to save files in")
    d.add_argument("--pool", choices=list(POOLS), default=None, help="force a pool (normally detected from the link)")
    d.add_argument("--pages", type=int, default=1, help="how many pages to go through")
    d.add_argument("--tracks", type=int, default=0, help="max tracks per page (0 = all)")
    d.add_argument("--djcity-rating", type=int, default=4, choices=[1, 2, 3, 4, 5],
                   help="DJCity needs a track rated before download; stars to give (default 4)")
    d.add_argument("--headless", action="store_true", help="hide the browser window (needs saved logins)")
    d.add_argument("--login-wait", type=int, default=300, help="seconds to wait for you to log in")
    a = ap.parse_args(argv)
    return cmd_login(a) if a.cmd == "login" else cmd_download(a)


if __name__ == "__main__":
    sys.exit(main())
