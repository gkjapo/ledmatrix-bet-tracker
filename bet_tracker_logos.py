"""Bet Tracker team logos.

LEDMatrix ships the logos of the big American leagues, one file per abbreviation. In
soccer and college two teams can share one (BRE is Brentford and Brest), so those are
downloaded once from ESPN and kept by team number.

Some logos, such as Iowa's, are black, which a panel shows as nothing. ESPN has a second
version of each for dark backgrounds, so that one comes first.

load() reads and downloads, so call it from update(). get() only looks in memory.
"""

import re
import time

from PIL import Image

from src.logo_downloader import download_missing_logo

SHIPPED = {"nfl": "nfl_logos", "nba": "nba_logos", "mlb": "mlb_logos", "nhl": "nhl_logos",
           "wnba": "wnba_logos"}  # under assets/sports
SAFE_URL = re.compile(r"https://[a-z0-9]+\.espncdn\.com/[\w./%-]+\.png")
MAX_DOWNLOADS = 4         # per update, so that scores are not held up
RETRY_SECONDS = 6 * 3600  # after a logo could not be had
MAX_SIZE = 128            # pixels; larger ones only take up memory


def team_key(league, team):
    number = str(team.get("id") or "")
    return f"{league}-{number if number.isdigit() else team['abbr'].upper()}"


class Logos:

    def __init__(self, root, plugin_id, download, logger):
        """root is the LEDMatrix folder. Previews pass download=False: files only."""
        self.shipped = root / "assets" / "sports"
        self.folder = root / "assets" / "plugins" / plugin_id / "logos"
        self.download = download
        self.logger = logger
        self.images = {}   # key -> image; replaced whole, as display() reads it
        self.failed = {}   # key -> when
        self.wanted = {}   # key -> (league, team)

    def get(self, key):
        return self.images.get(key)

    def want(self, teams):
        """Which logos the screens need now: (league, team) pairs."""
        self.wanted = {team_key(league, team): (league, team) for league, team in teams}

    def missing(self):
        now = time.time()
        return [key for key in self.wanted if key not in self.images
                and now - self.failed.get(key, 0) >= RETRY_SECONDS]

    def load(self):
        images = {key: image for key, image in self.images.items() if key in self.wanted}
        downloads = 0
        for key in self.missing():
            league, team = self.wanted[key]
            own, dark = self.folder / f"{key}.png", self.folder / f"{key}-dark.png"
            image = self._read(self._shipped(league, team)) or self._read(dark)
            url = str(team.get("logo") or "")
            if image is None and self.download and "id" in team and SAFE_URL.fullmatch(url):
                if downloads == MAX_DOWNLOADS:
                    continue  # still missing, so the next update goes on
                downloads += 1
                if "/500/" in url:
                    image = self._fetch(league, team, dark, url.replace("/500/", "/500-dark/"))
                # A few teams have only the usual version.
                image = image or self._read(own) or self._fetch(league, team, own, url)
            image = image or self._read(own)
            if image is None:
                self.failed[key] = time.time()
            else:
                self.failed.pop(key, None)
                images[key] = image
        self.images = images

    def _fetch(self, league, team, path, url):
        try:
            download_missing_logo(league, team["id"], team["abbr"], path, url,
                                  create_placeholder=False)
        except Exception as error:  # a logo must never cost the scores
            self.logger.warning("Could not download a team logo: %s", error)
        return self._read(path)

    def _shipped(self, league, team):
        abbr = team["abbr"].upper()
        if league in SHIPPED and re.fullmatch(r"[A-Z0-9]+", abbr):
            return self.shipped / SHIPPED[league] / f"{abbr}.png"
        return None

    @staticmethod
    def _read(path):
        if path is None:
            return None
        try:
            with Image.open(path) as file:
                image = file.convert("RGBA")
        except Exception:  # missing or damaged: the text screen is used instead
            return None
        box = image.getchannel("A").getbbox()
        if box is None:
            return None
        image = image.crop(box)
        image.thumbnail((MAX_SIZE, MAX_SIZE), Image.Resampling.LANCZOS)
        return image
