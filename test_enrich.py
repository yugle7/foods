import unittest
import unittest.mock

import alcohol
import allergens
import enrich
import kinds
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
        for name in ('апельсин', 'кукуруза сахарная консервированная', 'печень говяжья', 'плов с курицей',
                     'морская капуста', 'морской гриб'):  # «морс» - не начало «морской»
            self.assertEqual(enrich.free_sugar(name, 8), 0, name)
        self.assertEqual(enrich.free_sugar('морс клюквенный', 8), 8)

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


class SizesTest(unittest.TestCase):
    def test_size_is_median_of_real_sizes_of_at_least_two_neighbours(self):
        near = [{'name': 'а', 'sizes': {'piece': 120, 'middle': 200}}, {'name': 'б', 'sizes': {'piece': 140}},
                {'name': 'в', 'sizes': {'piece': 500}, 'estimated': ['sizes.piece']},  # оценка соседа - не в счет
                {'name': 'г'}]
        self.assertEqual(enrich.estimate_sizes(near), {'piece': 130})

    def test_neighbours_too_far_apart_give_no_size(self):
        near = [{'name': 'бородинский хлеб', 'sizes': {'piece': 100}}, {'name': 'пшеничный хлеб', 'sizes': {'piece': 600}}]
        self.assertEqual(enrich.estimate_sizes(near), {})

    def test_only_dish_without_sizes_gets_them_even_without_nutrients(self):
        near = [{'name': 'а', 'sizes': {'cup': 240}}, {'name': 'б', 'sizes': {'cup': 250}}]
        with unittest.mock.patch.object(enrich, 'neighbours', return_value=near):
            self.assertEqual(enrich.enrich({'name': 'в'}), {('sizes', 'cup'): 245})
            self.assertEqual(enrich.enrich({'name': 'в', 'sizes': {'middle': 100}}), {})


    def test_soup_or_drink_without_neighbour_sizes_gets_typical_ones(self):
        self.assertEqual(enrich.typical_sizes('суп гороховый'), {'middle': 320, 'plate': 300})
        self.assertEqual(enrich.typical_sizes('пиво светлое')['cup'], 240)
        for name in ('молоко сухое', 'кофе молотый', 'сыр'):
            self.assertEqual(enrich.typical_sizes(name), {}, name)
        with unittest.mock.patch.object(enrich, 'neighbours', return_value=[]):
            self.assertEqual(enrich.enrich({'name': 'окрошка овощная'}), {('sizes', 'middle'): 320, ('sizes', 'plate'): 300})


class KindTest(unittest.TestCase):
    def test_dish_of_several_products_by_recipe(self):
        for name in ('блины с творогом', 'гречка с курицей', 'морс клюквенный'):
            self.assertEqual(kinds.kind({'name': name}), 'dish', name)

    def test_product_even_cooked_or_with_dish_word(self):
        for food in ({'name': 'молоко 3.2%'}, {'name': 'сыр для пиццы'}, {'name': 'чипсы со вкусом шашлыка'},
                     {'name': 'курица', 'cooks': ['жареное']}, {'name': 'морс клюквенный', 'brand': 'добрый'}):
            self.assertIsNone(kinds.kind(food), food)


class AlcoholTest(unittest.TestCase):
    def test_strength_in_name_gives_grams_per_100_g(self):
        amount, moved, _ = alcohol.alcohol({'name': 'вино легкое 8%',
                                            'nutrients': {'energy': 49, 'protein': 0.1, 'fat': 0, 'carbohydrate': 1.5}})
        self.assertAlmostEqual(amount, 6.4, places=1)
        self.assertFalse(moved)

    def test_not_a_drink_or_known_alcohol_or_non_alcoholic(self):
        self.assertIsNone(alcohol.alcohol({'name': 'сок яблочный', 'nutrients': {'energy': 46}}))
        self.assertIsNone(alcohol.alcohol({'name': 'водка', 'nutrients': {'alcohol': 33.4}}))
        self.assertLess(alcohol.alcohol({'name': 'безалкогольное пиво', 'nutrients': {'carbohydrate': 5}})[0], 0.5)

    def test_spirit_recorded_as_fat_moves_to_alcohol(self):
        food = enrich.label({'name': 'пиво светлое', 'fatty_acids': {'saturated': 1.0},
                             'nutrients': {'energy': 43, 'protein': 0.5, 'fat': 3.0, 'carbohydrate': 3.5},
                             'estimated': ['fatty_acids.saturated']})
        self.assertEqual(food['nutrients']['alcohol'], 3.9)
        self.assertEqual(food['nutrients']['fat'], 0)
        self.assertEqual(food['fatty_acids']['saturated'], 0)  # оценка по ошибочному жиру
        self.assertIn('nutrients.alcohol', food['estimated'])


class AllergensTest(unittest.TestCase):
    def test_products_and_typical_recipe(self):
        self.assertEqual(allergens.allergens({'name': 'блины'}), ['коровье молоко', 'яйца', 'лактоза', 'глютен'])
        self.assertEqual(allergens.allergens({'name': 'пельмени'}),
                         ['яйца', 'глютен', 'красное мясо', 'свинина', 'говядина'])
        self.assertEqual(allergens.allergens({'name': 'яйцо куриное'}), ['яйца'])  # не курица

    def test_plant_milk_flavor_lactose_free_and_fasting(self):
        self.assertEqual(allergens.allergens({'name': 'молоко ореховое'}), ['орехи'])
        self.assertEqual(allergens.allergens({'name': 'чипсы со вкусом краба'}), [])
        self.assertEqual(allergens.allergens({'name': 'безлактозное молоко'}), ['коровье молоко'])
        self.assertEqual(allergens.allergens({'name': 'постные блины'}), ['глютен'])


class NumberedTest(unittest.TestCase):
    def test_new_foods_get_next_numbers_first_and_old_ids_stay(self):
        foods = enrich.numbered([{'id': 5, 'name': 'a'}, {'name': 'b'}, {'id': 2, 'name': 'c'}, {'name': 'd'}])
        self.assertEqual([food['id'] for food in foods], [5, 6, 2, 7])
        self.assertEqual(list(foods[1]), ['id', 'name'])
        self.assertEqual([food['id'] for food in enrich.numbered([{'name': 'a'}])], [1])


class LabelTest(unittest.TestCase):
    def test_labels_follow_names_and_kind(self):
        food = enrich.label({'name': 'блины', 'names': ['блинчики'], 'nutrients': {'energy': 200}})
        self.assertEqual(list(food), ['name', 'names', 'kind', 'allergens', 'nutrients'])
        self.assertEqual(food['kind'], 'dish')

    def test_existing_labels_are_kept_and_empty_ones_are_not_written(self):
        self.assertEqual(enrich.label({'name': 'блины', 'kind': 'dish', 'allergens': ['яйца']})['allergens'], ['яйца'])
        self.assertEqual(enrich.label({'name': 'сок яблочный'}), {'name': 'сок яблочный'})


if __name__ == '__main__':
    unittest.main()
