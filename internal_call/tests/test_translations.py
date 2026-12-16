"""Every label and message in the app must have an Arabic translation.

Copy to <package>/tests/test_translations.py. It reads the app's files directly, so it fails the moment
someone adds a field or an error message without adding it to translations/ar.csv.

Adapted from atta/tests/test_translations.py. Works on Frappe v15 and v16.
"""

import csv
import json
import re
from pathlib import Path

try:  # v16 (and recent v15)
	from frappe.tests import IntegrationTestCase as _Base
except ImportError:  # older v15
	from frappe.tests.utils import FrappeTestCase as _Base

APP_DIR = Path(__file__).resolve().parent.parent
PY_MESSAGE = re.compile(r"""\b_\(\s*(["'])(.+?)\1\s*[,)]""")
JS_MESSAGE = re.compile(r"""\b__\(\s*(["'])(.+?)\1\s*[,)]""")
ARABIC = re.compile(r"[؀-ۿ]")
# Strings that Frappe core translates by itself and the app does not want to repeat
SKIP = set()


def collect_source_strings():
	strings = set()
	for path in APP_DIR.rglob("*.json"):
		doc = json.loads(path.read_text(encoding="utf-8"))
		if not isinstance(doc, dict):
			continue
		if doc.get("doctype") == "DocType":
			strings.add(doc["name"])
			strings.add(doc["module"])
			for df in doc["fields"]:
				strings.update(filter(None, [df.get("label"), df.get("description")]))
				if df["fieldtype"] == "Select":
					strings.update(o for o in (df.get("options") or "").split("\n") if o)
		elif doc.get("doctype") == "Workspace":
			strings.add(doc["label"])
			strings.update(link["label"] for link in doc["links"])
			strings.update(shortcut["label"] for shortcut in doc["shortcuts"])
			for block in json.loads(doc["content"]):
				if block["type"] == "header":
					strings.add(re.sub(r"<[^>]+>", "", block["data"]["text"]))

	for path in APP_DIR.rglob("*.py"):
		if "tests" in path.parts or path.name.startswith("test_"):
			continue
		strings.update(m.group(2) for m in PY_MESSAGE.finditer(path.read_text(encoding="utf-8")))
	for path in APP_DIR.rglob("*.js"):
		strings.update(m.group(2) for m in JS_MESSAGE.finditer(path.read_text(encoding="utf-8")))

	# Text that is already Arabic (e.g. a default SMS template) needs no translation
	return {s for s in strings if not ARABIC.search(s)} - SKIP


def load_arabic():
	with open(APP_DIR / "translations" / "ar.csv", encoding="utf-8", newline="") as f:
		return {row[0]: row[1] for row in csv.reader(f) if len(row) >= 2}


class TestTranslations(_Base):
	def test_every_string_has_arabic(self):
		arabic = load_arabic()
		missing = sorted(s for s in collect_source_strings() if not arabic.get(s, "").strip())
		self.assertEqual(missing, [], "Add these to translations/ar.csv")

	def test_placeholders_are_kept(self):
		"""A translation must keep the same {0}, {1}... as its source, or the message breaks."""
		broken = []
		for source, translated in load_arabic().items():
			if sorted(re.findall(r"\{\d+\}", source)) != sorted(re.findall(r"\{\d+\}", translated)):
				broken.append(source)
		self.assertEqual(broken, [])
