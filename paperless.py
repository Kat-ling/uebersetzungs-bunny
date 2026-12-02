"""Paperless-ngx mit festen API-Grenzen und ohne Weiterleitungen."""
import json
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

LIMIT = 16 * 1024 * 1024

class SizeLimit(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Paperless:
    def __init__(self, base, token):
        self.base = base
        self.headers = {"Authorization": "Token " + token}
        self.client = build_opener(ProxyHandler({}), NoRedirect())

    def read(self, url, limit):
        url = urljoin(self.base, url)
        if not url.startswith(self.base) or ".." in urlsplit(url).path.split("/"):
            raise ValueError("Unerwartetes API-Ziel.")
        with self.client.open(Request(url, headers=self.headers), timeout=45) as response:
            data = response.read(limit + 1)
        if len(data) > limit:
            raise SizeLimit("Antwort über dem Größenlimit.")
        return data

    def ensure_review_tag(self, doc, tag, present=True):
        path = f"documents/{doc}/"
        def tagged():
            return tag in json.loads(self.read(path, LIMIT))["tags"]
        if tagged()==present:
            return
        payload = {"documents": [doc], "method": "modify_tags",
                   "parameters": {"add_tags": [tag] if present else [], "remove_tags": [] if present else [tag]}}
        request = Request(urljoin(self.base, "documents/bulk_edit/"),
                          data=json.dumps(payload).encode(),
                          headers={**self.headers, "Content-Type": "application/json"})
        with self.client.open(request, timeout=45):
            pass
        if tagged()!=present:
            raise ValueError("Tag-Änderung noch nicht sichtbar.")

    def rows(self, path):
        url = urljoin(self.base, path)
        seen = set()
        while url:
            if url in seen:
                raise ValueError("Seitenschleife der API.")
            seen.add(url)
            page = json.loads(self.read(url, 16 * 1024 * 1024))
            yield from page["results"]
            url = urljoin(url, page["next"]) if page["next"] else None


