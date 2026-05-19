# k_tile_builder

원천 공간정보 데이터를 업로드하면 Cesium 호환 타일(Terrain / 3D Tiles)을 자동 생성하고, 생성된 타일을 웹 뷰어에서 즉시 확인하는 사내/연구용 서비스. 자세한 요구사항은 `PRD.md` 참조.

## 하네스: Cesium 타일 빌드 서비스

**목표:** PRD.md의 Phase(기반 → Terrain → 3DTiles-mago → 3DTiles-pg2b3dm → 마무리)를 5인 전문가 팀(infra / backend / worker / frontend / QA)으로 협업 구현.

**트리거:** 이 프로젝트에서 PRD 기반 구현/수정/보완 요청(예: "구현해줘", "진행해줘", "뷰어 수정", "다시 만들어") 시 `cesium-tile-builder` 스킬을 사용하라. 단순 질문이나 PRD와 무관한 작업은 직접 응답 가능.

**변경 이력:** [`HISTORY.md`](./HISTORY.md) 참조. 신규 행은 거기에 추가하고 ID(`H{NNN}`) + git commit SHA를 함께 기록한다. CLAUDE.md 본문에는 더 이상 이력을 누적하지 않는다.

**배포:** Docker Compose. 시동은 `docker compose up -d --build`. `.env` 가 단일 진실 소스 — bundled DB(기본) / 외부 DB 분기, 호스트 storage·logs bind mount, 노출 포트는 모두 거기에서 조정. 외부 노출 자원은 frontend Nginx(`WEB_PORT`) + bundled DB(`DB_PORT`) + storage/logs bind mount 뿐 — backend(uvicorn) 는 내부 전용.

**기타:** [`Human.md`](./Human.md) 는 무시