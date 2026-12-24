"""Azure の API の版のうち、2 つ以上のモジュールが使うもの。

1 つのモジュールだけが使う版は、そのモジュールに置く。
Terraform が使う版（stacks/ と modules/）は、`alzkit versions update` が書き換える。
ここの版は、手で上げる。
"""

from __future__ import annotations

IDENTITY_API = "2024-11-30"
MANAGEMENT_GROUP_API = "2023-04-01"
# Terraform の modules/policy と同じ版（tests/unit/test_detach.py が確かめる）。
POLICY_ASSIGNMENT_API = "2026-07-01"
RESOURCE_GROUP_API = "2025-04-01"
ROLE_ASSIGNMENT_API = "2022-04-01"
