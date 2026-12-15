"""Облачная функция (точка входа index.handler): GET ?query=жареная куриная грудка ->
самое подходящее блюдо каталога в JSON (с confidence) или null, если ничего не нашлось."""
import json

import search

# Каталог и индекс (catalog.pickle из архива, собранного build.py) загружаются при запуске экземпляра функции,
# а не на первом запросе пользователя
search.load_foods()


def handler(event: dict, context) -> dict:
    food = search.search(event['queryStringParameters'].get('query', ''))
    if food:
        del food['matched']  # служебный вес отбора кандидатов
    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': json.dumps(food, ensure_ascii=False),
    }
