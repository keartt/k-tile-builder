
# TODO 

## 배포
- [ ] front / backend 모두 환경변수 루트 디렉토리에 분리. 한 파일에 환경변수 선언하고 각 프로젝트에서 사용할 수 있도록, product model 친화적이게 수정


- [ ] 최종 프로젝트 배포를 위해 DB 및 모든 프로세스 docker / compose 환경으로 구성하기 (DB 는 사용자에게 설정 파일 등에서 정보를 받고 db 정보를 만약 사용자가 넣지 않는다면 docker 안에 db 도 만들어서 사용, log 와 storage 는 볼륨으로 외부에서 볼 수 있도록 함, 외부에서는 log, storage, db 연결, front 뷰 만 가능하도록 오픈), scripts 폴더는 필요없다면 삭제

- [ ] 지금 사용한 외부라이브러리 및 프로젝트 및 폴더 구성 및 흐름도 그리기 (ascii), 프로젝트 내용 총 정리해서 README.md 만들기