# FEM LAB PAYROLL (웹)

GitHub Pages에서 열리는 인건비 관리 프로그램입니다. 이 저장소에는 **기능 코드만** 있습니다.
인건비 데이터(`payroll_data.zip`, `payroll.sqlite3`)와 접속 열쇠는 절대 올리지 마세요.

- `app/` 프로그램 본체 (PC 버전과 동일)
- `web.js`, `bridge.py` 브라우저 실행과 구글 드라이브 저장
- `config.js` 구글 클라이언트 ID와 허용할 계정
- `runtime/` 브라우저용 Python (Pyodide 314.0.8)

`web.js`나 `config.js`를 바꾸면 `index.html`과 `web.js`의 `?v=` 숫자도 함께 올리세요 (브라우저가 이전 파일을 쓰지 않도록).

`main`에 올리면 몇 분 안에 사이트에 반영됩니다.
