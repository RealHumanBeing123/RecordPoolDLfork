"""BPM Supreme downloader that runs without prompts.

Usage:
    bpmsupreme-dl login    [--profile DIR] [--browser edge|chrome]
    bpmsupreme-dl download URL --out DIR [--profile DIR] [--pages N] [--tracks N]
                               [--browser edge|chrome] [--headless] [--login-wait SECONDS]

It drives Microsoft Edge (pre-installed on Windows) with its OWN profile folder, so it never
touches your normal browser and you only have to log in once. Selenium Manager (part of
Selenium 4) fetches the matching Edge driver automatically.
"""
from __future__ import annotations

import argparse
import os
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
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

START_URL = "https://app.bpmsupreme.com/new-releases/classic/audio"

# Everything that depends on BPM Supreme's page layout lives here, so it is easy to fix
# if the site changes (these are the selectors the original recordpool-dl used).
SEL = {
    "table": (By.CLASS_NAME, "table-media"),
    "row": (By.CLASS_NAME, "row-container"),
    "genre": (By.XPATH, ".//*[@class='col-category link']"),
    "tags": (By.CLASS_NAME, "row-tags"),
    "download_tag": (By.XPATH, ".//*[@class='tag-view ']"),
    "pagination": (By.CLASS_NAME, "pagination"),
    "selected_page": (By.CLASS_NAME, "selected"),
    "next": (By.XPATH, ".//*[contains(text(), '\u203a')]"),
    "password": (By.CSS_SELECTOR, "input[type=password]"),
    "error_popup": (By.XPATH, ".//*[@class='sweet-alert showSweetAlert visible']"),
}

# Versions you probably do not want (kept from the original tool).
TRACK_IGNORE = {"Short Edit", "Clean Short Edit", "Dirty Short Edit",
                "Quick Hit Clean", "Quick Hit", "Quick Hit Dirty"}
GENRE_IGNORE = {"Alternative", "Bachata", "Banda", "Country", "Corrido", "Cumbia", "Cumbias",
                "Dancehall", "Dembow", "Drum Loops", "Latin Pop", "Mambo", "Mariachi", "Norteno",
                "Reggae", "Reggaeton", "Rock", "Salsa", "Scratch Tools", "Soca"}

PARTIAL_SUFFIXES = (".crdownload", ".tmp", ".part")


def say(msg: str) -> None:
    print(msg, flush=True)


def make_driver(browser: str, profile: Path, out_dir: Path | None, headless: bool,
                driver_path: str | None = None):
    profile.mkdir(parents=True, exist_ok=True)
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
    for extra in os.environ.get("BPMDL_EXTRA_ARGS", "").split():   # for testing / odd setups
        opts.add_argument(extra)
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
    try:
        driver = ctor(**kwargs)
    except WebDriverException as e:
        text = str(e)
        if "user data directory is already in use" in text or "already running" in text.lower():
            raise SystemExit("This BPM Supreme browser profile is already open in another window. "
                             "Close that window and try again.")
        raise SystemExit(f"Could not start {browser.title()}: {text.splitlines()[0]}\n"
                         "Make sure Microsoft Edge is installed and that this PC can reach "
                         "Microsoft's driver download (Selenium downloads it on first run).")
    driver.implicitly_wait(0.5)
    return driver


def needs_login(driver) -> bool:
    url = driver.current_url.lower()
    if any(w in url for w in ("login", "signin", "sign-in")):
        return True
    return bool(driver.find_elements(*SEL["password"]))


def wait_for_login(driver, seconds: int) -> bool:
    """Return True once the page no longer shows a login form."""
    if not needs_login(driver):
        return True
    say(f"Please log in to BPM Supreme in the browser window (waiting up to {seconds} s)...")
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(2)
        try:
            if not needs_login(driver):
                time.sleep(1.5)
                return True
        except WebDriverException:
            return False
    return False


def close_error_popup(driver) -> None:
    for el in driver.find_elements(*SEL["error_popup"]):
        try:
            driver.execute_script("arguments[0].click()", el.find_element(By.CLASS_NAME, "confirm"))
            time.sleep(0.5)
        except WebDriverException:
            pass


def collect_downloads(driver, limit: int = 0, wait: int = 15) -> list:
    """Clickable download elements on the current page (after filtering)."""
    try:
        WebDriverWait(driver, wait).until(EC.visibility_of_element_located(SEL["table"]))
    except TimeoutException:
        return []
    rows = driver.find_element(*SEL["table"]).find_elements(*SEL["row"])
    if limit > 0:
        rows = rows[:limit]
    found = []
    for row in rows:
        try:
            if row.find_element(*SEL["genre"]).text in GENRE_IGNORE:
                continue
            tags = row.find_element(*SEL["tags"]).find_elements(*SEL["download_tag"])
        except NoSuchElementException:
            continue
        found.extend(t for t in tags if t.text not in TRACK_IGNORE)
    return found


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


def next_page(driver) -> bool:
    close_error_popup(driver)
    try:
        container = driver.find_element(*SEL["pagination"])
        el = container.find_element(*SEL["next"])
        if "disabled" in (el.get_attribute("class") or "") or not el.is_displayed():
            return False
        before = driver.current_url
        driver.execute_script("arguments[0].click()", el)
    except (NoSuchElementException, ElementNotInteractableException,
            ElementClickInterceptedException, TimeoutException):
        return False
    time.sleep(1.5)
    return True


def cmd_login(a) -> int:
    driver = make_driver(a.browser, Path(a.profile), None, False, a.driver_path)
    try:
        driver.get(START_URL)
        say("Log in to BPM Supreme in the window that opened. Close the window when you're done.")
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
    out = Path(a.out).resolve()
    driver = make_driver(a.browser, Path(a.profile), out, a.headless, a.driver_path)
    total = 0
    try:
        driver.get(a.url)
        if not wait_for_login(driver, a.login_wait):
            say("ERROR: not logged in. Run the login step first (TuneHarbor: Tools tab, select "
                "recordpool-dl, 'Open console').")
            return 3
        if driver.current_url.rstrip("/") != a.url.rstrip("/") and "bpmsupreme" in driver.current_url:
            driver.get(a.url)       # after login the site may redirect elsewhere
        for page in range(1, a.pages + 1):
            tracks = collect_downloads(driver, a.tracks)
            if not tracks:
                say(f"ERROR: no downloadable tracks found on page {page}. The link may not be a "
                    "list page, your account may not have access, or BPM Supreme changed its layout.")
                return 2 if page == 1 else 0
            say(f"Page {page}/{a.pages}: {len(tracks)} file(s)")
            for i, t in enumerate(tracks, 1):
                before = download_files_in(out)
                try:
                    driver.execute_script("arguments[0].click()", t)
                except StaleElementReferenceException:
                    continue
                if not wait_for_new_file(out, before):
                    say("  (no new file appeared for this one; continuing)")
                total += 1
                pct = int(((page - 1) + i / len(tracks)) * 100 / a.pages)
                say(f"  file {i}/{len(tracks)} requested ({pct}%)")
            if not wait_for_downloads(out):
                say("WARNING: some downloads were still running after 3 minutes.")
            if page < a.pages and not next_page(driver):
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
        p.add_argument("--profile", default=default_profile, help="browser profile folder (keeps your login)")
        p.add_argument("--browser", choices=("edge", "chrome"), default="edge")
        p.add_argument("--driver-path", default=None, help="use this browser driver instead of auto-download")
    d = sub.choices["download"]
    d.add_argument("url", help="a BPM Supreme list page (new releases, a filtered list, a crate...)")
    d.add_argument("--out", required=True, help="folder to save files in")
    d.add_argument("--pages", type=int, default=1, help="how many pages to go through")
    d.add_argument("--tracks", type=int, default=0, help="max tracks per page (0 = all)")
    d.add_argument("--headless", action="store_true", help="hide the browser window (needs a saved login)")
    d.add_argument("--login-wait", type=int, default=300, help="seconds to wait for you to log in")
    a = ap.parse_args(argv)
    return cmd_login(a) if a.cmd == "login" else cmd_download(a)


if __name__ == "__main__":
    sys.exit(main())
