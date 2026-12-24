"""紹介ページの画面の代わり。画面（portal/site/setup/channel.ts）と同じ決まりで、作業とやり取りする。"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ec import (
    ECDH,
    SECP256R1,
    EllipticCurvePublicKey,
    generate_private_key,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from alzsetup.channel import TO_PAGE, TO_RUN, _key
from tests.setup_world import REPOSITORY, World


class PageSide:
    def __init__(self, world: World) -> None:
        self.world = world
        self._own = generate_private_key(SECP256R1())
        point = self._own.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        self.key = base64.b64encode(point).decode()
        self._id = 0
        world.files.update({TO_RUN: b"", TO_PAGE: b""})

    def read(self) -> dict[str, Any] | None:
        """作業からの、いちばん新しい知らせ。"""
        stored = self.world.files.get(TO_PAGE)
        if not stored:
            return None
        message = json.loads(stored)
        data = AESGCM(self._shared(message["key"], TO_PAGE)).decrypt(
            base64.b64decode(message["iv"]), base64.b64decode(message["data"]), None
        )
        found: dict[str, Any] = json.loads(data)
        return found

    def write(self, name: str, body: dict[str, Any], *, number: int = 0) -> int:
        self._id = number or self._id + 1
        command = {"id": self._id, "name": name, "body": body, "language": "ja"}
        run_key = json.loads(self.world.files[TO_PAGE])["key"]
        iv = b"0" * 12
        data = AESGCM(self._shared(run_key, TO_RUN)).encrypt(iv, json.dumps(command).encode(), None)
        self.world.files[TO_RUN] = json.dumps(
            {"iv": base64.b64encode(iv).decode(), "data": base64.b64encode(data).decode()}
        ).encode()
        return self._id

    def ask(self, name: str, **body: Any) -> Any:
        """頼んで、答えを待つ。断られたら、RuntimeError。"""
        number = self.write(name, body)
        message = self.until(lambda found: (found["reply"] or {}).get("id") == number)
        if message["reply"]["error"]:
            raise RuntimeError(message["reply"]["error"])
        return message["reply"]["body"]

    def until(self, check: Callable[[dict[str, Any]], object]) -> dict[str, Any]:
        for _ in range(1000):
            if (message := self.read()) and check(message):
                return message
            time.sleep(0.01)
        raise AssertionError(message)

    def _shared(self, run_key: str, direction: str) -> bytes:
        public = EllipticCurvePublicKey.from_encoded_point(SECP256R1(), base64.b64decode(run_key))
        return _key(self._own.exchange(ECDH(), public), direction)


def client(world: World) -> httpx.Client:
    return httpx.Client(
        base_url=f"https://api.github.com/repos/{REPOSITORY.owner}/{REPOSITORY.repository}",
        transport=httpx.MockTransport(world.github),
    )
