"""Tests for the interactive views.

They are HTML strings, so what matters is that the data is escaped, that the
counts are right, and that the script cannot be broken by the content.
"""

from pipeline import widgets


def test_a_flashcard_deck_carries_every_card():
    cards = [{"front": f"q{i}", "back": f"a{i}"} for i in range(8)]
    page = widgets.flashcards_html(cards)
    assert "q7" in page and "a7" in page
    assert "cards.length" in page  # the counter is driven by the data


def test_a_quiz_keeps_the_answer_index_and_the_options():
    questions = [
        {"question": "Which is 2+2?", "options": ["3", "4", "5", "6"],
         "answer_index": 1, "explanation": "Because 2+2 is 4."}
    ]
    page = widgets.quiz_html(questions)
    assert '"answer": 1' in page
    assert "Because 2+2 is 4." in page


def test_a_broken_answer_index_falls_back_to_the_first_option():
    page = widgets.quiz_html([{"question": "q", "options": ["a", "b"],
                               "answer_index": 9, "explanation": "e"}])
    assert '"answer": 0' in page


def test_slides_keep_the_bullets_and_the_notes():
    page = widgets.slides_html([{"title": "T", "bullets": ["one", "two"], "notes": "say this"}])
    assert "one" in page and "two" in page and "say this" in page


def test_model_text_cannot_close_the_script_tag():
    """A document that contains </script> must not break out of the data block."""
    nasty = '</script><img src=x onerror=alert(1)>'
    page = widgets.flashcards_html([{"front": nasty, "back": "b"}])
    assert "</script><img" not in page
    assert "<\\/script>" in page


def test_html_in_the_content_is_carried_as_data_not_markup():
    page = widgets.quiz_html([{"question": "<b>bold</b>", "options": ["<i>a</i>"],
                               "answer_index": 0, "explanation": "e"}])
    # the text is kept, the closing tag inside the data is escaped, and the
    # view writes it with textContent, so a tag is shown and never executed
    assert "<b>bold" in page
    assert "<\\/b>" in page
    assert "textContent" in page


def test_an_empty_deck_produces_valid_markup():
    assert "<script>" in widgets.flashcards_html([])
    assert "<script>" in widgets.quiz_html([])
