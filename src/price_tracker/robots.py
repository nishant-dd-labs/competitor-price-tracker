"""robots.txt compliance, checked before the browser opens."""

from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx


class RobotsDisallowedError(RuntimeError):
    """The site asks crawlers to stay away from this URL."""


class RobotsPolicy:
    """The robots.txt rules of one site, as they apply to one user agent."""

    def __init__(self, parser: RobotFileParser, user_agent: str) -> None:
        self._parser = parser
        self._user_agent = user_agent

    @classmethod
    def fetch(cls, target_url: str, user_agent: str, timeout: float = 10.0) -> "RobotsPolicy":
        """Load the rules for the site that hosts `target_url`.

        A missing file allows everything. A file that cannot be read (401, 403, server
        error, network failure) blocks the crawl, because the site's wishes are unknown.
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
            raise RobotsDisallowedError(
                f"Could not read {robots_url} ({type(error).__name__}), so the crawl is not allowed"
            ) from error

        status = response.status_code
        if response.is_success:
            parser.parse(response.text.splitlines())
        elif 400 <= status < 500 and status not in (401, 403, 429):
            parser.parse([])
        else:
            raise RobotsDisallowedError(
                f"{robots_url} answered HTTP {status}, so the crawl is not allowed"
            )
        return cls(parser, user_agent)

    def require_allowed(self, url: str) -> None:
        """Raise RobotsDisallowedError unless `url` may be crawled."""
        if not self._parser.can_fetch(self._user_agent, url):
            raise RobotsDisallowedError(f"robots.txt disallows {url} for {self._user_agent}")

    @property
    def crawl_delay(self) -> float:
        """Seconds the site asks crawlers to wait between requests, or 0."""
        return float(self._parser.crawl_delay(self._user_agent) or 0)
