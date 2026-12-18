import json


def script_json(value):
    """Quote JSON for an inline HTML script, including the HTML parser boundary."""
    return json.dumps(value, ensure_ascii=False).replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
