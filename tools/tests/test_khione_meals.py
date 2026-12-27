"""Tests for the Server's Meals, Recipes and TODO pages' scripts, khione_meals.py and
khione_todo.py in payload/editions/server/ha-dashboard.

    python3 -I tools/tests/test_khione_meals.py -v

Home Assistant itself is made up: see Pyscript in pretend_server.py.
"""
import ast
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pretend_server import DASHBOARD, Pyscript, settings  # noqa: E402

sys.dont_write_bytecode = True
RECIPE = {"id": "", "name": "Beans on toast", "meal_type": "lunch", "kcal_min": 400, "kcal_max": 450, "protein_min": 20,
          "protein_max": 22, "ingredients": "Beans, toast", "instructions": "Combine.", "batch": 0, "fresh": False}


class Case(unittest.TestCase):
    script = "khione_meals.py"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.states = Path(folder.name), {}
        self.it = self.start()

    def start(self):
        return Pyscript(self.script, self.folder, self.states)

    def saved(self, name):
        return json.loads((self.folder / name).read_text())

    def attributes(self, name):
        return self.states[name]["attributes"]


class Plan(Case):
    """The recipes and the plan Khione comes with."""

    def setUp(self):
        super().setUp()
        self.recipes = {recipe["id"]: recipe for recipe in self.it.SEED_RECIPES}
        self.plan = self.it.SEED_PLAN

    def test_recipes(self):
        self.assertEqual(len(self.recipes), len(self.it.SEED_RECIPES), "two recipes share an id")
        for recipe in self.it.SEED_RECIPES:
            with self.subTest(recipe["id"]):
                self.assertEqual(set(recipe), set(RECIPE))
                self.assertIn(recipe["meal_type"], self.it.MEAL_TYPES)
                self.assertTrue(0 < recipe["kcal_min"] <= recipe["kcal_max"] <= 3000)
                self.assertTrue(0 < recipe["protein_min"] <= recipe["protein_max"] <= 300)
                self.assertTrue(recipe["ingredients"] and recipe["instructions"] or recipe["meal_type"] == "snack")
                self.assertEqual(recipe["id"], self.it.slugify(recipe["id"]))

    def test_every_week_has_every_meal_of_every_day(self):
        for week, spans in self.plan["weeks"].items():
            with self.subTest(week):
                self.assertEqual([day for span in spans for day in span["days"]], self.it.DAY_NAMES)
                for span in spans:
                    for slot, kind in zip(self.it.SLOTS, self.it.MEAL_TYPES):
                        self.assertTrue(span[slot])
                        for recipe in span[slot]:
                            self.assertEqual(self.recipes[recipe]["meal_type"], kind, recipe)
                    dinner = self.recipes[span["dinner"][0]]
                    if not dinner["fresh"]:  # those are cooked every night
                        self.assertGreaterEqual(dinner["batch"], len(span["days"]), f"{dinner['id']} runs out")
                self.assertEqual(set(self.plan["shopping"][week]), set(self.it.SLOTS))
        self.assertEqual(sorted(map(int, self.plan["weeks"])), list(range(1, len(self.plan["weeks"]) + 1)))
        self.assertEqual(settings()["input_number"]["khione_meals_preview_week"]["max"], len(self.plan["weeks"]))

    def test_the_weeks_go_round(self):
        start = date.fromisoformat(self.plan["week1_monday"])
        self.assertEqual(start.weekday(), 0)
        for days, week in ((0, 1), (6, 1), (7, 2), (83, 12), (84, 1), (-1, 12)):
            self.assertEqual(self.it.week_for(start + timedelta(days=days), self.plan), week)

    def test_every_day_of_the_plan_can_be_shown(self):
        kinds = set()
        for n in range(84):
            day = date.fromisoformat(self.plan["week1_monday"]) + timedelta(days=n)
            kinds.add(self.it.dinner_status(day, self.plan, self.recipes)[0])
        self.assertEqual(kinds, {"cook", "leftovers"})

    def test_week_view(self):
        view = self.it.week_view(1, 12, 3, self.plan, self.recipes)
        self.assertEqual((view["next_week"], view["prev_week"], view["is_current"]), (2, 12, False))
        self.assertFalse(any(day["is_today"] for day in view["days"]))
        view = self.it.week_view(12, 12, 3, self.plan, self.recipes)
        self.assertEqual((view["next_week"], view["prev_week"]), (1, 11))
        self.assertEqual([day["name"] for day in view["days"] if day["is_today"]], ["Thu"])


class Weight(Case):
    def test_nothing_logged(self):
        self.assertFalse(self.attributes("sensor.khione_weight")["configured"])
        self.assertEqual(self.attributes("sensor.khione_weight")["profile_height"], self.it.DEFAULT_PROFILE["height_cm"])

    def test_logging(self):
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.it.write_json(self.it.WEIGHT_LOG_PATH, [{"date": yesterday, "kg": 88.0}])
        self.it.khione_meals_log_weight(kg="84.04")
        self.it.khione_meals_log_weight(kg=82.5)  # the same day again
        self.assertEqual([entry["kg"] for entry in self.saved("meals/weight-log.json")], [88.0, 82.5])
        weight = self.attributes("sensor.khione_weight")
        self.assertEqual((weight["current"], weight["goal"]), (82.5, None))
        self.assertNotIn("percent", weight)
        self.assertEqual([entry["kg"] for entry in weight["previous"]], [88.0])
        self.assertEqual(weight["maint"], self.it.maintenance_kcal(82.5, self.it.DEFAULT_PROFILE))

    def profile(self, **changed):
        self.it.khione_meals_save_profile(**{"age": 30, "height_cm": 170, "sex": "male", "activity": "1.2", **changed})
        return self.attributes("sensor.khione_weight")

    def progress(self, kg):
        self.it.khione_meals_log_weight(kg=kg)
        weight = self.attributes("sensor.khione_weight")
        return [weight[key] for key in ("goal_from", "change", "to_go", "percent")]

    def test_a_goal_to_lose(self):
        self.it.khione_meals_log_weight(kg=80)
        self.profile(goal_kg=70)
        self.assertEqual(self.progress(75), [80, -5, 5, 50])
        self.assertEqual(self.progress(70.1), [80, -9.9, 0.1, 99])
        self.assertEqual(self.progress(70), [80, -10, 0, 100])
        self.assertEqual(self.progress(65), [80, -15, 0, 100])
        self.assertEqual(self.progress(85), [80, 5, 15, 0])

    def test_a_goal_to_gain(self):
        self.profile(goal_kg=60)
        self.assertEqual(self.progress(50), [50, 0, 10, 0])
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.it.write_json(self.it.WEIGHT_LOG_PATH, [{"date": yesterday, "kg": 50}])
        self.assertEqual(self.progress(56), [50, 6, 4, 60])

    def test_a_goal_counts_from_when_it_was_set(self):
        self.it.khione_meals_log_weight(kg=60)
        self.assertEqual(self.profile(goal_kg=70)["goal_from"], 60)
        self.it.khione_meals_log_weight(kg=90)
        self.assertEqual(self.profile(goal_kg=70)["goal_from"], 60, "saving the same goal again doesn't start over")
        weight = self.profile(goal_kg="75")
        self.assertEqual((weight["goal_from"], weight["percent"]), (90, 0))
        self.assertNotIn("goal_from", self.profile(goal_kg=None))

    def test_targets(self):
        def today():
            return [self.attributes("sensor.khione_meals_today")[key] for key in ("kcal", "kcal_percent", "protein", "protein_percent")]
        kcal, percent, protein, protein_percent = today()
        self.assertEqual((percent, protein_percent), (min(100, round(kcal / 18)), min(100, round(protein / 1.2))))
        weight = self.profile(kcal=4000, protein=300)
        self.assertEqual((weight["profile_kcal"], weight["profile_protein"]), (4000, 300))
        self.assertEqual(today(), [kcal, round(kcal / 40), protein, round(protein / 3)])
        self.assertEqual(self.profile()["profile_kcal"], 4000, "a page from before targets doesn't reset them")

    def test_nonsense_is_refused(self):
        for kg in (None, "", "heavy", 5, 900, "nan"):
            with self.subTest(kg):
                self.it.errors.clear()
                self.it.khione_meals_log_weight(kg=kg)
                self.assertEqual(len(self.it.errors), 1)
        self.assertFalse(self.attributes("sensor.khione_weight")["configured"])

    def test_calories_from_the_formula(self):
        self.assertEqual(self.it.maintenance_kcal(80, {"height_cm": 180, "age": 30, "sex": "male", "activity": 1.2}), 2140)
        self.assertEqual(self.it.maintenance_kcal(60, {"height_cm": 165, "age": 40, "sex": "female", "activity": "1.55"}), 1970)

    def test_profile(self):
        self.it.khione_meals_save_profile(age=41, height_cm=170, sex="female", activity="1.55")
        self.it = self.start()  # it's still there after a restart
        weight = self.attributes("sensor.khione_weight")
        self.assertEqual([weight[f"profile_{key}"] for key in ("age", "height", "sex", "activity")], [41, 170, "female", "1.55"])
        for wrong in ({"age": 5}, {"height_cm": 20}, {"sex": "x"}, {"activity": "9"}, {"age": None},
                      {"kcal": 100}, {"protein": 900}, {"goal_kg": 5}, {"goal_kg": "light"}):
            self.it.errors.clear()
            self.it.khione_meals_save_profile(**{"age": 30, "height_cm": 170, "sex": "male", "activity": "1.2", **wrong})
            self.assertEqual(len(self.it.errors), 1, wrong)
        self.assertEqual(self.saved("meals/weight-profile.json")["age"], 41)


class Recipes(Case):
    def test_today(self):
        today = self.states["sensor.khione_meals_today"]
        self.assertEqual(today["state"], date.today().strftime("%A"))
        for slot in self.it.SLOTS:
            self.assertTrue(today["attributes"][slot])
        self.assertGreater(today["attributes"]["kcal"], 800)
        self.assertIn(self.attributes("sensor.khione_meals_tonight")["kind"], ("cook", "leftovers"))
        self.assertRegex(self.attributes("sensor.khione_meals_tonight")["tomorrow"], r" \((cooking|leftovers)\)$")
        self.it.times["cron(0 0 * * *)"]()

    def test_a_new_one(self):
        self.it.khione_meals_save_recipe(**RECIPE)
        self.it.khione_meals_save_recipe(**RECIPE)
        lunches = self.attributes("sensor.khione_meals_recipes_lunch")["recipes"]
        self.assertEqual([lunch["id"] for lunch in lunches[-2:]], ["beans-on-toast", "beans-on-toast-2"])
        self.assertEqual((lunches[-1]["detail"], lunches[-1]["in_use"]), ("~400–450 kcal · ~20–22g protein", False))
        self.it.khione_meals_save_recipe(**{**RECIPE, "name": "日本"})
        self.assertEqual(self.saved("meals/recipes.json")["recipes"][-1]["id"], "recipe")

    def test_saving_one_without_changing_it_changes_nothing(self):
        """What the Recipes page does when you press Edit and then Save."""
        before = self.it.load_recipes()
        for recipe in before:
            self.it.khione_meals_save_recipe(**recipe)
        self.assertEqual(self.it.errors, [])
        self.assertEqual(self.saved("meals/recipes.json")["recipes"], before)

    def test_changing_one(self):
        first = self.it.load_recipes()[0]
        self.it.khione_meals_save_recipe(**{**first, "name": "New name", "ingredients": "  "})
        after = self.saved("meals/recipes.json")["recipes"][0]
        self.assertEqual((after["id"], after["name"], after["ingredients"]), (first["id"], "New name", first["ingredients"]))

    def test_nonsense_is_refused(self):
        count = len(self.it.load_recipes())
        for wrong in ({"name": " "}, {"meal_type": "tea"}, {"kcal_min": 500}, {"kcal_max": 9000}, {"protein_max": 900},
                      {"batch": 50}, {"batch": None}, {"kcal_min": "lots"}):
            self.it.errors.clear()
            self.it.khione_meals_save_recipe(**{**RECIPE, **wrong})
            self.assertEqual(len(self.it.errors), 1, wrong)
        self.assertEqual(len(self.it.load_recipes()), count)

    def test_deleting(self):
        self.it.khione_meals_save_recipe(**RECIPE)
        self.it.khione_meals_delete_recipe(id="beans-on-toast")
        self.assertNotIn("beans-on-toast", {recipe["id"] for recipe in self.it.load_recipes()})
        used = next(recipe["id"] for recipe in self.it.load_recipes() if self.it.recipe_in_use(recipe["id"], self.it.load_plan()))
        self.it.khione_meals_delete_recipe(id=used)
        self.it.khione_meals_delete_recipe()
        self.assertEqual(len(self.it.errors), 2)
        self.assertIn(used, {recipe["id"] for recipe in self.it.load_recipes()})

    def test_looking_at_other_weeks(self):
        week = lambda: self.attributes("sensor.khione_meals_preview")["week"]  # noqa: E731
        now = week()
        self.it.khione_meals_preview_next()
        self.assertEqual(week(), now % 12 + 1)
        for _ in range(12):
            self.it.khione_meals_preview_prev()
        self.assertEqual(week(), now % 12 + 1)
        self.it.khione_meals_preview_today()
        self.assertEqual((week(), self.attributes("sensor.khione_meals_preview")["is_current"]), (now, True))
        self.it.khione_meals_set_preview_week(week="soon")
        self.assertEqual((len(self.it.errors), week()), (1, now))


class Notes(Case):
    script = "khione_todo.py"

    def cards(self):
        return self.attributes("sensor.khione_todo_cards")["cards"]

    def test_adding_changing_and_deleting(self):
        self.it.khione_todo_add_card()
        self.it.khione_todo_add_card()
        new, old = self.cards()
        self.assertNotEqual(new["id"], old["id"])
        self.it.khione_todo_save_card(id=old["id"], title=" Milk ", body="**two** pints\n")
        self.it = self.start()
        self.it.khione_todo_add_card()
        self.assertEqual([(card["title"], card["body"]) for card in self.cards()], [("", ""), ("", ""), ("Milk", "**two** pints")])
        self.it.khione_todo_delete_card(id=new["id"])
        self.assertEqual(len(self.cards()), 2)
        self.assertEqual(self.states["sensor.khione_todo_cards"]["state"], "2")
        self.assertEqual(self.it.errors, [])

    def test_long_ones_are_cut(self):
        self.it.khione_todo_add_card()
        self.it.khione_todo_save_card(id=self.cards()[0]["id"], title="t" * 500, body="b" * 99999)
        self.assertEqual((len(self.cards()[0]["title"]), len(self.cards()[0]["body"])), (self.it.TITLE_MAX, self.it.BODY_MAX))

    def test_cards_that_arent_there(self):
        for call in (self.it.khione_todo_save_card, self.it.khione_todo_delete_card):
            call()
            call(id="nope")
        self.assertEqual(len(self.it.errors), 4)


class BothScripts(unittest.TestCase):
    def test_nothing_home_assistants_python_cant_run(self):
        """pyscript has no generator expressions and no yield: they need list brackets."""
        for script in ("khione_meals.py", "khione_todo.py"):
            for node in ast.walk(ast.parse((DASHBOARD / script).read_text())):
                self.assertNotIsInstance(node, (ast.GeneratorExp, ast.Yield, ast.YieldFrom), f"{script}:{getattr(node, 'lineno', 0)}")


if __name__ == "__main__":
    unittest.main()
