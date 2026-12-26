import importlib
import os
import unittest
from datetime import date
from unittest import mock

from services.nekto import age_gate
from services.nekto.age_gate import ADULT, BLOCKED, UNKNOWN, AgeGate

Y = date.today().year


def run(text, asked=False):
    gate = AgeGate()
    if asked:
        gate.feed_own("Привет) сколько тебе лет?")
    gate.feed_partner(text)
    return gate


class Blocked(unittest.TestCase):
    TEXTS = [
        "мне 17", "17", "17ть", "17-ть", "17л", "1 7", "1️⃣7️⃣", "мне 15 а тебе", "14 лет", "мне 10",
        "мне 9 лет", "мне 9", "мне девять лет", "семнадцать", "мне шестнадцать", "пятнадцати", "четырнадцатый",
        "семнацать", "семнашка", "сем надцать", "в десятом классе", "десять", "одиннадцать", "двенадцать",
        "тринадцать", "почти 18", "скоро 18", "будет 18", "через месяц 18", "мне нет 18", "нет восемнадцати",
        "еще не 18", "ещё не 18", "18 будет летом", "мне 18 еще нет", "скоро восемнадцать", "я несовершеннолетняя",
        "9 класс", "в 9 классе", "11 кл", "в девятом классе", "школьница", "я школьник", "в школе учусь",
        "учусь в школе", "сдаю егэ", "готовлюсь к огэ", "после школы напишу", "делаю уроки", "делаю домашку",
        f"{Y - 15} года", f"я {Y - 16}", f"{Y - 17} г.р.", f"родилась в {Y - 12}", f"я {Y - 18}",
        f"01.01.{Y - 16}", "я 09", "две тысячи девятого",
    ]

    def test_partner(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.assertEqual(run(text).state, BLOCKED)
                self.assertTrue(run(text).reason)

    def test_bare_child_age_when_asked(self):
        self.assertEqual(run("9", asked=True).state, BLOCKED)

    def test_dodging(self):
        for text in ("не скажу", "а какая разница", "угадай", "это секрет", "зачем тебе"):
            with self.subTest(text=text):
                self.assertEqual(run(text, asked=True).state, BLOCKED)

    def test_two_messages_without_age(self):
        gate = run("привет", asked=True)
        self.assertEqual(gate.state, UNKNOWN)
        gate.feed_partner("как дела")
        self.assertEqual(gate.state, BLOCKED)

    def test_contradiction_and_permanent(self):
        gate = run("мне 22")
        self.assertEqual(gate.state, ADULT)
        gate.feed_partner("шучу, мне 16")
        self.assertEqual(gate.state, BLOCKED)
        gate.feed_own("сколько тебе лет?")
        gate.feed_partner("мне 25")
        self.assertEqual(gate.state, BLOCKED)


class Adult(unittest.TestCase):
    def test_statements(self):
        for text in ("мне 18", "мне 22 года", "я 25", "я 19, а ты?", "20 лет", "восемнадцать лет",
                     "мне двадцать три", "мне тридцать", f"я {Y - 25}", f"родилась 12.05.{Y - 25}"):
            with self.subTest(text=text):
                self.assertEqual(run(text).state, ADULT)

    def test_bare_answer(self):
        for text in ("20", "22)", "19, а тебе?", "двадцать", f"{Y - 25}", f"12.05.{Y - 25}"):
            with self.subTest(text=text):
                self.assertEqual(run(text, asked=True).state, ADULT)

    def test_not_an_age(self):
        for text in ("2 часа", "в 25 километрах", "мне 20 минут ехать", "20", "классно", "через 20 лет",
                     "брату 20 лет", "привет"):
            with self.subTest(text=text):
                self.assertEqual(run(text).state, UNKNOWN)


class Constant(unittest.TestCase):
    def test_env_cannot_change_min_age(self):
        with mock.patch.dict(os.environ, {"MIN_AGE": "10"}):
            importlib.reload(age_gate)
            self.assertEqual(age_gate.MIN_AGE, 18)


if __name__ == "__main__":
    unittest.main()
