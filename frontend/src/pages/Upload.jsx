import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import { inspectTileset, uploadTileset } from '../api/tilesets';
import { TILE_TYPES, TILE_TYPE_LABELS } from '../constants/tileTypes';
import { UploadDropzone } from '../components/UploadDropzone';
import { BuildLogStream } from '../components/BuildLogStream';
import { NavBar } from '../components/ui/NavBar';
import { Card } from '../components/ui/Card';
import { Button } from '../components/ui/Button';
import { Field } from '../components/ui/Field';
import { TextInput } from '../components/ui/TextInput';
import { Select } from '../components/ui/Select';
import { Chip } from '../components/ui/Chip';
import { Stepper } from '../components/ui/Stepper';
import './Upload.css';

// ----- 상태 머신 -----
// step: 'type' → 'mode' → 'detail' (mode 없는 tile_type 은 'type' → 'detail')
// inputMode (3dtiles_mago 한정): 'shp' | 'mesh'
//
// Step 'detail' 분기:
//   - wmts / terrain                              : 단일 파일 + 메타데이터
//   - 3dtiles_mago + 'shp' | 3dtiles_pg2b3dm      : zip → inspect → 컬럼 선택 → build_params
//   - 3dtiles_mago + 'mesh'                       : 단일 파일 (gltf/glb/obj/ifc)

const TILE_TYPE_META = {
  wmts:             { icon: '🗺️',  desc: '래스터 정사영상 → 2D 타일 (gdal2tiles)' },
  terrain:          { icon: '⛰️',  desc: '래스터 DEM → Cesium quantized-mesh' },
  '3dtiles_mago':   { icon: '🏙️',  desc: 'SHP/glTF 등 3D 메시 → 3D Tiles (mago)' },
  '3dtiles_pg2b3dm':{ icon: '🏢',  desc: 'SHP 폴리곤 → PostGIS ST_Extrude → b3dm' },
};

// SHP 컬럼 선택 흐름을 공유하는 케이스(3dtiles_mago+shp / 3dtiles_pg2b3dm) 식별 헬퍼
function isShpFlow(tileType, inputMode) {
  return (tileType === '3dtiles_mago' && inputMode === 'shp') || tileType === '3dtiles_pg2b3dm';
}

export function Upload() {
  const navigate = useNavigate();

  // ---- 공용 폼 상태 ----
  const [tileType, setTileType] = useState(null);     // 'wmts' | 'terrain' | '3dtiles_mago' | '3dtiles_pg2b3dm' | null
  const [inputMode, setInputMode] = useState(null);   // mago 한정: 'shp' | 'mesh' | null
  const [file, setFile] = useState(null);
  const [name, setName] = useState('');
  const [sourceCrs, setSourceCrs] = useState('');
  const [description, setDescription] = useState('');
  const [progress, setProgress] = useState(0);

  // ---- SHP build_params 상태 ----
  const [inspect, setInspect] = useState(/** @type {import('../api/tilesets').InspectResponse | null} */ (null));
  const [heightColumn, setHeightColumn] = useState('');
  const [altitudeColumn, setAltitudeColumn] = useState('');
  const [heightScale, setHeightScale] = useState('1.0');
  const [heightDefault, setHeightDefault] = useState('0.0');

  // ---- inspect mutation ----
  const inspectMutation = useMutation({
    mutationFn: (f) => inspectTileset({ file: f }),
    onSuccess: (data) => {
      setInspect(data);
      // 좌표계 자동 채우기
      if (data.source_crs && !sourceCrs) {
        setSourceCrs(data.source_crs);
      }
      // 첫 숫자 컬럼을 height_column 기본값으로
      const firstNumeric = data.columns.find((c) => c.numeric);
      if (firstNumeric) setHeightColumn(firstNumeric.name);
    },
  });

  // ---- created tileset (빌드 시작 후 BuildLogStream 표시용) ----
  const [createdTileset, setCreatedTileset] = useState(null);
  const [buildCompleted, setBuildCompleted] = useState(false);
  const [buildOk, setBuildOk] = useState(false);

  // ---- upload mutation ----
  const uploadMutation = useMutation({
    mutationFn: () => {
      const buildParams = computeBuildParams({
        tileType, inputMode, heightColumn, altitudeColumn, heightScale, heightDefault,
      });
      return uploadTileset({
        file: inspect ? null : file,
        inspect_token: inspect?.inspect_token,
        build_params: buildParams,
        name,
        tile_type: tileType,
        source_crs: sourceCrs || undefined,
        description: description || undefined,
        onUploadProgress: (evt) => {
          if (evt.total) setProgress(Math.round((evt.loaded / evt.total) * 100));
        },
      });
    },
    onSuccess: (data) => {
      // 빌드 시작 → BuildLogStream 으로 전환 (뷰어 이동은 완료 후)
      setCreatedTileset(data);
      setBuildCompleted(false);
      setBuildOk(false);
    },
  });

  // ---- 단계 산출 ----
  const stepKey = computeStepKey({ tileType, inputMode });
  const stepperItems = useMemo(() => buildStepperItems({ tileType }), [tileType]);
  const currentStepIdx = useMemo(
    () => stepperItems.findIndex((s) => s.key === stepKey),
    [stepperItems, stepKey],
  );

  // ---- 핸들러 ----
  const handleTileTypeSelect = (t) => {
    setTileType(t);
    // mode 자동 진행 (3dtiles_mago 외엔 mode 단계 스킵)
    if (t !== '3dtiles_mago') setInputMode(null);
  };

  const handleModeSelect = (m) => {
    setInputMode(m);
    setFile(null);
    setInspect(null);
  };

  const handleFileSelected = (f) => {
    setFile(f);
    setProgress(0);
    // SHP 컬럼 선택 흐름(mago+shp / pg2b3dm)이면 즉시 inspect
    if (isShpFlow(tileType, inputMode)) {
      setInspect(null);
      inspectMutation.mutate(f);
    }
  };

  const goBack = () => {
    if (stepKey === 'detail') {
      // detail → mode (mago) 또는 detail → type
      if (tileType === '3dtiles_mago') {
        setInputMode(null);
        setFile(null);
        setInspect(null);
      } else {
        setTileType(null);
        setFile(null);
        setInspect(null);
      }
      return;
    }
    if (stepKey === 'mode') {
      setTileType(null);
      setInputMode(null);
      return;
    }
  };

  const canSubmit = computeCanSubmit({
    tileType, inputMode, file, inspect, name, heightColumn,
    uploadPending: uploadMutation.isPending,
  });

  const submit = (e) => {
    e.preventDefault();
    if (!canSubmit) return;
    setProgress(0);
    uploadMutation.mutate();
  };

  // 빌드 완료 콜백
  const handleBuildComplete = (ok) => {
    setBuildCompleted(true);
    setBuildOk(ok);
  };

  // BuildLogStream 화면
  if (createdTileset) {
    return (
      <>
        <NavBar
          subTitle="빌드 진행 중"
          subActions={
            <Button variant="ghost" size="md" onClick={() => navigate('/')}>
              목록으로
            </Button>
          }
        />
        <main className="page-main page-main--narrow">
          <div className="upload-shell">
            <BuildLogStream
              tilesetId={createdTileset.id}
              onComplete={handleBuildComplete}
            />
            {buildCompleted && (
              <div className="upload-build-done">
                <div className={`inline-msg ${buildOk ? 'inline-msg--info' : 'inline-msg--error'}`}>
                  {buildOk
                    ? '빌드가 완료되었습니다.'
                    : '빌드에 실패했습니다. 원천 데이터 또는 좌표계 설정을 확인해 주세요.'}
                </div>
                <div className="upload-foot upload-foot--center" style={{ marginTop: 'var(--space-md)' }}>
                  {buildOk && (
                    <Button
                      variant="primary"
                      size="md"
                      onClick={() => navigate(`/viewer/${createdTileset.id}`)}
                    >
                      타일셋 보기
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="md"
                    onClick={() => navigate('/')}
                  >
                    목록으로
                  </Button>
                </div>
              </div>
            )}
          </div>
        </main>
      </>
    );
  }

  return (
    <>
      <NavBar
        subTitle="새 타일 빌드"
        subActions={
          <Button variant="ghost" size="md" onClick={() => navigate('/')}>
            취소
          </Button>
        }
      />

      <main className="page-main page-main--narrow">
        <div className="upload-shell">
          {stepperItems.length > 1 && (
            <Stepper steps={stepperItems} currentIndex={Math.max(0, currentStepIdx)} />
          )}

          {stepKey === 'type' && (
            <StepType tileType={tileType} onSelect={handleTileTypeSelect} />
          )}

          {stepKey === 'mode' && (
            <StepMode inputMode={inputMode} onSelect={handleModeSelect} onBack={goBack} />
          )}

          {stepKey === 'detail' && (
            <StepDetail
              tileType={tileType}
              inputMode={inputMode}
              file={file}
              onFileSelected={handleFileSelected}
              name={name} setName={setName}
              sourceCrs={sourceCrs} setSourceCrs={setSourceCrs}
              description={description} setDescription={setDescription}
              inspect={inspect}
              inspectPending={inspectMutation.isPending}
              inspectError={inspectMutation.error}
              heightColumn={heightColumn} setHeightColumn={setHeightColumn}
              altitudeColumn={altitudeColumn} setAltitudeColumn={setAltitudeColumn}
              heightScale={heightScale} setHeightScale={setHeightScale}
              heightDefault={heightDefault} setHeightDefault={setHeightDefault}
              uploadPending={uploadMutation.isPending}
              uploadError={uploadMutation.error}
              progress={progress}
              canSubmit={canSubmit}
              onBack={goBack}
              onSubmit={submit}
            />
          )}
        </div>
      </main>
    </>
  );
}

// =============================================================
// Step 1 — tile type 선택
// =============================================================
function StepType({ tileType, onSelect }) {
  return (
    <section className="upload-step">
      <div className="upload-step__head">
        <h1 className="upload-step__title">어떤 타일을 빌드하시겠어요?</h1>
        <p className="upload-step__subtitle">
          타일 유형에 따라 필요한 원천 데이터와 입력 옵션이 달라집니다.
        </p>
      </div>

      <div className="tile-type-grid">
        {TILE_TYPES.map((t) => {
          const meta = TILE_TYPE_META[t];
          const selected = tileType === t;
          const classes = ['tile-type-card', selected ? 'tile-type-card--selected' : '']
            .filter(Boolean)
            .join(' ');
          return (
            <button
              key={t}
              type="button"
              className={classes}
              onClick={() => onSelect(t)}
              aria-pressed={selected}
            >
              <span className="tile-type-card__icon" aria-hidden="true">{meta.icon}</span>
              <span className="tile-type-card__label">{TILE_TYPE_LABELS[t]}</span>
              <span className="tile-type-card__desc">{meta.desc}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

// =============================================================
// Step 2 — 입력 형식 (3dtiles_mago 전용)
// =============================================================
function StepMode({ inputMode, onSelect, onBack }) {
  return (
    <section className="upload-step">
      <div className="upload-step__head">
        <h1 className="upload-step__title">입력 형식을 선택하세요</h1>
        <p className="upload-step__subtitle">
          3D Tiles (mago) 는 두 가지 입력을 지원합니다. SHP 는 컬럼 기반 높이 추출이,
          glTF/GLB/OBJ/IFC 는 메시를 그대로 변환합니다.
        </p>
      </div>

      <div className="input-mode-chips">
        <Chip selected={inputMode === 'shp'} onClick={() => onSelect('shp')}>
          SHP (속성 컬럼 기반)
        </Chip>
        <Chip selected={inputMode === 'mesh'} onClick={() => onSelect('mesh')}>
          glTF / GLB / OBJ / IFC
        </Chip>
      </div>

      <div className="upload-foot">
        <Button variant="ghost" size="md" onClick={onBack}>← 이전</Button>
      </div>
    </section>
  );
}

// =============================================================
// Step 3 — 세부 입력 (tile_type / inputMode 분기)
// =============================================================
function StepDetail(props) {
  const { tileType, inputMode } = props;

  if (isShpFlow(tileType, inputMode)) {
    return <DetailShp {...props} />;
  }
  return <DetailSimple {...props} />;
}

// ---- 단순 단일 파일 흐름 ----
function DetailSimple({
  tileType, file, onFileSelected,
  name, setName, sourceCrs, setSourceCrs, description, setDescription,
  uploadPending, uploadError, progress, canSubmit, onBack, onSubmit,
}) {
  const hint = ACCEPT_HINTS[tileType] ?? 'tile_type 에 맞는 원천 파일';
  return (
    <form className="upload-step" onSubmit={onSubmit}>
      <div className="upload-step__head">
        <h1 className="upload-step__title">파일과 메타데이터를 입력하세요</h1>
        <p className="upload-step__subtitle">{TILE_TYPE_LABELS[tileType]}</p>
      </div>

      <Card>
        <UploadDropzone file={file} onFileSelected={onFileSelected} hint={hint} />
      </Card>

      <MetadataFields
        name={name} setName={setName}
        sourceCrs={sourceCrs} setSourceCrs={setSourceCrs}
        description={description} setDescription={setDescription}
      />

      <ProgressOrError
        uploadPending={uploadPending}
        uploadError={uploadError}
        progress={progress}
      />

      <div className="upload-foot">
        <Button variant="ghost" size="md" onClick={onBack} type="button">← 이전</Button>
        <div className="upload-foot__cta">
          <Button
            variant="primary"
            size="md"
            type="submit"
            disabled={!canSubmit}
          >
            {uploadPending ? '업로드 중…' : '빌드 시작'}
          </Button>
        </div>
      </div>
    </form>
  );
}

// ---- SHP 컬럼 선택 흐름 ----
function DetailShp({
  tileType,
  file, onFileSelected,
  name, setName, sourceCrs, setSourceCrs, description, setDescription,
  inspect, inspectPending, inspectError,
  heightColumn, setHeightColumn,
  altitudeColumn, setAltitudeColumn,
  heightScale, setHeightScale,
  heightDefault, setHeightDefault,
  uploadPending, uploadError, progress, canSubmit, onBack, onSubmit,
}) {
  const numericColumns = (inspect?.columns ?? []).filter((c) => c.numeric);
  const isPg2b3dm = tileType === '3dtiles_pg2b3dm';

  return (
    <form className="upload-step" onSubmit={onSubmit}>
      <div className="upload-step__head">
        <h1 className="upload-step__title">SHP 파일과 높이 컬럼을 지정하세요</h1>
        <p className="upload-step__subtitle">
          .shp + .shx + .dbf + .prj 를 zip 으로 묶어 업로드하면 컬럼 목록을 보여드립니다.
        </p>
        {isPg2b3dm && (
          <p className="upload-step__hint">
            PostGIS 에 적재 후 SFCGAL ST_Extrude 로 3D Tiles 를 생성합니다.
          </p>
        )}
      </div>

      <Card>
        <UploadDropzone
          file={file}
          onFileSelected={onFileSelected}
          accept=".zip"
          hint=".shp + .shx + .dbf + .prj 를 묶은 zip"
        />
        {inspectPending && (
          <div className="inline-msg inline-msg--info" style={{ marginTop: 'var(--space-md)' }}>
            컬럼 정보를 조회하는 중…
          </div>
        )}
        {inspectError && (
          <div className="inline-msg inline-msg--error" style={{ marginTop: 'var(--space-md)' }} role="alert">
            컬럼 조회 실패: {extractErrorMessage(inspectError)}
          </div>
        )}
      </Card>

      {inspect && (
        <>
          <Card>
            <div className="inspect-preview">
              <div className="inspect-preview__cell">
                <span className="inspect-preview__label">format</span>
                <span className="inspect-preview__value">{inspect.format}</span>
              </div>
              <div className="inspect-preview__cell">
                <span className="inspect-preview__label">features</span>
                <span className="inspect-preview__value">
                  {inspect.feature_count != null ? inspect.feature_count.toLocaleString() : '-'}
                </span>
              </div>
              <div className="inspect-preview__cell">
                <span className="inspect-preview__label">columns</span>
                <span className="inspect-preview__value">{inspect.columns.length}</span>
              </div>
            </div>
          </Card>

          <div className="shp-layout">
            <Card>
              <div className="upload-step" style={{ gap: 'var(--space-md)' }}>
                <Field
                  label="height_column"
                  htmlFor="shp-height-col"
                  required
                  help="폴리곤별 높이로 사용할 숫자 컬럼"
                >
                  <Select
                    id="shp-height-col"
                    value={heightColumn}
                    onChange={(e) => setHeightColumn(e.target.value)}
                    required
                  >
                    {numericColumns.length === 0 && (
                      <option value="">(숫자 컬럼 없음)</option>
                    )}
                    {numericColumns.map((c) => (
                      <option key={c.name} value={c.name}>
                        {formatColumnOption(c)}
                      </option>
                    ))}
                  </Select>
                </Field>

                <Field
                  label="altitude_column"
                  htmlFor="shp-alt-col"
                  help="절대 고도(해발) 컬럼이 있다면 선택. 기본은 미사용"
                >
                  <Select
                    id="shp-alt-col"
                    value={altitudeColumn}
                    onChange={(e) => setAltitudeColumn(e.target.value)}
                  >
                    <option value="">(미사용)</option>
                    {numericColumns.map((c) => (
                      <option key={c.name} value={c.name}>
                        {formatColumnOption(c)}
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
            </Card>

            <Card>
              <div className="upload-step" style={{ gap: 'var(--space-md)' }}>
                <Field
                  label="height_scale"
                  htmlFor="shp-height-scale"
                  help="컬럼 값에 곱할 계수 — 예: 층수 컬럼이면 3.0"
                >
                  <TextInput
                    id="shp-height-scale"
                    type="number"
                    step="0.1"
                    value={heightScale}
                    onChange={(e) => setHeightScale(e.target.value)}
                  />
                </Field>

                <Field
                  label="height_default"
                  htmlFor="shp-height-default"
                  help="컬럼 값이 비어있거나 0 인 피처에 적용할 기본 높이(m)"
                >
                  <TextInput
                    id="shp-height-default"
                    type="number"
                    step="0.1"
                    value={heightDefault}
                    onChange={(e) => setHeightDefault(e.target.value)}
                  />
                </Field>
              </div>
            </Card>
          </div>

          <MetadataFields
            name={name} setName={setName}
            sourceCrs={sourceCrs} setSourceCrs={setSourceCrs}
            description={description} setDescription={setDescription}
          />
        </>
      )}

      <ProgressOrError
        uploadPending={uploadPending}
        uploadError={uploadError}
        progress={progress}
      />

      <div className="upload-foot">
        <Button variant="ghost" size="md" onClick={onBack} type="button">← 이전</Button>
        <div className="upload-foot__cta">
          <Button
            variant="primary"
            size="md"
            type="submit"
            disabled={!canSubmit}
          >
            {uploadPending ? '업로드 중…' : '빌드 시작'}
          </Button>
        </div>
      </div>
    </form>
  );
}

// =============================================================
// 공용 — 메타데이터 폼 / 진행률 / 에러
// =============================================================
function MetadataFields({ name, setName, sourceCrs, setSourceCrs, description, setDescription }) {
  return (
    <Card>
      <div className="upload-step" style={{ gap: 'var(--space-md)' }}>
        <Field label="타일셋 이름" htmlFor="meta-name" required>
          <TextInput
            id="meta-name"
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="예: 서울_정사영상_2024"
            required
          />
        </Field>
        <div className="form-grid">
          <Field
            label="원천 좌표계"
            htmlFor="meta-crs"
            help="EPSG 코드. 비우면 자동 감지 시도"
          >
            <TextInput
              id="meta-crs"
              type="text"
              value={sourceCrs}
              onChange={(e) => setSourceCrs(e.target.value)}
              placeholder="예: EPSG:5186"
            />
          </Field>
          <Field
            label="설명"
            htmlFor="meta-desc"
            help="원천 출처 / 비고 등 (선택)"
          >
            <TextInput
              id="meta-desc"
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="국토지리정보원 샘플"
            />
          </Field>
        </div>
      </div>
    </Card>
  );
}

function ProgressOrError({ uploadPending, uploadError, progress }) {
  return (
    <>
      {uploadPending && (
        <div className="progress" aria-live="polite">
          <div className="progress__label">업로드 중 · {progress}%</div>
          <div className="progress__track">
            <div className="progress__bar" style={{ width: `${progress}%` }} />
          </div>
        </div>
      )}
      {uploadError && (
        <div className="inline-msg inline-msg--error" role="alert">
          업로드 실패: {extractErrorMessage(uploadError)}
        </div>
      )}
    </>
  );
}

// =============================================================
// 유틸 — step / canSubmit / buildParams
// =============================================================
function computeStepKey({ tileType, inputMode }) {
  if (!tileType) return 'type';
  if (tileType === '3dtiles_mago' && !inputMode) return 'mode';
  return 'detail';
}

function buildStepperItems({ tileType }) {
  if (tileType === '3dtiles_mago') {
    return [
      { key: 'type', label: '유형' },
      { key: 'mode', label: '입력' },
      { key: 'detail', label: '세부' },
    ];
  }
  return [
    { key: 'type', label: '유형' },
    { key: 'detail', label: '세부' },
  ];
}

function computeCanSubmit({ tileType, inputMode, file, inspect, name, heightColumn, uploadPending }) {
  if (uploadPending) return false;
  if (!tileType) return false;
  if (!name || name.trim().length === 0) return false;

  // SHP 컬럼 선택 흐름(mago+shp / pg2b3dm): inspect 응답 + heightColumn 필수
  if (isShpFlow(tileType, inputMode)) {
    if (!inspect) return false;
    if (!heightColumn) return false;
    return true;
  }

  // 일반 흐름: file 필수
  return !!file;
}

function computeBuildParams({ tileType, inputMode, heightColumn, altitudeColumn, heightScale, heightDefault }) {
  // SHP 컬럼 선택 흐름에서만 build_params 생성
  if (!isShpFlow(tileType, inputMode)) return null;
  if (!heightColumn) return null;
  /** @type {import('../api/tilesets').BuildParams} */
  const params = {
    height_column: heightColumn,
  };
  const scale = parseFloat(heightScale);
  if (!Number.isNaN(scale)) params.height_scale = scale;
  const defaultVal = parseFloat(heightDefault);
  if (!Number.isNaN(defaultVal)) params.height_default = defaultVal;
  if (altitudeColumn) params.altitude_column = altitudeColumn;
  return params;
}

function formatColumnOption(col) {
  const samples = (col.sample_values ?? []).slice(0, 2);
  if (samples.length === 0) return `${col.name} (${col.type})`;
  return `${col.name} (${col.type}, sample: ${samples.join(', ')})`;
}

function extractErrorMessage(error) {
  if (!error) return '알 수 없는 오류';
  const detail = error.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (detail) {
    try { return JSON.stringify(detail); } catch { return String(detail); }
  }
  return error.message || '알 수 없는 오류';
}

const ACCEPT_HINTS = {
  wmts:    'GeoTIFF (.tif/.tiff) 정사영상',
  terrain: 'GeoTIFF (.tif/.tiff) DEM',
  '3dtiles_mago': 'glTF (.gltf/.glb) / OBJ / IFC 등',
  '3dtiles_pg2b3dm': '.shp + .shx + .dbf + .prj 를 묶은 zip',
};
