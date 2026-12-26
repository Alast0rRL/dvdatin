import unittest

from services.nekto.hints import hints


def chat(*lines):
    return [{"own": own, "text": text} for own, text in lines]


class HintsTest(unittest.TestCase):
    def test_adult_chat(self):
        result = hints(chat((False, "мне 20"), (False, "что слушаешь?")), {"age": 20, "music": ["рок"]})
        self.assertEqual(result["state"], "ADULT")
        self.assertIn("рок", result["options"][0])

    def test_minor_stays_blocked(self):
        result = hints(chat((False, "мне 16"), (False, "шучу, мне 20")), {"age": 20})
        self.assertEqual((result["state"], result["options"]), ("BLOCKED", []))

    def test_extra_check_only_adds_blocks(self):
        result = hints(chat((False, "мне 20")), {"age": 20}, minor_check=lambda text: True)
        self.assertEqual((result["state"], result["options"]), ("BLOCKED", []))
        result = hints(chat((False, "мне 16")), {"age": 20}, minor_check=lambda text: False)
        self.assertEqual(result["state"], "BLOCKED")

    def test_profile_without_adult_age(self):
        for profile in ({}, {"age": 17}, {"age": "20"}, {"age": True}):
            self.assertEqual(hints([], profile)["options"], [], profile)


if __name__ == "__main__":
    unittest.main()
