"""worker.services.docker_env — sibling container 호출용 환경 헬퍼.

배포 시 backend 컨테이너는 호스트의 ``/var/run/docker.sock`` 을 마운트해
sibling container (ctb-tile / mago / pg2b3dm / ogr2ogr) 를 그대로 ``docker run``
한다. 그런데 다음 두 가지가 호스트 docker daemon 관점과 컨테이너 내부 관점
사이에서 어긋난다:

1. **bind mount 경로** — ``docker run -v {path}:/data/out`` 의 ``{path}`` 는
   *호스트* 파일시스템 경로여야 한다. backend 컨테이너 내부의 ``/app/storage``
   같은 in-container 절대 경로를 그대로 넘기면 호스트에 존재하지 않아 빈
   디렉토리가 마운트된다.
2. **DB 네트워크** — bundled DB(compose service ``db``)는 compose network
   안에서만 hostname 으로 resolve 된다. sibling container 는 기본적으로 compose
   network 에 붙지 않으므로 ``--network`` 로 명시해야 한다.

본 모듈은 환경변수로 그 두 정보를 받아 변환 함수를 제공한다.

환경변수:
    STORAGE_ROOT             — 컨테이너 내부의 storage 루트. 예: ``/app/storage``.
    STORAGE_HOST_ROOT        — 호스트의 storage 루트(절대 경로). 예: ``/var/lib/k_tile_builder/storage``.
                               미설정 시 컨테이너 내부 경로를 그대로 사용 (호스트 직접 실행 모드).
    DOCKER_NETWORK           — sibling container 가 join 할 docker network 이름.
                               예: ``k_tile_builder_default``. 미설정 시 ``--network`` 인자 생략.
    DB_HOST_FOR_CONTAINERS   — sibling container 가 DB 에 접속할 때 사용할 host 라벨.
                               예: bundled DB → ``db`` (compose service 이름).
                               외부 DB → ``host.docker.internal`` 또는 실제 호스트명.
                               미설정 시 ``host.docker.internal`` (기존 호스트 실행 호환).
"""

from __future__ import annotations

import os
from pathlib import Path


def _norm(p: str | os.PathLike[str] | None) -> str | None:
    if p is None:
        return None
    s = str(p).rstrip("/")
    return s or "/"


def to_host_path(path: str | os.PathLike[str]) -> str:
    """컨테이너 내부 절대 경로를 호스트 절대 경로로 변환.

    ``STORAGE_HOST_ROOT`` 가 설정된 경우에만 prefix 치환을 수행한다.
    설정되지 않았다면(예: 호스트 직접 실행 환경) 입력 경로를 그대로 반환.

    Args:
        path: 컨테이너 내부의 절대 경로 (Pathlike).

    Returns:
        호스트 docker daemon 이 인식할 수 있는 절대 경로(str).
    """
    p = str(Path(path).resolve())
    container_root = _norm(os.getenv("STORAGE_ROOT"))
    host_root = _norm(os.getenv("STORAGE_HOST_ROOT"))
    if not container_root or not host_root:
        return p
    if p == container_root:
        return host_root
    if p.startswith(container_root + "/"):
        return host_root + p[len(container_root):]
    # storage 외 경로(예: /tmp) 는 변환 대상이 아님 — 호스트에 없을 수 있다.
    return p


def docker_network_args() -> list[str]:
    """sibling ``docker run`` 에 붙일 ``--network`` argv 조각.

    ``DOCKER_NETWORK`` 미설정 시 빈 리스트.
    """
    net = os.getenv("DOCKER_NETWORK", "").strip()
    if not net:
        return []
    return ["--network", net]


def db_host_for_containers(default: str = "host.docker.internal") -> str:
    """sibling container 안에서 DB 에 접속할 때 사용할 host 라벨.

    bundled DB 모드: compose service 이름 ``db``.
    외부 DB 모드: ``host.docker.internal`` (호스트 직접 실행과 동일).
    """
    return os.getenv("DB_HOST_FOR_CONTAINERS", default).strip() or default


def add_host_args() -> list[str]:
    """``host.docker.internal`` 을 강제로 해석시키기 위한 ``--add-host`` argv.

    DB_HOST_FOR_CONTAINERS 가 ``host.docker.internal`` 인 경우(외부 DB 모드)에만
    필요하다. compose service hostname (``db``) 사용 시에는 의미가 없다.
    """
    host = db_host_for_containers()
    if host == "host.docker.internal":
        return ["--add-host", "host.docker.internal:host-gateway"]
    return []


__all__ = [
    "to_host_path",
    "docker_network_args",
    "db_host_for_containers",
    "add_host_args",
]
