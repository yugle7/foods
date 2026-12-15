import json

from search import search


def handler(event, context):
    if event.get('httpMethod') != 'GET':
        return response(405, {'error': 'Method not allowed, use POST'})
    if not event.get('body'):
        return response(400, {'error': 'Missing request body'})

    query = ...

    if not query:
        return response(400, {'error': 'Empty "query"'})

    try:
        return response(200, search(query))
    except Exception as e:
        return response(500, {'error': f'Internal error: {e}'})


def response(code: int, body) -> dict:
    return {'statusCode': code, 'headers': {'content-type': 'application/json'}, 'body': json.dumps(body)}
