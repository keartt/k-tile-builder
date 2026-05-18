"""Service layer.

  - upload.py      파일 저장 로직 (스트리밍, path traversal 방지)
  - crs_detect.py  좌표계 자동 감지 (GDAL osgeo)
  - queue.py       작업 큐 추상화 (BackgroundTasks → Celery 교체 가능)
"""
