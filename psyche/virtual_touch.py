"""A finite software contact surface for the tactile-reading shelf activity."""

import json
from pathlib import Path

STATION = 'virtual_touch:v1'
READING_CARD = 'tactile-braille-cell'
TILES = ('virtual_touch:v1:tile-a', 'virtual_touch:v1:tile-b')

# Coordinates run down each column of a six-position cell. These anonymous
# samples are fixtures, with no assigned linguistic or emotional meaning.
_RELIEF = {
    TILES[0]: (True, False, True, False, True, False),
    TILES[1]: (False, True, True, True, False, False),
}

def installed_offer(kernel, session):
    database = getattr(kernel.db, 'db_path', None)
    if not database:
        return None
    path = Path(database).parent.parent / 'workspace' / 'virtual-touch' / 'station.json'
    try:
        offer = json.loads(path.read_text('utf8'))
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(offer, dict) or offer.get('session') != session or offer.get('station') != STATION:
        return None
    source = offer.get('offer_id')
    return source if isinstance(source, str) and 0 < len(source) <= 96 else None


def available(book):
    observed = book.get('virtual_touch_observations', {})
    for tile in TILES:
        for point in range(1, 7):
            site = f'{tile}:point-{point}'
            if site not in observed:
                yield tile, point, site


def sample(book, tile, point, action_id, reading_source, offer_id):
    if tile not in TILES or type(point) is not int or not 1 <= point <= 6 or not action_id or not reading_source or not offer_id:
        return None
    site = f'{tile}:point-{point}'
    observed = book.setdefault('virtual_touch_observations', {})
    if site in observed:
        return None
    index = point - 1
    level = 'virtual_touch:raised' if _RELIEF[tile][index] else 'virtual_touch:flat'
    measured = dict(status='virtual_contact_measured', station=STATION, tile=tile, site=site,
                    row=index % 3 + 1, column=index // 3 + 1, level=level, channel='software_contact')
    observed[site] = dict(source=action_id, level=level, station=STATION)
    return dict(kind='sample_virtual_surface', domain='virtual_touch', source=action_id,
                operation_trace=dict(operation='sample_virtual_surface', inputs=[
                    dict(kind='virtual_fixture', id=STATION, offer_id=offer_id), dict(kind='selected_site', id=site),
                    dict(kind='reading_context', source_id=reading_source)], result=measured),
                text=f'软件触面回传了第 {measured["row"]} 行第 {measured["column"]} 列的虚拟高度。')


def observation(measured):
    return dict(cues=[measured['site']], relations=[
        dict(predicate='virtual_contact_reading', mode='observed', roles=dict(
            station=measured['station'], tile=measured['tile'], site=measured['site'], level=measured['level']))])
