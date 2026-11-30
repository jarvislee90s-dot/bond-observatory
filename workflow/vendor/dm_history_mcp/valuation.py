from datetime import date
from .errors import DmError

PATH = '/onshore-valuation-service/api/dwd/cb/valuation/f9/bond-uni-code/paging'
SOURCES = {'中债': 1, '中证': 2, 'CFETS': 3, '上清所': 4}
TYPES = {'全部': None, '推荐': 0, '到期': 1, '行权': 2}


def validate(bond_code, start_date, end_date, source, valuation_type, output_dir=None):
    if (not isinstance(bond_code, str) or not bond_code.strip()
            or source not in SOURCES or valuation_type not in TYPES
            or (source == '上清所' and valuation_type != '全部')
            or (output_dir is not None and (not isinstance(output_dir, str) or not output_dir.strip()))):
        raise DmError('INVALID_INPUT')
    try:
        a, b = date.fromisoformat(start_date), date.fromisoformat(end_date)
        if a.isoformat() != start_date or b.isoformat() != end_date or a > b:
            raise ValueError()
    except (ValueError, TypeError):
        raise DmError('INVALID_DATE') from None


def collect_valuation(client, target, start_date, end_date, source, valuation_type, *, page_size=30):
    if type(page_size) is not int or not 1 <= page_size <= 500:
        raise ValueError('invalid valuation page size')
    body = dict(bondUniCode=target['bondUniCode'], valuationDataSourceType=SOURCES[source],
                startDate=start_date, endDate=end_date, pageNum=1, pageSize=page_size, calcTotal=True)
    if TYPES[valuation_type] is not None:
        body['bondRecommendationType'] = TYPES[valuation_type]
    rows, ids = [], set()
    pages = total = None
    while True:
        page = client.post(PATH, body.copy())
        if not isinstance(page, dict) or not isinstance(page.get('list'), list):
            raise DmError('API_SCHEMA_ERROR')
        if any(type(page.get(key)) is not int for key in ('pageNum', 'pageSize', 'pages', 'total')):
            raise DmError('API_SCHEMA_ERROR')
        empty = (page.get('pageNum') == page.get('pageSize') == page.get('pages') == page.get('total') == 0
                 and page.get('hasNextPage') is False and not page['list'] and body['pageNum'] == 1)
        if empty:
            return [], 0
        if pages is None:
            pages, total = page.get('pages'), page.get('total')
        if (type(pages) is not int or type(total) is not int or pages < 1 or total < 1
                or pages != (total + page_size - 1) // page_size or page.get('pages') != pages
                or page.get('total') != total or page.get('pageNum') != body['pageNum']
                or page.get('pageSize') != page_size or page.get('hasNextPage') is not (body['pageNum'] < pages)
                or len(page['list']) != min(page_size, total - page_size * (body['pageNum'] - 1))):
            raise DmError('API_SCHEMA_ERROR')
        for row in page['list']:
            if (not isinstance(row, dict) or row.get('id') is None or row['id'] in ids
                    or str(row.get('bondUniCode')) != str(target['bondUniCode'])
                    or row.get('valuationDataSourceType') != SOURCES[source]
                    or not isinstance(row.get('valuationDate'), str)
                    or not start_date <= row['valuationDate'] <= end_date
                    or (valuation_type == '推荐' and row.get('reliabilityType') != 1)
                    or (valuation_type in ('行权', '到期') and row.get('valuationType') != TYPES[valuation_type])):
                raise DmError('API_DATA_INCONSISTENT')
            for key in ('valuationYield', 'valuationNetPrice'):
                value = row.get(key)
                if key not in row or (value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, float)))):
                    raise DmError('API_DATA_INCONSISTENT')
            try:
                if date.fromisoformat(row['valuationDate']).isoformat() != row['valuationDate']:
                    raise ValueError()
            except ValueError:
                raise DmError('API_DATA_INCONSISTENT') from None
            ids.add(row['id'])
            rows.append(row)
        if body['pageNum'] == pages:
            return rows, pages
        body['pageNum'] += 1


