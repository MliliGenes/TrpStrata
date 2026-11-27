from pathlib import Path
import tempfile
import unittest

from trp_strata.file_search import normalize
from trp_strata.spotlight import SpotlightModel


class App:
    def __init__(self, app_id, name, description=""):
        self.app_id, self.name, self.description = app_id, name, description

    def get_id(self):
        return self.app_id

    def get_display_name(self):
        return self.name

    def get_description(self):
        return self.description

    def should_show(self):
        return True


class Apps:
    def __init__(self, changed):
        self.changed = changed
        self.items = [App("org.example.Editor.desktop", "Text Editor", "Write code and notes")]
        self.launched = []

    def applications(self):
        return self.items

    def launch(self, app):
        self.launched.append(app)

    def close(self):
        pass


class SpotlightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / "Projects"
        self.folder.mkdir()
        self.file = self.folder / "report.txt"
        self.file.write_text("hello")
        self.apps = None
        self.opened = []

    def make_model(self, **kwargs):
        def app_factory(changed):
            self.apps = Apps(changed)
            return self.apps

        model = SpotlightModel(app_factory=app_factory, scanner=self.scanner,
                               opener=self.opened.append, **kwargs)
        def cleanup():
            model.close()
            model.files.thread.join(2)
        self.addCleanup(cleanup)
        return model

    def scanner(self, root, cancelled=lambda: False, limit=50000, include_directories=False):
        if cancelled():
            return (), False
        result = []
        for path in (self.folder, self.file):
            if path.is_dir() and not include_directories:
                continue
            result.append((str(path), normalize(path.name), normalize(path.relative_to(root)
                         if Path(root) in path.parents else path.name)))
        return tuple(result[:limit]), False

    def ready(self, model):
        with model.files.condition:
            self.assertTrue(model.files.condition.wait_for(lambda: not model.files.busy, timeout=3))

    def test_search_unifies_apps_files_and_folders_and_launches_them(self):
        model = self.make_model()
        model.set_query("report")
        self.ready(model)
        results, _status, _busy = model.view()
        self.assertEqual([(item.kind, item.target) for item in results], [("file", str(self.file))])
        model.launch(results[0])
        self.assertEqual(self.opened, [str(self.file)])

        model.set_query("text editor")
        self.ready(model)
        results, _status, _busy = model.view()
        self.assertEqual(results[0].kind, "app")
        self.assertEqual(results[0].title, "Text Editor")
        model.launch(results[0])
        self.assertEqual(self.apps.launched[0].name, "Text Editor")

        model.set_query("projects")
        self.ready(model)
        results, _status, _busy = model.view()
        self.assertIn(("folder", str(self.folder)), [(item.kind, item.target) for item in results])

    def test_configured_roots_trigger_a_reindex(self):
        extra = self.root / "Extra"
        extra.mkdir()
        model = self.make_model()
        self.ready(model)
        model.configure([str(extra)])
        self.ready(model)
        self.assertEqual(model.roots, (str(Path.home()), str(extra)))


if __name__ == "__main__":
    unittest.main()
