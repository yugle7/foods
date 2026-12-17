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

    def test_nothing_found_or_no_query_gives_null(self):
        for parameters in ({'query': 'xyzzy'}, {'query': ''}, {}):
            self.assertIsNone(self.call(parameters), parameters)


if __name__ == '__main__':
    unittest.main()
