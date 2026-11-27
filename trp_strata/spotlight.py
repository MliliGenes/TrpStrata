"""Unified app, file and folder search used by the global search popup."""
from dataclasses import dataclass
import os

from .file_search import FileSearchModel, fuzzy_score, normalize, open_file, scan_files
from .launcher import DesktopApps


@dataclass(frozen=True)
class SearchResult:
    kind: str
    target: str
    title: str
    subtitle: str
    icon: object


def _score(query, fields):
    """Score all query terms against a set of already-normalized fields."""
    words = normalize(query).split()
    scores = [max((fuzzy_score(word, field) for field in fields), default=0) for word in words]
    return sum(scores) if words and all(scores) else 0


class SpotlightModel:
    def __init__(self, folders=(), app_factory=DesktopApps, scanner=scan_files, opener=open_file):
        home = os.path.abspath(os.path.expanduser("~"))
        self.roots = self._roots(home, folders)
        self.scanner = scanner
        self.opener = opener
        self.query = ""
        self.apps_dirty = True
        self.apps = {}
        self.backend = app_factory(self.invalidate_apps)
        self.files = FileSearchModel(self.roots[0], scanner=self._scan)

    @staticmethod
    def _roots(home, folders):
        roots = [home]
        for path in folders:
            path = os.path.abspath(os.path.expanduser(path))
            if path not in roots and os.path.isdir(path):
                roots.append(path)
        return tuple(roots)

    def _scan(self, _root, cancelled):
        entries, seen, capped = [], set(), False
        for root in self.roots:
            if cancelled():
                return (), False
            remaining = max(1, 50000 - len(entries))
            found, root_capped = self.scanner(root, cancelled, limit=remaining, include_directories=True)
            for item in found:
                path = os.path.abspath(item[0])
                if path not in seen:
                    seen.add(path)
                    entries.append((path, item[1], item[2]))
            capped = capped or root_capped
            if len(entries) >= 50000:
                capped = True
                break
        return tuple(entries), capped

    def configure(self, folders):
        roots = self._roots(os.path.abspath(os.path.expanduser("~")), folders)
        if roots != self.roots:
            self.roots = roots
            self.files.configure(roots[0])
            self.files.refresh()

    def invalidate_apps(self, *_args):
        self.apps_dirty = True

    def set_query(self, text):
        self.query = text
        self.files.set_query(text)

    def _applications(self):
        if self.apps_dirty:
            self.apps = {app.get_id(): app for app in self.backend.applications()
                         if app.get_id() and app.should_show()}
            self.apps_dirty = False
        return self.apps

    def view(self):
        paths, status, busy = self.files.view()
        query = self.query.strip()
        results = []
        if query:
            for app_id, app in self._applications().items():
                display_name = app.get_display_name() or app_id
                name, description, app_id_normalized = map(normalize,
                    (display_name, app.get_description() or "", app_id))
                scores = [max(fuzzy_score(word, name), 100 if word in description or word in app_id_normalized else 0)
                          for word in normalize(query).split()]
                score = sum(scores) if scores and all(scores) else 0
                if score:
                    icon = app.get_icon() if hasattr(app, "get_icon") else None
                    results.append((score + 1, SearchResult("app", app_id, display_name,
                                      app.get_description() or "Application", icon or "application-x-executable")))
            for path in paths:
                name = os.path.basename(path)
                score = _score(query, (normalize(name), normalize(os.path.relpath(path, self.roots[0]))))
                results.append((score, SearchResult("folder" if os.path.isdir(path) else "file", path,
                                name, path, "folder-symbolic" if os.path.isdir(path) else "text-x-generic")))
            results.sort(key=lambda item: (-item[0], item[1].kind != "app", item[1].title.casefold()))
        if results and status.startswith("No matching files. "):
            status = status.removeprefix("No matching files. ")
        status = status.replace(" files indexed", " files and folders indexed", 1)
        return tuple(result for _score_value, result in results[:8]), status, busy

    def launch(self, result):
        if result.kind == "app":
            app = self._applications().get(result.target)
            if app is None:
                raise RuntimeError("Application no longer available. Refresh the search.")
            self.backend.launch(app)
        else:
            self.opener(result.target)

    def close(self):
        self.files.close()
        self.backend.close()
