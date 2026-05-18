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
- [ ] react 디자인 fdesign 스킬을 통해 깔끔하게 변경
- [ ] front / backend 모두 환경변수 루트 디렉토리에 분리. 한 파일에 환경변수 선언하고 프로젝트에서 사용할 수 있도록, product model 친화적이게 수정