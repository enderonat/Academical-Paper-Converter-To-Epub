"""Exercise the CLI and the real PDF/EPUB I/O without loading a model."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

import fitz

import module_01_renderer as renderer
import module_02_layout as layout
import module_03_extractor as extractor
import module_04_epub as epub
import pipeline


class RecursiveConversion(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.books, self.output, self.data = root / "books", root / "output", root / "data"
        for module in (renderer, layout, extractor, epub):
            self.enterContext(patch.object(module, "DATA_DIR", self.data))
        for module in (pipeline, epub):
            self.enterContext(patch.object(module, "OUTPUT_DIR", self.output))
        self.enterContext(patch.object(pipeline, "BOOKS_DIR", self.books))

        # One text region per page. The input, caches and EPUBs are real files.
        def predictions(images, *_):
            return [[SimpleNamespace(label="Text", bbox=[0, 0, *im.size])] for im in images]

        self.load = self.enterContext(
            patch.object(layout, "_load_surya", return_value=(None, "test"))
        )
        self.enterContext(patch.object(layout, "_run_surya", predictions))

    def paper(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as doc:
            doc.new_page(width=200, height=120).insert_text((24, 60), text)
            doc.save(path)

    def convert(self, target, *options):
        argv = ["pipeline.py", str(target), *options]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as log:
            pipeline.main()
        return log.getvalue()

    def test_same_names_have_separate_caches_and_epubs(self):
        self.paper(self.books / "A/1/paper.v2.pdf", "First paper")
        self.paper(self.books / "B/paper.v2.PDF", "Second paper")
        log = self.convert(self.books, "--recursive", "--batch-size", "1")
        for folder, ext, text in [("A/1", "pdf", b"First paper"), ("B", "PDF", b"Second paper")]:
            self.assertIn(f"{folder}/paper.v2.{ext}", log)
            self.assertTrue((self.data / folder / "paper.v2/manifest.json").is_file())
            with ZipFile(self.output / folder / "paper.v2.epub") as book:
                chapters = [n for n in book.namelist() if n.endswith(".xhtml")]
                self.assertIn(text, b"".join(book.read(n) for n in chapters))
                metadata = ElementTree.fromstring(book.read("EPUB/content.opf"))
                self.assertEqual(metadata.findtext(".//{*}title"), "paper.v2")

    def test_in_place_conversion_honors_skip_and_force(self):
        self.paper(self.output / "physics/issue/paper.pdf", "Physics")
        self.convert(self.output, "--recursive")
        self.assertTrue((self.output / "physics/issue/paper.epub").is_file())
        self.convert(self.output, "--recursive")
        self.assertEqual(self.load.call_count, 1)
        self.convert(self.output, "--recursive", "--force")
        self.assertEqual(self.load.call_count, 2)

    def test_default_folder_and_single_file_still_use_flat_output(self):
        self.paper(self.books / "top.pdf", "Top")
        nested = self.books / "journal/nested.pdf"
        self.paper(nested, "Nested")
        self.convert(self.books)
        self.assertEqual(list(self.output.iterdir()), [self.output / "top.epub"])
        self.convert(nested)
        self.assertTrue((self.output / "nested.epub").is_file())
