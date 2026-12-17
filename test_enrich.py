import unittest

import enrich
import search

if search.LANGUAGE != 'ru':
    raise unittest.SkipTest('правила - для русских названий (LANGUAGE=ru)')


class FreeSugarTest(unittest.TestCase):
    def test_all_sugar_of_sweets_juices_and_drinks_is_free(self):
        for name in ('сок апельсиновый', 'печенье овсяное', 'газированный напиток, кола', 'мед', 'сахар'):
            self.assertEqual(enrich.free_sugar(name, 20), 20, name)

    def test_dairy_sugar_over_lactose_is_free(self):
        self.assertEqual(enrich.free_sugar('молоко 3.2%', 4.7), 0)
        self.assertEqual(enrich.free_sugar('йогурт клубничный 2.5%', 12), 7.2)
        self.assertEqual(enrich.free_sugar('сгущенное молоко с сахаром', 55), 43)

    def test_sugar_of_fruits_vegetables_and_dishes_is_not_free(self):
        for name in ('апельсин', 'кукуруза сахарная консервированная', 'печень говяжья', 'плов с курицей'):
            self.assertEqual(enrich.free_sugar(name, 8), 0, name)

    def test_bread_sugar_is_almost_all_free(self):
        self.assertEqual(enrich.free_sugar('хлеб белый', 5), 4.5)


class SaltTest(unittest.TestCase):
    def test_free_salt_is_sodium_over_natural_in_grams_of_salt(self):
        self.assertEqual(enrich.free_salt('колбаса докторская', 800), 1.7)
        self.assertEqual(enrich.free_salt('говядина', 60), 0)
        self.assertEqual(enrich.free_salt('креветки', 300), 0)  # у морепродуктов свой натрий выше
        self.assertEqual(enrich.free_salt('фасоль консервированная без соли', 300), 0)

    def test_only_savory_home_dish_without_source_gets_typical_salt(self):
        self.assertTrue(enrich.unsalted_home_dish({'name': 'плов с курицей'}, 73, estimated=False))
        self.assertFalse(enrich.unsalted_home_dish({'name': 'плов с курицей'}, 290, estimated=False))
        self.assertFalse(enrich.unsalted_home_dish({'name': 'фруктовый салат'}, 5, estimated=True))
        self.assertFalse(enrich.unsalted_home_dish({'name': 'творожная запеканка'}, 60, estimated=True))
        for name in ('яблоки запеченные', 'арахис жареный', 'салат листовой в горшке', 'детское питание, овощное пюре',
                     'спагетти barilla', 'паста из рисовой муки', 'пирог с хурмой', 'кофе по-венски',
                     'соевые бобы, поджаренные', 'лук салатный', 'говядина, котлетное мясо', 'тыква, пюре',
                     'салат овощной без заправки'):
            self.assertFalse(enrich.unsalted_home_dish({'name': name}, 5, estimated=True), name)
        self.assertTrue(enrich.unsalted_home_dish({'name': 'паста с креветками'}, 90, estimated=True))
        self.assertFalse(enrich.unsalted_home_dish({'name': 'шашлык', 'cooks': ['сырое']}, 60, estimated=True))

    def test_sodium_of_source_is_kept_but_estimated_sodium_of_dish_with_source_is_salted(self):
        self.assertFalse(enrich.unsalted_home_dish({'name': 'плов с курицей', 'usda': 1}, 73, estimated=False))
        self.assertTrue(enrich.unsalted_home_dish({'name': 'плов с курицей', 'off': '1'}, 73, estimated=True))
        self.assertFalse(enrich.unsalted_home_dish({'name': 'плов с курицей', 'brand': 'ашан'}, 73, estimated=False))
        self.assertTrue(enrich.unsalted_home_dish({'name': 'плов с курицей', 'brand': 'ашан'}, 73, estimated=True))


class EstimateTest(unittest.TestCase):
    def test_estimates_of_neighbours_are_not_used(self):
        food = {'name': 'а', 'minerals': {'na': 300}, 'estimated': ['minerals.na']}
        self.assertIsNone(enrich.value(food, ('minerals', 'na')))
        self.assertEqual(enrich.value(food, ('minerals', 'na'), real=False), 300)

    def test_share_of_fat_moves_from_neighbours_to_dish(self):
        dish = {'name': 'а', 'nutrients': {'fat': 20}}
        near = [{'name': 'б', 'nutrients': {'fat': 10}, 'fatty_acids': {'saturated': 6}},
                {'name': 'в', 'nutrients': {'fat': 30}, 'fatty_acids': {'saturated': 0.001}}]  # заглушка
        self.assertEqual(enrich.estimate(dish, ('fatty_acids', 'saturated'), near), 12)


if __name__ == '__main__':
    unittest.main()
