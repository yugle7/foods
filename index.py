"""Облачная функция (точка входа index.handler): GET ?query=200 г жареной куриной грудки ->
самое подходящее блюдо каталога в JSON (id, name, names, brand, cooks, equipment, данные и confidence; если в запросе есть
количество - amount: {"value": 200, "unit": "g", "grams": 200}, см. search.amount_of) или null, если ничего
не нашлось. brand, cooks, equipment и allergens - ключи camelCase, одинаковые для всех языков ("mcdonalds", "fried",
"oven", "cowsMilk"): названия по ним подставляет приложение. Архив функции одного языка собирает build.py.
Каждый запрос - одна строка JSON в журнале облака (stdout): запрос, id, название и уверенность найденного блюда."""
import json

import search

# Каталог и индекс (data/catalog.pickle из архива, собранного build.py) загружаются при запуске экземпляра функции,
# а не на первом запросе пользователя
search.load_foods()

# Длиннее запросы обрезаются: в поиске важны первые слова, а длинный текст только замедлит функцию
QUERY_MAX = 200


def handler(event: dict, context) -> dict:
    parameters = event.get('queryStringParameters') or {}  # без параметров - None
    query = (parameters.get('query') or '')[:QUERY_MAX]
    food = search.search(query)
    if food:
        del food['matched']  # служебный вес отбора кандидатов
    found = food or {}
    print(json.dumps({'query': query, 'id': found.get('id'), 'name': found.get('name'),
                      'confidence': found.get('confidence')}, ensure_ascii=False))
    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': json.dumps(food, ensure_ascii=False),
    }
