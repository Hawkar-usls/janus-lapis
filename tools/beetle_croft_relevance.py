"""CROFT discovery relevance only; matching does not establish historical evidence."""
import re

CROFT = 'croft_bubastis_house_of_secrets'

def relevant(direction, item):
    base = str(direction.get('base_direction_id', direction.get('id', ''))).split('::', 1)[0]
    if base != CROFT:
        return True
    text = ' '.join((str(item.get('title') or ''), str(item.get('summary') or ''),
                     ' '.join(str(x) for x in (item.get('tags') or [])))).casefold()
    return bool(re.search(r'\b(?:bubastis|tell\s+basta|bastet|egyptolog\w*|egyptian\s+priesthood|'
                          r'khoiak|shentayt)\b', text) or
                (re.search(r'\b(?:house\s+of\s+life|osiris|mendes|iouny)\b', text) and
                 re.search(r'\b(?:egypt\w*|pharao\w*)\b', text)))
