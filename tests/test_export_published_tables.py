import gzip
import json

from openpyxl import load_workbook

from workflow.export_published_tables import DAILY, LEGACY, SCHEMAS, digest, export


def test_combined_export_uses_template_and_reads_single_bond_details(tmp_path):
    pages = tmp_path/'pages'
    (pages/'data').mkdir(parents=True)
    code = '081900421.IB'
    shards = []
    for name, rows in (
        ('bondDaily', {'tradeDays':[{'id':code}], 'observations':[
            {'id':code, 'date':'2024-01-01', 'kind':'valuation', 'price':101}]}),
        ('bondDetails', {'observations':[
            {'id':code, 'date':'2024-01-01', 'kind':'trade', 'price':100}]}),
    ):
        raw = json.dumps(rows).encode()
        path = f'data/{name}.json'
        (pages/(path+'.gz')).write_bytes(gzip.compress(raw))
        shards.append({'kind':name, 'bond':code, 'path':path, 'sha256':digest(raw)})
    manifest = {'layout':'bond-history-v1', 'catalog':[{'code':code, 'name':'券', 'issuer':'主体'}],
                'shards':shards, 'curveRegistry':[{'family':'家族','source':'Wind','provider_code':'C1','enabled':True,'evidence':'核对'}]}
    snapshot = json.dumps({'observatoryManifest':manifest}).encode()
    name = f'snapshot.{digest(snapshot)}.json'
    (pages/name).write_bytes(snapshot)
    (pages/'index.html').write_text(name)

    output = tmp_path/'combined.xlsx'
    counts = export(pages, output, workbook=True)
    assert counts['DM逐笔成交'] == counts['DM独立估值'] == 1
    book = load_workbook(output, read_only=True)
    try:
        schemas = {**SCHEMAS, LEGACY:DAILY}
        assert book.sheetnames == list(schemas)
        for name, columns in schemas.items():
            rows = iter(book[name].values)
            assert next(rows) == tuple(label for _, label in columns)
            assert next(rows) == tuple(field for field, _ in columns)
            if name == '请求清单':
                assert next(rows, None) is None
        assert book['债券目录']['A3'].value == code
        assert tuple(cell.value for cell in book['曲线登记'][3]) == ('家族','Wind','C1',True,'核对')
    finally:
        book.close()
    receipt = json.loads(output.with_suffix('.xlsx.receipt.json').read_bytes())
    assert receipt['rows'] == counts
    assert receipt['sha256'] == digest(output.read_bytes())
