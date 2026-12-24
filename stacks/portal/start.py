"""ポータルの起動。配布物をストレージから読んで展開し、アプリ（または定期通知）を起動する。

Container App の中で、Python の標準ライブラリだけで動く（アプリと依存ライブラリは、配布物の中）。
配布物は、ポータルのマネージド ID で読む。
"""

import json
import os
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# 展開する場所。
ROOT = Path(os.environ.get("ALZPORTAL_ROOT", "/tmp/portal"))
# 最初のデプロイでは、配布物を読むロールの割り当てが、効くまでに数分かかることがある。
# 待つ回数（10 秒ごと）。
WAIT_FOR_ROLE = 30


def get(url: str, headers: dict[str, str]) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as reply:
        return reply.read()


# マネージド ID のトークンを、Container Apps が用意する受付口から受け取る。
identity = urllib.parse.urlencode(
    {
        "api-version": "2019-08-01",
        "resource": "https://storage.azure.com/",
        "mi_res_id": os.environ["ALZPORTAL_IDENTITY"],
    }
)
token = json.loads(
    get(
        f"{os.environ['IDENTITY_ENDPOINT']}?{identity}",
        {"X-IDENTITY-HEADER": os.environ["IDENTITY_HEADER"]},
    )
)["access_token"]

ROOT.mkdir(parents=True, exist_ok=True)
archive = ROOT / "release.tar.gz"
for attempt in range(WAIT_FOR_ROLE):
    try:
        archive.write_bytes(
            get(
                os.environ["ALZPORTAL_RELEASE_URL"],
                {"Authorization": f"Bearer {token}", "x-ms-version": "2023-11-03"},
            )
        )
        break
    except urllib.error.HTTPError as error:
        if error.code != 403 or attempt == WAIT_FOR_ROLE - 1:
            raise
        time.sleep(10)
with tarfile.open(archive) as release:
    release.extractall(ROOT, filter="data")
archive.unlink()

os.environ.update(PYTHONPATH=str(ROOT / "app"), ALZPORTAL_REPO=str(ROOT / "repo"))
# 後ろに渡した引数（定期通知のジョブでは notify）は、そのままアプリに渡す。
os.execv(sys.executable, [sys.executable, "-m", "alzportal", *sys.argv[1:]])
