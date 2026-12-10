"""Start the unmodified worker after API schema initialization in an isolated UI run."""
import os
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

if os.environ.get('UI_TEST_ISOLATED') != '1':
    sys.exit('Run via npm run test:ui.')
for _ in range(150):
    try:
        with urlopen(f"http://127.0.0.1:{int(os.environ['UI_TEST_API_PORT'])}/health/ready", timeout=1):
            break
    except URLError:
        time.sleep(.2)
else:
    sys.exit('Local API did not initialize.')
(Path(os.environ['LEDGERLENS_DATA']) / 'test-worker.pid').write_text(str(os.getpid()))
print('Worker ready', flush=True)
os.execv(sys.executable, [sys.executable, '-m', 'ledgerlens.worker'])
