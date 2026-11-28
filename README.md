# 몬헌 라이즈 선브레이크 스킬 시뮬레이터

> This project is built for Korean-speaking users. English localization is not currently planned.

Steam판을 기준으로 개발하는 장비 탐색 프로그램입니다. 시작 시 Ver.16 최종 콘텐츠의 기본 방어구와 일반 장식주를 불러옵니다. 예제는 탐색 검증용 가상 장비를 사용합니다.

## 다운로드

[GitHub 베타 릴리스 v0.1.0-beta](https://github.com/patrick17391/mhrsb-skill-simulator/releases/tag/v0.1.0-beta)에서 실행 파일과 패치 노트를 확인할 수 있습니다. 배포 파일에는 한국어 장비 데이터가 포함되어 있습니다.

| 환경 | 다운로드 | 실행 방법 |
| --- | --- | --- |
| Windows | [MHRSB_Skill_Simulator.exe](https://github.com/patrick17391/mhrsb-skill-simulator/releases/download/v0.1.0-beta/MHRSB_Skill_Simulator.exe) | 내려받은 EXE 파일을 실행합니다. |
| Linux x86-64 (실험적) | [MHRSB_Skill_Simulator-linux-x86_64.AppImage](https://github.com/patrick17391/mhrsb-skill-simulator/releases/download/v0.1.0-beta/MHRSB_Skill_Simulator-linux-x86_64.AppImage) | 파일 속성에서 실행 권한을 허용한 뒤 실행합니다. |

> [!WARNING]
> Linux 빌드는 Ubuntu 22.04 x86-64 Docker에서 AppImage 추출 실행과 조합 검색을 확인했습니다. Steam Deck 실기와 일반 Linux 데스크톱의 FUSE 실행은 미검증입니다.

[한국어 사용 가이드](docs/usage.md)에서 첫 조합 검색, 호석·괴이연성 방어구 가져오기, 결과 비교 방법을 확인할 수 있습니다.

## 예제로 실행

저장소를 받은 뒤 프로젝트 폴더에서 아래 명령을 실행하세요. Python 3.10 기준이며, 가상 장비 예제는 게임 데이터 없이 실행할 수 있습니다.

```powershell
python -X utf8 -m mhrsb examples/inventory.json
```

## Windows 화면 직접 실행

게임 장비를 검색하려면 [기본 데이터 출처](#기본-데이터-출처)에서 안내하는 MHRice 스냅숏 `mhrice.json.xz`을 준비한 뒤 다음 명령을 프로젝트 폴더에서 실행하세요.

```powershell
python -X utf8 tools/build_steam_catalog.py mhrice.json.xz data/steam_inventory.json
python -m pip install ortools==9.14.6206
python -X utf8 -m mhrsb.desktop
```

창을 연 뒤에는 [한국어 사용 가이드](docs/usage.md)에서 장비 가져오기, 검색 조건 설정, 결과 비교 방법을 확인하세요. 이론 옵션을 사용하려면 아래 [이론 후보 추가](#이론-후보-추가) 절에 따라 이론 카탈로그도 생성합니다.

개발 환경에서 EXE를 빌드하려면 카탈로그를 만든 뒤 PyInstaller를 설치하고 `build_desktop.ps1`을 실행하세요. 빌드한 PC의 `dist` 폴더에 실행 파일이 생성됩니다.

## 이론 후보 추가

- 스킬 검색의 **이론 괴이호석**, **이론 괴이연성**을 각각 켤 수 있습니다. 두 옵션의 기본값은 꺼짐입니다. 체크 해제된 기본 방어구와 고정된 부위에는 새 이론 연성본을 붙이지 않습니다.
- 호석 후보 282개는 패기·원환에서 관측된 스킬 순서, 레벨, 슬롯 조합입니다. 연성 후보 27,330개는 673개 기본 방어구 ID에 대해 공개 재현 엔진으로 방식마다 16회씩 생성한 표본에서, 검색 가능한 스킬 또는 슬롯 변화가 있는 중복 없는 결과입니다. 두 후보 풀은 게임의 모든 가능한 결과를 열거한 범위가 아닙니다.
- **이론 내역**에서 당첨된 연금 방식, 호석 스킬 및 슬롯, 방어구별 스킬 증감과 슬롯 변화를 확인합니다. 이론 내역은 마이 세트에 저장되고 텍스트 내보내기에 포함됩니다.
- 검색 시간은 기본 15초이며 상단에서 바꿀 수 있습니다. 0초를 고르면 시간 제한 없이 계속합니다. 탐색 중에는 경과 시간과 후보 준비·조합 탐색·최적성 확인 등 실제 진행 단계가 나오며, 탐색 중지를 누르면 그때까지 구한 조합을 표시합니다. 이론 모드의 최적·불가능 표시는 포함한 표본에만 적용합니다. 더 높은 점수의 유무가 미결정이면 최적성 미확인 또는 시간 내 미결정 상태를 표시합니다. 같은 저장 데이터에서의 파밍 횟수나 여러 연속 결과의 획득 순서는 계산하지 않습니다.

이론 후보 생성기는 `tools/build_theory_catalog.py`입니다. 기본 카탈로그에 사용한 MHRice 덤프, 다음 고정 버전의 파일을 같은 입력 폴더에 놓고 프로젝트 루트에서 실행합니다. 소스는 빌드 결과에 포함되지 않습니다.

- [mhrise-qurious-predictor 고정 버전](https://github.com/Gustavo-Ragazzi/mhrise-qurious-predictor/tree/120b864acabd3cab907cce22433dea3455d3327b)에서 `qurious_predictor/engine.py`, `qurious_predictor/rng.py`, `tests/data/melding_samples.json`
- [mhrise-exporter 고정 버전](https://github.com/Gustavo-Ragazzi/mhrise-exporter/tree/c2f578767972b6f7afb0227f90814adaeda95774)에서 `mhrise_exporter/export.py`를 `exporter_export.py`로 배치

```powershell
python -X utf8 tools/build_theory_catalog.py mhrice.json.xz . data/steam_inventory.json data/theory.json.gz
```

생성기는 고정 SHA-256을 확인하고, 에스피나스 아종 팔 방어구의 인게임 연성 기록 4개를 재현하며, 관측된 괴이호석을 방식별 알케미 추첨표의 스킬 자리·레벨과 대조합니다.

## CLI에서 솔버 선택

CP-SAT나 MILP로 비교하려면 프로젝트 폴더에서 아래 명령을 실행하세요.

```powershell
python -m pip install -r requirements-solvers.txt
python -X utf8 -m mhrsb examples/inventory.json --solver cp-sat
python -X utf8 -m mhrsb examples/inventory.json --solver milp
python -X utf8 -m unittest discover -s tests -v
```

기본 완전 탐색은 소규모 검증에 적합합니다. 모든 솔버에 선택적으로 `--time-limit SECONDS`를 지정할 수 있습니다. CP-SAT와 MILP는 솔버 실행에 시간을 적용하며, CLI가 보여 주는 경과 시간에는 모델 생성과 결과 검증도 포함됩니다.

## 입력과 결과

- `armor`는 다섯 부위별 보유품 목록입니다. 같은 기본 방어구의 연성본은 별도 ID와 최종 스킬·슬롯으로 입력합니다. 선택적으로 `fixed_armor`에 부위별 고정 ID를 지정하고, `excluded_armor`에 제외할 ID를 나열할 수 있습니다.
- `talismans`는 보유 호석, `decorations`는 요구 슬롯·스킬·보유 수량으로 구성합니다. 무기와 방어구, 호석의 일반 슬롯은 1~4를 배열로 작성하고 빈 슬롯 칸은 생략합니다.
- `skill_caps`의 스킬 ID를 장비와 요청에서 공통으로 사용합니다. `required_skills`는 반드시 충족합니다. `optional_skills`의 점수는 목표 레벨까지의 유효 레벨에 가중치를 곱한 합입니다. 같은 점수의 해가 여러 개면 솔버마다 다른 세트가 나올 수 있습니다.
- 결과에는 장비 ID, 장식주의 장착 위치, 최종 레벨과 점수, 점수 상계가 들어갑니다. `optimal`은 점수와 상계가 같은 결과, `feasible`은 유효해, `infeasible`은 모델에서 해 없음, `unknown`은 탐색을 중단할 때 해가 결정되지 않은 상태입니다. MILP 경계는 HiGHS의 수치 계산에 기반합니다.
- 장비 행의 `enabled`를 `false`로 지정하면 제외됩니다. `steam_v16` 모델은 풍뢰합일에 따른 방어구 스킬 보정도 적용합니다. 등록한 괴이연성본의 실제 게임 내 입수 가능성 판정과 무기 전용 백룡 장식주는 이후 범위입니다.

## 기본 데이터 출처

- 콘텐츠는 [Capcom의 Steam 보너스 업데이트 Ver.16.0.0.0](https://steamcommunity.com/games/1446780/announcements/detail/3662036267728009172) 기준이며, [Steam 패치 Ver.16.0.2.0](https://steamcommunity.com/games/1446780/announcements/detail/3970553140557253785?l=english)은 별도 실행 호환성 패치입니다.
- 카탈로그는 wwylele의 [MHRice](https://github.com/wwylele/mhrice) 게임 추출 데이터에서 생성했습니다. [사용한 스냅숏](https://github.com/HAWKSTER7337/MonsterHunterRiseArmorCalculator/blob/5e8ba81422880923cac09285c8800555d9a251c5/mhrice.json.xz)에는 자체 Steam 빌드 번호가 없어 장비 내용은 공개 데이터와 대조했습니다. 검증 표본은 [프라이멀 방어구](https://mhrise.mhrice.info/armor/502.html), [공격주Ⅱ](https://mhrise.kiranico.com/data/decorations/1422352365)입니다.
- 생성기는 `tools/build_steam_catalog.py`입니다. 고정 SHA-256을 확인하고 유효한 장비의 한국어 이름·슬롯·스킬을 읽습니다. 장비 명칭이 없는 내부 레코드와 플레이어가 착용하는 기본 스킬을 제공하지 않는 덧입기 목록은 카탈로그 범위에서 제외합니다.

