"""Equal-weight criterion ratings, with exact half-up rounding."""
import json

CRITERIA = (('text', 'Текст'), ('beat', 'Бит'), ('flow', 'Флоу'),
            ('vibe', 'Вайб'), ('mix', 'Сведение / мастеринг'))
BEAT_CRITERIA = (('melody', 'Мелодия'), ('groove', 'Грув'), ('drums', 'Ударные'),
                 ('bass', 'Бас'), ('arrangement', 'Аранжировка'),
                 ('mix', 'Сведение / мастеринг'))


def checked_maximum(value):
    if type(value) is not int or not 1 <= value <= 10000:
        raise ValueError('Максимум оценки должен быть целым числом от 1 до 10 000.')
    return value


def calculate_beat(scores, maximum=66):
    if any(type(scores.get(key)) is not int or not 1 <= scores[key] <= 6
           for key, _ in BEAT_CRITERIA):
        raise ValueError('Выбери оценку от 1 до 6 для каждого критерия бита.')
    denominator = len(BEAT_CRITERIA) * 6
    return (checked_maximum(maximum) * sum(scores[key] for key, _ in BEAT_CRITERIA) + denominator // 2) // denominator


def beat_details(row):
    try:
        value = json.loads(row.get('rating_details') or '{}')
        if not isinstance(value, dict) or value.get('version') != 2 or value.get('mode') != 'beat':
            return None
        calculate_beat(value['scores'])
        return value
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def calculate(scores, text_enabled=True, maximum=66):
    if type(text_enabled) is not bool:
        raise ValueError('Укажи, оценивается ли текст.')
    active = [key for key, _ in CRITERIA if key != 'text' or text_enabled]
    if any(type(scores.get(key)) is not int or not 1 <= scores[key] <= 6 for key in active):
        raise ValueError('Выбери оценку от 1 до 6 для каждого включённого критерия.')
    denominator = len(active) * 6
    return (checked_maximum(maximum) * sum(scores[key] for key in active) + denominator // 2) // denominator


def details(row):
    try:
        value = json.loads(row.get('rating_details') or '{}')
        if not isinstance(value, dict) or value.get('version') != 1:
            return None
        calculate(value['scores'], value['text_enabled'])
        return value
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def score_label(row):
    return f"{row['rating']}/{row.get('rating_scale') or 10}" if row.get('rating') is not None else 'без оценки'


def rating_out_of_66(row):
    rating = row['rating']
    if row.get('rating_scale') and (row['rating_scale'] != 10 or row.get('rating_details')):
        return rating * 66 / row['rating_scale']
    # Match the conversion used for older ratings in viewer profiles.
    return 11 + (rating - 1) * 55 / 9


def summary(row):
    beat = beat_details(row)
    if beat:
        return ' · '.join(f"{label}: {beat['scores'][key]}/6" for key, label in BEAT_CRITERIA)
    value = details(row)
    if not value:
        return ''
    return ' · '.join(f"{label}: {value['scores'][key]}/6" if key != 'text' or value['text_enabled']
                      else 'Текст: не оценивается' for key, label in CRITERIA)
