import copy
import unittest

from services.nekto.site_filter import check_search_params

GOOD = {"topic": "talk", "mySex": "M", "myAge": {"talk": "22,25", "adult": "", "roles": "10,20"},
        "wishSexes": "F", "wishAges": {"talk": ["18,21", "22,25"], "adult": []}}


def changed(**values):
    params = copy.deepcopy(GOOD)
    params.update(values)
    return params


class SiteFilter(unittest.TestCase):
    def test_good(self):
        self.assertTrue(check_search_params(GOOD)[0])

    def test_bad(self):
        cases = [None, {}, [], "x", changed(topic="roles"), changed(topic="adult"), changed(mySex=""),
                 changed(myAge={"talk": "10,20"}), changed(myAge={"talk": ""}), changed(myAge=None),
                 changed(wishAges={"talk": []}), changed(wishAges={"talk": ["18,21", "10,17"]}),
                 changed(wishAges={"talk": "18,21"}), changed(wishAges={"talk": ["a,b"]}),
                 changed(wishAges={})]
        for params in cases:
            with self.subTest(params=params):
                ok, reason = check_search_params(params)
                self.assertFalse(ok)
                self.assertTrue(reason)


if __name__ == "__main__":
    unittest.main()
