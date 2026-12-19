import contextlib
import io
import json
import unittest

import index
import search


class HandlerTest(unittest.TestCase):
    def call(self, parameters):
        result = index.handler({'httpMethod': 'GET', 'queryStringParameters': parameters}, None)
        self.assertEqual(result['statusCode'], 200)
        self.assertEqual(result['headers']['Content-Type'], 'application/json; charset=utf-8')
        return json.loads(result['body'])

    def test_returns_best_food_with_confidence_without_service_fields(self):
        food = self.call({'query': {'ru': 'чипсы лейс', 'en': 'lays chips'}[search.LANGUAGE]})
        self.assertEqual(food['brand'], 'lays')
        self.assertIn('name', food)
        self.assertEqual(food['confidence'], 1.0)
        self.assertIn('nutrients', food)
        self.assertNotIn('matched', food)

    def test_amount_of_query_is_returned(self):
        food = self.call({'query': {'ru': '200 г гречки', 'en': '200 g buckwheat'}[search.LANGUAGE]})
        self.assertEqual(food['amount'], {'value': 200, 'unit': 'g', 'grams': 200})

    def test_nothing_found_or_no_query_gives_null(self):
        for parameters in ({'query': 'xyzzy'}, {'query': ''}, {}, None):
            self.assertIsNone(self.call(parameters), parameters)

    def test_each_query_is_one_log_line_with_found_id_and_confidence(self):
        query = {'ru': 'чипсы лейс', 'en': 'lays chips'}[search.LANGUAGE]
        with contextlib.redirect_stdout(io.StringIO()) as log:
            food = self.call({'query': query})
            self.call({'query': 'xyzzy'})
        found, missing = map(json.loads, log.getvalue().splitlines())
        self.assertEqual(found, {'query': query, 'id': food.get('id'), 'name': food['name'], 'confidence': 1.0})
        self.assertEqual(missing, {'query': 'xyzzy', 'id': None, 'name': None, 'confidence': None})

    def test_event_without_parameters_and_long_query_do_not_fail(self):
        self.assertEqual(index.handler({'httpMethod': 'GET'}, None)['statusCode'], 200)
        self.assertEqual(self.call({'query': 'xyzzy ' * 1000}), None)


if __name__ == '__main__':
    unittest.main()
