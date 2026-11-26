"""UI source-contract tests for consistent category action alignment."""
import ast
import unittest
from pathlib import Path


class CategoryAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / 'ulpm' / 'desktop.py'
        cls.source = path.read_text(encoding='utf-8')
        cls.tree = ast.parse(cls.source)

    def test_same_action_column_for_every_category(self):
        src = self.source
        self.assertIn('CATEGORY_ACTION_WIDTH = 216', src)
        self.assertIn('row.setColumnMinimumWidth(1, CATEGORY_ACTION_WIDTH)', src)
        self.assertIn('row.addWidget(choose, 0, 0)', src)
        self.assertIn('row.addWidget(label(subtitle, "muted"), 1, 0)', src)
        self.assertIn('row.addLayout(actions, 0, 1, Qt.AlignVCenter | Qt.AlignRight)', src)
        self.assertIn('choose.setFixedWidth(CATEGORY_PROFILE_WIDTH)', src)
        self.assertIn('CATEGORY_PROFILE_WIDTH = CATEGORY_SWITCH_WIDTH * 2 + CATEGORY_SWITCH_GAP', src)
        self.assertIn('choose.setObjectName("categoryProfile")', src)
        self.assertIn('QComboBox#categoryProfile { min-width: 0px; }', src)
        self.assertIn('actions.addStretch(1)', src)
        self.assertIn('button.setFixedWidth(CATEGORY_SWITCH_WIDTH)', src)

    def test_dropdown_matches_switches_and_keeps_reserved_column(self):
        self.assertEqual(64 * 2 + 8, 136)
        self.assertIn('CATEGORY_ACTION_WIDTH = 216', self.source)
        self.assertIn('CATEGORY_SWITCH_WIDTH = 64', self.source)
        self.assertIn('CATEGORY_SWITCH_GAP = 8', self.source)
        self.assertIn('CATEGORY_PROFILE_WIDTH = CATEGORY_SWITCH_WIDTH * 2 + CATEGORY_SWITCH_GAP', self.source)

    def test_all_category_actions_share_exact_row_and_height(self):
        src = self.source
        self.assertIn('CATEGORY_ROW_CONTROL_HEIGHT = 42', src)
        self.assertIn('row.addWidget(choose, 0, 0)', src)
        self.assertIn('row.addLayout(actions, 0, 1, Qt.AlignVCenter | Qt.AlignRight)', src)
        self.assertIn('row.addWidget(label(subtitle, "muted"), 1, 0)', src)
        self.assertIn('choose.setFixedHeight(CATEGORY_ROW_CONTROL_HEIGHT)', src)
        self.assertIn('button.setFixedHeight(CATEGORY_ROW_CONTROL_HEIGHT)', src)
        self.assertIn('row.setVerticalSpacing(6)', src)
        self.assertNotIn('row.addLayout(block, 0, 0)', src)

    def test_mixed_system_settings_still_shows_profile_selector(self):
        src = self.source
        self.assertIn('profiles = [c for c in controls if c.kind in ("profile", "tuned")]', src)
        self.assertIn('if len(profiles) == 1:', src)
        self.assertIn('self.add_choices(actions, profiles, title, category_row=True)', src)
        self.assertIn('self.add_choices(actions, controls, title, category_row=True)', src)

    def test_profile_actions_and_existing_save_behavior_not_removed(self):
        self.assertIn('self.request_profile_change(ctrl, box.itemData(idx))', self.source)
        self.assertIn('apply_changes([(control, target)], persist=True)', self.source)
        self.assertNotIn('Save for restart', self.source)


if __name__ == '__main__':
    unittest.main()
