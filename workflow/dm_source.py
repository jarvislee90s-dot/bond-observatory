"""Resolve a unique DM instrument and capture complete, sanitized pages."""
import re
import unicodedata
from datetime import date, timedelta
import json
import os
from pathlib import Path

from ._dm_audit import safe_page, validate_audit, write_audit
from .vendor.dm_history_mcp.client import DmApiClient
from .vendor.dm_history_mcp.collector import collect
from .vendor.dm_history_mcp.config import Config
from .vendor.dm_history_mcp.errors import DmError
from .vendor.dm_history_mcp.session import SessionManager


CODE = re.compile(r'[0-9]+\.(?:IB|SH|SZ)')
AUTH_CONTROL = '148438.SZ'
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def normalize_name(value):
    return unicodedata.normalize('NFKC', value).strip().upper() if isinstance(value, str) else ''


def normalize_platform_tenors(raw):
    """Return (ytm/到期 tenor, yte/行权 tenor) in years from DM's remainingTenor.

    ``51D+5.00Y``: the first component is the time to the next exercise (YTE tenor),
    and first+second is the time to maturity (YTM tenor).  ``1.5Y`` has one tenor used
    for both.  Invalid values return (None, None).
    """
    pieces = str(raw or '').replace(' ', '').upper().split('+')
    def years(piece):
        import re
        match = re.fullmatch(r'(\d+(?:\.\d+)?)([DMY])', piece)
        return float(match[1]) / {'D': 365.25, 'M': 12, 'Y': 1}[match[2]] if match else None
    if len(pieces) == 1:
        value = years(pieces[0])
        return value, value
    if len(pieces) == 2:
        first, second = map(years, pieces)
        if first is None or second is None:
            return None, None
        return first + second, first
    return None, None


def dm_windows(start, end):
    day, last = date.fromisoformat(start), date.fromisoformat(end)
    while day <= last:
        stop = min(date(day.year,12,31),last)
        yield day.isoformat(),stop.isoformat()
        day = stop+timedelta(days=1)


def exact_bond(query, rows):
    wanted = normalize_name(query)
    matches = {}
    for row in rows:
        code = normalize_name(row.get('bondCode'))
        if not CODE.fullmatch(code) or not wanted or wanted not in {
            code, code.split('.')[0], normalize_name(row.get('bondShortName')),
            normalize_name(row.get('bondFullName')),
        }:
            continue
        issuer = str(row.get('comFullName') or '').strip()
        name = str(row.get('bondShortName') or '').strip()
        if not issuer or not name or not all(str(row.get(key,'')).isdigit() and int(row[key]) > 0
                                            for key in ('bondUniCode','comUniCode')):
            raise ValueError('DM 结果缺完整代码、简称或发行主体身份')
        full_name = str(row.get('bondFullName') or '').strip()
        target = {'kind':'bond', 'bondCode':code, 'name':name, 'issuer':issuer, 'fullName':full_name,
                  'bondUniCode':int(row['bondUniCode']), 'comUniCode':int(row['comUniCode'])}
        if code in matches and matches[code] != target:
            raise ValueError('DM 返回的债券身份不一致，请提供完整代码')
        matches[code] = target
    if not matches:
        raise ValueError('DM 未找到唯一的准确券名或债券代码')
    if len(matches) != 1:
        raise ValueError('同名或同号债券有多个市场代码，请提供带市场后缀的代码')
    target = next(iter(matches.values()))
    if any(word in target['fullName'] for word in ('可转换公司债券','可交换公司债券','可转换债券','可交换债券')):
        raise ValueError('图览的券池范围排除转债和交债')
    return target


class DMSource:
    def __init__(self, config_root=None):
        override = config_root or os.environ.get('DM_HISTORY_ROOT')
        self.config = Config.from_env(
            override or PROJECT_ROOT/'.private/dm',
            env_file=None if override else PROJECT_ROOT/'.env',
        )
        self.manager = SessionManager(self.config)

    def _run(self, action, code=AUTH_CONTROL):
        for attempt in range(2):
            client = DmApiClient(self.manager.get_session(bond_code=code, force=bool(attempt)),
                                 timeout=self.config.timeout)
            try:
                return action(client)
            except DmError as exc:
                if exc.code != 'AUTH_EXPIRED' or attempt:
                    raise
            finally:
                client.close()

    def resolve(self, query):
        def lookup(client):
            results = client.search(query).get('onshoreBondWithScore', {}).get('results')
            if not isinstance(results, list) or not all(isinstance(row, dict) for row in results):
                raise ValueError('DM 搜索结果格式异常')
            return exact_bond(query, results)
        return self._run(lookup)

    def collect(self, target, start, end, directory, *, single_window=False, page_size=200):
        identity = {key:target[key] for key in ('kind','bondCode','comUniCode','bondUniCode')}
        output = []
        windows = [(start,end)] if single_window else dm_windows(start,end)
        for lo,hi in windows:
            path = directory/f'{lo}--{hi}.json'
            if path.exists():
                payload = json.loads(path.read_text(encoding='utf8'))
                if set(payload)!={'target','pages','records'} or any(safe_page(p)!=p for p in payload['pages']):
                    raise ValueError('DM 检查点含未登记字段')
            else:
                def fetch(client):
                    pages = []
                    collect(client,identity,lo,hi,page_size=page_size,audit=lambda page:pages.append(safe_page(page)))
                    return {'target':identity,'pages':pages,
                            'records':[row for page in pages for row in page['response']['list']]}
                payload = self._run(fetch,code=target['bondCode'])
            summary = validate_audit(payload,identity)
            if (summary['start'],summary['end'])!=(lo,hi):
                raise ValueError('DM 检查点日期不符')
            digest = write_audit(path,payload)
            output.extend((row,{'file':path.name,'sha256':digest,'row':line})
                          for line,row in enumerate(payload['records'],1))
        return output
