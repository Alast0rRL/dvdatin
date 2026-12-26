import re
import unittest

from services.nekto.age_gate import AgeGate
from services.nekto.suggestions import suggest

QUESTION = re.compile(r"сколько тебе|сколько лет|тебе сколько|возраст")


class Suggestions(unittest.TestCase):
    def test_blocked_is_empty(self):
        gate = AgeGate()
        gate.feed_partner("мне 15")
        self.assertEqual(suggest(gate, "привет", 25), [])

    def test_unknown_only_asks_age(self):
        for text in ("", "привет", "как дела", "откуда ты", "сколько тебе лет?"):
            with self.subTest(text=text):
                options = suggest(AgeGate(), text, 25, "Иван", "Казань")
                self.assertTrue(0 < len(options) <= 3)
                for option in options:
                    self.assertRegex(option.lower(), QUESTION)
                    self.assertNotIn("Иван", option)

    def test_adult_uses_only_given_facts(self):
        gate = AgeGate()
        gate.feed_partner("мне 22")
        self.assertIn("Мне 25", suggest(gate, "а тебе сколько?", 25))
        self.assertTrue(any("Иван" in o for o in suggest(gate, "как тебя зовут", 25, "Иван")))
        self.assertTrue(any("Казань" in o for o in suggest(gate, "ты откуда", 25, my_city="Казань")))
        for text in ("как тебя зовут", "ты откуда", "что делаешь", "ахаха", "ну"):
            options = suggest(gate, text, 25)
            self.assertTrue(0 < len(options) <= 3)
            self.assertFalse(any(re.search(r"\d|зовут [А-Я]|Я из", o) for o in options))


if __name__ == "__main__":
    unittest.main()
