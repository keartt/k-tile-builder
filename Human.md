# 국토지리정보원 타일
단순 tif 가 아닌 geotif 로 변환해야 함 

## 1. 항공 정사영상 TIF (단순 쌩 .tif) : 
- 좌표계 : EPSG:5186
- QGIS 로 변환하기 : https://bongra.tistory.com/226

---

## 2. DEM (.img)
- 좌표계 : EPSG:5179
- gdal 로 변환하기 

```bash
gdalinfo 37611.tif # 좌표계 있는지 확인
gdal_translate -of GTiff 37611.img 37611.tif #geo-tif 로 변환
```

---

# TODO 

## 배포
- [ ] front / backend 모두 환경변수 루트 디렉토리에 분리. 한 파일에 환경변수 선언하고 각 프로젝트에서 사용할 수 있도록, product model 친화적이게 수정


- [ ] 최종 프로젝트 배포를 위해 DB 및 모든 프로세스 docker / compose 환경으로 구성하기 (DB 는 사용자에게 설정 파일 등에서 정보를 받고 db 정보를 만약 사용자가 넣지 않는다면 docker 안에 db 도 만들어서 사용, log 와 storage 는 볼륨으로 외부에서 볼 수 있도록 함, 외부에서는 log, storage, db 연결, front 뷰 만 가능하도록 오픈)

- [ ] 지금 사용한 외부라이브러리 및 프로젝트 구성 및 흐름도 그리기 (ascii), 프로젝트 내용 총 정리해서 README.md 만들기