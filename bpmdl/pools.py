"""Site-specific parts for each record pool. Everything that depends on a website's page
layout lives here (and the BPM Supreme selectors in SEL), so it is easy to fix if a site changes.

A pool provides:
    collect(driver, limit) -> list of items to download (web elements or URLs)
    fire(driver, item)     -> start the download of one item
    next_page(driver)      -> go to the next list page, False when there is none
"""
from __future__ import annotations

import re
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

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

# ---- BPM Supreme -------------------------------------------------------------------------
SEL = {
    "table": (By.CLASS_NAME, "table-media"),
    "row": (By.CLASS_NAME, "row-container"),
    "genre": (By.XPATH, ".//*[@class='col-category link']"),
    "tags": (By.CLASS_NAME, "row-tags"),
    "download_tag": (By.XPATH, ".//*[@class='tag-view ']"),
    "pagination": (By.CLASS_NAME, "pagination"),
    "next": (By.XPATH, ".//*[contains(text(), '\u203a')]"),
    "error_popup": (By.XPATH, ".//*[@class='sweet-alert showSweetAlert visible']"),
}
TRACK_IGNORE = {"Short Edit", "Clean Short Edit", "Dirty Short Edit",
                "Quick Hit Clean", "Quick Hit", "Quick Hit Dirty"}
GENRE_IGNORE = {"Alternative", "Bachata", "Banda", "Country", "Corrido", "Cumbia", "Cumbias",
                "Dancehall", "Dembow", "Drum Loops", "Latin Pop", "Mambo", "Mariachi", "Norteno",
                "Reggae", "Reggaeton", "Rock", "Salsa", "Scratch Tools", "Soca"}


def _js_click(driver, el) -> None:
    driver.execute_script("arguments[0].click()", el)


class Pool:
    id = ""
    name = ""
    domains: tuple[str, ...] = ()
    start_url = ""

    def __init__(self, options=None):
        self.options = options or {}
        self.list_url = ""

    def logged_out(self, driver) -> bool:
        """Site-specific sign-in hint (the generic check in cli.py also runs)."""
        return False

    def collect(self, driver, limit: int = 0) -> list:
        raise NotImplementedError

    def fire(self, driver, item) -> None:
        raise NotImplementedError

    def next_page(self, driver) -> bool:
        raise NotImplementedError

    def back_to_list(self, driver) -> None:
        """Called after downloads that navigated away from the list page."""
        if self.list_url and driver.current_url != self.list_url:
            driver.get(self.list_url)


class BPMSupreme(Pool):
    id, name = "bpmsupreme", "BPM Supreme"
    domains = ("bpmsupreme.com",)
    start_url = "https://app.bpmsupreme.com/new-releases/classic/audio"

    def collect(self, driver, limit=0, wait=15):
        self.list_url = driver.current_url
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

    def fire(self, driver, item):
        try:
            _js_click(driver, item)
        except StaleElementReferenceException:
            pass

    def next_page(self, driver):
        for el in driver.find_elements(*SEL["error_popup"]):
            try:
                _js_click(driver, el.find_element(By.CLASS_NAME, "confirm"))
                time.sleep(0.5)
            except WebDriverException:
                pass
        try:
            el = driver.find_element(*SEL["pagination"]).find_element(*SEL["next"])
            if "disabled" in (el.get_attribute("class") or "") or not el.is_displayed():
                return False
            _js_click(driver, el)
        except (NoSuchElementException, ElementNotInteractableException,
                ElementClickInterceptedException, TimeoutException):
            return False
        time.sleep(1.5)
        return True


class Beatjunkies(Pool):
    id, name = "beatjunkies", "Beatjunkies"
    domains = ("beatjunkies.com",)
    start_url = "https://www.beatjunkies.com/record-pool/page/1/"

    def collect(self, driver, limit=0, wait=15):
        self.list_url = driver.current_url
        try:
            WebDriverWait(driver, wait).until(EC.presence_of_element_located(
                (By.CSS_SELECTOR, ".widget.widget-beats.playlist")))
        except TimeoutException:
            return []
        playlist = driver.find_element(By.CSS_SELECTOR, ".widget.widget-beats.playlist")
        songs = playlist.find_elements(
            By.CSS_SELECTOR, ".glyphicon.glyphicon-arrow-down.icon-right.inline-exclude")
        if limit > 0:
            songs = songs[:limit]
        return [u for u in (s.get_attribute("href") for s in songs) if u]

    def fire(self, driver, item):
        driver.get(item)               # the link itself is the file download

    def next_page(self, driver):
        self.back_to_list(driver)
        link = driver.find_elements(By.CLASS_NAME, "nextpostslink")
        if not link:
            return False
        _js_click(driver, link[0])
        time.sleep(1.5)
        return True


_UP = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_LOW = "abcdefghijklmnopqrstuvwxyz"


def _text_xpath(tags: str, phrase: str) -> str:
    """XPath for elements whose visible text contains `phrase` (case-insensitive)."""
    parts = [f"//{t}[contains(translate(normalize-space(.), '{_LOW}', '{_UP}'), '{phrase.upper()}')]"
             for t in tags.split("|")]
    return " | ".join(parts)


class DJCity(Pool):
    """DJCity. Accepts a single record page (https://www.djcity.com/records/<id>-<name>) or a list
    page. For each record the tool rates it (DJCity requires a rating) and presses Download Now."""
    id, name = "djcity", "DJCity"
    domains = ("djcity.com",)
    start_url = "https://www.djcity.com/"
    RECORD = re.compile(r"/records/\d+", re.I)
    DOWNLOAD_PHRASES = ("DOWNLOAD NOW", "DOWNLOAD")

    def logged_out(self, driver):
        return bool(driver.find_elements(By.LINK_TEXT, "Sign In")) or \
            bool(driver.find_elements(By.LINK_TEXT, "Log In"))

    # --- list / record discovery ------------------------------------------------------
    def collect(self, driver, limit=0, wait=15):
        self.list_url = driver.current_url
        if self.RECORD.search(urlparse(driver.current_url).path):
            return [driver.current_url]                      # a single record page
        time.sleep(2)
        urls, seen = [], set()
        anchors = driver.find_elements(By.CSS_SELECTOR, "a[href*='/records/']")
        anchors += driver.find_elements(By.CSS_SELECTOR, ".float_left.page_left .downloadBtn")  # old layout
        for a in anchors:
            href = a.get_attribute("href") or ""
            is_record = bool(self.RECORD.search(urlparse(href).path))
            if (is_record or "downloadBtn" in (a.get_attribute("class") or "")) and href not in seen:
                seen.add(href)
                urls.append(href)
        return urls[:limit] if limit > 0 else urls

    # --- one record ---------------------------------------------------------------------
    def _rate(self, driver) -> bool:
        n = int(self.options.get("djcity_rating", 4))
        for css in (f'.rating-stars [data-value="{n}"]', f'[class*="rating"] [data-value="{n}"]',
                    f'[class*="rating"] [data-rating="{n}"]', f'[data-value="{n}"]'):
            for el in driver.find_elements(By.CSS_SELECTOR, css):
                try:
                    if el.is_displayed():
                        _js_click(driver, el)
                        time.sleep(0.8)
                        return True
                except WebDriverException:
                    continue
        return False

    def _download_button(self, driver):
        for phrase in self.DOWNLOAD_PHRASES:
            for el in driver.find_elements(By.XPATH, _text_xpath("a|button", phrase)):
                try:
                    if el.is_displayed():
                        return el
                except WebDriverException:
                    continue
        return None

    def fire(self, driver, item):
        if driver.current_url.split("#")[0] != item.split("#")[0]:
            driver.get(item)
            time.sleep(1.5)
        rated = False
        btn = self._download_button(driver)
        if btn is None:
            rated = self._rate(driver)                   # some records only show the button after rating
            btn = self._download_button(driver)
        if btn is None:
            old = [d.find_element(By.CSS_SELECTOR, "a").get_attribute("href")       # old site layout
                   for d in driver.find_elements(By.CSS_SELECTOR, ".float_right.reviw_tdonw")]
            if old:
                for url in filter(None, old):
                    driver.get(url)
                    time.sleep(0.8)
                return
            raise WebDriverException("no 'Download Now' button found on " + item)
        handles = list(driver.window_handles)
        _js_click(driver, btn)
        time.sleep(1.2)
        if not rated and self._rate(driver):             # rating pop-up after pressing the button
            btn = self._download_button(driver)
            if btn is not None:
                _js_click(driver, btn)
                time.sleep(1.0)
        # close any tab the site opened for the download and go back to our tab
        for h in list(driver.window_handles):
            if h not in handles:
                try:
                    driver.switch_to.window(h)
                    driver.close()
                except WebDriverException:
                    pass
        driver.switch_to.window(handles[0])

    def next_page(self, driver):
        self.back_to_list(driver)
        for xp in ("//a[@rel='next']", _text_xpath("a", "NEXT"), "//a[contains(text(), '\u203a')]",
                   "//a[contains(text(), '\u00bb')]"):
            for el in driver.find_elements(By.XPATH, xp):
                try:
                    if el.is_displayed():
                        _js_click(driver, el)
                        time.sleep(2)
                        self.list_url = driver.current_url
                        return True
                except WebDriverException:
                    continue
        parts = urlparse(self.list_url)                  # old layout: ?p=N
        q = dict(parse_qsl(parts.query, keep_blank_values=True))
        if "p" not in q and "page" not in q:
            return False
        key = "p" if "p" in q else "page"
        q[key] = str(int(q[key]) + 1)
        driver.get(urlunparse(parts._replace(query=urlencode(q))))
        self.list_url = driver.current_url
        return bool(self.collect(driver, 1))


POOLS = {p.id: p for p in (BPMSupreme, Beatjunkies, DJCity)}


def pool_for_url(url: str):
    host = (urlparse(url).hostname or "").lower()
    for cls in POOLS.values():
        if any(host == d or host.endswith("." + d) for d in cls.domains):
            return cls
    return None
