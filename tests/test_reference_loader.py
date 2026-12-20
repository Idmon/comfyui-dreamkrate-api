"""Run from the ComfyUI root using venv/bin/python custom_nodes/comfyui-dreamkrate-api/tests/test_reference_loader.py --cpu."""

import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

pack = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(pack.parents[1]), str(pack.parent)]
from comfy.options import enable_args_parsing

enable_args_parsing()
import folder_paths
import nodes
from comfy_extras.nodes_toolkit import GetItemFromList

refs = importlib.import_module(f"{pack.name}.reference_loader")


class ReferenceTests(unittest.TestCase):
    def test_empty_guides_keep_existing_conditioning(self):
        loader = refs.DreamKrateReferenceLoader
        positive = [[None, {"reference_latents": [1]}]]
        budget = refs.Ideogram46Budget(20480, {"split": "Lead priority", "lead_percent": 40})
        disabled = json.dumps([{"src": "missing.png", "enabled": False}])
        for inputs in ({}, {"references": "[]"}, {"references": disabled}):
            with self.subTest(inputs=inputs):
                self.assertEqual(loader.fingerprint_inputs(**inputs), [])
                out = loader.execute(settings=budget, **inputs)
                self.assertEqual(out[0], [])
                self.assertEqual(out.ui, {"reference_sizes": []})
                result = refs.DreamKrateApplyReferenceImages.execute([positive], [None], out[0])
                self.assertIs(result[0], positive)

    def test_invalid_guides_still_fail(self):
        for value in ("{}", "not JSON", '[""]', '[{"enabled":true}]'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                refs.DreamKrateReferenceLoader.execute(value)

    def test_budget(self):
        large = [(4096, 4096)] * 5
        lead = refs.Ideogram46Budget(20480, {"split": "Lead priority", "lead_percent": 40})
        self.assertEqual(lead.target_sizes(large), [(2880, 2880)] + [(1760, 1760)] * 4)
        self.assertEqual(lead.target_sizes([large[0], (256, 256)]), [(4096, 4096), (256, 256)])
        equal = refs.Ideogram46Budget(20480, {"split": "Equal"})
        self.assertEqual(equal.target_sizes(large), [(2048, 2048)] * 5)
        custom = refs.Ideogram46Budget(20480, {"split": "Custom", "image_1": 4, "image_2": 1})
        self.assertEqual(custom.target_sizes(large[:2]), [(4096, 4096), (2048, 2048)])

    def test_minimum_and_extreme_aspects(self):
        for count in (1, 5, 6, 32):
            for split in ({"split": "Lead priority", "lead_percent": 85}, {"split": "Custom", "image_2": 100}):
                sizes = refs.Ideogram46Budget(2048, split).target_sizes(([(5000, 640), (1280, 8440), (12, 21)] * 11)[:count])
                self.assertEqual(len(sizes), count)
                self.assertLessEqual(sum(w*h//1024 for w, h in sizes), 2048)
                for w, h in sizes:
                    self.assertTrue(256 <= min(w,h) <= max(w,h) <= min(8192, 6*min(w,h)))
                    self.assertEqual((w%32, h%32), (0,0))

    def test_order_and_settings(self):
        with tempfile.TemporaryDirectory() as root, patch.object(folder_paths, "get_input_directory", return_value=root):
            Image.new("RGB", (333, 420), "red").save(Path(root) / "a.png")
            Image.new("RGB", (365, 320), "blue").save(Path(root) / "b.png")
            sources = json.dumps(["b.png", {"enabled": False, "src": "missing.png"}, "a.png"])
            out = refs.DreamKrateReferenceLoader.execute(sources)
            schema = refs.DreamKrateReferenceLoader.define_schema()
            self.assertEqual([i.id for i in schema.inputs], ["references", "settings"])
            self.assertTrue(schema.inputs[1].optional)
            self.assertEqual(schema.inputs[1].get_io_type(), "DREAMKRATE_REFERENCE_SETTINGS")
            outputs = schema.outputs
            self.assertEqual([o.id for o in outputs], ["images"])
            self.assertTrue(outputs[0].is_output_list)
            self.assertEqual(len(out.result), 1)
            self.assertEqual(len(out[0]), 2)
            self.assertEqual(GetItemFromList.execute(out[0], [0])[0].shape, (1, 320, 365, 3))
            self.assertEqual(GetItemFromList.execute(out[0], [1])[0].shape, (1, 420, 333, 3))
            budget = refs.Ideogram46Budget(20480, {"split": "Equal"})
            prepared = refs.DreamKrateReferenceLoader.execute(sources, settings=budget)[0]
            self.assertEqual(prepared[0].shape, (1, 320, 352, 3))
            self.assertEqual(prepared[1].shape, (1, 416, 320, 3))
            with self.assertRaises(ValueError):
                refs.DreamKrateReferenceLoader.execute('["../outside.png"]')

    def test_single_conditioning(self):
        class VAE:
            def encode(self, image):
                return image.shape[2]

        images = [refs.torch.zeros(1, 8, w, 3) for w in (16, 24, 8)]
        positive = [[None, {"reference_latents": [1]}]]
        out = refs.DreamKrateApplyReferenceImages.execute([positive], [VAE()], images)[0]
        self.assertEqual(out[0][1]["reference_latents"], [1, 16, 24, 8])
        self.assertEqual(positive[0][1]["reference_latents"], [1])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
