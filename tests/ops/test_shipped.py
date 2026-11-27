"""The shipped ops as a whole: valid, described by data, one folder per tool."""
import unittest

from convert.engine import folders, registry as engine_registry


class ShippedTests(unittest.TestCase):
    def test_shipped_definitions_are_valid(self):
        r = engine_registry.registry               # the .py ops @register into this one
        r.load_all()
        self.assertEqual(r.problems, [])
        self.assertEqual(len(r.all()), 13)
        self.assertIsNotNone(r.get("video.to-mp4"))

    def test_shipped_ops_name_their_files_by_data(self):
        r = engine_registry.registry               # the .py ops @register into this one
        r.load_all()
        self.assertEqual(r.problems, [])
        for d in r.describe():
            self.assertFalse(d["python_accepts"] or d["python_output"], d["id"])
        meta = r.get("media.meta")
        self.assertEqual(meta.output_name("/x/clip.mov"), "clip.mov.meta")

    def test_layout_is_one_folder_per_tool(self):
        """Every shipped op sits in the folder named after its tool, and ids carry no tool name."""
        r = engine_registry.registry
        r.load_all()
        tool_names = {o.tool for o in r.all()}
        for path in folders.shipped_dir().rglob("*.*"):
            if path.suffix in (".json", ".py") and "__pycache__" not in path.parts:
                self.assertIn(path.parent.name, tool_names, path)
        for op in r.all():
            self.assertNotIn(op.tool, op.id.split("."), op.id)


if __name__ == "__main__":
    unittest.main()
