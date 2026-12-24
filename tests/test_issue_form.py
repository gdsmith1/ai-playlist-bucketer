import re
import unittest
from pathlib import Path

from bucketer import ci_inputs
from tests.test_ci_inputs import CONSENT

TEMPLATES = Path(__file__).resolve().parent.parent / ".github" / "ISSUE_TEMPLATE"
FORM = TEMPLATES / "bucket-request.yml"
# Top-level `body:` items start at "  - type: <type>"; PyYAML isn't a dependency, so the form is split on that line.
ELEMENT = re.compile(r"^  - type: (\w+)\s*$", re.MULTILINE)


def elements(text: str) -> list[tuple[str, str]]:
    """(type, raw text) for each body element of the issue form, in order."""
    starts = list(ELEMENT.finditer(text))
    ends = [m.start() for m in starts[1:]] + [len(text)]
    return [(m.group(1), text[m.end() : end]) for m, end in zip(starts, ends)]


def value(block: str, key: str) -> list[str]:
    """Unquoted values of every `key:` line in a block, at any indentation (also `- key:` list items)."""
    found = re.findall(rf"^\s*(?:- )?{key}:\s*(.*?)\s*$", block, re.MULTILINE)
    return [v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v for v in found]


class IssueFormTest(unittest.TestCase):
    def setUp(self):
        self.text = FORM.read_text(encoding="utf-8")
        self.elements = elements(self.text)

    def of_type(self, kind: str) -> list[str]:
        return [block for t, block in self.elements if t == kind]

    def test_upload_label_matches_ci_inputs(self):
        uploads = self.of_type("upload")
        self.assertEqual(len(uploads), 1)
        # The first label is the field's; ci_inputs finds the file under "### <label>" in the issue body.
        self.assertEqual(value(uploads[0], "label")[0], ci_inputs.UPLOAD_LABEL)
        self.assertEqual(value(uploads[0], "required"), ["true"])
        self.assertEqual(value(uploads[0], "accept"), [".csv"])

    def test_no_other_field_uses_the_upload_heading(self):
        others = [block for t, block in self.elements if t != "upload"]
        self.assertNotIn(ci_inputs.UPLOAD_LABEL, [label for block in others for label in value(block, "label")])

    def test_consent_checkbox_is_required_and_matches_fixture(self):
        checkboxes = self.of_type("checkboxes")
        self.assertEqual(len(checkboxes), 1)
        heading, option = value(checkboxes[0], "label")
        self.assertEqual(CONSENT, f"### {heading}\n\n- [x] {option}")
        self.assertEqual(value(checkboxes[0], "required"), ["true"])

    def test_applies_request_label(self):
        self.assertRegex(self.text, r"(?m)^labels: \[bucket-request\]\s*$")

    def test_blank_issues_stay_enabled(self):
        config = (TEMPLATES / "config.yml").read_text(encoding="utf-8")
        self.assertRegex(config, r"(?m)^blank_issues_enabled: true\s*$")


if __name__ == "__main__":
    unittest.main()
