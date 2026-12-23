"""Site-specific parts for each record pool. Everything that depends on a website's page
layout lives here (and the BPM Supreme selectors in SEL), so it is easy to fix if a site changes.

A pool provides:
    collect(driver, limit) -> list of items to download (web elements or URLs)
    fire(driver, item)     -> start the download of one item
    next_page(driver)      -> go to the next list page, False when there is none
"""
from __future__ import annotations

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


class DJCity(Pool):
    id, name = "djcity", "DJCity"
    domains = ("djcity.com",)
    start_url = "https://www.djcity.com/uk/digital/records.aspx?p=1"

    def logged_out(self, driver):
        return bool(driver.find_elements(By.LINK_TEXT, "Sign In"))

    def collect(self, driver, limit=0, wait=15):
        self.list_url = driver.current_url
        try:
            WebDriverWait(driver, wait).until(EC.presence_of_element_located(
                (By.CSS_SELECTOR, ".float_left.page_left")))
        except TimeoutException:
            return []
        page = driver.find_element(By.CSS_SELECTOR, ".float_left.page_left")
        links = page.find_elements(By.CSS_SELECTOR, ".downloadBtn")
        if limit > 0:
            links = links[:limit]
        track_pages = [u for u in (l.get_attribute("href") for l in links) if u]
        rating = int(self.options.get("djcity_rating", 4))
        files = []
        for n, link in enumerate(track_pages, 1):
            print(f"  reading track page {n}/{len(track_pages)}", flush=True)
            driver.get(link)
            # DJCity wants the song rated before it allows the download. Tracks that were
            # already rated are skipped, as in the original tool.
            stars = driver.find_elements(By.CSS_SELECTOR, ".rating-stars")
            if not stars:
                continue
            try:
                stars[0].find_element(By.CSS_SELECTOR, f'[data-value="{rating}"]').click()
            except WebDriverException:
                continue
            time.sleep(0.5)
            for d in driver.find_elements(By.CSS_SELECTOR, ".float_right.reviw_tdonw"):
                try:
                    url = d.find_element(By.CSS_SELECTOR, "a").get_attribute("href")
                except NoSuchElementException:
                    continue
                if url:
                    files.append(url)
        return files

    def fire(self, driver, item):
        driver.get(item)

    def next_page(self, driver):
        parts = urlparse(self.list_url)
        q = dict(parse_qsl(parts.query, keep_blank_values=True))
        q["p"] = str(int(q.get("p", "1")) + 1)
        nxt = urlunparse(parts._replace(query=urlencode(q)))
        driver.get(nxt)
        if not driver.find_elements(By.CSS_SELECTOR, ".float_left.page_left .downloadBtn"):
            return False
        return True


POOLS = {p.id: p for p in (BPMSupreme, Beatjunkies, DJCity)}


def pool_for_url(url: str):
    host = (urlparse(url).hostname or "").lower()
    for cls in POOLS.values():
        if any(host == d or host.endswith("." + d) for d in cls.domains):
            return cls
    return None
