"""Regression tests for release version and visible author credit."""
from pathlib import Path
import unittest
from ulpm import __version__
from ulpm.inventory import VERSION

class ReleaseFooterTests(unittest.TestCase):
    def test_version_metadata(self):
        self.assertEqual(__version__, '1.0.0')
        self.assertEqual(VERSION, __version__)

    def test_footer_has_real_clickable_github_link(self):
        code = (Path(__file__).resolve().parents[1] / 'ulpm' / 'desktop.py').read_text()
        self.assertIn('https://github.com/LionheartTim', code)
        self.assertIn('credit.setOpenExternalLinks(True)', code)
        self.assertIn('credit.setTextInteractionFlags(Qt.TextBrowserInteraction)', code)
        self.assertIn('root.addWidget(credit)', code)
        self.assertIn('V\' + __version__', code)
        self.assertIn('self.credit = credit', code)

    def test_report_uses_same_version(self):
        code = (Path(__file__).resolve().parents[1] / 'ulpm' / 'desktop.py').read_text()
        self.assertIn('"version": __version__', code)

if __name__ == '__main__':
    unittest.main()
