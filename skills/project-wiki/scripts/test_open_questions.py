#!/usr/bin/env python3
"""Regression tests for project wiki open-question extraction."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from project_wiki_ops.core import extract_open_questions_from_page

EXPECTED_QUESTION_COUNT = 3
FIRST_QUESTION_LINE = 5


class OpenQuestionsTest(unittest.TestCase):
    def test_extracts_questions_and_ignores_placeholder(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "topic.md"
            page.write_text(
                "\n".join(
                    [
                        "# Topic",
                        "",
                        "## Open Questions",
                        "",
                        "- Which runtime should be the default?",
                        "- Should multi-line questions keep",
                        "  their continuation text?",
                        "- No open wiki questions are recorded for another topic.",
                        "- Which security model should be reviewed first?",
                        "",
                        "## Maintenance Notes",
                        "",
                        "- Created for testing.",
                    ]
                ),
                encoding="utf-8",
            )

            questions = extract_open_questions_from_page(page)

        self.assertEqual(EXPECTED_QUESTION_COUNT, len(questions))
        self.assertEqual(FIRST_QUESTION_LINE, questions[0].line)
        self.assertEqual("Which runtime should be the default?", questions[0].question)
        self.assertEqual("Should multi-line questions keep their continuation text?", questions[1].question)
        self.assertEqual("Which security model should be reviewed first?", questions[2].question)


    def test_references_and_empty_states_do_not_duplicate_owned_questions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "digest.md"
            page.write_text(
                "# Digest\n\n## Open Questions\n\n"
                "- See [Platform](platform.md#open-questions).\n"
                "- No open questions.\n"
                "- No unresolved questions.\n"
                "- None\n"
                "- Which runtime? See [Platform](platform.md#open-questions).\n"
                "- See [Platform](platform.md#open-questions). Is its evidence current?\n"
            )
            questions = extract_open_questions_from_page(page)
        self.assertEqual(2, len(questions))
        self.assertTrue(questions[0].question.startswith("Which runtime?"))
        self.assertTrue(questions[1].question.endswith("Is its evidence current?"))

    def test_non_question_links_remain_visible_as_records(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "topic.md"
            page.write_text("# Topic\n\n## Open Questions\n\n- See [Evidence](source.md).\n")
            questions = extract_open_questions_from_page(page)
        self.assertEqual(1, len(questions))


if __name__ == "__main__":
    unittest.main()
