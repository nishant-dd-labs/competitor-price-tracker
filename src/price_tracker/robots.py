"""robots.txt compliance, checked before the browser opens."""

from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx


class RobotsDisallowedError(RuntimeError):
    """The site asks crawlers to stay away from this URL."""


class RobotsUnavailableError(RuntimeError):
    """robots.txt could not be read, so the site's rules are unknown."""


class RobotsPolicy:
    """The robots.txt rules of one site, as they apply to one user agent."""

    def __init__(self, parser: RobotFileParser, user_agent: str) -> None:
        self._parser = parser
        self._user_agent = user_agent

    @classmethod
    def fetch(cls, target_url: str, user_agent: str, timeout: float = 10.0) -> "RobotsPolicy":
        """Load the rules for the site that hosts `target_url`.

        A missing file allows everything and a protected one (401, 403) forbids everything.
        Any other failure stops the crawl, because the rules are unknown.
        """
        robots_url = urljoin(target_url, "/robots.txt")
        parser = RobotFileParser(robots_url)
        try:
            response = httpx.get(
                robots_url,
                headers={"User-Agent": user_agent},
                timeout=timeout,
                follow_redirects=True,
            )
        except httpx.HTTPError as error:
            raise RobotsUnavailableError(
                f"Could not read {robots_url} ({type(error).__name__})"
            ) from error

        status = response.status_code
        if response.is_success:
            parser.parse(response.text.splitlines())
        elif status in (401, 403):
            raise RobotsDisallowedError(f"{robots_url} answered HTTP {status}: access refused")
        elif 400 <= status < 500 and status != 429:
            parser.parse([])
        else:
            raise RobotsUnavailableError(f"{robots_url} answered HTTP {status}")
        return cls(parser, user_agent)

    def require_allowed(self, url: str) -> None:
        """Raise RobotsDisallowedError unless `url` may be crawled."""
        if not self._parser.can_fetch(self._user_agent, url):
            raise RobotsDisallowedError(f"robots.txt disallows {url} for {self._user_agent}")

    @property
    def crawl_delay(self) -> float:
        """Seconds the site asks crawlers to wait between requests, or 0."""
        return float(self._parser.crawl_delay(self._user_agent) or 0)
