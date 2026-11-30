from dataclasses import dataclass, field
from pathlib import Path
import os

@dataclass
class Config:
    root: Path
    output_dir: Path
    runtime_dir: Path
    cdp_url: str
    chrome_path: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    timeout: float = 30.0

    @classmethod
    def from_env(cls, root, *, env_file=None):
        root = Path(root).expanduser().resolve()
        from dotenv import dotenv_values
        values = {**dotenv_values(env_file or root / '.env', encoding='utf-8-sig'), **os.environ}
        return cls(root, root / 'output', root / '.runtime', values.get('DM_CDP_URL') or 'http://127.0.0.1:9222', values.get('DM_CHROME_PATH') or r'C:\Program Files\Google\Chrome\Application\chrome.exe', values.get('DM_USERNAME') or '', values.get('DM_PASSWORD') or '', float(values.get('DM_TIMEOUT') or 30))
