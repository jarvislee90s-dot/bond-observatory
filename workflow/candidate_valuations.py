"""Apply the verified valuation observations prepared for a candidate build."""

from datetime import date
import hashlib
import json

from .bond_packages import finite


def apply_valuations(records, code, path):
    """Replace only valuation rows. Input records have already passed provider checks."""
    if not path or not (file := path / (code + '.json')).is_file():
        return records
    incoming = {}
    for row in json.loads(file.read_bytes()):
        day = row.get('date', '')
        if (row.get('id') != code or row.get('kind') != 'valuation' or
                date.fromisoformat(day).isoformat() != day or day in incoming or
                not (finite(row.get('price')) or finite(row.get('yieldPct')) or row.get('yields'))):
            raise ValueError(f'Invalid candidate valuation: {code} {day}')
        incoming[day] = row
    output = []
    for row in records:
        if row.get('kind') == 'valuation' and row['date'] in incoming:
            output.append(incoming.pop(row['date']))
        else:
            output.append(row)
    output.extend(incoming.values())
    return output


def validate_overrides(path, codes):
    receipt = json.loads((path/'receipt.json').read_bytes())
    hashes = receipt['files']
    actual = {file.name:hashlib.sha256(file.read_bytes()).hexdigest()
              for file in path.glob('*.json') if file.name != 'receipt.json'}
    if actual != hashes or any(name[:-5] not in codes for name in actual):
        raise ValueError('Candidate valuation receipt mismatch')
